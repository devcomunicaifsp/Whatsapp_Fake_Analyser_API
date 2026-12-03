import base64

import pytest

from services.ai.image import ImageInput
from services.analysis import news
from services.search.brave import SearchResult


pytestmark = pytest.mark.anyio

RESULTS = [SearchResult(title=f"T{i}", url=f"https://fonte{i}.example", description="") for i in range(1, 7)]


class Pipeline:
    def __init__(self, monkeypatch, query="consulta gerada", results=RESULTS, analysis="*Veredito:* ❌ Falsa [2]"):
        self.query = query
        self.results = results
        self.analysis = analysis
        self.calls: list[tuple] = []

        monkeypatch.setattr(news, "search_query", self.search_query)
        monkeypatch.setattr(news, "search_web", self.search_web)
        monkeypatch.setattr(news, "text_analisys", self.text_analisys)

    async def search_query(self, notice, client):
        self.calls.append(("search_query", notice))
        return self.query

    async def search_web(self, query, client):
        self.calls.append(("search_web", query))
        return self.results

    async def text_analisys(self, notice, results, client):
        self.calls.append(("text_analisys", notice, results))
        return self.analysis


async def test_fluxo_consulta_busca_e_analise_em_ordem(monkeypatch):
    pipeline = Pipeline(monkeypatch)

    await news.analyse_news("Notícia", client=None)

    assert pipeline.calls == [
        ("search_query", "Notícia"),
        ("search_web", "consulta gerada"),
        ("text_analisys", "Notícia", RESULTS),
    ]


async def test_sem_consulta_do_gemini_usa_o_comeco_da_noticia(monkeypatch):
    pipeline = Pipeline(monkeypatch, query=None)

    await news.analyse_news("🚨 Vacina causa autismo", client=None)

    assert pipeline.calls[1] == ("search_web", "Vacina causa autismo")


async def test_falha_da_busca_ainda_analisa_sem_fontes(monkeypatch):
    pipeline = Pipeline(monkeypatch, results=[], analysis="*Veredito:* ❓ Não foi possível confirmar")

    result = await news.analyse_news("Notícia", client=None)

    assert pipeline.calls[2] == ("text_analisys", "Notícia", [])
    assert result == "*Veredito:* ❓ Não foi possível confirmar"


async def test_falha_da_analise_retorna_none(monkeypatch):
    Pipeline(monkeypatch, analysis=None)

    assert await news.analyse_news("Notícia", client=None) is None


async def test_anexa_os_links_citados(monkeypatch):
    Pipeline(monkeypatch, analysis="*Justificativa:* segundo [3] e [1][3].")

    result = await news.analyse_news("Notícia", client=None)

    assert result.endswith("*Fontes:*\n[3] https://fonte3.example\n[1] https://fonte1.example")


def test_sem_citacao_lista_os_3_primeiros():
    result = news.append_sources("Análise", RESULTS)

    assert result == (
        "Análise\n\n*Fontes:*\n"
        "[1] https://fonte1.example\n[2] https://fonte2.example\n[3] https://fonte3.example"
    )


def test_ignora_citacoes_inexistentes_e_limita_a_5():
    result = news.append_sources("[9] [6] [5] [4] [3] [2] [1]", RESULTS)

    assert "fonte9" not in result
    assert result.count("https://") == news.MAX_SOURCES


def test_sem_resultados_nao_anexa_fontes():
    assert news.append_sources("Análise", []) == "Análise"


# ---------- load_image ----------

def test_decodifica_o_base64_da_evolution():
    image = news.load_image("aGVsbG8=", "image/jpeg")

    assert image == ImageInput(data=b"hello", mime_type="image/jpeg")


def test_sem_mimetype_assume_jpeg_e_ignora_parametros():
    assert news.load_image("aGVsbG8=", None).mime_type == "image/jpeg"
    assert news.load_image("aGVsbG8=", "Image/PNG; charset=x").mime_type == "image/png"


def test_aceita_data_url_e_quebras_de_linha():
    image = news.load_image("data:image/webp;base64,aGVs\nbG8=", None)

    assert image == ImageInput(data=b"hello", mime_type="image/webp")


@pytest.mark.parametrize("value", [None, "", "não é base64!", "aGVsbG8"])
def test_base64_ausente_ou_invalido(value):
    with pytest.raises(news.InvalidImageError):
        news.load_image(value, "image/jpeg")


def test_formato_nao_suportado():
    with pytest.raises(news.InvalidImageError):
        news.load_image("aGVsbG8=", "image/gif")


def test_imagem_grande_demais_nem_e_decodificada(monkeypatch):
    monkeypatch.setattr(news, "MAX_IMAGE_BYTES", 10)
    value = base64.b64encode(b"x" * 11).decode()

    with pytest.raises(news.ImageTooLargeError):
        news.load_image(value, "image/jpeg")

    assert news.load_image(base64.b64encode(b"x" * 10).decode(), "image/jpeg").data == b"x" * 10


def test_repr_da_imagem_nao_mostra_o_conteudo():
    assert "hello" not in repr(news.load_image("aGVsbG8=", None))


# ---------- analyse_image ----------

IMAGE = ImageInput(data=b"hello", mime_type="image/jpeg")


class ImagePipeline:
    def __init__(self, monkeypatch, extracted="Manchete: vacina causa autismo", analysis="*Veredito:* ❌ Falsa"):
        self.extracted = extracted
        self.analysis = analysis
        self.calls: list[tuple] = []

        monkeypatch.setattr(news, "image_extraction", self.image_extraction)
        monkeypatch.setattr(news, "analyse_news", self.analyse_news)

    async def image_extraction(self, image, caption, client):
        self.calls.append(("image_extraction", image, caption))
        return self.extracted

    async def analyse_news(self, notice, client):
        self.calls.append(("analyse_news", notice))
        return self.analysis


async def test_imagem_transcrita_segue_o_fluxo_do_texto(monkeypatch):
    pipeline = ImagePipeline(monkeypatch)

    assert await news.analyse_image(IMAGE, None, client=None) == "*Veredito:* ❌ Falsa"
    assert pipeline.calls == [
        ("image_extraction", IMAGE, None),
        ("analyse_news", "Manchete: vacina causa autismo"),
    ]


async def test_legenda_vai_junto_do_texto_extraido(monkeypatch):
    pipeline = ImagePipeline(monkeypatch)

    await news.analyse_image(IMAGE, "  é verdade?  ", client=None)

    assert pipeline.calls[1] == (
        "analyse_news", "Manchete: vacina causa autismo\n\nLegenda enviada com a imagem: é verdade?",
    )


async def test_imagem_sem_noticia_nao_busca(monkeypatch):
    pipeline = ImagePipeline(monkeypatch, extracted=news.NO_NEWS_MARKER)

    with pytest.raises(news.NoNewsInImageError):
        await news.analyse_image(IMAGE, None, client=None)

    assert [call[0] for call in pipeline.calls] == ["image_extraction"]


async def test_falha_na_leitura_da_imagem_retorna_none(monkeypatch):
    pipeline = ImagePipeline(monkeypatch, extracted=None)

    assert await news.analyse_image(IMAGE, None, client=None) is None
    assert len(pipeline.calls) == 1
