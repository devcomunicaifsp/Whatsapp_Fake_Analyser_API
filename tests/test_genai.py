from types import SimpleNamespace

import pytest

from services.ai import genai
from services.ai.image import ImageInput
from services.search.brave import SearchResult


pytestmark = pytest.mark.anyio

RESULTS = [
    SearchResult(title="Checagem: vacina não causa autismo", url="https://lupa.example/1",
                 description="Estudos descartam relação.", age="20 de nov. de 2026"),
    SearchResult(title="Ministério da Saúde", url="https://gov.example/2", description=""),
]


class FakeModels:
    # by_model: respostas por modelo ({modelo: resultado ou exceção}); os demais usam result/error
    def __init__(self, result=None, error=None, by_model=None):
        self.result = result
        self.error = error
        self.by_model = by_model or {}
        self.calls = []

    async def generate_content(self, **kwargs):
        self.calls.append(kwargs)
        outcome = self.by_model.get(kwargs["model"], self.error or self.result)
        if isinstance(outcome, Exception):
            raise outcome
        return outcome


def fake_gemini(monkeypatch, **kwargs) -> FakeModels:
    models = FakeModels(**kwargs)
    monkeypatch.setattr(genai, "client", SimpleNamespace(aio=SimpleNamespace(models=models)))
    return models


class FakeGroq:
    # Substitui generate_groq; por padrão falha (None), como se a Groq estivesse fora
    def __init__(self, result=None):
        self.result = result
        self.calls = []

    async def __call__(self, models, contents, system_instruction, timeout_ms, task, client, image=None, temperature=None):
        self.calls.append({
            "models": models, "contents": contents, "timeout_ms": timeout_ms, "task": task, "image": image,
            "temperature": temperature,
        })
        return self.result


@pytest.fixture(autouse=True)
def groq(monkeypatch) -> FakeGroq:
    fake = FakeGroq()
    monkeypatch.setattr(genai, "generate_groq", fake)
    monkeypatch.setattr(genai, "GROQ_FIRST", False)
    return fake


# ---------- text_analisys ----------

async def test_retorna_o_texto_da_analise(monkeypatch):
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="É falsa."))

    assert await genai.text_analisys("notícia", RESULTS, None) == "É falsa."
    assert "<noticia>\nnotícia\n</noticia>" in models.calls[0]["contents"]


async def test_conteudo_inclui_data_de_hoje_e_resultados_numerados(monkeypatch):
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="ok"))

    await genai.text_analisys("Vacina causa autismo", RESULTS, None)
    contents = models.calls[0]["contents"]

    assert contents.startswith("Data de hoje: ")
    assert "[1] Checagem: vacina não causa autismo" in contents
    assert "Data: 20 de nov. de 2026" in contents
    assert "Trecho: Estudos descartam relação." in contents
    assert "Fonte: https://lupa.example/1" in contents
    assert "[2] Ministério da Saúde" in contents


async def test_sem_resultados_avisa_o_modelo(monkeypatch):
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="ok"))

    await genai.text_analisys("notícia", [], None)

    assert "Nenhum resultado disponível" in models.calls[0]["contents"]


async def test_falha_retorna_none_sem_vazar_o_erro(monkeypatch):
    fake_gemini(monkeypatch, error=RuntimeError("chave inválida"))

    assert await genai.text_analisys("notícia", RESULTS, None) is None


@pytest.mark.parametrize("text", [None, "", "   "])
async def test_resposta_sem_texto_retorna_none(monkeypatch, text):
    fake_gemini(monkeypatch, result=SimpleNamespace(text=text))

    assert await genai.text_analisys("notícia", RESULTS, None) is None


async def test_modelo_sobrecarregado_passa_para_o_proximo(monkeypatch):
    monkeypatch.setattr(genai, "ANALYSIS_MODELS", ["sobrecarregado", "reserva"])
    models = fake_gemini(monkeypatch, by_model={
        "sobrecarregado": RuntimeError("503 UNAVAILABLE"),
        "reserva": SimpleNamespace(text="*Veredito:* ❌ Falsa"),
    })

    assert await genai.text_analisys("notícia", RESULTS, None) == "*Veredito:* ❌ Falsa"
    assert [call["model"] for call in models.calls] == ["sobrecarregado", "reserva"]


async def test_resposta_vazia_tambem_passa_para_o_proximo(monkeypatch):
    monkeypatch.setattr(genai, "ANALYSIS_MODELS", ["vazio", "reserva"])
    fake_gemini(monkeypatch, by_model={
        "vazio": SimpleNamespace(text=None),
        "reserva": SimpleNamespace(text="ok"),
    })

    assert await genai.text_analisys("notícia", RESULTS, None) == "ok"


