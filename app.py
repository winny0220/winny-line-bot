"""
小屋精靈 家庭群組機器人 — 第一階段 C：被點名才回應＋接上 Gemini 人設
功能：「小屋精靈」「小屋」「小wu」開頭的訊息才回覆，其他訊息安靜略過。
被點名後，把「問題文字」交給 Gemini，用 persona.py 的人設回答。
"""
import hmac
import json
import logging
import os
import threading
import time

from dotenv import load_dotenv
from flask import Flask, request, abort

from linebot.v3 import WebhookHandler
from linebot.v3.exceptions import InvalidSignatureError
from linebot.v3.messaging import (
    Configuration,
    ApiClient,
    MessagingApi,
    ReplyMessageRequest,
    PushMessageRequest,
    TextMessage,
)
from linebot.v3.webhooks import MessageEvent, TextMessageContent

from persona import SYSTEM_INSTRUCTION, fill_nickname, anime_note
from weather import is_weather_request, get_weather_text
import dedup
import gcal
import memory
import points

# 1) 讀取 .env 檔裡的「鑰匙」（本機開發用；部署到雲端時改用平台的環境變數）
load_dotenv()
CHANNEL_ACCESS_TOKEN = os.getenv("LINE_CHANNEL_ACCESS_TOKEN")
CHANNEL_SECRET = os.getenv("LINE_CHANNEL_SECRET")
GEMINI_API_KEY = os.getenv("GEMINI_API_KEY")
# 模型名稱放環境變數，之後換模型不用改程式
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite")
# 主模型忙碌（503）或逾時時改問備用模型
GEMINI_FALLBACK_MODEL = os.getenv("GEMINI_FALLBACK_MODEL", "gemini-3.1-flash-lite")
# 沒指定城市時查哪裡（用氣象署的正式寫法，例如 臺中市）
WEATHER_DEFAULT_CITY = os.getenv("WEATHER_DEFAULT_CITY", "臺北市")
# 定時推播用：推播到哪個群組、以及呼叫排程網址的暗號（皆放環境變數，不進 git）
LINE_GROUP_ID = os.getenv("LINE_GROUP_ID")
CRON_SECRET = os.getenv("CRON_SECRET")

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
        http_options=types.HttpOptions(timeout=12000),  # 毫秒；主模型＋備用模型合計要在 LINE 回覆期限內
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

    # 先驗章；印章不對 = 不是 LINE 寄來的，拒收
    if not handler.parser.signature_validator.validate(body, signature):
        abort(400)

    # 先應門簽收、再慢慢拆箱：馬上回 200 給 LINE，實際處理丟到背景執行。
    # 處理（記憶、Gemini、寫紀錄）要 2～8 秒，等做完才回覆，LINE 會以為失敗而重送。
    def run():
        try:
            handler.handle(body, signature)
        except Exception:
            log.exception("背景處理訊息失敗")
    threading.Thread(target=run, daemon=True).start()
    return "OK"


# 6) 觸發規則：開頭叫到任一名字才算（英文大小寫都可以）
# 長的名字要排前面，否則「小屋精靈」會先被當成「小屋」＋「精靈」
TRIGGERS = ("小屋精靈", "小屋", "小wu")
# 這些名字後面一定要空一格（或只叫名字），避免「吳政鴻…」這類句子被誤判
SPACE_TRIGGERS = ("吳",)
CARE_WORDS = ("生病", "不舒服", "發燒", "頭痛", "肚子痛", "受傷", "難過", "傷心", "想哭", "好痛", "救命",
              "壓力", "好累", "很累", "累死", "睡不著", "心情不好", "被罵", "考不好", "不想活")
WHO_AM_I = ("我是誰", "你知道我是誰嗎", "我叫什麼", "我叫什麼名字", "我是哪位")


