import hashlib
import uuid
from datetime import datetime
from decimal import Decimal

import pytest

from services.analysis.news import NewsAnalysis, Verdict
from services.registry import news as registry
from services.registry.ddd import UF_DDDS, uf_from_jid
from services.search.brave import SearchResult


pytestmark = pytest.mark.anyio

BOT_ID = "7e9f8170-1961-4006-9781-87d067389ee0"
NEWS_ID = uuid.UUID("11111111-1111-1111-1111-111111111111")
CATEGORY_ID = uuid.UUID("22222222-2222-2222-2222-222222222222")
UF_ID = uuid.UUID("33333333-3333-3333-3333-333333333333")
NOW = datetime(2026, 12, 7, 21, 0, 0)

ANALYSIS = NewsAnalysis(
    notice="Vacina causa autismo",
    message="*Veredito:* ❌ Falsa ...",
    verdict=Verdict.FALSE,
    justification="Estudos descartam relação.",
    title="Vacina não causa autismo",
    category="Saúde",
    confidence=0.95,
    model="gemini-teste",
    sources=(
        SearchResult(title="Lupa", url="https://lupa.example/1", description="Checagem da Lupa"),
        SearchResult(title="Ministério", url="https://gov.example/2", description=""),
    ),
)


# Cursor do pymssql simulado: responde aos SELECTs pela tabela consultada
class FakeCursor:
    def __init__(self, existing_news=None, category=CATEGORY_ID, uf=UF_ID):
        self.rows = {"dbo.Noticia": existing_news, "dbo.Categoria": category, "dbo.Uf": uf}
        self.executed: list[tuple[str, tuple]] = []
        self.last_row = None

    def execute(self, query, params=()):
        self.executed.append((" ".join(query.split()), params))
        if query.lstrip().startswith("SELECT"):
            table = next(name for name in self.rows if f"FROM {name} " in query + " ")
            value = self.rows[table]
            self.last_row = (value,) if value is not None else None

    def fetchone(self):
        return self.last_row

    def inserts(self, table: str) -> list[tuple]:
        return [params for query, params in self.executed if query.startswith(f"INSERT INTO dbo.{table} ")]


@pytest.fixture(autouse=True)
def bot_user(monkeypatch):
    monkeypatch.setattr(registry.azure.settings, "DB_BOT_USER_ID", BOT_ID)


# ---------- save_news ----------

def test_noticia_nova_grava_noticia_fontes_e_origem():
    cursor = FakeCursor()

    registry.save_news(cursor, ANALYSIS, "SP", NOW)

    [news] = cursor.inserts("Noticia")
    news_id = news[0]
    assert news[1:] == (
        "Vacina não causa autismo",
        "Vacina causa autismo",
        str(CATEGORY_ID),
        registry.content_hash("Vacina causa autismo"),
        BOT_ID,
        False,
        "FALSA: Estudos descartam relação.",
        "gemini-teste",
        Decimal("0.95"),
        NOW,
    )

    sources = cursor.inserts("Fonte_Consultada")
    assert [source[1:] for source in sources] == [
        (news_id, "https://lupa.example/1", "Checagem da Lupa"),
        # Sem descrição, o resumo (NOT NULL) usa o título
        (news_id, "https://gov.example/2", "Ministério"),
    ]

    [origin] = cursor.inserts("Origem")
    assert origin[1:] == (BOT_ID, news_id, str(UF_ID), NOW)


def test_noticia_ja_registrada_so_grava_a_origem():
    cursor = FakeCursor(existing_news=NEWS_ID)

    registry.save_news(cursor, ANALYSIS, "SP", NOW)

    assert cursor.inserts("Noticia") == []
    assert cursor.inserts("Fonte_Consultada") == []
    [origin] = cursor.inserts("Origem")
    assert origin[2] == str(NEWS_ID)


def test_sem_uf_grava_a_noticia_e_pula_a_origem():
    cursor = FakeCursor()

    registry.save_news(cursor, ANALYSIS, None, NOW)

    assert len(cursor.inserts("Noticia")) == 1
    assert cursor.inserts("Origem") == []


def test_uf_nao_cadastrada_no_banco_pula_a_origem():
    cursor = FakeCursor(uf=None)

    registry.save_news(cursor, ANALYSIS, "PE", NOW)

    assert len(cursor.inserts("Noticia")) == 1
    assert cursor.inserts("Origem") == []


