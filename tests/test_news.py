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
    assert result.message == "*Veredito:* ❓ Não foi possível confirmar"
    assert result.sources == ()


async def test_falha_da_analise_retorna_none(monkeypatch):
    Pipeline(monkeypatch, analysis=None)

    assert await news.analyse_news("Notícia", client=None) is None


async def test_anexa_os_links_citados(monkeypatch):
    Pipeline(monkeypatch, analysis="*Justificativa:* segundo [3] e [1][3].")

    result = await news.analyse_news("Notícia", client=None)

    assert result.message.endswith("*Fontes:*\n[3] https://fonte3.example\n[1] https://fonte1.example")
    # As fontes do registro são as mesmas listadas para o usuário
    assert [source.url for source in result.sources] == ["https://fonte3.example", "https://fonte1.example"]


ANSWER = (
    "*Veredito:* ❌ Falsa\n\n"
    "*Justificativa:* A *Anvisa* desmentiu [1]. Estudos não mostram relação [2][3].\n\n"
    "---DADOS---\n"
    "Título: Vacina não causa autismo\n"
    "Categoria: Saúde\n"
    "Confiança: 0.92"
)


async def test_bloco_de_dados_vai_para_o_registro_e_nao_para_o_usuario(monkeypatch):
    Pipeline(monkeypatch, analysis=ANSWER)
    # O provedor que respondeu grava o modelo; aqui o fake da análise não chama nenhum
    news.answered_model.set("gemini-teste")

    result = await news.analyse_news("Vacina causa autismo!!", client=None)

    assert "DADOS" not in result.message and "Confiança" not in result.message
    assert result.message.startswith("*Veredito:* ❌ Falsa\n\n*Justificativa:*")
    assert result.message.endswith("[1] https://fonte1.example\n[2] https://fonte2.example\n[3] https://fonte3.example")
    assert result.notice == "Vacina causa autismo!!"
    assert result.verdict is news.Verdict.FALSE
    assert result.justification == "A Anvisa desmentiu. Estudos não mostram relação."
    assert (result.title, result.category, result.confidence) == ("Vacina não causa autismo", "Saúde", 0.92)
    assert result.model == "gemini-teste"


async def test_citacoes_com_colchetes_de_largura_total(monkeypatch):
    # Formato que o gpt-oss da Groq usou num teste real (2026-12-08)
    Pipeline(monkeypatch, analysis="*Justificativa:* Veículos confirmam【2】【4】 e ［6］.")

    result = await news.analyse_news("Notícia", client=None)

    assert "【" not in result.message and "［" not in result.message
    assert result.message.startswith("*Justificativa:* Veículos confirmam[2][4] e [6].")
    assert [source.url for source in result.sources] == [
        "https://fonte2.example", "https://fonte4.example", "https://fonte6.example",
    ]
    assert result.justification == "Veículos confirmam e."


def test_sem_bloco_de_dados_usa_o_comeco_da_noticia_como_titulo():
    notice = "Receita libera devolução do DPVAT de R$ 1.800.   Pague a taxa de R$ 38 por Pix e receba em 10 minutos."

    result = news.build_news_analysis(notice, "*Veredito:* ❌ Falsa\n\n*Justificativa:* Golpe.", [])

    assert result.message == "*Veredito:* ❌ Falsa\n\n*Justificativa:* Golpe."
    assert result.title == "Receita libera devolução do DPVAT de R$ 1.800. Pague a taxa de R$ 38 por Pix e r"
    assert (result.category, result.confidence, result.model) == (None, None, None)
    assert result.verdict is news.Verdict.FALSE


def test_bloco_de_dados_com_negrito_e_sem_acentos():
    text = "*Veredito:* ✅ Verdadeira\n\n*Justificativa:* ok.\n\n**---DADOS---**\n*Titulo:* \"IBGE divulga IPCA\"\n*Categoria:* Outros\n*Confianca:* 0,8"

    result = news.build_news_analysis("n", text, [])

    assert result.message == "*Veredito:* ✅ Verdadeira\n\n*Justificativa:* ok."
    assert (result.title, result.category, result.confidence) == ("IBGE divulga IPCA", "Outros", 0.8)


@pytest.mark.parametrize(("line", "verdict"), [
    ("*Veredito:* ✅ Verdadeira", news.Verdict.TRUE),
    ("*Veredito:* ❌ Falsa", news.Verdict.FALSE),
    # Saiu do prompt; se um modelo ainda usar, conta como falsa
    ("*Veredito:* ⚠️ Enganosa", news.Verdict.FALSE),
    ("*Veredito:* enganosa", news.Verdict.FALSE),
    ("*Veredito:* ❓ Não foi possível confirmar", news.Verdict.UNCONFIRMED),
    ("*Veredito:* Não foi possível confirmar se é verdadeira", news.Verdict.UNCONFIRMED),
    ("*Veredito:* falsa", news.Verdict.FALSE),
    ("Sem veredito nenhum", None),
])
def test_veredito(line, verdict):
    assert news.parse_verdict(f"{line}\n\n*Justificativa:* x") is verdict


@pytest.mark.parametrize(("value", "expected"), [
    ("0.85", 0.85), ("0,9", 0.9), ("1", 1.0), ("0", 0.0), ("85%", 0.85), ("95", 0.95),
    ("0.123456", 0.1235), ("150", None), ("alta", None), (None, None),
])
def test_confianca(value, expected):
    assert news.parse_confidence(value) == expected


def test_titulo_limitado_a_255_caracteres():
    assert len(news.clean_title("a" * 300)) == 255
    assert news.clean_title("  ") is None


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
