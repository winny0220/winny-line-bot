"""
家庭點數功能：讀寫 Google 試算表「2026點數加扣點紀錄表」。
- 只有管理員（Winny、先生）能加點、扣點；孩子只能查自己的點數。
- 點數由程式計算，不交給 Gemini。
- 身分用 LINE user ID 判斷（放環境變數，不進 git）。

試算表欄位（工作表1）：
A 日期｜B 人物｜C 紀錄者｜D 原來點數｜E 事由｜F 加扣點｜G 加扣點後點數｜H 備註
"""
import json
import logging
import os
import re
from datetime import datetime
from zoneinfo import ZoneInfo

log = logging.getLogger("xiaowu")

TZ = ZoneInfo("Asia/Taipei")
SCOPES = ["https://www.googleapis.com/auth/spreadsheets"]


def kids():
    """孩子名字從環境變數 POINTS_NAMES 讀（逗號分隔），程式裡不寫真名。
    沒設時，改用 POINTS_KIDS 裡的名字。"""
    raw = os.getenv("POINTS_NAMES", "").replace("，", ",")
    names = [n.strip() for n in raw.split(",") if n.strip()]
    if not names:
        names = list(dict.fromkeys(_parse_id_map("POINTS_KIDS").values()))
    return tuple(names)
MAX_DELTA = 100  # 一次最多加扣 100 點，避免打錯字（例如多打一個 0）
HISTORY_N = 3  # 「點數紀錄」列最近 3 筆

# 事由：常用的幾種依關鍵字對應（由上往下比對，先對到先用）。
# 對不上的，直接用當下打的文字當事由，情境再多都能記。
REASONS = [
    ("Time table 未填寫或未簽名", ("time table", "timetable", "時間表", "簽名", "未填")),
    ("生活常規未做好", ("常規", "規範", "沒做好", "未做好", "未作好")),
    ("換玩樂時間", ("玩樂", "遊戲時間", "手機時間", "電腦時間", "玩的時間")),
    ("換零食", ("零食",)),
    ("換物品", ("換物品", "換東西", "換禮物")),
    ("購物", ("購物", "買東西")),
    ("主動協助家務", ("家務", "家事", "幫忙", "協助", "洗碗", "倒垃圾", "掃地")),
    ("課業表現優良", ("課業", "成績", "考試", "功課", "作業", "讀書")),
    ("表現優良", ("表現優良", "表現好", "表現很好")),
]
CUSTOM_MAX = 20  # 自訂事由最多 20 字
# 兌換類：用點數換東西，不是做錯事，不給改善建議
EXCHANGE = ("換玩樂時間", "換零食", "換物品", "購物")
EXCHANGE_WORDS = ("換", "購", "買")

# 小屋說的話：Gemini 沒回應時用這些固定句子
ENCOURAGE = "做得好！小屋都看在眼裡，繼續保持 💪"
TIPS = {
    "生活常規未做好": "建議：一起把要做的事寫成小清單貼在房門，做完打勾。",
    "Time table 未填寫或未簽名": "建議：設個睡前鬧鐘，提醒填 Time table、請爸媽簽名。",
}
TIP_DEFAULT = "建議：想想下次可以怎麼做，跟爸爸媽媽說一個小方法。"

# 加扣點寫法：+5、＋5、-3、－3、加5、扣3、減3（後面可接「點」「分」）
AMOUNT_RE = re.compile(r"([+＋\-－]|加|扣|減)\s*(\d+)\s*(點|分)?")

_service = None


# ---------- 設定 ----------
def _parse_id_map(env_name):
    """把「Uxxx=媽媽,Uyyy=爸爸」轉成 {Uxxx: 媽媽, Uyyy: 爸爸}。"""
    result = {}
    for part in os.getenv(env_name, "").replace("，", ",").split(","):
        if "=" in part:
            uid, name = part.split("=", 1)
            if uid.strip() and name.strip():
                result[uid.strip()] = name.strip()
    return result


def is_configured():
    return bool(
        os.getenv("GOOGLE_SERVICE_ACCOUNT_JSON")
        and os.getenv("POINTS_SHEET_ID")
        and os.getenv("POINTS_ADMINS")
    )


def _sheet_name():
    return os.getenv("POINTS_SHEET_NAME", "工作表1")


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
        _service = build("sheets", "v4", http=http, cache_discovery=False)
    return _service


# ---------- 判斷是不是點數指令 ----------
def is_points_request(command):
    """有「點數」兩字，或「孩子名字＋加扣數字」才算；避免「孩子名字 下週行程」被誤判。"""
    if "點數" in command:
        return True
    if command.startswith(("新增", "加入", "幫我加", "記一下")) or "行程" in command or "行事曆" in command:
        return False  # 「新增 12-30 家長會」的 -30 不是扣點
    return any(k in command for k in kids()) and bool(AMOUNT_RE.search(command))


def _names_in(command):
    return [k for k in kids() if k in command]


def _to_int(value):
    try:
        return int(float(str(value).strip()))
    except (TypeError, ValueError):
        return None


def _reason_of(text):
    """回傳 (事由, 備註)。對到常用事由時，原句放備註；對不到就用原句當事由。"""
    # 去掉使用者自己加的外層括號，例如「（吃雞排）」→「吃雞排」，避免顯示成「（（吃雞排） -3）」
    text = text.strip().strip("()（）[]【】「」 　").strip()
    low = text.lower()
    for reason, words in REASONS:
        if any(w in low for w in words):
            note = "" if (not text or text in reason) else text[:50]
            return reason, note
    if text:
        return text[:CUSTOM_MAX], ""
    return "其他", ""


