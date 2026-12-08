import base64
import binascii
import logging
import re
from dataclasses import dataclass
from enum import Enum

from httpx import AsyncClient

from services.ai.genai import NO_NEWS_MARKER, image_extraction, search_query, text_analisys
from services.ai.groq import answered_model
from services.ai.image import ImageInput
from services.search.brave import SearchResult, fallback_query, search_web

logger = logging.getLogger(__name__)

# Quantos links listar quando o Gemini não citar nenhuma fonte com [n]
DEFAULT_SOURCES = 3
MAX_SOURCES = 5

CITATION_RE = re.compile(r"\[(\d{1,2})\]")
# Alguns modelos (gpt-oss da Groq) citam com colchetes de largura total: 【2】 ou ［2］
WIDE_CITATION_RE = re.compile(r"[【［]\s*(\d{1,2})\s*[】］]")

# Bloco de dados que a IA escreve depois da resposta (prompts/prompt.json). Ele vai só para o
# registro no banco e é removido antes de a resposta chegar ao usuário.
DATA_MARKER_RE = re.compile(r"^[\s*_]*-{2,}\s*DADOS\s*-{2,}[\s*_]*$", re.MULTILINE | re.IGNORECASE)
DATA_FIELD_RE = re.compile(r"^[\s*_-]*(t[ií]tulo|categoria|confian[cç]a)[\s*_]*:[\s*_]*(.*?)[\s*_]*$", re.IGNORECASE)
JUSTIFICATION_RE = re.compile(r"\*?Justificativa:\*?\s*(.*)", re.IGNORECASE | re.DOTALL)
VERDICT_LINE_RE = re.compile(r"^.*Veredito:.*$", re.IGNORECASE | re.MULTILINE)

# Título de reserva (IA sem bloco de dados): o começo da notícia, como faz o bot do Telegram
FALLBACK_TITLE_CHARS = 80
# Noticia.titulo é nvarchar(255)
MAX_TITLE_CHARS = 255


class Verdict(str, Enum):
    TRUE = "VERDADEIRA"
    FALSE = "FALSA"
    UNCONFIRMED = "NÃO CONFIRMADA"


# Vereditos do prompt (*Veredito:* ✅ Verdadeira | ❌ Falsa | ❓ Não foi possível confirmar).
# O emoji decide primeiro; sem emoji, as palavras, da mais específica para a mais genérica
# ("Não foi possível confirmar se é verdadeira" não pode virar VERDADEIRA).
# "Enganosa" saiu do prompt; se um modelo ainda usar, conta como falsa.
VERDICT_EMOJIS = (
    (Verdict.TRUE, "✅"),
    (Verdict.FALSE, "❌"),
    (Verdict.FALSE, "⚠"),
    (Verdict.UNCONFIRMED, "❓"),
)
VERDICT_WORDS = (
    (Verdict.UNCONFIRMED, "não foi possível"),
    (Verdict.UNCONFIRMED, "nao foi possivel"),
    (Verdict.FALSE, "enganosa"),
    (Verdict.FALSE, "falsa"),
    (Verdict.TRUE, "verdadeira"),
)


# Resultado da análise: a resposta do usuário e os dados para o registro no banco
@dataclass(frozen=True)
class NewsAnalysis:
    # Texto analisado: a mensagem do usuário ou o texto transcrito da imagem
    notice: str
    # Resposta enviada ao usuário (veredito, justificativa e links), sem o bloco de dados
    message: str
    verdict: Verdict | None
    justification: str
    title: str
    category: str | None = None
    confidence: float | None = None
    model: str | None = None
    # Resultados da Brave listados em *Fontes:*, na mesma ordem
    sources: tuple[SearchResult, ...] = ()

# Imagens do WhatsApp costumam ter poucas centenas de KB. Limite conservador: a Groq não
# publica o limite para base64, e redimensionar exigiria uma dependência nova (Pillow).
MAX_IMAGE_BYTES = 3 * 1024 * 1024

