"""
小屋精靈 家庭群組機器人 — 第一階段 C：被點名才回應
功能：「小屋精靈」「小屋」「小wu」開頭的訊息才回覆，其他訊息安靜略過。
"""
import os

from dotenv import load_dotenv
from flask import Flask, request, abort

from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    Configuration,
    ApiClient,
    MessagingApi,
    ReplyMessageRequest,
    TextMessage,
)
from linebot.v3.webhooks import MessageEvent, TextMessageContent

# 1) 讀取 .env 檔裡的「鑰匙」（本機開發用；部署到雲端時改用平台的環境變數）
load_dotenv()
CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET")

# 2) 建立 Flask 網站 與 LINE 的兩個工具
app = Flask(__name__)
configuration = Configuration(access_token=CHANNEL_ACCESS_TOKEN)  # 用來「說話」的通行證
handler = WebhookHandler(CHANNEL_SECRET)                          # 用來「驗身分」的印章


# 3) 健康檢查：用瀏覽器打開首頁，看到這行字就代表伺服器活著
@app.route("/", methods=["GET"])
def home():
    return "小屋精靈醒著喔！"


# 4) Webhook 入口：LINE 收到訊息後，會把資料 POST 到這個網址
@app.route("/callback", methods=["POST"])
def callback():
    signature = request.headers.get("X-Line-Signature", "")  # LINE 蓋的防偽印章
    body = request.get_data(as_text=True)                     # 訊息內容（JSON 文字）

    try:
        handler.handle(body, signature)  # 驗章 → 通過才分派給下面的函式
    except InvalidSignatureError:
        abort(400)  # 印章不對 = 不是 LINE 寄來的，拒收
    return "OK"


# 5) 觸發規則：開頭叫到任一名字才算（英文大小寫都可以）
# 長的名字要排前面，否則「小屋精靈」會先被當成「小屋」＋「精靈」
TRIGGERS = ("小屋精靈", "小屋", "小wu")


def parse_command(text):
    """被點名時回傳後面的內容（可能是空字串）；沒被點名回傳 None。"""
    text = text.strip()
    for name in TRIGGERS:
        if text.lower().startswith(name.lower()):
            return text[len(name):].lstrip(" ，,、:：　")
    return None


def make_reply(command):
    if not command:
        return "我在！有什麼事嗎？"
    return f"小屋精靈收到：{command}"


# 6) 收到文字訊息：沒點名就不回
@handler.add(MessageEvent, message=TextMessageContent)
def handle_text_message(event):
    command = parse_command(event.message.text)
    if command is None:
        return

    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        line_bot_api.reply_message(
            ReplyMessageRequest(
                reply_token=event.reply_token,  # 一次性回郵信封，只能用一次、很快過期
                messages=[TextMessage(text=make_reply(command))],
            )
        )


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))  # 雲端平台會指定 PORT，本機預設 5000
    app.run(host="0.0.0.0", port=port, debug=True)