def test_categoria_fora_da_lista_fica_nula():
    cursor = FakeCursor(category=None)

    registry.save_news(cursor, ANALYSIS, "SP", NOW)

    assert cursor.inserts("Noticia")[0][3] is None


@pytest.mark.parametrize(("verdict", "value", "prefix"), [
    (Verdict.TRUE, True, "VERDADEIRA: "),
    (Verdict.FALSE, False, "FALSA: "),
    (Verdict.UNCONFIRMED, None, "NÃO CONFIRMADA: "),
    (None, None, ""),
])
def test_veredito_vira_bit_e_prefixo_da_justificativa(verdict, value, prefix):
    cursor = FakeCursor()
    analysis = NewsAnalysis(**{**ANALYSIS.__dict__, "verdict": verdict, "confidence": None, "category": None})

    registry.save_news(cursor, analysis, "SP", NOW)

    news = cursor.inserts("Noticia")[0]
    assert news[6] is value
    assert news[7] == f"{prefix}Estudos descartam relação."
    assert news[9] is None


def test_hash_igual_ao_do_bot_do_telegram():
    # Telegram: SHA-256 do texto em minúsculas (lido do banco em 2026-12-07)
    expected = hashlib.sha256("receita libera devolução do dpvat".encode()).hexdigest()

    assert registry.content_hash("  Receita libera devolução do DPVAT ") == expected


# ---------- register_news / schedule_registration ----------

async def test_falha_do_banco_so_vai_para_o_log(monkeypatch, caplog):
    async def failing_transaction(work):
        raise RuntimeError("40613 banco indisponível")

    monkeypatch.setattr(registry.azure, "run_in_transaction", failing_transaction)

    await registry.register_news(ANALYSIS, "5519999999999@s.whatsapp.net", NOW)

    assert "Falha ao registrar a notícia no banco" in caplog.text


async def test_registra_com_a_uf_do_ddd(monkeypatch):
    cursor = FakeCursor()

    async def fake_transaction(work):
        return work(cursor)

    monkeypatch.setattr(registry.azure, "run_in_transaction", fake_transaction)

    await registry.register_news(ANALYSIS, "5519999999999@s.whatsapp.net", NOW)

    assert ("SELECT uf_id FROM dbo.Uf WHERE sigla = %s", ("SP",)) in cursor.executed
    assert len(cursor.inserts("Origem")) == 1


async def test_sem_configuracao_nao_agenda_nada(monkeypatch):
    monkeypatch.setattr(registry.azure, "is_configured", lambda: False)
    monkeypatch.setattr(registry, "register_news", None)  # chamaria e quebraria

    registry.schedule_registration(ANALYSIS, "5519999999999@s.whatsapp.net")

    assert registry.pending_tasks == set()


async def test_agenda_o_registro_em_segundo_plano(monkeypatch):
    calls = []

    async def fake_register(analysis, jid, analysed_at):
        calls.append((analysis, jid))

    monkeypatch.setattr(registry.azure, "is_configured", lambda: True)
    monkeypatch.setattr(registry, "register_news", fake_register)

    registry.schedule_registration(ANALYSIS, "5519999999999@s.whatsapp.net")
    # Retorna antes de registrar: a conversa não espera o banco
    assert calls == []

    [task] = registry.pending_tasks
    await task
    assert calls == [(ANALYSIS, "5519999999999@s.whatsapp.net")]
    assert registry.pending_tasks == set()


# ---------- DDD → UF ----------

@pytest.mark.parametrize(("jid", "uf"), [
    ("5519999999999@s.whatsapp.net", "SP"),
    ("5511912345678@s.whatsapp.net", "SP"),
    ("552112345678@s.whatsapp.net", "RJ"),
    ("5581999999999@s.whatsapp.net", "PE"),
    ("5561999999999:12@s.whatsapp.net", "DF"),
    # DDD que não existe
    ("5520999999999@s.whatsapp.net", None),
    # Número de outro país
    ("14155552671@s.whatsapp.net", None),
    # @lid do Baileys: identificador sem o telefone
    ("123456789012345@lid", None),
    (None, None),
    ("", None),
])
def test_uf_pelo_ddd(jid, uf):
    assert uf_from_jid(jid) == uf


def test_todos_os_ddds_tem_um_estado_so():
    ddds = [ddd for ddds in UF_DDDS.values() for ddd in ddds]

    assert len(ddds) == len(set(ddds)) == 67
    assert len(UF_DDDS) == 27
