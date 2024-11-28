from fastapi import FastAPI
from routers import chatbot_router, openai_router

app = FastAPI()

app.include_router(chatbot_router.router)
app.include_router(openai_router.router)
