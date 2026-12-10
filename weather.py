"""
天氣功能：呼叫中央氣象署開放資料「一般天氣預報－今明36小時天氣預報」(F-C0032-001)。
數字一律由程式整理，不交給 Gemini 改寫，避免編造。
"""
import json
import logging
import os
import urllib.parse
import urllib.request

log = logging.getLogger("xiaowu")

API_URL = "https://opendata.cwa.gov.tw/api/v1/rest/datastore/F-C0032-001"

# 氣象署使用「臺」字；使用者常打「台」。城市別名 → 正式名稱
CITIES = {
    "臺北": "臺北市", "台北": "臺北市", "新北": "新北市", "桃園": "桃園市",
    "臺中": "臺中市", "台中": "臺中市", "臺南": "臺南市", "台南": "臺南市",
    "高雄": "高雄市", "基隆": "基隆市", "新竹": "新竹市", "嘉義": "嘉義市",
    "苗栗": "苗栗縣", "彰化": "彰化縣", "南投": "南投縣", "雲林": "雲林縣",
    "屏東": "屏東縣", "宜蘭": "宜蘭縣", "花蓮": "花蓮縣", "臺東": "臺東縣",
    "台東": "臺東縣", "澎湖": "澎湖縣", "金門": "金門縣", "連江": "連江縣", "馬祖": "連江縣",
}
# 「新竹縣」「嘉義縣」與市同名開頭，優先比對帶「縣」的寫法
COUNTY_FIRST = {"新竹縣": "新竹縣", "嘉義縣": "嘉義縣"}


# 不只「天氣」：問冷熱、下雨、帶傘、幾度也算（用片語，避免「冷氣」「冷靜」被誤判）
WEATHER_WORDS = ("天氣", "氣象", "會冷", "冷不冷", "會熱", "熱不熱", "下雨", "帶傘", "雨傘",
                 "氣溫", "溫度", "幾度")


def is_weather_request(command):
    return any(w in command for w in WEATHER_WORDS)


def wanted_day(command):
    """問的是哪一天：「明天」→ tomorrow，其餘（今天、今晚、沒說）→ now。"""
    return "tomorrow" if ("明天" in command or "明日" in command) else "now"


def pick_period(starts, want, today):
    """從 36 小時預報的各時段起始時間（字串）挑一段。
    明天：優先挑「明天 06:00 開始」的白天時段，沒有就挑第一段明天開始的；都沒有就用第一段。"""
    if want == "tomorrow":
        tomorrow = (today + __import__("datetime").timedelta(days=1)).isoformat()
        for i, st in enumerate(starts):
            if st.startswith(tomorrow) and st[11:13] == "06":
                return i
        for i, st in enumerate(starts):
            if st.startswith(tomorrow):
                return i
    return 0


def find_city(command, default_city):
    """從指令找城市名；找不到就用預設城市。"""
    for alias, official in COUNTY_FIRST.items():
        if alias in command:
            return official
    for alias, official in CITIES.items():
        if alias in command:
            return official
    for official in set(CITIES.values()):
        if official in command:
            return official
    return default_city


def fetch_forecast(city, api_key, timeout=10):
    query = urllib.parse.urlencode(
        {"Authorization": api_key, "locationName": city, "format": "JSON"}
    )
    with urllib.request.urlopen(f"{API_URL}?{query}", timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def parse_forecast(data, want="now", today=None):
    """整理成指定時段的資料（預設最近一段；want="tomorrow" 挑明天白天）；格式不符時回傳 None。"""
    try:
        location = data["records"]["location"][0]
        elements = {e["elementName"]: e["time"] for e in location["weatherElement"]}
        if today is None:
            from datetime import datetime, timedelta, timezone
            today = datetime.now(timezone(timedelta(hours=8))).date()
        i = pick_period([t["startTime"] for t in elements["Wx"]], want, today)
        first = lambda name: elements[name][i]["parameter"]["parameterName"]
        return {
            "city": location["locationName"],
            "start": elements["Wx"][i]["startTime"],
            "end": elements["Wx"][i]["endTime"],
            "wx": first("Wx"),
            "pop": first("PoP"),
            "min": first("MinT"),
            "max": first("MaxT"),
            "ci": first("CI"),
        }
    except (KeyError, IndexError, TypeError):
        return None


def format_weather(info):
    """時間字串 2026-12-07 18:00:00 → 12/07 18:00。"""
    short = lambda s: f"{s[5:7]}/{s[8:10]} {s[11:16]}"
    return (
        f"🌤 {info['city']}　{short(info['start'])}～{short(info['end'])}\n"
        f"天氣：{info['wx']}\n"
        f"氣溫：{info['min']}～{info['max']}°C（{info['ci']}）\n"
        f"降雨機率：{info['pop']}%"
    )


def get_weather_text(command, default_city="臺北市"):
    """回傳 (天氣文字, 資料 dict)；失敗回傳 (None, None)。"""
    api_key = os.getenv("CWA_API_KEY")
    if not api_key:
        return None, None
    city = find_city(command, default_city)
    try:
        info = parse_forecast(fetch_forecast(city, api_key), wanted_day(command))
    except Exception as e:  # 不記錄網址（網址內含金鑰）
        log.warning("氣象署呼叫失敗：%s", type(e).__name__)
        return None, None
    if not info:
        log.warning("氣象署資料格式無法解析")
        return None, None
    return format_weather(info), info
