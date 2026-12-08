import os

import pytest


# Valores falsos: o Settings() e os clientes de IA são criados no import dos módulos.
# Variáveis de ambiente têm prioridade sobre o .env, então nenhum teste usa as chaves reais.
os.environ["OWN_API_URL"] = "http://fake-analyser-api.test:8000"
os.environ["EVOLUTION_API_URL"] = "http://evolution-api.test:8080"
os.environ["EVOLUTION_AUTHENTICATION_API_KEY"] = "test-evolution-key"
os.environ["CHATBOT_INSTANCE_NAME"] = "test-instance"
os.environ["GEMINI_API_KEY"] = "test-gemini-key"
os.environ["BRAVE_SEARCH_API_KEY"] = "test-brave-key"
os.environ["GROQ_API_KEY"] = "test-groq-key"
# Ordem padrão nos testes, mesmo que o .env tenha GROQ_FIRST=true
os.environ["GROQ_FIRST"] = "false"
# Banco desligado nos testes, mesmo com as credenciais reais no .env (vazio = não configurado)
for name in ("DB_SERVER", "DB_DATABASE", "DB_USER", "DB_PASSWORD", "DB_BOT_USER_ID"):
    os.environ[name] = ""


# Testes async rodam com o plugin do anyio (já instalado com o FastAPI), só no asyncio
@pytest.fixture
def anyio_backend():
    return "asyncio"
