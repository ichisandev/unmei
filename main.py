from fastapi import FastAPI
from routers import chatbot_router, openai_router

app = FastAPI(docs_url=None, redoc_url=None)

app.include_router(chatbot_router.router)
app.include_router(openai_router.router)
