import logging

from fastapi import FastAPI

from dependencies.http import lifespan

from routes.instances import router as instances_router

from routes.messages import router as messages_router


# Sem isso só aparecem avisos e erros dos services; os logs INFO (tempo de cada IA) ficariam ocultos.
# O httpx loga cada request em INFO: fica em WARNING para não poluir.
logging.basicConfig(level=logging.INFO, format="%(levelname)s:     %(name)s - %(message)s")
logging.getLogger("httpx").setLevel(logging.WARNING)

# Passar o lifespan para o fastapi
app = FastAPI(lifespan=lifespan)

app.include_router(instances_router)
app.include_router(messages_router)

