# API - Whatsapp Chatbot - Fake Analyser

API intermediária (FastAPI) do chatbot **Fake Analyser**. Ela se comunica com a Evolution API: recebe os webhooks de mensagens do WhatsApp, decide a resposta e envia as mensagens de volta.

A Evolution API (e o banco dela) sobem em **outro repositório**, `Whatsapp_Evolution_API`. Este projeto não altera a estrutura interna da Evolution, só consome a API dela.

## O que o bot faz

O usuário conversa com o bot em uma conversa privada do WhatsApp (grupos, status e canais são ignorados):

1. Na primeira mensagem, o bot se apresenta e mostra o menu numerado:
   ```
   1 - Analisar notícia (texto, link ou imagem)
   2 - Como funciona
   ```
2. Na opção 1, o usuário envia o **texto**, o **link** ou um **print** da notícia (`0` ou `menu` cancela). O pedido expira depois de 10 minutos sem resposta.
3. O bot pesquisa o assunto na web (Brave Search), a IA (Groq e Gemini, um como reserva do outro) avalia a notícia com base nos resultados e o bot responde:
   ```
   *Veredito:* ❌ Falsa
   *Justificativa:* <2 a 4 frases, citando as fontes [1], [2]...>
   [1] https://...
   [2] https://...
   ```
   Os vereditos possíveis são ✅ Verdadeira, ❌ Falsa e ❓ Não foi possível confirmar.
4. Depois da resposta, a análise é registrada no banco compartilhado do projeto (Azure SQL), sem atrasar o usuário.

A análise é automática e pode errar; o próprio bot avisa isso na opção "Como funciona". Os textos enviados pelo bot ficam em `templates/*.json`, e os prompts da IA em `prompts/*.json`.

## Estrutura do projeto

| Pasta | Conteúdo |
|---|---|
| `fake_analyser_api/main.py` | App FastAPI (o *lifespan* cria o cliente HTTP compartilhado) |
| `routes/` | Endpoints: `instances.py` (instância e QR Code) e `messages.py` (webhook) |
| `dependencies/` | Providers do `Depends` (cliente HTTP, coordenador) |
| `services/evolution/` | Chamadas à Evolution: instâncias, webhook, envio de mensagens, download de mídia |
| `services/handlers/` | Parser das mensagens do webhook e fluxo da conversa |
| `services/conversation/` | Estado da conversa por usuário, em memória |
| `services/cordination/` | `MemoryCoordinator`: descarta eventos repetidos (`key.id`) e processa em fila as mensagens de cada usuário (`remoteJid`) |
| `services/search/` | Busca na Brave Search |
| `services/ai/` | Gemini (`genai.py`) e Groq (`groq.py`), com modelos reserva |
| `services/analysis/` | Fluxo da análise: consulta → busca → veredito → fontes |
| `services/database/` e `services/registry/` | Conexão com o Azure SQL e registro das notícias (DDD → UF) |
| `settings/settings.py` | Variáveis do `.env` (`pydantic-settings`) |
| `templates/`, `prompts/` | Textos do bot e prompts da IA |
| `tests/` | Testes automatizados (pytest) |

A conversa **não usa banco de dados**: o estado fica em memória, e o bot responde mesmo com o banco fora do ar ou não configurado.

## Visão geral

Dois projetos Docker Compose separados, conectados por uma rede compartilhada.

| Serviço | Repositório / pasta | Container | Porta no PC | Porta interna |
|---|---|---|---|---|
| **API intermediária** (FastAPI) | `Whatsapp_Fake_Analyser_API` (este) | `fake-analyser-api` | 8000 | 8000 |
| Evolution API | `Whatsapp_Evolution_API` (outro repo) | `evolution_api` | 8080 | 8080 |
| Banco da Evolution (Postgres) | `Whatsapp_Evolution_API` (outro repo) | `evolution_db` | não publicada | 5432 |

Ajuste os nomes das pastas se os seus forem diferentes. Todos os comandos abaixo são executados no terminal do WSL, dentro da pasta deste projeto.

### Como os serviços se comunicam

- **Do seu PC** (Insomnia, navegador): `http://localhost:8000` (esta API) e `http://localhost:8080` (Evolution).
- **Entre containers** (rede `fake-analyser-net`): esta API chama a Evolution em `http://evolution-api:8080`, e a Evolution entrega o webhook em `http://fake-analyser-api:8000/messages/new-message/`. Nesse caminho vale a **porta interna** do container, e não `localhost`.

## Serviços externos

