import os
import requests
import pytz
from datetime import datetime, date, timedelta
from PIL import Image, ImageDraw, ImageFont
import icalendar
import recurring_ical_events

TZ = pytz.timezone("Asia/Taipei")
NOW = datetime.now(TZ)

FONT_REG = "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc"
FONT_BOLD = "/usr/share/fonts/opentype/noto/NotoSansCJK-Bold.ttc"

WMO_CODES = {
    0: "晴朗", 1: "大致晴朗", 2: "多雲時晴", 3: "陰天",
    45: "起霧", 48: "濃霧", 51: "毛毛雨", 53: "小雨", 55: "細雨",
    61: "小雨", 63: "中雨", 65: "大雨", 80: "短暫陣雨", 81: "陣雨",
    82: "強陣雨", 95: "雷陣雨", 96: "雷陣雨伴冰雹", 99: "強雷陣雨"
}

def get_weather():
    # 主要來源：Open-Meteo
    try:
        params = {
            "latitude": 23.4801,
            "longitude": 120.4491,
            "current": "temperature_2m,apparent_temperature,weather_code",
            "daily": "temperature_2m_max,temperature_2m_min,precipitation_probability_max",
            "timezone": "Asia/Taipei",
            "forecast_days": 2,
        }
        r = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=15).json()
        if "current" in r and "daily" in r:
            curr = r["current"]
            daily = r["daily"]
            return {
                "temp": round(curr["temperature_2m"]),
                "feels": round(curr["apparent_temperature"]),
                "desc": WMO_CODES.get(curr["weather_code"], "多雲"),
                "max": round(daily["temperature_2m_max"][0]),
                "min": round(daily["temperature_2m_min"][0]),
                "rain": daily["precipitation_probability_max"][0],
            }
        print("Open-Meteo 回傳異常:", r)
    except Exception as e:
        print("Open-Meteo 連線失敗:", e)

    # 備用來源：wttr.in
    try:
        r = requests.get("https://wttr.in/Chiayi?format=j1&lang=zh-tw", timeout=15).json()
        curr = r["current_condition"][0]
        today = r["weather"][0]
        desc = curr.get("lang_zh-tw", [{}])[0].get("value") or curr["weatherDesc"][0]["value"]
        rain = max(int(h.get("chanceofrain", 0)) for h in today["hourly"])
        return {
            "temp": int(curr["temp_C"]),
            "feels": int(curr["FeelsLikeC"]),
            "desc": desc,
            "max": int(today["maxtempC"]),
            "min": int(today["mintempC"]),
            "rain": rain,
        }
    except Exception as e:
        print("備用天氣來源失敗:", e)

    return {"temp": "--", "feels": "--", "desc": "暫無資料", "max": "--", "min": "--", "rain": "--"}

def get_events():
    ical_url = os.environ.get("ICAL_URL", "").strip()