# Formatos aceitos pelo Gemini e pela Groq; o WhatsApp envia fotos como JPEG
SUPPORTED_MIME_TYPES = {"image/jpeg", "image/png", "image/webp"}
DEFAULT_MIME_TYPE = "image/jpeg"


class ImageError(Exception):
    """A imagem não pode ser analisada; o tipo do erro define o aviso ao usuário."""


class InvalidImageError(ImageError):
    """base64 ausente ou inválido, ou formato não suportado."""


class ImageTooLargeError(ImageError):
    """Imagem acima de MAX_IMAGE_BYTES."""


class NoNewsInImageError(ImageError):
    """A IA não encontrou notícia nem afirmação para verificar na imagem."""


# Fluxo da análise: consulta curta (IA) → busca (Brave) → veredito (IA) + links.
# IA = Gemini e Groq, um como reserva do outro (ver services/ai/genai.py).
# Retorna None só quando a análise em si falha; a falha da busca não impede a resposta.
async def analyse_news(notice: str, client: AsyncClient) -> NewsAnalysis | None:
    query = await search_query(notice, client) or fallback_query(notice)
    logger.info("Consulta de busca: %s", query)

    results = await search_web(query, client)

    text = await text_analisys(notice, results, client)
    if text is None:
        return None

    return build_news_analysis(notice, text, results, answered_model.get())


# Separa a resposta do usuário do bloco de dados e extrai o que vai para o banco.
# Se a IA não escrever o bloco, o usuário recebe a resposta igual e o título vira o começo da notícia.
def build_news_analysis(
    notice: str, text: str, results: list[SearchResult], model: str | None = None,
) -> NewsAnalysis:
    answer, data = split_data_block(normalize_citations(text))
    numbers = source_numbers(answer, len(results))

    return NewsAnalysis(
        notice=notice,
        message=append_sources(answer, results),
        verdict=parse_verdict(answer),
        justification=parse_justification(answer),
        title=clean_title(data.get("título")) or fallback_title(notice),
        category=data.get("categoria") or None,
        confidence=parse_confidence(data.get("confiança")),
        model=model,
        sources=tuple(results[number - 1] for number in numbers),
    )


# 【2】 → [2]: assim as fontes citadas são encontradas e o usuário vê sempre o mesmo formato
def normalize_citations(text: str) -> str:
    return WIDE_CITATION_RE.sub(r"[\1]", text)


def split_data_block(text: str) -> tuple[str, dict[str, str]]:
    match = DATA_MARKER_RE.search(text)
    if match is None:
        return text.strip(), {}

    data: dict[str, str] = {}
    for line in text[match.end():].splitlines():
        field = DATA_FIELD_RE.match(line)
        if field:
            # Chaves sem variação de acento: título, categoria, confiança
            key = field.group(1).lower().replace("titulo", "título").replace("confianca", "confiança")
            data[key] = field.group(2).strip()

    return text[:match.start()].strip(), data


def parse_verdict(answer: str) -> Verdict | None:
    line = VERDICT_LINE_RE.search(answer)
    if line is None:
        return None

    text = line.group(0).lower()
    for verdict, marker in (*VERDICT_EMOJIS, *VERDICT_WORDS):
        if marker in text:
            return verdict
    return None


# Justificativa sem a formatação do WhatsApp e sem os números das fontes ([1], [2]...)
def parse_justification(answer: str) -> str:
    match = JUSTIFICATION_RE.search(answer)
    text = match.group(1) if match else VERDICT_LINE_RE.sub("", answer)
    text = CITATION_RE.sub("", text).replace("*", "").replace("_", " ")
    text = re.sub(r"\s+", " ", text).strip()
    return re.sub(r"\s+([.,;:!?])", r"\1", text)


def clean_title(title: str | None) -> str | None:
    title = re.sub(r"\s+", " ", (title or "").replace("*", "")).strip().strip("\"'“”")
    return title[:MAX_TITLE_CHARS] or None