As contas do Gemini, da Groq e da Brave Search estão no e-mail **dev.comunicaifsp@gmail.com**.

| Serviço | Uso no projeto | Acesso |
|---|---|---|
| Google Gemini (Google AI Studio) | Leitura das imagens (1ª opção) e reserva da Groq na análise | https://aistudio.google.com |
| Groq | Consulta de busca e análise da notícia (1ª opção) e reserva do Gemini na leitura de imagens | https://console.groq.com |
| Brave Search API | Busca de notícias na web | https://api-dashboard.search.brave.com |
| Azure SQL | Banco compartilhado `FakeAnalyzerDB` (registro das notícias) | https://portal.azure.com |
| Evolution API | Conexão com o WhatsApp (roda no Docker, sem conta) | https://docs.evolutionfoundation.com.br |

## 1. Pré-requisitos (uma vez só)

1. Docker funcionando no WSL. Para não precisar de `sudo`:
   ```bash
   sudo usermod -aG docker $USER
   ```
   Depois feche e abra o terminal.
2. Rede compartilhada criada (a mesma usada pela Evolution):
   ```bash
   docker network create fake-analyser-net
   ```
   Se responder que já existe, está tudo certo. O `docker-compose.yml` desta API também deve declarar `fake-analyser-net` como rede `external: true`.
3. Evolution API rodando. Siga o README do repositório `Whatsapp_Evolution_API` antes de subir esta API.

## 2. Configuração de ambiente

Crie um arquivo `.env` na raiz do projeto e preencha as variáveis abaixo. **Não coloque esse arquivo no Git.**

```properties
# URL desta API, vista de dentro da rede Docker (usada na URL do webhook)
OWN_API_URL=http://fake-analyser-api:8000

# Conexão com a Evolution API (WhatsApp), vista de dentro da rede Docker
EVOLUTION_API_URL=http://evolution-api:8080

# Tem que ser IGUAL à AUTHENTICATION_API_KEY do .env da Evolution
EVOLUTION_AUTHENTICATION_API_KEY=<a mesma chave da Evolution>

# Nome da instância que será criada na evolution por esta api (Nome do chatbot)
CHATBOT_INSTANCE_NAME="fake-analyser-chatbot"

# Chave do Google Gemini (leitura das imagens e reserva da Groq na análise)
GEMINI_API_KEY=<sua chave do Gemini>

# Chave da Brave Search API (busca de notícias atuais), em https://api-dashboard.search.brave.com
BRAVE_SEARCH_API_KEY=<sua chave da Brave>

# Opcional: modelos do Gemini em ordem de preferência. Se um estiver sobrecarregado
# (503) ou demorar mais de 20 s, a API tenta o próximo da lista.
# GEMINI_MODELS=gemini-3.6-flash,gemini-flash-latest,gemini-3.5-flash-lite
# GEMINI_QUERY_MODELS=gemini-3.5-flash-lite,gemini-flash-latest
# Leitura das imagens (precisam de visão; o 3.5 Flash-Lite lê imagem no plano grátis)
# GEMINI_VISION_MODELS=gemini-3.5-flash-lite,gemini-flash-latest

# Chave da Groq (plano grátis), em https://console.groq.com/keys. Groq e Gemini são reserva
# um do outro: se todos os modelos de um provedor falharem, a API tenta os do outro.
GROQ_API_KEY=<sua chave da Groq>

# O projeto usa true (Groq primeiro na consulta de busca e na análise).
# Com false (padrão do código), o Gemini vem primeiro. A leitura de imagens começa sempre pelo Gemini.
GROQ_FIRST=true
# GROQ_MODELS=openai/gpt-oss-120b,qwen/qwen3.8-27b
# GROQ_QUERY_MODELS=qwen/qwen3.8-27b,openai/gpt-oss-20b
# Só modelos de visão (os gpt-oss não leem imagens)
# GROQ_VISION_MODELS=qwen/qwen3.8-27b

# Opcional: registro das notícias no Azure SQL (FakeAnalyzerDB, compartilhado com o portal
# e os outros bots). Sem estas variáveis o registro fica desligado e o bot funciona igual.
# DB_SERVER=<servidor>.database.windows.net
# DB_PORT=1433
# DB_DATABASE=FakeAnalyzerDB
# DB_USER=<usuário>
# DB_PASSWORD=<senha>
# usuario_id do "Bot WhatsApp" na tabela Usuario
# DB_BOT_USER_ID=<uuid>
```

Rodando a API **fora** do Docker (direto no PC), use `http://localhost:8000` e `http://localhost:8080` nas duas primeiras variáveis.

