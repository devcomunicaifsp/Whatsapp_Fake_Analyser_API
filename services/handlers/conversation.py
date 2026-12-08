from httpx import AsyncClient

from services.analysis.news import (
    ImageError,
    ImageTooLargeError,
    InvalidImageError,
    NewsAnalysis,
    NoNewsInImageError,
    analyse_image,
    analyse_news,
    load_image,
)

from services.conversation.state import ConversationState, MemoryConversationStore

from services.evolution.chats import get_media_base64

from services.evolution.messages import send_text_message, get_template

from services.handlers.parser import MessageType, ParsedMessage

from services.registry.news import schedule_registration

from settings.settings import Settings


chatbot_instance_name = Settings().CHATBOT_INSTANCE_NAME

# Menu em texto numerado (botões não são exibidos pelo WhatsApp): opções 1 e 2 em handle_idle
CANCEL_WORDS = {"0", "menu"}

# Aviso enviado para cada motivo de a imagem não poder ser analisada
IMAGE_ERROR_TEMPLATES = {
    InvalidImageError: "image_invalid",
    ImageTooLargeError: "image_too_large",
    NoNewsInImageError: "image_no_news",
}


# Máquina de estados da conversa. O MemoryCoordinator já processa as mensagens de cada
# usuário em sequência, então não há duas transições do mesmo usuário ao mesmo tempo.
async def handle_conversation(
    jid: str,
    user_name: str | None,
    parsed: ParsedMessage,
    store: MemoryConversationStore,
    client: AsyncClient,
):
    # Reações, mensagens apagadas/editadas e message vazio não mudam nada
    if parsed.type is MessageType.IGNORED:
        return

    if store.get_state(jid) is ConversationState.AWAITING_NEWS:
        await handle_awaiting_news(jid, parsed, store, client)
    else:
        await handle_idle(jid, user_name, parsed, store, client)


# OCIOSO: qualquer mensagem que não seja uma opção recebe saudação + menu
async def handle_idle(
    jid: str,
    user_name: str | None,
    parsed: ParsedMessage,
    store: MemoryConversationStore,
    client: AsyncClient,
):
    option = parsed.text if parsed.type is MessageType.TEXT else None

    match option:
        # Uma opção só para a notícia: o usuário manda texto, link ou imagem
        case "1":
            store.set_awaiting(jid)
            await send(jid, get_template("request_news"), client)

        case "2":
            await send(jid, join(get_template("how_it_works"), get_template("menu")), client)

        case _:
            await send(jid, join(get_greeting(user_name), get_template("menu")), client)


# AGUARDANDO_NOTICIA: analisa o texto (sem limite de tamanho) ou a imagem recebida
async def handle_awaiting_news(
    jid: str,
    parsed: ParsedMessage,
    store: MemoryConversationStore,
    client: AsyncClient,
):
    match parsed.type:
        case MessageType.TEXT if parsed.text.lower() in CANCEL_WORDS:
            store.reset(jid)
            await send(jid, join(get_template("analysis_canceled"), get_template("menu")), client)

        case MessageType.TEXT:
            await send(jid, get_template("text_analysis_message"), client)

            # Busca na web (Brave) antes de a IA dar o veredito
            analysis = await analyse_news(parsed.text, client)
            await send_analysis(jid, analysis, store, client)

        case MessageType.IMAGE:
            await handle_image(jid, parsed, store, client)

        case _:
            await send(jid, get_template("prohibited_message_type"), client)


# A IA transcreve a notícia da imagem e o texto segue o mesmo fluxo da opção de texto
async def handle_image(
    jid: str,
    parsed: ParsedMessage,
    store: MemoryConversationStore,
    client: AsyncClient,
):
    try:
        value, mimetype = await get_image_base64(parsed, client)
        image = load_image(value, mimetype)

        await send(jid, get_template("image_analysis_message"), client)
        analysis = await analyse_image(image, parsed.caption, client)

    except ImageError as error:
        # Continua aguardando para o usuário mandar outra imagem, o texto ou o link
        store.set_awaiting(jid)
        await send(jid, get_template(IMAGE_ERROR_TEMPLATES.get(type(error), "image_invalid")), client)
        return

    await send_analysis(jid, analysis, store, client)


# O base64 vem no webhook ("base64": true); se faltar, pede a mídia à Evolution
async def get_image_base64(parsed: ParsedMessage, client: AsyncClient) -> tuple[str | None, str | None]:
    if parsed.base64 or not parsed.message_id:
        return parsed.base64, parsed.mimetype

    media = await get_media_base64(chatbot_instance_name, parsed.message_id, client)
    if media is None:
        return None, parsed.mimetype

    return media.get("base64"), parsed.mimetype or media.get("mimetype")


async def send_analysis(
    jid: str,
    analysis: NewsAnalysis | None,
    store: MemoryConversationStore,
    client: AsyncClient,
):
    if analysis is None:
        # Continua aguardando e reinicia os 10 minutos para o usuário reenviar
        store.set_awaiting(jid)
        await send(jid, get_template("analysis_failed"), client)
        return

    await send(jid, analysis.message, client)
    await send(jid, get_template("analysis_done"), client)
    store.reset(jid)

    # Registro no banco (Azure) só depois da resposta, em segundo plano: não atrasa a conversa
    schedule_registration(analysis, jid)


def get_greeting(user_name: str | None) -> str:
    hello = f'🤖 Olá {user_name}, tudo bem?' if user_name else '🤖 Olá, tudo bem?'
    return f'{hello}\n{get_template("greetings")}'


# Junta textos numa única mensagem do WhatsApp
def join(*texts: str) -> str:
    return "\n\n".join(texts)


async def send(jid: str, text: str, client: AsyncClient):
    await send_text_message(
        instance_name=chatbot_instance_name,
        number=jid,
        text=text,
        client=client
    )
