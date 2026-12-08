import asyncio
import logging
from typing import Callable, TypeVar

import pymssql

from settings.settings import Settings

logger = logging.getLogger(__name__)

settings = Settings()

T = TypeVar("T")

# O FakeAnalyzerDB é serverless: parado, ele pausa e a primeira conexão falha (erro 40613)
# enquanto o banco "acorda", o que leva de 30 s a 1 min. Por isso várias tentativas espaçadas.
CONNECT_ATTEMPTS = 5
RETRY_DELAY = 15

# Em segundos
LOGIN_TIMEOUT = 30
QUERY_TIMEOUT = 30


# Sem as variáveis DB_* no .env o registro fica desligado e o bot funciona igual
def is_configured() -> bool:
    return all((
        settings.DB_SERVER,
        settings.DB_DATABASE,
        settings.DB_USER,
        settings.DB_PASSWORD,
        settings.DB_BOT_USER_ID,
    ))


def connect() -> pymssql.Connection:
    # TDS 7.4: o Azure SQL exige conexão criptografada (TLS)
    return pymssql.connect(
        server=settings.DB_SERVER,
        port=settings.DB_PORT,
        user=settings.DB_USER,
        password=settings.DB_PASSWORD,
        database=settings.DB_DATABASE,
        login_timeout=LOGIN_TIMEOUT,
        timeout=QUERY_TIMEOUT,
        tds_version="7.4",
        autocommit=False,
    )


# Executa work(cursor) numa transação: commit se der certo, rollback e exceção se falhar.
# O pymssql é síncrono, então tudo roda numa thread para não travar o bot.
async def run_in_transaction(work: Callable[[pymssql.Cursor], T]) -> T:
    connection = await connect_with_retry()
    try:
        return await asyncio.to_thread(run_work, connection, work)
    finally:
        await asyncio.to_thread(connection.close)


async def connect_with_retry() -> pymssql.Connection:
    for attempt in range(1, CONNECT_ATTEMPTS + 1):
        try:
            return await asyncio.to_thread(connect)
        except Exception as error:
            if attempt == CONNECT_ATTEMPTS:
                raise
            logger.warning(
                "Banco indisponível (tentativa %d de %d), tentando de novo em %ds: %s",
                attempt, CONNECT_ATTEMPTS, RETRY_DELAY, str(error)[:200],
            )
            await asyncio.sleep(RETRY_DELAY)

    raise RuntimeError("CONNECT_ATTEMPTS precisa ser maior que zero")


def run_work(connection: pymssql.Connection, work: Callable[[pymssql.Cursor], T]) -> T:
    cursor = connection.cursor()
    try:
        result = work(cursor)
        connection.commit()
        return result
    except Exception:
        connection.rollback()
        raise