### Como a notícia é analisada

1. A IA transforma a mensagem do usuário numa consulta curta de busca (`prompts/search_query.json`). Se falhar, usa as primeiras palavras da notícia.
2. A Brave Search (`web/search`, Brasil, pt-br) devolve até 8 resultados atuais (`services/search/brave.py`).
3. A IA recebe a data de hoje, a notícia e os resultados numerados, e dá o veredito citando as fontes com `[n]` (`prompts/prompt.json`).
4. A API anexa os links das fontes citadas, tirados dos resultados reais da Brave (`services/analysis/news.py`).
5. Depois da resposta, a IA escreve um bloco `---DADOS---` com título, categoria e confiança. Ele é removido antes de a resposta ir para o usuário e só serve para o registro no banco.

"A IA" é o Gemini ou a Groq (`services/ai/genai.py` e `services/ai/groq.py`). A API tenta os modelos de um provedor e, se todos falharem, os do outro; a ordem vem do `GROQ_FIRST` (no projeto: Groq primeiro). O log mostra quanto tempo cada tentativa levou.

Se a Brave falhar, a análise continua só com a IA, sem a lista de fontes.

### Como a imagem é analisada

No menu, a opção 1 aceita texto, link ou imagem (print da notícia).

1. O webhook (`"base64": true`) traz a imagem em base64. Se não vier, a API pede a mídia à Evolution em `POST /chat/getBase64FromMediaMessage/{instância}` pelo `key.id` da mensagem (`services/evolution/chats.py`).
2. A API decodifica a imagem e confere o formato (JPEG, PNG ou WebP) e o tamanho (até 3 MB) (`load_image` em `services/analysis/news.py`).
3. Um modelo com visão transcreve a notícia da imagem e descreve o que for relevante (`prompts/image_extraction.json`). Começa sempre pelo Gemini (`GEMINI_VISION_MODELS`), porque na Groq cada imagem consome cerca de 2 mil tokens do limite por minuto; a reserva é a Groq (`GROQ_VISION_MODELS`). Se a imagem não tiver nada para verificar, o modelo responde `SEM_NOTICIA` e o usuário é avisado.
4. O texto extraído (mais a legenda, se houver) segue o mesmo fluxo da notícia em texto: consulta, busca na Brave, veredito e fontes.

O base64 da imagem nunca é escrito no log.

### Como a notícia é registrada no banco

Com as variáveis `DB_*` no `.env`, cada análise concluída é registrada no Azure SQL (`services/registry/news.py`). O registro roda **depois** da resposta, em segundo plano: a conversa nunca espera o banco nem lê dele, e qualquer falha só vai para o log.

- **`Noticia`**: `texto` é a notícia enviada (ou o texto transcrito da imagem); `titulo`, `categoria_id` e `confianca_ia` vêm do bloco de dados da IA; `verdadeiro_ia` é 1 para verdadeira, 0 para falsa e nulo quando não foi possível confirmar (o prompt só tem esses três vereditos); `justificativa` começa pelo veredito (`FALSA: ...`); `cadastrado_por` é o usuário do bot (`DB_BOT_USER_ID`). A coluna `imagem` fica nula.
- **`Fonte_Consultada`**: os links listados na resposta, com a descrição da Brave em `resumo`.
- **`Origem`**: uma linha por envio, com o estado (`Uf`) tirado do DDD do número. Sem DDD (por exemplo, remetente `@lid`) ou com um estado que ainda não está na tabela `Uf`, a origem fica de fora.
- **Duplicadas**: `hash_conteudo` é o SHA-256 do texto em minúsculas, o mesmo cálculo do bot do Telegram. Se a notícia já existe, só uma `Origem` nova é gravada, sem mudar o veredito.

O banco é serverless e pausa quando fica parado: a primeira conexão pode falhar enquanto ele "acorda". A API tenta 5 vezes, com 15 s entre as tentativas (`services/database/azure.py`).

## 3. Subir

Suba a Evolution primeiro (veja o README dela) e espere aparecer `HTTP - ON: 8080` nos logs. Depois, nesta pasta:

```bash
docker compose up -d --build
docker compose logs -f
```

Procure por `Application startup complete`. O `--build` só é necessário na primeira vez e quando mudar `pyproject.toml` ou o `Dockerfile`.

Confirme que respondem:

- `http://localhost:8000/docs` abre o Swagger desta API.
- `GET http://localhost:8080` (com o header `apikey`) responde da Evolution.

## 4. Conectar o WhatsApp

