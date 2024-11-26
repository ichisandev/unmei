import os
import fastapi
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from dotenv import load_dotenv

from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import Configuration, ApiClient, MessagingApi, ReplyMessageRequest, TextMessage
from linebot.v3.webhooks import MessageEvent, TextMessageContent

router = fastapi.APIRouter()

load_dotenv()
configuration = Configuration(access_token=os.environ.get("LINE_CHANNEL_SECRET"))
handler = WebhookHandler(os.environ.get("LINE_CHANNEL_ACCESS_TOKEN"))


class LineBotRequest(BaseModel):
    events: list
    destination: str


@router.post("/callback")
async def callback(request: fastapi.Request):
    # get X-Line-Signature header value
    signature = request.headers.get("X-Line-Signature", "")

    body = await request.body()
    body_str = body.decode("utf-8")

    # Log the request body (optional)
    print(f"Request body: {body_str}")

    try:
        handler.handle(body_str, signature)
    except InvalidSignatureError:
        raise fastapi.HTTPException(
            status_code=400, detail="Invalid signature. Please check your channel access token/channel secret."
        )

    return JSONResponse(content={"message": "OK"})


@handler.add(MessageEvent, message=TextMessageContent)
def handle_message(event):
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        line_bot_api.reply_message_with_http_info(
            ReplyMessageRequest(reply_token=event.reply_token, messages=[TextMessage(text=event.message.text)])
        )