def parse_command(text):
    """被點名時回傳後面的內容（可能是空字串）；沒被點名回傳 None。"""
    text = text.strip()
    for name in TRIGGERS:
        if text.lower().startswith(name.lower()):
            return text[len(name):].lstrip(" ，,、:：　")
    for name in SPACE_TRIGGERS:
        if text == name:
            return ""
        if text.startswith((name + " ", name + "　")):
            return text[len(name):].lstrip(" ，,、:：　")
    return None


# 7) 取得提問者的 LINE 顯示名稱（只在程式內使用，送給 Gemini 前會先換成「家人A」）
_NAME_CACHE = {}  # (聊天ID, user_id) → (名稱, 取得時間)；名字很少改，快取 6 小時
NAME_TTL = 6 * 3600


def get_display_name(line_bot_api, source):
    try:
        user_id = getattr(source, "user_id", None)
        if not user_id:
            return "家人"
        cache_key = (memory.chat_key(source)[0], user_id)
        cached = _NAME_CACHE.get(cache_key)
        if cached and time.time() - cached[1] < NAME_TTL:
            return cached[0]
        source_type = getattr(source, "type", "user")
        if source_type == "group":
            profile = line_bot_api.get_group_member_profile(source.group_id, user_id)
        elif source_type == "room":
            profile = line_bot_api.get_room_member_profile(source.room_id, user_id)
        else:
            profile = line_bot_api.get_profile(user_id)
        name = profile.display_name or "家人"
        if profile.display_name:
            _NAME_CACHE[cache_key] = (name, time.time())
        return name
    except Exception as e:  # 查不到就用預設稱呼，不影響回覆
        log.warning("取得顯示名稱失敗：%s", type(e).__name__)
        return "家人"


# 8) 產生回覆：只把「問題文字」送給 Gemini；暱稱由程式代入
def time_note():
    """給 Gemini 的現在時間（台灣），避免它亂猜「一大早」「晚上」。"""
    now = gcal.now_tw()
    h = now.hour
    period = ("深夜" if h < 5 else "清晨" if h < 8 else "早上" if h < 11 else "中午" if h < 13
              else "下午" if h < 18 else "晚上" if h < 23 else "深夜")
    week = "一二三四五六日"[now.weekday()]
    h12 = h % 12 or 12
    return f"（現在時間：{now.month}/{now.day}（{week}）{period}{h12}點{now.minute:02d}分）\n"


def _log_gemini_finish(model, resp):
    """觀測用：記錄 Gemini 為什麼停下來、用了多少 token（不記內容）。
    finish=MAX_TOKENS 代表輸出被長度上限切斷。"""
    try:
        cand = (resp.candidates or [None])[0]
        reason = getattr(getattr(cand, "finish_reason", None), "name", None) or str(getattr(cand, "finish_reason", None))
        u = resp.usage_metadata
        log.info("Gemini 結束（%s）：finish=%s 輸入=%s 輸出=%s 思考=%s tokens", model, reason,
                 getattr(u, "prompt_token_count", None), getattr(u, "candidates_token_count", None),
                 getattr(u, "thoughts_token_count", None))
        if reason == "MAX_TOKENS":
            log.warning("Gemini 回覆被長度上限切斷（max_output_tokens=400）")
    except Exception as e:
        log.info("Gemini 結束資訊讀取失敗：%s", type(e).__name__)


def ask_gemini(text):
    last_error = None
    # 先問主模型；忙碌或逾時就改問備用模型（兩個同時都忙的機率較低）
    for model in dict.fromkeys((GEMINI_MODEL, GEMINI_FALLBACK_MODEL)):
        try:
            resp = gemini_client.models.generate_content(
                model=model,
                contents=text,
                config=types.GenerateContentConfig(
                    system_instruction=SYSTEM_INSTRUCTION,
                    max_output_tokens=400,
                ),
            )
            answer = (resp.text or "").strip()
            _log_gemini_finish(model, resp)
            if answer:
                return answer
        except Exception as e:
            last_error = e
            # 只記錯誤類型、狀態碼與 Google 的錯誤說明（不含金鑰與訊息內容）
            log.warning("Gemini 呼叫失敗（%s）：%s code=%s %s", model, type(e).__name__, getattr(e, "code", None), str(getattr(e, "message", ""))[:300])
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
        "動畫比方照最前面「（本次動畫：…）」的規定。"
    )
    try:
        note = anime_note()
        log.info("動畫抽籤（天氣）：%s", note.strip())
        tip = fill_nickname(ask_gemini(note + prompt), nickname)
    except Exception:
        return text  # Gemini 失敗時，至少給準確的天氣
    return f"{text}\n\n{tip}"