async def test_primeiro_modelo_ok_nao_chama_os_outros(monkeypatch):
    monkeypatch.setattr(genai, "ANALYSIS_MODELS", ["principal", "reserva"])
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="ok"))

    await genai.text_analisys("notícia", RESULTS, None)

    assert [call["model"] for call in models.calls] == ["principal"]


async def test_todos_os_modelos_falham_retorna_none(monkeypatch):
    monkeypatch.setattr(genai, "ANALYSIS_MODELS", ["a", "b", "c"])
    models = fake_gemini(monkeypatch, error=RuntimeError("503"))

    assert await genai.text_analisys("notícia", RESULTS, None) is None
    assert len(models.calls) == 3


async def test_cada_chamada_tem_timeout_proprio(monkeypatch):
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="ok"))

    await genai.text_analisys("notícia", RESULTS, None)
    await genai.search_query("notícia", None)

    assert models.calls[0]["config"].http_options.timeout == genai.ANALYSIS_TIMEOUT_MS
    assert models.calls[1]["config"].http_options.timeout == genai.QUERY_TIMEOUT_MS



# ---------- Gemini + Groq ----------

async def test_gemini_ok_nao_chama_a_groq(monkeypatch, groq):
    fake_gemini(monkeypatch, result=SimpleNamespace(text="ok"))

    assert await genai.text_analisys("notícia", RESULTS, None) == "ok"
    assert groq.calls == []


async def test_todos_os_gemini_falham_usa_a_groq(monkeypatch, groq):
    monkeypatch.setattr(genai, "ANALYSIS_MODELS", ["a", "b"])
    models = fake_gemini(monkeypatch, error=RuntimeError("503"))
    groq.result = "*Veredito:* ❌ Falsa"

    assert await genai.text_analisys("notícia", RESULTS, None) == "*Veredito:* ❌ Falsa"
    assert len(models.calls) == 2
    assert groq.calls[0]["models"] == genai.GROQ_ANALYSIS_MODELS
    assert groq.calls[0]["contents"] == models.calls[0]["contents"]
    assert groq.calls[0]["timeout_ms"] == genai.ANALYSIS_TIMEOUT_MS


async def test_groq_first_chama_a_groq_antes_do_gemini(monkeypatch, groq):
    monkeypatch.setattr(genai, "GROQ_FIRST", True)
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="gemini"))
    groq.result = "groq"

    assert await genai.text_analisys("notícia", RESULTS, None) == "groq"
    assert models.calls == []


async def test_groq_first_com_groq_fora_usa_o_gemini(monkeypatch, groq):
    monkeypatch.setattr(genai, "GROQ_FIRST", True)
    fake_gemini(monkeypatch, result=SimpleNamespace(text="gemini"))

    assert await genai.text_analisys("notícia", RESULTS, None) == "gemini"
    assert len(groq.calls) == 1


async def test_gemini_e_groq_falham_retorna_none(monkeypatch, groq):
    fake_gemini(monkeypatch, error=RuntimeError("503"))

    assert await genai.text_analisys("notícia", RESULTS, None) is None
    assert len(groq.calls) == 1


# ---------- temperatura ----------

async def test_analise_na_groq_usa_temperatura_baixa(monkeypatch, groq):
    models = fake_gemini(monkeypatch, error=RuntimeError("503"))
    groq.result = "ok"

    await genai.text_analisys("notícia", RESULTS, None)

    assert groq.calls[0]["temperature"] == genai.GROQ_ANALYSIS_TEMPERATURE
    # Gemini 3 fica com a temperatura padrão
    assert models.calls[0]["config"].temperature is None


async def test_consulta_e_imagem_mantem_a_temperatura_padrao(monkeypatch, groq):
    fake_gemini(monkeypatch, error=RuntimeError("503"))
    groq.result = "consulta"

    await genai.search_query("notícia", None)
    await genai.image_extraction(ImageInput(data=b"x", mime_type="image/png"), None, None)

    assert [call["temperature"] for call in groq.calls] == [None, None]


# ---------- modelo que respondeu (modelo_ia no registro) ----------

async def test_guarda_o_modelo_do_gemini_que_respondeu(monkeypatch):
    monkeypatch.setattr(genai, "ANALYSIS_MODELS", ["a", "b"])
    fake_gemini(monkeypatch, result=SimpleNamespace(text="ok"), by_model={"a": RuntimeError("503")})

    await genai.text_analisys("notícia", RESULTS, None)

    assert genai.answered_model.get() == "b"


async def test_falha_geral_limpa_o_modelo_da_analise_anterior(monkeypatch):
    genai.answered_model.set("modelo-da-mensagem-anterior")
    fake_gemini(monkeypatch, error=RuntimeError("503"))

    assert await genai.text_analisys("notícia", RESULTS, None) is None
    assert genai.answered_model.get() is None


