import os
import fastapi
import traceback
from dotenv import load_dotenv
from services.chatbot.chatbot import LineBotRequest, chatbot_pocess, auto_chat
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from apscheduler.triggers.interval import IntervalTrigger

from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import Configuration

router = fastapi.APIRouter(prefix="/webhook")
scheduler = AsyncIOScheduler()

load_dotenv()
configuration = Configuration(access_token=os.environ.get("LINE_CHANNEL_ACCESS_TOKEN"))
handler = WebhookHandler(os.environ.get("LINE_CHANNEL_SECRET"))


def get_serializable_dict(json_obj):
    import json

    serializable_dict = {}
    for key, value in json_obj.items():
        try:
            json.dumps(value)
            serializable_dict[key] = value
        except Exception:
            pass
    return serializable_dict


@router.post("/")
async def receive(request: fastapi.Request, body: LineBotRequest):
    signature = request.headers.get("X-Line-Signature", "")
    r_body = await request.body()
    body_str = r_body.decode("utf-8")
    try:
        handler.handle(body_str, signature)
    except InvalidSignatureError:
        raise fastapi.HTTPException(
            status_code=400, detail="Invalid signature. Please check your channel access token/channel secret."
        )
    try:
        chatbot_pocess(body)
    except Exception as e:
        traceback.print_exc()
        error = {type(e).__name__: str(e)}
        error.update(get_serializable_dict(e.__dict__))
        raise fastapi.HTTPException(status_code=error.get("status_code", 500), detail=error)
    return fastapi.responses.JSONResponse(content={"message": "OK"})


@router.on_event("startup")
async def start_auto_chat():
    scheduler.add_job(auto_chat, IntervalTrigger(seconds=60), id="auto_chat", replace_existing=True)
    if not scheduler.running:
        scheduler.start()