def fallback_title(notice: str) -> str:
    title = re.sub(r"\s+", " ", notice).strip()
    return title[:FALLBACK_TITLE_CHARS]


# Aceita "0.85", "0,85" e "85%"; fora de 0 a 1 vira None (Noticia.confianca_ia é decimal(5,4))
def parse_confidence(value: str | None) -> float | None:
    match = re.search(r"\d+(?:[.,]\d+)?", value or "")
    if match is None:
        return None

    number = float(match.group(0).replace(",", "."))
    if "%" in value or 1 < number <= 100:
        number /= 100
    if not 0 <= number <= 1:
        return None
    return round(number, 4)


# Decodifica o base64 da Evolution e confere tamanho e formato antes de chamar a IA
def load_image(value: str | None, mime_type: str | None) -> ImageInput:
    if not value:
        raise InvalidImageError("imagem sem base64")

    # Aceita também o formato data URL ("data:image/jpeg;base64,...")
    if value.startswith("data:") and "," in value:
        header, value = value.split(",", 1)
        mime_type = mime_type or header[5:].split(";")[0]

    value = "".join(value.split())

    # Confere pelo tamanho do texto para não decodificar megabytes à toa (4 caracteres = 3 bytes)
    if len(value) * 3 // 4 > MAX_IMAGE_BYTES + 3:
        raise ImageTooLargeError(f"base64 com {len(value)} caracteres")

    try:
        data = base64.b64decode(value, validate=True)
    except (binascii.Error, ValueError) as error:
        raise InvalidImageError("base64 inválido") from error

    if not data:
        raise InvalidImageError("imagem vazia")
    if len(data) > MAX_IMAGE_BYTES:
        raise ImageTooLargeError(f"imagem com {len(data)} bytes")

    mime_type = (mime_type or DEFAULT_MIME_TYPE).split(";")[0].strip().lower()
    if mime_type not in SUPPORTED_MIME_TYPES:
        raise InvalidImageError(f"formato {mime_type} não suportado")

    return ImageInput(data=data, mime_type=mime_type)


# Fluxo da imagem: a IA transcreve a notícia da imagem e o texto segue pelo analyse_news.
# Retorna None quando a IA falha; NoNewsInImageError quando não há o que verificar.
async def analyse_image(image: ImageInput, caption: str | None, client: AsyncClient) -> NewsAnalysis | None:
    extracted = await image_extraction(image, caption, client)
    if extracted is None:
        return None
    if extracted == NO_NEWS_MARKER:
        raise NoNewsInImageError()

    logger.info("Texto extraído da imagem (%d caracteres)", len(extracted))

    caption = (caption or "").strip()
    notice = f"{extracted}\n\nLegenda enviada com a imagem: {caption}" if caption else extracted

    return await analyse_news(notice, client)


# Os links vêm dos resultados reais da Brave, nunca do texto do modelo
def append_sources(analysis: str, results: list[SearchResult]) -> str:
    if not results:
        return analysis

    numbers = source_numbers(analysis, len(results))

    lines = [f"[{number}] {results[number - 1].url}" for number in numbers]
    return f"{analysis.rstrip()}\n\n*Fontes:*\n" + "\n".join(lines)


# Fontes listadas: as citadas (até MAX_SOURCES) ou, sem citação, as DEFAULT_SOURCES primeiras
def source_numbers(analysis: str, total: int) -> list[int]:
    if total == 0:
        return []
    cited = cited_numbers(analysis, total)
    return cited[:MAX_SOURCES] or list(range(1, min(DEFAULT_SOURCES, total) + 1))


# Números citados no texto, na ordem em que aparecem, sem repetir e só os que existem
def cited_numbers(analysis: str, total: int) -> list[int]:
    numbers: list[int] = []
    for match in CITATION_RE.finditer(analysis):
        number = int(match.group(1))
        if 1 <= number <= total and number not in numbers:
            numbers.append(number)
    return numbers
