import pytest

from services.database import azure


pytestmark = pytest.mark.anyio


class FakeConnection:
    def __init__(self):
        self.events: list[str] = []

    def cursor(self):
        self.events.append("cursor")
        return "cursor"

    def commit(self):
        self.events.append("commit")

    def rollback(self):
        self.events.append("rollback")

    def close(self):
        self.events.append("close")


@pytest.fixture
def no_wait(monkeypatch):
    sleeps: list[float] = []

    async def fake_sleep(seconds):
        sleeps.append(seconds)

    monkeypatch.setattr(azure.asyncio, "sleep", fake_sleep)
    return sleeps


def test_desligado_sem_as_variaveis_db():
    # O conftest deixa as variáveis DB_* vazias
    assert azure.is_configured() is False


def test_ligado_com_todas_as_variaveis(monkeypatch):
    for name in ("DB_SERVER", "DB_DATABASE", "DB_USER", "DB_PASSWORD", "DB_BOT_USER_ID"):
        monkeypatch.setattr(azure.settings, name, "x")

    assert azure.is_configured() is True

    monkeypatch.setattr(azure.settings, "DB_BOT_USER_ID", "")
    assert azure.is_configured() is False


async def test_transacao_faz_commit_e_fecha(monkeypatch, no_wait):
    connection = FakeConnection()
    monkeypatch.setattr(azure, "connect", lambda: connection)

    result = await azure.run_in_transaction(lambda cursor: f"feito com {cursor}")

    assert result == "feito com cursor"
    assert connection.events == ["cursor", "commit", "close"]


async def test_erro_faz_rollback_fecha_e_propaga(monkeypatch, no_wait):
    connection = FakeConnection()
    monkeypatch.setattr(azure, "connect", lambda: connection)

    def failing(cursor):
        raise ValueError("insert falhou")

    with pytest.raises(ValueError):
        await azure.run_in_transaction(failing)

    assert connection.events == ["cursor", "rollback", "close"]


async def test_banco_pausado_tenta_de_novo(monkeypatch, no_wait):
    connection = FakeConnection()
    attempts = []

    def connect():
        attempts.append(1)
        if len(attempts) < 3:
            raise RuntimeError("40613 Database is not currently available")
        return connection

    monkeypatch.setattr(azure, "connect", connect)

    assert await azure.run_in_transaction(lambda cursor: "ok") == "ok"
    assert len(attempts) == 3
    assert no_wait == [azure.RETRY_DELAY, azure.RETRY_DELAY]


async def test_desiste_depois_de_todas_as_tentativas(monkeypatch, no_wait):
    def connect():
        raise RuntimeError("40613")

    monkeypatch.setattr(azure, "connect", connect)

    with pytest.raises(RuntimeError):
        await azure.run_in_transaction(lambda cursor: "ok")

    assert len(no_wait) == azure.CONNECT_ATTEMPTS - 1
