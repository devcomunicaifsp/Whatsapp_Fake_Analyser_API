import json

import httpx
import pytest

from services.evolution import chats


pytestmark = pytest.mark.anyio


def fake_client(outcome) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if isinstance(outcome, Exception):
            raise outcome
        status, body = outcome
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), requests


async def test_pede_a_midia_pelo_id_da_mensagem():
    media = {"base64": "aGVsbG8=", "mimetype": "image/jpeg"}
    client, requests = fake_client((200, media))

    assert await chats.get_media_base64("test-instance", "ABC", client) == media

    request = requests[0]
    assert str(request.url) == "http://evolution-api.test:8080/chat/getBase64FromMediaMessage/test-instance"
    assert request.headers["apikey"] == "test-evolution-key"
    assert json.loads(request.content) == {"message": {"key": {"id": "ABC"}}, "convertToMp4": False}


@pytest.mark.parametrize("outcome", [
    (400, {"message": "Message not found"}),
    (500, {}),
    (200, {"mimetype": "image/jpeg"}),
    (200, []),
    httpx.ConnectError("fora do ar"),
    httpx.ReadTimeout("timeout"),
])
async def test_falha_retorna_none(outcome):
    client, _ = fake_client(outcome)

    assert await chats.get_media_base64("test-instance", "ABC", client) is None
