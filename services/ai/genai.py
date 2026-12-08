import json
import logging
import time
from datetime import datetime, timedelta, timezone
from functools import cache
from pathlib import Path

from google import genai
from google.genai import types
from httpx import AsyncClient

from services.ai.groq import answered_model, generate_groq
from services.ai.image import ImageInput
from services.search.brave import SearchResult
from settings.settings import Settings

logger = logging.getLogger(__name__)

base_path = Path().cwd()
prompts_path = base_path / "prompts"

settings = Settings()

ANALYSIS_MODELS = [model.strip() for model in settings.GEMINI_MODELS.split(",") if model.strip()]
QUERY_MODELS = [model.strip() for model in settings.GEMINI_QUERY_MODELS.split(",") if model.strip()]
GROQ_ANALYSIS_MODELS = [model.strip() for model in settings.GROQ_MODELS.split(",") if model.strip()]
GROQ_QUERY_MODELS = [model.strip() for model in settings.GROQ_QUERY_MODELS.split(",") if model.strip()]
# Leitura de imagem: só modelos com visão (os gpt-oss da Groq não leem imagens)
VISION_MODELS = [model.strip() for model in settings.GEMINI_VISION_MODELS.split(",") if model.strip()]
GROQ_VISION_MODELS = [model.strip() for model in settings.GROQ_VISION_MODELS.split(",") if model.strip()]

# true: Groq → Gemini; false: Gemini → Groq
GROQ_FIRST = settings.GROQ_FIRST

# Timeout por modelo, em milissegundos. Curto de propósito: um modelo sobrecarregado
# às vezes fica pendurado em vez de responder 503, e aí passamos para o próximo.
ANALYSIS_TIMEOUT_MS = 20_000
QUERY_TIMEOUT_MS = 8_000
# Ler a imagem demora mais que gerar a consulta
IMAGE_TIMEOUT_MS = 25_000

# Temperatura da análise na Groq: baixa para a mesma notícia receber o mesmo veredito.
# No Gemini fica o padrão: a documentação do Gemini 3 recomenda não baixar a temperatura
# (pode entrar em loop ou piorar a resposta).
GROQ_ANALYSIS_TEMPERATURE = 0.2

# Resposta combinada no prompt image_extraction quando a imagem não traz nada para verificar
NO_NEWS_MARKER = "SEM_NOTICIA"

# Horário de Brasília (sem horário de verão desde 2019); não depende do tzdata da imagem
BRASILIA = timezone(timedelta(hours=-3))

client = genai.Client(api_key=settings.GEMINI_API_KEY)


# Tenta os dois provedores na ordem do GROQ_FIRST (ou de groq_first, se informado);
# None só se todos os modelos falharem
async def generate_with_fallback(
    gemini_models: list[str],
    groq_models: list[str],
    contents: str,
    system_instruction: str,
    timeout_ms: int,
    task: str,
    http_client: AsyncClient,
    image: ImageInput | None = None,
    groq_first: bool | None = None,
    groq_temperature: float | None = None,
) -> str | None:
    start = time.perf_counter()

    async def gemini() -> str | None:
        return await generate_gemini(gemini_models, contents, system_instruction, timeout_ms, task, image)

    async def groq() -> str | None:
        return await generate_groq(
            groq_models, contents, system_instruction, timeout_ms, task, http_client,
            image=image, temperature=groq_temperature,
        )

    groq_first = GROQ_FIRST if groq_first is None else groq_first

    for provider in ([groq, gemini] if groq_first else [gemini, groq]):
        text = await provider()
        if text is not None:
            logger.info("%s concluída em %.1fs no total", task.capitalize(), time.perf_counter() - start)
            return text

    logger.error("Gemini e Groq falharam em %s após %.1fs", task, time.perf_counter() - start)
    return None


# Tenta cada modelo do Gemini em ordem e devolve o primeiro texto não vazio, ou None se todos falharem
async def generate_gemini(
    models: list[str],
    contents: str,
    system_instruction: str,
    timeout_ms: int,
    task: str,
    image: ImageInput | None = None,
) -> str | None:
    # Com imagem, o Gemini recebe a imagem e o texto juntos
    parts = contents if image is None else [
        types.Part.from_bytes(data=image.data, mime_type=image.mime_type),
        contents,
    ]

    for model in models:
        start = time.perf_counter()
        try:
            response = await client.aio.models.generate_content(
                model=model,
                contents=parts,
                config=types.GenerateContentConfig(
                    system_instruction=system_instruction,
                    http_options=types.HttpOptions(timeout=timeout_ms),
                ),
            )

        except Exception as error:
            # 503 (alta demanda), 429 (cota), timeout...: o próximo modelo resolve
            logger.warning(
                "Gemini %s falhou em %s após %.1fs: %s", model, task, time.perf_counter() - start, error,
            )
            continue

        # response.text vem None quando a resposta é bloqueada ou vazia
        if response.text and response.text.strip():
            logger.info("Gemini %s respondeu %s em %.1fs", model, task, time.perf_counter() - start)
            answered_model.set(model)
            return response.text

        logger.warning("Gemini %s não retornou texto em %s", model, task)

    logger.error("Todos os modelos do Gemini falharam em %s: %s", task, ", ".join(models))
    return None


