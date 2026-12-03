import base64
import binascii
import logging
import re

from httpx import AsyncClient

from services.ai.genai import NO_NEWS_MARKER, image_extraction, search_query, text_analisys
from services.ai.image import ImageInput
from services.search.brave import SearchResult, fallback_query, search_web

logger = logging.getLogger(__name__)

# Quantos links listar quando o Gemini não citar nenhuma fonte com [n]
DEFAULT_SOURCES = 3
MAX_SOURCES = 5

CITATION_RE = re.compile(r"\[(\d{1,2})\]")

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
async def analyse_news(notice: str, client: AsyncClient) -> str | None:
    query = await search_query(notice, client) or fallback_query(notice)
    logger.info("Consulta de busca: %s", query)

    results = await search_web(query, client)

    analysis = await text_analisys(notice, results, client)
    if analysis is None:
        return None

    return append_sources(analysis, results)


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
async def analyse_image(image: ImageInput, caption: str | None, client: AsyncClient) -> str | None:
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

    cited = cited_numbers(analysis, len(results))
    numbers = cited[:MAX_SOURCES] or list(range(1, min(DEFAULT_SOURCES, len(results)) + 1))

    lines = [f"[{number}] {results[number - 1].url}" for number in numbers]
    return f"{analysis.rstrip()}\n\n*Fontes:*\n" + "\n".join(lines)


# Números citados no texto, na ordem em que aparecem, sem repetir e só os que existem
def cited_numbers(analysis: str, total: int) -> list[int]:
    numbers: list[int] = []
    for match in CITATION_RE.finditer(analysis):
        number = int(match.group(1))
        if 1 <= number <= total and number not in numbers:
            numbers.append(number)
    return numbers
