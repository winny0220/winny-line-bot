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


def is_weather_request(command):
    return "天氣" in command or "氣象" in command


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


def parse_forecast(data):
    """整理成最近一個時段的資料；格式不符時回傳 None。"""
    try:
        location = data["records"]["location"][0]
        elements = {e["elementName"]: e["time"] for e in location["weatherElement"]}
        first = lambda name: elements[name][0]["parameter"]["parameterName"]
        return {
            "city": location["locationName"],
            "start": elements["Wx"][0]["startTime"],
            "end": elements["Wx"][0]["endTime"],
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
        info = parse_forecast(fetch_forecast(city, api_key))
    except Exception as e:  # 不記錄網址（網址內含金鑰）
        log.warning("氣象署呼叫失敗：%s", type(e).__name__)
        return None, None
    if not info:
        log.warning("氣象署資料格式無法解析")
        return None, None
    return format_weather(info), info