# 行事曆：「新增…」「加入…」開頭是新增；提到「行事曆」「行程」是查詢
CAL_ADD_WORDS = ("新增", "加入", "幫我加", "記一下")


def parse_event_text(text, today):
    """請 Gemini 把一句話解析成事件資料（JSON）；日期由程式再檢查，不信任模型。"""
    prompt = (
        f"今天是 {today.isoformat()}（週{gcal.WEEKDAYS[today.weekday()]}）。"
        "請把下面這句話解析成行事曆事件，只輸出 JSON，格式："
        '{"title": 行程名稱, "date": "YYYY-MM-DD", "start_time": "HH:MM" 或 null, '
        '"end_time": "HH:MM" 或 null, "all_day": true 或 false}。'
        "時間用 24 小時制（下午3點 = 15:00）。沒有時間就 all_day 為 true。"
        "「下週三」「這週五」請依今天推算。若缺少日期或行程名稱，改輸出 "
        '{"error": "缺少什麼"}，不可自行編造。\n句子：' + text
    )
    resp = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=prompt,
        config=types.GenerateContentConfig(response_mime_type="application/json", max_output_tokens=300),
    )
    return json.loads(resp.text)


def make_calendar_reply(command, nickname):
    if not gcal.is_configured():
        return "小屋的行事曆還沒設定好，請管理員先完成設定。"
    try:
        if command.startswith(CAL_ADD_WORDS):
            if gemini_client is None:
                return "小屋現在沒辦法解析文字，晚點再試。"
            today = gcal.now_tw().date()
            data, err = gcal.validate_parsed(parse_event_text(command, today), today)
            if err:
                return f"小屋沒辦法新增：{err}。可以這樣說：「小屋 新增 12/20 下午3點 家長會」。"
            return gcal.add_event(data, nickname)
        start, end, title = gcal.range_from_text(command)
        return gcal.format_events(gcal.list_events(start, end), title, start, end)
    except Exception as e:  # 只記類型與狀態碼，不記內容
        status = getattr(getattr(e, "resp", None), "status", None)
        log.warning("行事曆處理失敗：%s status=%s", type(e).__name__, status)
        return "小屋連不上行事曆，等一下再問一次吧。"


POINTS_COMMENT_RULE = (
    "你是家庭小管家「小屋精靈」，用繁體中文對家中孩子說一句話，40 字以內，不加名字、不加引號。"
    "加點時：具體肯定這件事，溫暖鼓勵。"
    "扣點時：不責備、不說教，給一個今天就做得到的具體改善方法，以「建議：」開頭。"
)


def points_comment(reason, delta):
    """只送「事由＋加或扣」給 Gemini，不送孩子名字與點數。"""
    if gemini_client is None:
        return None
    kind = "加點" if delta > 0 else "扣點"
    resp = gemini_client.models.generate_content(
        model=GEMINI_MODEL,
        contents=f"{kind}，事由：{reason}",
        config=types.GenerateContentConfig(
            system_instruction=POINTS_COMMENT_RULE,
            max_output_tokens=120,
        ),
    )
    return (resp.text or "").strip()[:80] or None


def make_points_reply(command, source):
    """點數：身分用 LINE user ID 判斷；點數由程式計算，不送 Gemini。"""
    if not points.is_configured():
        return "小屋的點數表還沒設定好，請管理員先完成設定。"
    try:
        return points.handle(command, getattr(source, "user_id", None), comment_fn=points_comment)
    except Exception as e:  # 只記類型與狀態碼，不記內容
        status = getattr(getattr(e, "resp", None), "status", None)
        log.warning("點數處理失敗：%s status=%s", type(e).__name__, status)
        return "小屋打不開點數表，等一下再試一次吧。"