1. Chame `GET http://localhost:8000/instances/chatbot/` (pelo Swagger, em `/docs`). Se a Evolution ainda não tiver nenhuma instância, a API cria uma com o nome de `CHATBOT_INSTANCE_NAME`; depois conecta a instância, cria o webhook (se ela ainda não tiver um) e devolve o QR Code em base64.
2. Para ver o QR como imagem, abra o **Manager** da Evolution em `http://localhost:8080/manager` (entre com a `AUTHENTICATION_API_KEY`) e abra a instância.
3. No celular: **WhatsApp > Aparelhos conectados > Conectar um aparelho**, e escaneie o QR.
4. Teste mandando uma mensagem de **outro número** para o número conectado.

A rota usa a **primeira** instância que encontrar na Evolution. Para recriar a instância, apague a antiga primeiro (no Manager) e só depois chame a rota.

Se a instância já estiver conectada (os dados ficam no volume da Evolution), não é preciso escanear de novo.

### Trocar o número conectado

Não é preciso apagar a instância: no Manager, faça **Logout** da instância, clique em **Conectar** e escaneie o novo QR com o outro celular. A instância e o webhook continuam os mesmos.

Não deixe o mesmo número conectado em duas Evolutions ao mesmo tempo (por exemplo, a local e a do servidor): as duas receberiam as mensagens, e o usuário teria duas respostas.

Nos comandos abaixo, `<instância>` é o valor de `CHATBOT_INSTANCE_NAME`.

## 5. Webhook

O webhook da instância deve ter:

```json
{
  "webhook": {
    "enabled": true,
    "url": "http://fake-analyser-api:8000/messages/new-message/",
    "events": ["MESSAGES_UPSERT"],
    "headers": { "apikey": "<sua chave>" },
    "base64": true
  }
}
```

- Cada evento é uma string **separada** na lista. `"MESSAGES_UPSERT, CONNECTION_UPDATE"` numa string só dá erro 400.
- O código desta API só cria o webhook quando a instância ainda **não tem nenhum**. Para alterar um webhook existente, sobrescreva com `POST http://localhost:8080/webhook/set/<instância>` (header `apikey`) usando o JSON acima.
- Para conferir o que está salvo: `GET http://localhost:8080/webhook/find/<instância>`.

## 6. Testes rápidos

- **Rede Evolution → API** (deve responder `{"ok":true}`):
  ```bash
  docker exec evolution_api sh -c "wget -qO- --post-data='{\"teste\":1}' --header='Content-Type: application/json' http://fake-analyser-api:8000/messages/new-message/"
  ```
- **Envio de texto pela Evolution:** `POST http://localhost:8080/message/sendText/<instância>` com `{"number": "55DDDNUMERO", "text": "teste"}`.
- **Mensagem recebida:** mande uma mensagem de **outro número** para o número conectado e acompanhe `docker compose logs -f` nesta pasta. Mensagem para si mesmo é um teste pouco confiável.

## 7. Comandos do dia a dia

```bash
docker compose logs -f                  # logs em tempo real (Ctrl+C só sai da visualização)
docker compose restart                  # reinicia sem reler o .env
docker compose up -d --force-recreate   # recria o container (obrigatório após mudar o .env)
docker compose up -d --build            # reconstrói a imagem (após mudar pyproject.toml ou Dockerfile)
docker compose down                     # para e remove os containers
```

A API roda com `--reload` e o código montado como volume, então editar arquivos `.py` recarrega sozinho, sem rebuild.

## 8. Testes automatizados

Os testes ficam em `tests/` e usam pytest. Nenhum teste faz chamadas reais à Evolution, às IAs, à Brave ou ao banco: tudo é simulado (mock). Como `Settings()` é lido no import dos módulos, o `tests/conftest.py` define variáveis de ambiente falsas antes, e não é preciso ter `.env` para rodar os testes.

Com a API rodando (`docker compose up -d`):

```bash
docker compose exec fake-analyser-api pytest -q
```

Os testes rodam a partir da raiz do projeto, porque os caminhos dos templates usam a pasta atual.

## 9. Deploy em servidor (VPS)

O projeto roda em uma VPS Linux com Docker, do mesmo jeito que no PC. O que muda:

1. **Swap**: em VPS com pouca memória (4 GB), crie um swap de 2 GB antes de subir os containers:
   ```bash
   sudo fallocate -l 2G /swapfile && sudo chmod 600 /swapfile
   sudo mkswap /swapfile && sudo swapon /swapfile
   echo '/swapfile none swap sw 0 0' | sudo tee -a /etc/fstab
   ```
