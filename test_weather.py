"""weather.py 的單元測試：用假資料，不需要網路與金鑰。執行：python test_weather.py"""
from datetime import date

import weather


def fake(starts):
    def times(val):
        return [{"startTime": s, "endTime": s, "parameter": {"parameterName": f"{val}{i}"}}
                for i, s in enumerate(starts)]
    return {"records": {"location": [{"locationName": "臺中市", "weatherElement": [
        {"elementName": n, "time": times(n)} for n in ("Wx", "PoP", "MinT", "MaxT", "CI")]}]}}


def test_keywords():
    for q in ("明天天氣如何", "明天會冷嗎", "今天冷不冷", "會下雨嗎", "要帶傘嗎", "現在幾度"):
        assert weather.is_weather_request(q), q
    for q in ("冷氣好吵", "我要冷靜一下", "晚餐吃什麼"):
        assert not weather.is_weather_request(q), q


def test_evening_ask_tomorrow_gets_daytime():
    # 12/10 晚上 8 點問「明天」：三段是 今晚、明天白天、明天晚上 → 要拿明天白天
    data = fake(["2026-12-10 18:00:00", "2026-12-11 06:00:00", "2026-12-11 18:00:00"])
    info = weather.parse_forecast(data, "tomorrow", today=date(2026, 12, 10))
    assert info["start"] == "2026-12-11 06:00:00"


def test_morning_ask_tomorrow():
    # 12/11 早上問「明天」：三段是 今天白天、今晚、明天白天 → 要拿 12/12 白天
    data = fake(["2026-12-11 06:00:00", "2026-12-11 18:00:00", "2026-12-12 06:00:00"])
    info = weather.parse_forecast(data, "tomorrow", today=date(2026, 12, 11))
    assert info["start"] == "2026-12-12 06:00:00"


def test_default_is_first_period():
    data = fake(["2026-12-10 18:00:00", "2026-12-11 06:00:00", "2026-12-11 18:00:00"])
    assert weather.parse_forecast(data, "now", today=date(2026, 12, 10))["start"] == "2026-12-10 18:00:00"
    assert weather.wanted_day("今天天氣") == "now" and weather.wanted_day("明天會冷嗎") == "tomorrow"


if __name__ == "__main__":
    tests = [v for k, v in list(globals().items()) if k.startswith("test_")]
    for t in tests:
        t()
        print("✅", t.__name__)
    print(f"全部通過：{len(tests)} 項")