def is_id_request(command):
    """「我的ID」「我的ID是」「群組ID是多少？」都算；太長的句子不算，避免誤判。"""
    c = command.replace(" ", "").lower().rstrip("?？!！。")
    if c in ("群組id", "我的id", "id"):
        return True
    return "id" in c and ("我" in c or "群組" in c) and len(c) <= 10


def id_reply(source):
    """回報群組 ID 與提問者 ID，設定定時推播時用一次即可。"""
    uid = getattr(source, "user_id", None)
    if getattr(source, "type", "user") == "group":
        return f"群組 ID：{source.group_id}\n你的 ID：{uid}"
    return f"你的 ID：{uid}\n（群組 ID 要在群組裡叫我才看得到）"


def make_reply(command, nickname="家人", original=None, source=None):
    if not command:
        return "我在！有什麼事嗎？"
    if command.startswith(CAL_ADD_WORDS) or "行事曆" in command or "行程" in command:
        return make_calendar_reply(command, nickname)
    if is_weather_request(command):
        return make_weather_reply(command, nickname)
    if gemini_client is None:
        return f"小屋精靈收到：{command}"
    # 送完整原句（含「小屋」），Gemini 才分得出是在叫它，還是在說屋子
    prompt_text = original or command
    context, mapping = "", {}
    if source is not None and memory.is_configured() and memory.is_enabled_for(memory.chat_key(source)[1]):
        # 最近對話＋記住清單；名字先換成「家人A」，讀取失敗就當作沒有背景資料
        chat_id, _ = memory.chat_key(source)
        context, mapping, prompt_text = memory.build_prompt(chat_id, nickname, prompt_text)
    try:
        note = anime_note()
        log.info("動畫抽籤：%s", note.strip())
        reply = memory.unmask(ask_gemini(time_note() + note + context + prompt_text), mapping)
    except Exception:
        if any(w in command for w in CARE_WORDS):
            # Gemini 連不上時，對方不舒服也不能只回「打瞌睡」
            if "不想活" in command:
                return ("小屋現在有點連不上，可是很擔心你。請馬上去找身邊的家人陪你，"
                        "也可以撥 1925 安心專線（24 小時）。你不是一個人。")
            return ("小屋現在有點連不上，可是聽到你不舒服、心情不好，好擔心你！"
                    "先喝杯溫水、休息一下，跟家人說說話；身體很不舒服或有緊急狀況，馬上找身邊的人幫忙或撥 119。")
        return "小屋精靈剛剛打了個瞌睡，等一下再叫我一次吧。"
    return fill_nickname(reply, nickname)


# 9) 收到文字訊息：沒點名就不回（但記憶功能開啟時，所有文字訊息都會記錄）
def _record_bystander_async(source, text, when):
    """沒叫小屋的訊息：另開執行緒查名字並記錄，不拖慢 LINE 的回應。"""
    def run():
        try:
            with ApiClient(configuration) as api_client:
                who = get_display_name(MessagingApi(api_client), source)
            chat_id, chat_type = memory.chat_key(source)
            memory.record([(when, chat_id, chat_type, who, text)])
        except Exception as e:
            log.warning("記錄訊息失敗：%s", type(e).__name__)
    threading.Thread(target=run, daemon=True).start()


