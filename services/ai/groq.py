import logging
import re
import time

from httpx import AsyncClient

from services.ai.image import ImageInput
from settings.settings import Settings

logger = logging.getLogger(__name__)

# API da Groq no formato da OpenAI; chamada com o httpx, sem SDK
GROQ_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"

groq_api_key = Settings().GROQ_API_KEY

# Alguns modelos de raciocínio (Qwen) podem devolver o "pensamento" dentro do texto
THINK_RE = re.compile(r"<think>.*?</think>", re.DOTALL)


# Tenta cada modelo da Groq em ordem e devolve o primeiro texto não vazio, ou None se todos falharem
async def generate_groq(
    models: list[str],
    contents: str,
    system_instruction: str,
    timeout_ms: int,
    task: str,
    client: AsyncClient,
    image: ImageInput | None = None,
) -> str | None:
    # Com imagem, o conteúdo do usuário vira uma lista (texto + data URL), só para modelos de visão
    user_content = contents if image is None else [
        {"type": "text", "text": contents},
        {"type": "image_url", "image_url": {"url": image.data_url}},
    ]

    for model in models:
        start = time.perf_counter()
        try:
            response = await client.post(
                GROQ_CHAT_URL,
                json={
                    "model": model,
                    "messages": [
                        {"role": "system", "content": system_instruction},
                        {"role": "user", "content": user_content},
                    ],
                },
                headers={"Authorization": f"Bearer {groq_api_key}"},
                timeout=timeout_ms / 1000,
            )
            response.raise_for_status()
            text = response.json()["choices"][0]["message"]["content"]

        except Exception as error:
            # 429 (limite do plano grátis), 5xx, timeout...: o próximo modelo resolve
            logger.warning(
                "Groq %s falhou em %s após %.1fs: %s", model, task, time.perf_counter() - start, error,
            )
            continue

        text = THINK_RE.sub("", text or "").strip()
        if text:
            logger.info("Groq %s respondeu %s em %.1fs", model, task, time.perf_counter() - start)
            return text

        logger.warning("Groq %s não retornou texto em %s", model, task)

    logger.error("Todos os modelos da Groq falharam em %s: %s", task, ", ".join(models))
    return None