2. **Código**: clone os dois repositórios com `git clone` e crie o `.env` de cada um na VPS (por exemplo, com `nano .env`), porque ele não vai para o Git. O `.env` desta API pode ser o mesmo do PC: as URLs já usam os nomes dos containers.
3. **Portas fechadas para a internet**: o Docker publica as portas por cima do firewall (`ufw`). Nos dois `docker-compose.yml`, troque `"8000:8000"` por `"127.0.0.1:8000:8000"` e `"8080:8080"` por `"127.0.0.1:8080:8080"`. A Evolution continua chamando a API pela rede interna do Docker, então o webhook funciona sem porta pública.
4. **Subir**: primeiro a Evolution, depois esta API (seção 3).
5. **Acesso ao Swagger e ao Manager**: pelo túnel SSH, rodado **no seu PC** (não na VPS), com o terminal aberto enquanto estiver usando:
   ```bash
   ssh -o ServerAliveInterval=60 -L 18080:localhost:8080 -L 18000:localhost:8000 <usuário>@<ip-da-vps>
   ```
   Depois abra `http://localhost:18000/docs` e `http://localhost:18080/manager`. As portas 18000 e 18080 evitam conflito com uma Evolution/API rodando no próprio PC.
6. **Firewall do provedor**: basta liberar a porta 22 (SSH). As portas 8000 e 8080 não precisam ser liberadas.
7. **Azure SQL**: libere o IP da VPS no firewall do servidor SQL (Portal do Azure > SQL Server > Networking). Sem isso, o bot responde normalmente, mas o registro das notícias falha (só aparece no log).

Os containers usam `restart: always`/`unless-stopped` e voltam sozinhos se a VPS reiniciar.

## 10. Problemas comuns

| Sintoma | Causa provável | O que fazer |
|---|---|---|
| `500 Connection error: The Whatsapp's endpoint is inaccessible` | A API não alcança a Evolution | Conferir `docker exec fake-analyser-api env \| grep URL`: deve ser `http://evolution-api:8080`. Corrigir o `.env` e recriar o container |
| Webhook não chega na API | URL salva antiga, evento não assinado ou containers fora da rede | `GET /webhook/find/<instância>`, `docker network inspect fake-analyser-net` e sobrescrever o webhook |
| `400 ... events[0] is not one of enum values` | Eventos juntos numa única string | Separar cada evento como string própria |
| `container name "/fake-analyser-api" is already in use` | Container antigo com o mesmo nome | `docker rm -f fake-analyser-api` e subir de novo |
| `permission denied` no socket do Docker | Usuário fora do grupo `docker` | `sudo usermod -aG docker $USER` e reabrir o terminal |
| Mudou o `.env` e nada mudou | `restart` não relê o `.env` | `docker compose up -d --force-recreate` |
| `Caught handled exception, but response already started` | Exceção HTTP dentro de uma background task | Ver a linha `Falha no handler...` acima dele no log |
| `bind ... Address already in use` ao abrir o túnel SSH | O túnel foi rodado de dentro da VPS (ou já existe outro túnel aberto) | Rodar o `ssh -L ...` num terminal do **PC**; na VPS, encerrar túneis perdidos com `pkill -f ServerAliveInterval` |
| `connection refused` em `localhost:18000`/`18080` | O túnel SSH caiu | Abrir o túnel de novo e deixar o terminal aberto |
| O usuário recebe duas respostas | O mesmo número está conectado em duas Evolutions | Fazer Logout na Evolution que não deve responder |

## 11. Limitações conhecidas e implementações futuras

Limitações:

- **Botões interativos não funcionam** no modo Baileys: a Evolution responde 200 em `/message/sendButtons`, mas o WhatsApp não mostra a mensagem. Por isso o menu é em texto numerado.
- **Estado da conversa em memória**: se o container reiniciar, quem estava no meio de um pedido volta ao menu.
- **Áudio e vídeo** não são analisados; o bot pede a notícia em texto, link ou imagem.
- **A análise é automática** (IA + busca na web) e pode errar. Não há checagem humana.

Implementações futuras sugeridas:

- **Áudio**: mesmo fluxo da imagem (baixar a mídia, transcrever com a IA e seguir para `analyse_news`).
- **Checagens já publicadas**: consultar verificações de agências (por exemplo, Google Fact Check Tools) antes da IA.
- **Vídeos curtos**: começando só pela trilha de áudio.
- **Autenticação do webhook**: necessária apenas se a API passar a receber o webhook pela internet.