@handler.add(MessageEvent, message=TextMessageContent)
def handle_text_message(event):
    # 防重複：LINE 重送時同一事件可能來兩次，處理過的就跳過（避免扣點扣兩次）
    event_id = getattr(event, "webhook_event_id", None)
    redelivery = bool(getattr(getattr(event, "delivery_context", None), "is_redelivery", False))
    if dedup.seen_before(event_id):
        log.info("略過重複事件（重送=%s）", redelivery)
        return
    if redelivery:
        log.info("收到 LINE 重送的事件，第一次處理")
    text = event.message.text
    when = memory.fmt_ts(memory.now_tw())
    command = parse_command(text)
    if command is None:
        if memory.is_configured() and memory.is_enabled_for(memory.chat_key(event.source)[1]):
            _record_bystander_async(event.source, text, when)
        return

    skip_record = False
    with ApiClient(configuration) as api_client:
        line_bot_api = MessagingApi(api_client)
        speaker = get_display_name(line_bot_api, event.source)
        if is_id_request(command):
            reply_text = id_reply(event.source)
            skip_record = True  # 回覆裡有 LINE ID，不寫進紀錄
        elif command.replace(" ", "").rstrip("?？!！。") in WHO_AM_I:
            # 用 LINE 顯示名稱直接回答，不經過 Gemini（Google 忙碌時也能回）
            reply_text = f"你是「{speaker}」呀！小屋認得你的 LINE 名字 🏠"
        elif memory.is_memory_command(command):
            chat_id, chat_type = memory.chat_key(event.source)
            is_admin = getattr(event.source, "user_id", None) in points._parse_id_map("POINTS_ADMINS")
            reply_text = memory.handle_command(command, chat_id, chat_type, speaker, is_admin)
        elif points.is_points_request(command):
            reply_text = make_points_reply(command, event.source)
        else:
            reply_text = make_reply(command, speaker, text.strip(), event.source)
        try:
            line_bot_api.reply_message(
                ReplyMessageRequest(
                    reply_token=event.reply_token,  # 一次性回郵信封，只能用一次、很快過期
                    messages=[TextMessage(text=reply_text)],
                )
            )
        except Exception as e:
            # 重送的事件可能晚到，回郵信封已過期 → 改用推播送出（會用到每月推播額度）
            target = getattr(event.source, "group_id", None) or getattr(event.source, "user_id", None)
            if not (redelivery and target):
                raise
            log.warning("回覆失敗（%s），重送事件改用推播", type(e).__name__)
            line_bot_api.push_message(
                PushMessageRequest(to=target, messages=[TextMessage(text=reply_text)])
            )
    if memory.is_configured() and not skip_record and memory.is_enabled_for(memory.chat_key(event.source)[1]):
        # 回覆送出後才記錄，下一則訊息就讀得到這一來一往
        chat_id, chat_type = memory.chat_key(event.source)
        memory.record_async([
            (when, chat_id, chat_type, speaker, text),
            (memory.fmt_ts(memory.now_tw()), chat_id, chat_type, "小屋", reply_text),
        ])


# 10) 定時提醒：由 GitHub Actions 每週日、週三 20:00 呼叫；帶暗號才處理，否則假裝不存在
@app.route("/cron/weekly", methods=["GET", "POST"])
def cron_weekly():
    given = request.headers.get("X-Cron-Secret", "")
    if not CRON_SECRET or not hmac.compare_digest(given.encode(), CRON_SECRET.encode()):
        abort(404)
    if not LINE_GROUP_ID or not gcal.is_configured():
        return "not configured", 503
    try:
        start, end, title = gcal.weekly_range()
        events = gcal.list_events(start, end)
        # 沒有行程也要推播，讓群組知道這段時間是空的（format_events 會寫「…沒有行程。」）
        text = "小屋精靈提醒 🏠\n" + gcal.format_events(events, title, start, end)
        with ApiClient(configuration) as api_client:
            MessagingApi(api_client).push_message(
                PushMessageRequest(to=LINE_GROUP_ID, messages=[TextMessage(text=text)])
            )
    except Exception as e:
        status = getattr(getattr(e, "resp", None), "status", None)
        log.warning("定時提醒失敗：%s status=%s", type(e).__name__, status)
        return "error", 500
    if memory.is_configured():
        memory.purge_safe()  # 順便清掉超過保存期限的對話紀錄
    return "sent", 200


if __name__ == "__main__":
    port = int(os.getenv("PORT", 5000))  # 雲端平台會指定 PORT，本機預設 5000
    app.run(host="0.0.0.0", port=port, debug=True)
