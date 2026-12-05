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
    if not ical_url:
        return [], []
    resp = requests.get(ical_url, timeout=20)
    cal = icalendar.Calendar.from_ical(resp.content)
    today = NOW.date()
    tomorrow = today + timedelta(days=1)

    def fetch_day(target_date):
        events = recurring_ical_events.of(cal).at(target_date)
        items = []
        for ev in events:
            summary = str(ev.get("SUMMARY", "無標題"))
            dtstart = ev.get("DTSTART").dt
            if isinstance(dtstart, datetime):
                dt_local = dtstart.astimezone(TZ)
                time_str = dt_local.strftime("%H:%M")
                sort_key = dt_local.strftime("%H:%M")
            else:
                time_str = "全天"
                sort_key = "00:00"
            items.append((sort_key, time_str, summary))
        items.sort(key=lambda x: x[0])
        return [(t, s) for _, t, s in items]

    return fetch_day(today), fetch_day(tomorrow)

def load_font(path, size):
    return ImageFont.truetype(path, size)

def draw_dashboard(width, height, filename, weather, today_ev, tomorrow_ev):
    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)

    weekdays = ["星期一", "星期二", "星期三", "星期四", "星期五", "星期六", "星期日"]
    date_str = f"{NOW.strftime('%Y / %m / %d')}  {weekdays[NOW.weekday()]}"
    update_str = f"更新時間 {NOW.strftime('%H:%M')}"

    f_title = load_font(FONT_BOLD, 56)
    f_huge = load_font(FONT_BOLD, 110)
    f_sub = load_font(FONT_BOLD, 38)
    f_body = load_font(FONT_REG, 34)
    f_small = load_font(FONT_REG, 26)

    is_landscape = width > height
    margin = 60

    # 頂部日期與更新時間
    draw.text((margin, 45), date_str, font=f_title, fill=0)
    draw.text((width - margin - 210, 65), update_str, font=f_small, fill=80)
    draw.line([(margin, 130), (width - margin, 130)], fill=0, width=4)

    if is_landscape:
        # 左側天氣區塊，右側行事曆區塊
        split_x = 560
        draw.line([(split_x, 160), (split_x, height - margin)], fill=160, width=2)

        # 天氣
        draw.text((margin, 170), "嘉義市天氣", font=f_sub, fill=60)
        draw.text((margin, 230), f"{weather['temp']}°C", font=f_huge, fill=0)
        draw.text((margin, 375), weather["desc"], font=f_title, fill=0)
        draw.text((margin, 470), f"體感溫度：{weather['feels']}°C", font=f_body, fill=40)
        draw.text((margin, 530), f"今日溫差：{weather['min']}°C - {weather['max']}°C", font=f_body, fill=40)
        draw.text((margin, 590), f"降雨機率：{weather['rain']}%", font=f_body, fill=40)

        # 行事曆
        cal_x = split_x + 50
        y = 170
        draw.text((cal_x, y), "今日行程", font=f_sub, fill=0)
        y += 65
        if not today_ev:
            draw.text((cal_x, y), "今日無排定行程", font=f_body, fill=100)
            y += 60
        else:
            for t, s in today_ev[:7]:
                draw.text((cal_x, y), f"{t}  {s[:22]}", font=f_body, fill=0)
                y += 55

        y += 30
        draw.line([(cal_x, y), (width - margin, y)], fill=180, width=2)
        y += 30
        draw.text((cal_x, y), "明日行程", font=f_sub, fill=0)
        y += 65
        if not tomorrow_ev:
            draw.text((cal_x, y), "明日無排定行程", font=f_body, fill=100)
        else:
            for t, s in tomorrow_ev[:5]:
                draw.text((cal_x, y), f"{t}  {s[:22]}", font=f_body, fill=0)
                y += 55
    else:
        # 直式：上方天氣，下方行事曆
        draw.text((margin, 165), "嘉義市天氣", font=f_sub, fill=60)
        draw.text((margin, 220), f"{weather['temp']}°C", font=f_huge, fill=0)
        draw.text((380, 245), weather["desc"], font=f_title, fill=0)
        draw.text((380, 325), f"體感 {weather['feels']}°C ｜ {weather['min']}°-{weather['max']}°C ｜ 降雨 {weather['rain']}%", font=f_body, fill=40)

        draw.line([(margin, 410), (width - margin, 410)], fill=0, width=3)

        y = 450
        draw.text((margin, y), "今日行程", font=f_sub, fill=0)
        y += 65
        if not today_ev:
            draw.text((margin, y), "今日無排定行程", font=f_body, fill=100)
            y += 60
        else:
            for t, s in today_ev[:9]:
                draw.text((margin, y), f"{t}  {s[:26]}", font=f_body, fill=0)
                y += 58

        y += 40
        draw.line([(margin, y), (width - margin, y)], fill=180, width=2)
        y += 35
        draw.text((margin, y), "明日行程", font=f_sub, fill=0)
        y += 65
        if not tomorrow_ev:
            draw.text((margin, y), "明日無排定行程", font=f_body, fill=100)
        else:
            for t, s in tomorrow_ev[:7]:
                draw.text((margin, y), f"{t}  {s[:26]}", font=f_body, fill=0)
                y += 58

    img.save(filename)

if __name__ == "__main__":
    w = get_weather()
    t_ev, tm_ev = get_events()
    draw_dashboard(1680, 1264, "dashboard_landscape.png", w, t_ev, tm_ev)
    draw_dashboard(1264, 1680, "dashboard_portrait.png", w, t_ev, tm_ev)
