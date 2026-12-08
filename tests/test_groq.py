import json

import httpx
import pytest

from services.ai import groq
from services.ai.image import ImageInput


pytestmark = pytest.mark.anyio


def chat_response(text) -> dict:
    return {"choices": [{"message": {"role": "assistant", "content": text}}]}


# by_model: resposta por modelo ({modelo: (status, corpo) ou exceção}); guarda os requests enviados
def fake_client(by_model: dict) -> tuple[httpx.AsyncClient, list[httpx.Request]]:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        outcome = by_model[json.loads(request.content)["model"]]
        if isinstance(outcome, Exception):
            raise outcome
        status, body = outcome
        return httpx.Response(status, json=body)

    return httpx.AsyncClient(transport=httpx.MockTransport(handler)), requests


async def generate(client, models=("principal",)):
    return await groq.generate_groq(list(models), "a notícia", "o prompt", 20_000, "análise", client)


async def test_envia_o_request_no_formato_da_openai():
    client, requests = fake_client({"principal": (200, chat_response("ok"))})

    assert await generate(client) == "ok"

    request = requests[0]
    assert str(request.url) == groq.GROQ_CHAT_URL
    assert request.headers["Authorization"] == "Bearer test-groq-key"
    assert json.loads(request.content) == {
        "model": "principal",
        "messages": [
            {"role": "system", "content": "o prompt"},
            {"role": "user", "content": "a notícia"},
        ],
    }


async def test_envia_a_temperatura_so_quando_informada():
    client, requests = fake_client({"principal": (200, chat_response("ok"))})

    await groq.generate_groq(["principal"], "a notícia", "o prompt", 20_000, "análise", client, temperature=0.2)
    await generate(client)

    assert json.loads(requests[0].content)["temperature"] == 0.2
    assert "temperature" not in json.loads(requests[1].content)


async def test_guarda_o_modelo_que_respondeu():
    client, _ = fake_client({"principal": (429, {}), "reserva": (200, chat_response("ok"))})
    groq.answered_model.set(None)

    assert await generate(client, models=("principal", "reserva")) == "ok"
    assert groq.answered_model.get() == "reserva"


async def test_com_imagem_envia_texto_e_data_url():
    client, requests = fake_client({"visao": (200, chat_response("texto da imagem"))})
    image = ImageInput(data=b"hello", mime_type="image/png")

    result = await groq.generate_groq(["visao"], "a legenda", "o prompt", 25_000, "leitura", client, image=image)

    assert result == "texto da imagem"
    assert json.loads(requests[0].content)["messages"] == [
        {"role": "system", "content": "o prompt"},
        {"role": "user", "content": [
            {"type": "text", "text": "a legenda"},
            {"type": "image_url", "image_url": {"url": "data:image/png;base64,aGVsbG8="}},
        ]},
    ]


@pytest.mark.parametrize("outcome", [
    (429, {"error": {"message": "Rate limit reached"}}),
    (503, {"error": {"message": "Service unavailable"}}),
    httpx.ReadTimeout("timeout"),
    (200, chat_response(None)),
    (200, chat_response("   ")),
    (200, {"inesperado": True}),
])
async def test_falha_ou_resposta_vazia_passa_para_o_proximo(outcome):
    client, requests = fake_client({"falho": outcome, "reserva": (200, chat_response("ok"))})

    assert await generate(client, ["falho", "reserva"]) == "ok"
    assert len(requests) == 2


async def test_todos_falham_retorna_none():
    client, requests = fake_client({"a": (500, {}), "b": (429, {})})

    assert await generate(client, ["a", "b"]) is None
    assert len(requests) == 2


async def test_remove_o_bloco_de_raciocinio():
    client, _ = fake_client({"principal": (200, chat_response("<think>\nhmm\n</think>\n*Veredito:* ❌ Falsa"))})

    assert await generate(client) == "*Veredito:* ❌ Falsa"