async def test_consulta_usa_os_modelos_de_consulta_da_groq(monkeypatch, groq):
    fake_gemini(monkeypatch, error=RuntimeError("503"))
    groq.result = "vacina autismo"

    assert await genai.search_query("notícia", None) == "vacina autismo"
    assert groq.calls[0]["models"] == genai.GROQ_QUERY_MODELS
    assert groq.calls[0]["timeout_ms"] == genai.QUERY_TIMEOUT_MS


# ---------- search_query ----------

async def test_consulta_usa_primeira_linha_sem_aspas(monkeypatch):
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text='"vacina autismo Anvisa"\nexplicação'))

    assert await genai.search_query("URGENTE!!! vacina causa autismo", None) == "vacina autismo Anvisa"
    assert models.calls[0]["contents"] == "URGENTE!!! vacina causa autismo"


async def test_consulta_falha_retorna_none(monkeypatch):
    fake_gemini(monkeypatch, error=RuntimeError("timeout"))

    assert await genai.search_query("notícia", None) is None


@pytest.mark.parametrize("text", [None, "", "   "])
async def test_consulta_vazia_retorna_none(monkeypatch, text):
    fake_gemini(monkeypatch, result=SimpleNamespace(text=text))

    assert await genai.search_query("notícia", None) is None


# ---------- image_extraction ----------

IMAGE = ImageInput(data=b"\xff\xd8imagem", mime_type="image/jpeg")


async def test_imagem_vai_junto_do_texto_para_o_gemini(monkeypatch):
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="  Manchete: vacina causa autismo  "))

    assert await genai.image_extraction(IMAGE, "isso é verdade?", None) == "Manchete: vacina causa autismo"

    call = models.calls[0]
    image_part, text = call["contents"]
    assert image_part.inline_data.data == IMAGE.data
    assert image_part.inline_data.mime_type == "image/jpeg"
    assert "<legenda>\nisso é verdade?\n</legenda>" in text
    assert call["model"] == genai.VISION_MODELS[0]
    assert call["config"].http_options.timeout == genai.IMAGE_TIMEOUT_MS
    assert call["config"].system_instruction == genai.get_prompt_text("image_extraction")


async def test_imagem_sem_legenda_avisa_o_modelo(monkeypatch):
    models = fake_gemini(monkeypatch, result=SimpleNamespace(text="texto"))

    await genai.image_extraction(IMAGE, "  ", None)

    assert models.calls[0]["contents"][1] == "Imagem enviada pelo usuário, sem legenda."


@pytest.mark.parametrize("text", ["SEM_NOTICIA", "sem_noticia.", "  SEM_NOTICIA\n"])
async def test_imagem_sem_noticia_retorna_o_marcador(monkeypatch, text):
    fake_gemini(monkeypatch, result=SimpleNamespace(text=text))

    assert await genai.image_extraction(IMAGE, None, None) == genai.NO_NEWS_MARKER


async def test_imagem_com_gemini_fora_usa_os_modelos_de_visao_da_groq(monkeypatch, groq):
    fake_gemini(monkeypatch, error=RuntimeError("503"))
    groq.result = "texto da imagem"

    assert await genai.image_extraction(IMAGE, None, None) == "texto da imagem"
    assert groq.calls[0]["models"] == genai.GROQ_VISION_MODELS
    assert groq.calls[0]["image"] is IMAGE
    assert groq.calls[0]["timeout_ms"] == genai.IMAGE_TIMEOUT_MS


async def test_imagem_comeca_pelo_gemini_mesmo_com_groq_first(monkeypatch, groq):
    monkeypatch.setattr(genai, "GROQ_FIRST", True)
    fake_gemini(monkeypatch, result=SimpleNamespace(text="gemini"))
    groq.result = "groq"

    assert await genai.image_extraction(IMAGE, None, None) == "gemini"
    assert groq.calls == []


async def test_imagem_com_os_dois_provedores_fora_retorna_none(monkeypatch, groq):
    fake_gemini(monkeypatch, error=RuntimeError("503"))

    assert await genai.image_extraction(IMAGE, None, None) is None


async def test_texto_nao_envia_imagem_para_a_groq(monkeypatch, groq):
    fake_gemini(monkeypatch, error=RuntimeError("503"))

    await genai.text_analisys("notícia", RESULTS, None)

    assert groq.calls[0]["image"] is None


def test_modelos_de_visao_da_groq_nao_incluem_gpt_oss():
    assert genai.GROQ_VISION_MODELS
    assert not any("gpt-oss" in model for model in genai.GROQ_VISION_MODELS)


def test_prompts_existem():
    assert genai.get_prompt_text("prompt")
    assert genai.get_prompt_text("search_query")
    assert genai.NO_NEWS_MARKER in genai.get_prompt_text("image_extraction")
