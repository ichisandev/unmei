from fastapi import FastAPI
from routers import line_router, openai_router

app = FastAPI()

app.include_router(line_router.router)
app.include_router(openai_router.router)
