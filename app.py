"""
小屋精靈 家庭群組機器人 — 第一階段 C：被點名才回應＋接上 Gemini 人設
功能：「小屋精靈」「小屋」「小wu」開頭的訊息才回覆，其他訊息安靜略過。
被點名後，把「問題文字」交給 Gemini，用 persona.py 的人設回答。
"""
import logging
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

from persona import SYSTEM_INSTRUCTION, fill_nickname
from weather import is_weather_request, get_weather_text

# 1) 讀取 .env 檔裡的「鑰匙」（本機開發用；部署到雲端時改用平台的環境變數）
load_dotenv()
CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
# 模型名稱放環境變數，之後換模型不用改程式
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
# 沒指定城市時查哪裡（用氣象署的正式寫法，例如 臺中市）
WEATHER_DEFAULT_CITY = os.getenv("WEATHER_DEFAULT_CITY", "臺北市")

logging.basicConfig(level=logging.INFO)
log = logging.getLogger("xiaowu")

# 2) 建立 Flask 網站 與 LINE 的兩個工具
app = Flask(__name__)
configuration = Configuration(access_token=CHANNEL_ACCESS_TOKEN)  # 用來「說話」的通行證
handler = WebhookHandler(CHANNEL_SECRET)                          # 用來「驗身分」的印章

# 3) Gemini 用戶端：沒設金鑰就退回「原句回覆」，機器人不會壞掉
gemini_client = None
if GEMINI_API_KEY:
    from google import genai
    from google.genai import types

    gemini_client = genai.Client(
        api_key=GEMINI_API_KEY,
        http_options=types.HttpOptions(timeout=20000),  # 毫秒；LINE 回覆信封很快過期
    )


# 4) 健康檢查：用瀏覽器打開首頁，看到這行字就代表伺服器活著
@app.route("/", methods=["GET"])
def home():
    return "小屋精靈醒著喔！"


# 5) Webhook 入口：LINE 收到訊息後，會把資料 POST 到這個網址
@app.route("/callback", methods=["POST"])
def callback():
    signature = request.headers.get("X-Line-Signature", "")  # LINE 蓋的防偽印章
    body = request.get_data(as_text=True)                     # 訊息內容（JSON 文字）

    try:
        handler.handle(body, signature)  # 驗章 → 通過才分派給下面的函式
    except InvalidSignatureError:
        abort(400)  # 印章不對 = 不是 LINE 寄來的，拒收
    return "OK"


# 6) 觸發規則：開頭叫到任一名字才算（英文大小寫都可以）
# 長的名字要排前面，否則「小屋精靈」會先被當成「小屋」＋「精靈」
TRIGGERS = ("小屋精靈", "小屋", "小wu")


def parse_command(text):
    """被點名時回傳後面的內容（可能是空字串）；沒被點名回傳 None。"""
    text = text.strip()
    for name in TRIGGERS:
        if text.lower().startswith(name.lower()):
            return text[len(name):].lstrip(" ，,、:：　")
    return None


# 7) 取得提問者的 LINE 顯示名稱（只在程式內使用，不會送給 Gemini）
def get_display_name(line_bot_api, source):
    try:
        user_id = getattr(source, "user_id", None)
        if not user_id:
            return "家人"
        source_type = getattr(source, "type", "user")
        if source_type == "group":
            profile = line_bot_api.get_group_member_profile(source.group_id, user_id)
        elif source_type == "room":
            profile = line_bot_api.get_room_member_profile(source.room_id, user_id)
        else:
            profile = line_bot_api.get_profile(user_id)
        return profile.display_name or "家人"
    except Exception as e:  # 查不到就用預設稱呼，不影響回覆
        log.warning("取得顯示名稱失敗：%s", type(e).__name__)
        return "家人"


# 8) 產生回覆：只把「問題文字」送給 Gemini；暱稱由程式代入
def ask_gemini(text):
    last_error = None
    for _ in range(2):  # 失敗（例如 503 暫時忙碌）就重試一次
        try:
            resp = gemini_client.models.generate_content(
                model=GEMINI_MODEL,
                contents=text,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    max_output_tokens=400,
                ),
            )
            text = (resp.text or "").strip()
            if text:
                return text
        except Exception as e:
            last_error = e
            # 只記錯誤類型、狀態碼與 Google 的錯誤說明（不含金鑰與訊息內容）
            log.warning("Gemini 呼叫失敗：%s code=%s %s", type(e).__name__, getattr(e, "code", None), str(getattr(e, "message", ""))[:300])
    raise RuntimeError("Gemini 無回應") from last_error


def make_weather_reply(command, nickname):
    """天氣數字由程式整理；Gemini 只負責第二段的貼心吐槽。"""
    text, info = get_weather_text(command, WEATHER_DEFAULT_CITY)
    if not text:
        return "小屋查不到天氣，可能是氣象署沒回應，等一下再問一次吧。"
    if gemini_client is None:
        return text
    prompt = (
        f"天氣資料：{info['city']}，{info['wx']}，氣溫{info['min']}到{info['max']}度，"
        f"降雨機率{info['pop']}%，體感{info['ci']}。\n"
        "請只輸出人設規定的第二段（以「親愛的，{暱稱}」開頭），"
        "針對這個天氣給一句帶點吐槽的生活提醒（例如帶傘、穿衣）。不要重複天氣數字，不要輸出第一段。"
    )
    try:
        tip = fill_nickname(ask_gemini(prompt), nickname)
    except Exception:
        return text  # Gemini 失敗時，至少給準確的天氣
    return f"{text}\n\n{tip}"


def make_reply(command, nickname="家人", original=None):
    if not command:
        return "我在！有什麼事嗎？"
    if is_weather_request(command):
        return make_weather_reply(command, nickname)
    if gemini_client is None:
        return f"小屋精靈收到：{command}"
    try:
        # 送完整原句（含「小屋」），Gemini 才分得出是在叫它，還是在說屋子
        reply = ask_gemini(original or command)
    except Exception:
        return "小屋精靈剛剛打了個瞌睡，等一下再叫我一次吧。"
    return fill_nickname(reply, nickname)


# 9) 收到文字訊息：沒點名就不回
@handler.add(MessageEvent, message=TextMessageContent)
def handle_text_message(event):
    command = parse_command(event.message.text)
    if command is None:
        return

    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        nickname = get_display_name(line_bot_api, event.source) if command else "家人"
        line_bot_api.reply_message(
            ReplyMessageRequest(
                reply_token=event.reply_token,  # 一次性回郵信封，只能用一次、很快過期
                messages=[TextMessage(text=make_reply(command, nickname, event.message.text.strip()))],
            )
        )


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))  # 雲端平台會指定 PORT，本機預設 5000
    app.run(host="0.0.0.0", port=port, debug=True)