def is_exchange(reason):
    return reason in EXCHANGE or any(w in reason for w in EXCHANGE_WORDS)


def _fallback_comment(reason, delta):
    return ENCOURAGE if delta > 0 else TIPS.get(reason, TIP_DEFAULT)


# ---------- 讀寫試算表 ----------
def read_rows():
    resp = _get_service().spreadsheets().values().get(
        spreadsheetId=os.environ["POINTS_SHEET_ID"],
        range=f"{_sheet_name()}!A2:H",
    ).execute()
    return resp.get("values", [])


def balances(rows):
    """依表格順序，取每個人最後一列的點數（G 欄；第一列只有 D 欄時用 D）。"""
    result = {}
    for row in rows:
        row = row + [""] * (8 - len(row))
        name = row[1].strip()
        if name not in kids():
            continue
        after = _to_int(row[6])
        if after is None:
            after = _to_int(row[3])
        if after is not None:
            result[name] = after
    return result


def history(rows, name, n=HISTORY_N):
    items = []
    for row in rows:
        row = row + [""] * (8 - len(row))
        if row[1].strip() == name and _to_int(row[5]) is not None:
            items.append(row)
    return items[-n:]


def append_rows(new_rows):
    _get_service().spreadsheets().values().append(
        spreadsheetId=os.environ["POINTS_SHEET_ID"],
        range=f"{_sheet_name()}!A:H",
        valueInputOption="RAW",          # 照原樣寫入，不讓試算表自己改格式
        insertDataOption="INSERT_ROWS",
        body={"values": new_rows},
    ).execute()


# ---------- 指令處理 ----------
def handle(command, user_id, rows_reader=read_rows, writer=append_rows, today=None, comment_fn=None):
    """回傳要回覆的文字。rows_reader、writer 可換成假資料，方便測試。
    comment_fn(事由, 加扣點) 產生鼓勵或改善建議（app.py 接 Gemini）；失敗就用固定句子。"""
    admins = _parse_id_map("POINTS_ADMINS")
    kids_ids = _parse_id_map("POINTS_KIDS")
    is_admin = user_id in admins
    my_kid = kids_ids.get(user_id)
    names = _names_in(command)
    m = AMOUNT_RE.search(command)

    # 1) 加扣點：一定要有名字＋數字
    if m and names:
        if not is_admin:
            return "加點、扣點要請爸爸媽媽來喔，小屋只聽管理員的。"
        sign, num = m.group(1), int(m.group(2))
        if num == 0:
            return "0 點就不用記了吧？"
        if num > MAX_DELTA:
            return f"一次最多 {MAX_DELTA} 點，小屋怕你多打了一個 0，請再確認一次。"
        delta = -num if sign in ("-", "－", "扣", "減") else num

        rest = command
        for k in names:
            rest = rest.replace(k, " ")
        rest = rest.replace(m.group(0), " ")
        rest = re.sub(r"[\s，,、:：]+", " ", rest).strip()
        reason, note = _reason_of(rest)

        rows = rows_reader()
        bal = balances(rows)
        date_str = (today or datetime.now(TZ).date()).isoformat()
        recorder = admins[user_id]
        new_rows, lines = [], []
        for k in names:
            before = bal.get(k, 0)
            after = before + delta
            new_rows.append([date_str, k, recorder, before, reason, delta, after, note])
            lines.append(f"{k}：{before} → {after}")
        writer(new_rows)
        sign_text = f"+{delta}" if delta > 0 else str(delta)
        head = f"✅ 已記錄（{reason} {sign_text}）"
        tail = f"\n備註：{note}" if note else ""
        comment = None
        if delta < 0 and is_exchange(reason):
            comment = "兌換成功，好好享受 🎁"
        elif comment_fn:
            try:
                comment = comment_fn(reason, delta)
            except Exception as e:
                log.warning("點數小語失敗：%s", type(e).__name__)
        comment = comment or _fallback_comment(reason, delta)
        return head + "\n" + "\n".join(lines) + tail + "\n\n🏠 " + comment

    # 2) 只有數字沒有名字
    if m and "點" in command and not names:
        example = kids()[0] if kids() else "孩子名字"
        return f"要幫誰加扣點呢？例如：「小屋 {example} +5 主動協助家務」。"

    # 3) 查詢：決定能看誰
    if is_admin:
        targets = names or list(kids())
    elif my_kid:
        if names and names != [my_kid]:
            return "只能查自己的點數喔。"
        targets = [my_kid]
    else:
        return "小屋還不認識你，請爸爸媽媽幫你設定後再查。"

    rows = rows_reader()
    if "紀錄" in command or "記錄" in command or "明細" in command:
        blocks = []
        for k in targets:
            items = history(rows, k)
            if not items:
                blocks.append(f"📒 {k}：還沒有紀錄")
                continue
            lines = [f"📒 {k} 最近 {len(items)} 筆"]
            for r in items:
                d = _to_int(r[5])
                lines.append(f"{r[0]} {r[4] or '其他'} {'+' if d > 0 else ''}{d} → {r[6]}")
            blocks.append("\n".join(lines))
        return "\n\n".join(blocks)

    bal = balances(rows)
    lines = ["⭐ 目前點數"] + [(f"{k}：{bal[k]} 點" if k in bal else f"{k}：還沒有紀錄") for k in targets]
    return "\n".join(lines)
