import logging

from httpx import AsyncClient, HTTPError

from settings.settings import Settings

logger = logging.getLogger(__name__)

evolution_api_url = Settings().EVOLUTION_API_URL
apikey = Settings().EVOLUTION_AUTHENTICATION_API_KEY


# Baixa a mídia de uma mensagem recebida, para quando o webhook chega sem o base64.
# A Evolution procura a mensagem pelo key.id no banco dela. Retorna o JSON da resposta
# (com "base64" e "mimetype") ou None se falhar: o usuário só recebe um aviso para reenviar.
async def get_media_base64(instance_name: str, message_id: str, client: AsyncClient) -> dict | None:
    try:
        response = await client.post(
            url=f'{evolution_api_url}/chat/getBase64FromMediaMessage/{instance_name}',
            json={
                "message": {"key": {"id": message_id}},
                "convertToMp4": False,
            },
            headers={
                "apikey": apikey
            },
            timeout=30,
        )
        response.raise_for_status()
        media = response.json()

    except (HTTPError, ValueError) as error:
        logger.warning("Não foi possível baixar a mídia %s da Evolution: %s", message_id, error)
        return None

    if not isinstance(media, dict) or not media.get("base64"):
        logger.warning("Evolution não retornou o base64 da mídia %s", message_id)
        return None

    return media