# Retorna uma consulta curta para o buscador, ou None se a IA falhar
async def search_query(notice: str, http_client: AsyncClient) -> str | None:
    # O tamanho final é cortado em search_web (limites da Brave)
    text = await generate_with_fallback(
        QUERY_MODELS,
        GROQ_QUERY_MODELS,
        notice,
        get_prompt_text("search_query"),
        QUERY_TIMEOUT_MS,
        "consulta de busca",
        http_client,
    )
    if text is None:
        return None

    # Só a primeira linha, sem aspas que o modelo às vezes coloca
    return text.strip().splitlines()[0].strip().strip('"\'')


# Transcreve a notícia da imagem para seguir o mesmo fluxo do texto.
# Retorna o texto, NO_NEWS_MARKER se não houver o que verificar, ou None se a IA falhar.
async def image_extraction(
    image: ImageInput, caption: str | None, http_client: AsyncClient,
) -> str | None:
    text = await generate_with_fallback(
        VISION_MODELS,
        GROQ_VISION_MODELS,
        build_image_contents(caption),
        get_prompt_text("image_extraction"),
        IMAGE_TIMEOUT_MS,
        "leitura da imagem",
        http_client,
        image=image,
        # Gemini primeiro: na Groq cada imagem consome ~2 mil tokens do limite por minuto
        groq_first=False,
    )
    if text is None:
        return None

    text = text.strip()
    if NO_NEWS_MARKER in text.upper():
        return NO_NEWS_MARKER
    return text


def build_image_contents(caption: str | None) -> str:
    caption = (caption or "").strip()
    if not caption:
        return "Imagem enviada pelo usuário, sem legenda."
    return f"Imagem enviada pelo usuário. Legenda:\n<legenda>\n{caption}\n</legenda>"


# Retorna o texto da análise, ou None se a IA falhar ou não devolver texto.
# O nome do modelo que respondeu fica em answered_model (modelo_ia no registro da notícia).
async def text_analisys(
    notice: str, search_results: list[SearchResult], http_client: AsyncClient,
) -> str | None:
    answered_model.set(None)
    # O erro fica só no log; o usuário recebe uma mensagem padrão
    return await generate_with_fallback(
        ANALYSIS_MODELS,
        GROQ_ANALYSIS_MODELS,
        build_analysis_contents(notice, search_results),
        get_prompt_text("prompt"),
        ANALYSIS_TIMEOUT_MS,
        "análise",
        http_client,
        groq_temperature=GROQ_ANALYSIS_TEMPERATURE,
    )


def build_analysis_contents(notice: str, search_results: list[SearchResult]) -> str:
    today = datetime.now(BRASILIA).strftime("%d/%m/%Y")

    if search_results:
        sources = "\n\n".join(
            format_result(number, result)
            for number, result in enumerate(search_results, start=1)
        )
    else:
        sources = (
            "Nenhum resultado disponível (a busca falhou ou não encontrou nada). "
            "Se não tiver certeza, responda que não foi possível confirmar."
        )

    return (
        f"Data de hoje: {today}\n\n"
        f"<noticia>\n{notice}\n</noticia>\n\n"
        f"<resultados_da_busca>\n{sources}\n</resultados_da_busca>"
    )


def format_result(number: int, result: SearchResult) -> str:
    lines = [f"[{number}] {result.title}"]
    if result.age:
        lines.append(f"Data: {result.age}")
    if result.description:
        lines.append(f"Trecho: {result.description}")
    lines.append(f"Fonte: {result.url}")
    return "\n".join(lines)


@cache
def get_prompt_text(name: str) -> str:
    # Lido uma vez só; o @cache evita abrir o arquivo a cada mensagem
    with open(prompts_path / f"{name}.json", 'r', encoding='utf-8') as file:
        return json.load(file)["text"]
