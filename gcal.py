"""
Google 行事曆功能（服務帳戶連線家庭日曆）：查詢、新增、整理成 LINE 文字。
注意：檔名不叫 calendar.py，避免蓋掉 Python 內建的 calendar 模組。
金鑰只從環境變數讀取，不寫進程式、不寫進 log。
"""
import json
import logging
import os
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo

log = logging.getLogger("xiaowu")

TZ = ZoneInfo("Asia/Taipei")
SCOPES = ["https://www.googleapis.com/auth/calendar"]
WEEKDAYS = "一二三四五六日"
MAX_LINES = 40  # 一則 LINE 文字不要太長

_service = None


def is_configured():
    return bool(os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON") and os.getenv("GOOGLE_CALENDAR_ID"))


def _get_service():
    global _service
    if _service is None:
        import google_auth_httplib2
        import httplib2
        from google.oauth2 import service_account
        from googleapiclient.discovery import build

        info = json.loads(os.environ["GOOGLE_SERVICE_ACCOUNT_JSON"])
        creds = service_account.Credentials.from_service_account_info(info, scopes=SCOPES)
        http = google_auth_httplib2.AuthorizedHttp(creds, http=httplib2.Http(timeout=10))
        _service = build("calendar", "v3", http=http, cache_discovery=False)
    return _service


def now_tw():
    return datetime.now(TZ)


# ---------- 查詢範圍 ----------
def range_from_text(text, today=None):
    """依指令文字決定查詢範圍，回傳 (起始日, 結束日含當天, 標題)。"""
    today = today or now_tw().date()
    monday = today - timedelta(days=today.weekday())
    if "今天" in text or "今日" in text:
        return today, today, "今天"
    if "明天" in text:
        d = today + timedelta(days=1)
        return d, d, "明天"
    if "下週" in text or "下周" in text:
        s = monday + timedelta(days=7)
        return s, s + timedelta(days=6), "下週"
    if "本週" in text or "這週" in text or "這周" in text or "本周" in text:
        return today, monday + timedelta(days=6), "本週剩下"
    return today, today + timedelta(days=13), "接下來兩週"


def weekly_range(today=None):
    """定時提醒的範圍：週日 → 週一到下週日；週三 → 週四到週日；其他日 → 明天到本週日。"""
    today = today or now_tw().date()
    start = today + timedelta(days=1)
    if today.weekday() == 6:      # 週日
        return start, start + timedelta(days=6), "下週整週行程"
    sunday = today + timedelta(days=6 - today.weekday())
    return start, sunday, "本週剩下的行程"


# ---------- 讀取 ----------
def list_events(start_day, end_day):
    """取得 start_day ~ end_day（含）的事件。看不到標題的私人事件會被略過。"""
    tmin = datetime.combine(start_day, time.min, TZ).isoformat()
    tmax = datetime.combine(end_day + timedelta(days=1), time.min, TZ).isoformat()
    result = (
        _get_service()
        .events()
        .list(
            calendarId=os.environ["GOOGLE_CALENDAR_ID"],
            timeMin=tmin,
            timeMax=tmax,
            singleEvents=True,
            orderBy="startTime",
            maxResults=100,
        )
        .execute()
    )
    return result.get("items", [])


def _parse_event(ev):
    """回傳 (開始日, 結束日含當天, 時間字串或空字串, 標題)；私人無標題事件回傳 None。"""
    summary = (ev.get("summary") or "").strip()
    if not summary:
        return None
    start, end = ev["start"], ev["end"]
    if "date" in start:  # 整日事件，end 是「隔天」(不含)
        s = date.fromisoformat(start["date"])
        e = date.fromisoformat(end["date"]) - timedelta(days=1)
        return s, max(s, e), "", summary
    s_dt = datetime.fromisoformat(start["dateTime"]).astimezone(TZ)
    e_dt = datetime.fromisoformat(end["dateTime"]).astimezone(TZ)
    return s_dt.date(), e_dt.date(), _fmt_time(s_dt), summary


def _fmt_time(dt):
    h, m = dt.hour, dt.minute
    ampm = "上午" if h < 12 else "下午"
    h12 = h % 12 or 12
    return f"{ampm}{h12}:{m:02d}"


def _fmt_day(d):
    return f"{d.month}/{d.day}（{WEEKDAYS[d.weekday()]}）"


def format_events(events, title, start_day, end_day):
    rows = sorted((r for r in (_parse_event(e) for e in events) if r), key=lambda r: r[0])  # 同日維持 Google 的時間順序
    head = f"📅 {title}（{start_day.month}/{start_day.day}～{end_day.month}/{end_day.day}）"
    if not rows:
        return head + "沒有行程。"  # 例：「📅 下週整週行程（12/7～12/13）沒有行程。」
    lines = []
    for s, e, t, summary in rows:
        day = _fmt_day(s) if s == e else f"{_fmt_day(s)}～{_fmt_day(e)}"
        lines.append(f"{day}{t} {summary}")
    extra = len(lines) - MAX_LINES
    lines = lines[:MAX_LINES]
    if extra > 0:
        lines.append(f"…還有 {extra} 筆，請到 Google 日曆查看")
    return head + "\n" + "\n".join(lines)


def has_visible_events(events):
    return any(_parse_event(e) for e in events)


# ---------- 新增 ----------
def validate_parsed(p, today=None):
    """檢查 Gemini 解析出的事件；回傳 (資料, 錯誤訊息)。"""
    today = today or now_tw().date()
    if not isinstance(p, dict):
        return None, "看不懂這句話"
    if p.get("error"):
        return None, str(p["error"])[:60]
    title = str(p.get("title") or "").strip()[:100]
    if not title:
        return None, "沒有看到行程名稱"
    try:
        d = date.fromisoformat(str(p.get("date")))
    except ValueError:
        return None, "沒有看到日期"
    if d < today:
        return None, f"{d.month}/{d.day} 已經過了，請確認日期"
    if d > today + timedelta(days=730):
        return None, "日期太遠了，請確認"
    start_t = end_t = None
    if not p.get("all_day") and p.get("start_time"):
        try:
            start_t = time.fromisoformat(str(p["start_time"]))
            end_t = time.fromisoformat(str(p["end_time"])) if p.get("end_time") else None
        except ValueError:
            return None, "時間格式看不懂"
    return {"title": title, "date": d, "start": start_t, "end": end_t}, None


def add_event(data, added_by="家人"):
    """新增事件並回傳確認文字。"""
    d, title = data["date"], data["title"]
    body = {"summary": title, "description": f"由小屋精靈新增（{added_by}）"}
    if data["start"] is None:
        body["start"] = {"date": d.isoformat()}
        body["end"] = {"date": (d + timedelta(days=1)).isoformat()}
        when = f"{_fmt_day(d)} 整天"
    else:
        s = datetime.combine(d, data["start"], TZ)
        e = datetime.combine(d, data["end"], TZ) if data["end"] else s + timedelta(hours=1)
        if e <= s:
            e = s + timedelta(hours=1)
        body["start"] = {"dateTime": s.isoformat(), "timeZone": "Asia/Taipei"}
        body["end"] = {"dateTime": e.isoformat(), "timeZone": "Asia/Taipei"}
        when = f"{_fmt_day(d)} {_fmt_time(s)}～{_fmt_time(e)}"
    _get_service().events().insert(calendarId=os.environ["GOOGLE_CALENDAR_ID"], body=body).execute()
    return f"已加入行事曆 ✅\n{when}\n{title}\n（如果有誤，請到 Google 日曆修改或刪除）"
