from pydantic_settings import BaseSettings, SettingsConfigDict

class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file='.env', env_file_encoding='utf-8'
    )

    OWN_API_URL : str
    EVOLUTION_API_URL:str 
    EVOLUTION_AUTHENTICATION_API_KEY : str
    CHATBOT_INSTANCE_NAME:str
    GEMINI_API_KEY: str
    BRAVE_SEARCH_API_KEY: str

    # Modelos do Gemini em ordem de preferência, separados por vírgula.
    # Se um estiver sobrecarregado (503) ou demorar demais, tenta o próximo.
    GEMINI_MODELS: str = "gemini-3.6-flash,gemini-flash-latest,gemini-3.5-flash-lite"
    # Geração da consulta de busca: tarefa simples, começa pelo modelo mais rápido
    GEMINI_QUERY_MODELS: str = "gemini-3.5-flash-lite,gemini-flash-latest"
    # Leitura da notícia nas imagens: modelos com visão (o 3.5 Flash-Lite lê imagem no plano grátis)
    GEMINI_VISION_MODELS: str = "gemini-3.5-flash-lite,gemini-flash-latest"

    # Groq (plano grátis): reserva do Gemini, ou o primeiro a ser chamado com GROQ_FIRST=true
    GROQ_API_KEY: str
    GROQ_MODELS: str = "openai/gpt-oss-120b,qwen/qwen3.8-27b"
    GROQ_QUERY_MODELS: str = "qwen/qwen3.8-27b,openai/gpt-oss-20b"
    # Só modelos de visão; os gpt-oss não leem imagens
    GROQ_VISION_MODELS: str = "qwen/qwen3.8-27b"
    GROQ_FIRST: bool = False

    # Azure SQL (FakeAnalyzerDB): registro das notícias, separado da conversa com o usuário.
    # Opcionais: sem eles o registro fica desligado e o bot responde normalmente.
    DB_SERVER: str | None = None
    DB_PORT: int = 1433
    DB_DATABASE: str | None = None
    DB_USER: str | None = None
    DB_PASSWORD: str | None = None
    # usuario_id do "Bot WhatsApp" na tabela Usuario (Origem.usuario_id e Noticia.cadastrado_por)
    DB_BOT_USER_ID: str | None = None
