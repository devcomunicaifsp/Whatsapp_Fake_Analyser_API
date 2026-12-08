import asyncio
import hashlib
import logging
import uuid
from datetime import datetime, timezone
from decimal import Decimal

import pymssql

from services.analysis.news import NewsAnalysis, Verdict
from services.database import azure
from services.registry.ddd import uf_from_jid

logger = logging.getLogger(__name__)

# Registro das notícias analisadas no Azure SQL (FakeAnalyzerDB), compartilhado com o portal
# e os bots do Telegram e do Instagram. Roda depois da resposta ao usuário, em segundo plano:
# nunca atrasa nem impede a conversa, e as falhas só vão para o log.

# Fonte_Consultada.url é nvarchar(2048)
MAX_URL_CHARS = 2048

# verdadeiro_ia é bit; sem confirmação fica nulo
VERDICT_VALUES = {
    Verdict.TRUE: True,
    Verdict.FALSE: False,
    Verdict.UNCONFIRMED: None,
}

# Registros em andamento: o asyncio só guarda referência fraca às tarefas
pending_tasks: set[asyncio.Task] = set()

# Um registro por vez: duas pessoas mandando a mesma notícia ao mesmo tempo não a duplicam
registry_lock = asyncio.Lock()


# Agenda o registro e retorna na hora; a conversa segue sem esperar o banco
def schedule_registration(analysis: NewsAnalysis, jid: str) -> None:
    if not azure.is_configured():
        return

    analysed_at = datetime.now(timezone.utc).replace(tzinfo=None)
    task = asyncio.create_task(register_news(analysis, jid, analysed_at))
    pending_tasks.add(task)
    task.add_done_callback(pending_tasks.discard)


async def register_news(analysis: NewsAnalysis, jid: str, analysed_at: datetime) -> None:
    uf = uf_from_jid(jid)
    try:
        async with registry_lock:
            await azure.run_in_transaction(lambda cursor: save_news(cursor, analysis, uf, analysed_at))
    except Exception:
        logger.exception("Falha ao registrar a notícia no banco")


# Notícia nova: Noticia + Fonte_Consultada. Já registrada (mesmo hash): só a Origem nova,
# sem mudar o veredito que já está lá. A Origem fica de fora quando não há UF.
def save_news(cursor: pymssql.Cursor, analysis: NewsAnalysis, uf: str | None, analysed_at: datetime) -> None:
    notice_hash = content_hash(analysis.notice)

    cursor.execute("SELECT TOP 1 noticia_id FROM dbo.Noticia WHERE hash_conteudo = %s", (notice_hash,))
    row = cursor.fetchone()

    if row:
        news_id = str(row[0])
        logger.info("Notícia já registrada (%s); só a origem será adicionada", news_id)
    else:
        news_id = insert_news(cursor, analysis, notice_hash, analysed_at)
        logger.info("Notícia registrada (%s) com %d fonte(s)", news_id, len(analysis.sources))

    uf_id = find_uf_id(cursor, uf)
    if uf_id is None:
        logger.info("Origem não registrada: estado não identificado ou não cadastrado (%s)", uf or "sem DDD")
        return

    cursor.execute(
        """INSERT INTO dbo.Origem (origem_id, usuario_id, noticia_id, uf_id, data)
           VALUES (%s, %s, %s, %s, %s)""",
        (str(uuid.uuid4()), azure.settings.DB_BOT_USER_ID, news_id, uf_id, analysed_at),
    )
    logger.info("Origem registrada (%s)", uf)


def insert_news(cursor: pymssql.Cursor, analysis: NewsAnalysis, notice_hash: str, analysed_at: datetime) -> str:
    news_id = str(uuid.uuid4())
    confidence = Decimal(str(analysis.confidence)) if analysis.confidence is not None else None

    cursor.execute(
        """INSERT INTO dbo.Noticia (
               noticia_id, titulo, texto, imagem, categoria_id, hash_conteudo, cadastrado_por,
               visualizacoes, verdadeiro_ia, justificativa, modelo_ia, confianca_ia,
               data_classificacao_ia, verificado
           ) VALUES (%s, %s, %s, NULL, %s, %s, %s, 0, %s, %s, %s, %s, %s, 0)""",
        (
            news_id,
            analysis.title,
            analysis.notice,
            find_category_id(cursor, analysis.category),
            notice_hash,
            azure.settings.DB_BOT_USER_ID,
            VERDICT_VALUES.get(analysis.verdict),
            format_justification(analysis),
            analysis.model,
            confidence,
            analysed_at,
        ),
    )

    for source in analysis.sources:
        cursor.execute(
            "INSERT INTO dbo.Fonte_Consultada (fonte_id, noticia_id, url, resumo) VALUES (%s, %s, %s, %s)",
            (str(uuid.uuid4()), news_id, source.url[:MAX_URL_CHARS], source.description or source.title or source.url),
        )

    return news_id


# Mesmo cálculo do bot do Telegram: SHA-256 do texto em minúsculas. Assim a mesma mensagem
# enviada pelos dois bots vira uma notícia só. (O portal usa MD5 do título.)
def content_hash(notice: str) -> str:
    return hashlib.sha256(notice.strip().lower().encode("utf-8")).hexdigest()


# Como o Telegram: "FALSA: explicação"
def format_justification(analysis: NewsAnalysis) -> str | None:
    if not analysis.justification:
        return None
    if analysis.verdict is None:
        return analysis.justification
    return f"{analysis.verdict.value}: {analysis.justification}"


def find_category_id(cursor: pymssql.Cursor, name: str | None) -> str | None:
    if not name:
        return None

    cursor.execute("SELECT TOP 1 categoria_id FROM dbo.Categoria WHERE nome = %s", (name,))
    row = cursor.fetchone()
    if row is None:
        logger.info("Categoria fora da lista do banco: %s", name)
        return None
    return str(row[0])


def find_uf_id(cursor: pymssql.Cursor, uf: str | None) -> str | None:
    if uf is None:
        return None

    cursor.execute("SELECT uf_id FROM dbo.Uf WHERE sigla = %s", (uf,))
    row = cursor.fetchone()
    return str(row[0]) if row else None
