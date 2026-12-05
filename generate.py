import os
import calendar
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
    82: "強陣雨", 95: "雷陣雨", 96: "雷陣雨", 99: "強雷陣雨"
}

WEEKDAYS_ZH = ["一", "二", "三", "四", "五", "六", "日"]


def get_weather_and_aqi():
    weather = {
        "temp": "--", "feels": "--", "desc": "暫無資料",
        "max": "--", "min": "--", "rain": "--",
        "sunrise": "--:--", "sunset": "--:--",
        "forecast": [],
        "aqi": "--", "aqi_level": ""
    }

    try:
        params = {
            "latitude": 23.4801,
            "longitude": 120.4491,
            "current": "temperature_2m,apparent_temperature,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
            "timezone": "Asia/Taipei",
            "forecast_days": 4,
        }
        r = requests.get("https://api.open-meteo.com/v1/forecast", params=params, timeout=15).json()
        if "current" in r and "daily" in r:
            curr = r["current"]
            daily = r["daily"]
            weather["temp"] = round(curr["temperature_2m"])
            weather["feels"] = round(curr["apparent_temperature"])
            weather["desc"] = WMO_CODES.get(curr["weather_code"], "多雲")
            weather["max"] = round(daily["temperature_2m_max"][0])
            weather["min"] = round(daily["temperature_2m_min"][0])
            weather["rain"] = daily["precipitation_probability_max"][0]
            weather["sunrise"] = daily["sunrise"][0].split("T")[-1][:5]
            weather["sunset"] = daily["sunset"][0].split("T")[-1][:5]

            forecast = []
            for i in range(1, 4):
                d_obj = datetime.strptime(daily["time"][i], "%Y-%m-%d").date()
                wd = WEEKDAYS_ZH[d_obj.weekday()]
                forecast.append({
                    "day": f"週{wd}",
                    "desc": WMO_CODES.get(daily["weather_code"][i], "多雲"),
                    "min": round(daily["temperature_2m_min"][i]),
                    "max": round(daily["temperature_2m_max"][i]),
                    "rain": daily["precipitation_probability_max"][i],
                })
            weather["forecast"] = forecast
    except Exception as e:
        print("Open-Meteo 天氣抓取失敗:", e)

    try:
        aqi_params = {
            "latitude": 23.4801,
            "longitude": 120.4491,
            "current": "us_aqi",
            "timezone": "Asia/Taipei",
        }
        aq = requests.get("https://air-quality-api.open-meteo.com/v1/air-quality", params=aqi_params, timeout=15).json()
        if "current" in aq and aq["current"].get("us_aqi") is not None:
            val = round(aq["current"]["us_aqi"])
            weather["aqi"] = val
            if val <= 50:
                weather["aqi_level"] = "良好"
            elif val <= 100:
                weather["aqi_level"] = "普通"
            elif val <= 150:
                weather["aqi_level"] = "對敏感不健康"
            else:
                weather["aqi_level"] = "不健康"
    except Exception as e:
        print("AQI 抓取失敗:", e)

    return weather


def get_multi_events():
    raw = os.environ.get("ICAL_URL", "").strip()
    if not raw:
        return [], [], set()

    today = NOW.date()
    tomorrow = today + timedelta(days=1)
    first_day = today.replace(day=1)
    last_day = today.replace(day=calendar.monthrange(today.year, today.month)[1])

    today_items = []
    tomorrow_items = []
    month_event_days = set()

    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        if "|" in line:
            label, url = line.split("|", 1)
            label = label.strip()
            url = url.strip()
        else:
            label = "行程"
            url = line

        if not url.startswith("http"):
            continue

        try:
            resp = requests.get(url, timeout=20)
            cal = icalendar.Calendar.from_ical(resp.content)
            r_cal = recurring_ical_events.of(cal)

            month_evs = r_cal.between(first_day, last_day + timedelta(days=1))
            for ev in month_evs:
                dtstart = ev.get("DTSTART").dt
                if isinstance(dtstart, datetime):
                    d_local = dtstart.astimezone(TZ).date() if dtstart.tzinfo else dtstart.date()
                else:
                    d_local = dtstart
                if d_local.year == today.year and d_local.month == today.month:
                    month_event_days.add(d_local.day)

            for target_date, bucket in [(today, today_items), (tomorrow, tomorrow_items)]:
                evs = r_cal.at(target_date)
                for ev in evs:
                    summary = str(ev.get("SUMMARY", "無標題"))
                    dtstart = ev.get("DTSTART").dt
                    if isinstance(dtstart, datetime):
                        dt_local = dtstart.astimezone(TZ) if dtstart.tzinfo else TZ.localize(dtstart)
                        time_str = dt_local.strftime("%H:%M")
                        sort_key = dt_local.strftime("%H:%M")
                    else:
                        time_str = "全天"
                        sort_key = "00:00"
                    bucket.append((sort_key, time_str, label, summary))
        except Exception as e:
            print(f"日曆 {label} 讀取失敗:", e)

    today_items.sort(key=lambda x: x[0])
    tomorrow_items.sort(key=lambda x: x[0])
    return (
        [(t, lbl, s) for _, t, lbl, s in today_items],
        [(t, lbl, s) for _, t, lbl, s in tomorrow_items],
        month_event_days,
    )


def load_font(path, size):
    return ImageFont.truetype(path, size)


def draw_centered_text(draw, cx, cy, text, font, fill):
    bbox = draw.textbbox((0, 0), text, font=font)
    w = bbox[2] - bbox[0]
    h = bbox[3] - bbox[1]
    draw.text((cx - w / 2, cy - h / 2 - bbox[1]), text, font=font, fill=fill)


def draw_date_block(draw, x, y, w, h):
    draw.rectangle([x, y, x + w, y + h], outline=0, width=3)

    f_date = load_font(FONT_BOLD, 92)
    f_year = load_font(FONT_BOLD, 34)
    f_wd = load_font(FONT_BOLD, 40)
    f_upd = load_font(FONT_REG, 26)

    date_main = NOW.strftime("%m.%d")
    draw.text((x + 22, y + 8), date_main, font=f_date, fill=0)

    r = 32
    cx = x + w - 58
    cy = y + 54
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=0)
    draw_centered_text(draw, cx, cy, WEEKDAYS_ZH[NOW.weekday()], f_wd, 255)

    bar_y = y + h - 46
    draw.line([(x, bar_y), (x + w, bar_y)], fill=0, width=2)
    draw.text((x + 22, bar_y + 4), NOW.strftime("%Y"), font=f_year, fill=0)
    upd_str = f"UPD {NOW.strftime('%H:%M')}"
    bbox = draw.textbbox((0, 0), upd_str, font=f_upd)
    draw.text((x + w - (bbox[2] - bbox[0]) - 20, bar_y + 8), upd_str, font=f_upd, fill=80)


def draw_weather_block(draw, x, y, w, weather):
    f_loc = load_font(FONT_BOLD, 28)
    f_temp = load_font(FONT_BOLD, 104)
    f_desc = load_font(FONT_BOLD, 38)
    f_aqi = load_font(FONT_BOLD, 26)
    f_detail = load_font(FONT_REG, 28)

    draw.text((x, y), "CHIAYI WEATHER  嘉義市", font=f_loc, fill=80)
    draw.text((x, y + 28), f"{weather['temp']}°", font=f_temp, fill=0)

    rx = x + 215
    draw.text((rx, y + 40), weather["desc"], font=f_desc, fill=0)

    aqi_text = f"AQI {weather['aqi']} {weather['aqi_level']}".strip()
    bbox = draw.textbbox((0, 0), aqi_text, font=f_aqi)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    draw.rectangle([rx, y + 92, rx + tw + 20, y + 92 + th + 14], fill=0)
    draw.text((rx + 10, y + 97), aqi_text, font=f_aqi, fill=255)

    info_y = y + 158
    draw.line([(x, info_y), (x + w, info_y)], fill=180, width=2)
    draw.text((x, info_y + 10), f"體感 {weather['feels']}°  {weather['min']}°-{weather['max']}°  降雨 {weather['rain']}%", font=f_detail, fill=20)
    draw.text((x, info_y + 48), f"日出 {weather['sunrise']}   日落 {weather['sunset']}", font=f_detail, fill=60)


def draw_forecast_vertical(draw, x, y, w, forecast):
    f_head = load_font(FONT_BOLD, 26)
    f_row = load_font(FONT_REG, 30)
    f_bold = load_font(FONT_BOLD, 30)

    draw.line([(x, y), (x + w, y)], fill=0, width=3)
    draw.text((x, y + 8), "3-DAY FORECAST", font=f_head, fill=0)
    cy = y + 46
    for item in forecast[:3]:
        draw.text((x, cy), item["day"], font=f_bold, fill=0)
        draw.text((x + 82, cy), item["desc"][:4], font=f_row, fill=30)
        draw.text((x + 245, cy), f"{item['min']}°-{item['max']}°", font=f_row, fill=0)
        draw.text((x + 405, cy), f"雨 {item['rain']}%", font=f_row, fill=60)
        cy += 46


def draw_forecast_horizontal(draw, x, y, w, forecast):
    f_day = load_font(FONT_BOLD, 32)
    f_info = load_font(FONT_REG, 28)

    draw.line([(x, y), (x + w, y)], fill=0, width=3)
    col_w = w // 3
    for idx, item in enumerate(forecast[:3]):
        cx = x + idx * col_w
        if idx > 0:
            draw.line([(cx - 15, y + 14), (cx - 15, y + 92)], fill=180, width=2)
        draw.text((cx, y + 12), f"{item['day']}  {item['desc']}", font=f_day, fill=0)
        draw.text((cx, y + 54), f"{item['min']}°-{item['max']}°  雨 {item['rain']}%", font=f_info, fill=50)
    draw.line([(x, y + 104), (x + w, y + 104)], fill=180, width=2)


def draw_calendar_grid(draw, x, y, w, h, event_days):
    calendar.setfirstweekday(calendar.SUNDAY)
    cal_matrix = calendar.monthcalendar(NOW.year, NOW.month)

    f_month = load_font(FONT_BOLD, 36)
    f_wd = load_font(FONT_BOLD, 22)
    f_num = load_font(FONT_BOLD, 30)

    draw.text((x, y), f"{NOW.year} . {NOW.month:02d}", font=f_month, fill=0)
    grid_y = y + 48
    grid_h = h - 48

    cols = 7
    rows = len(cal_matrix)
    cell_w = w / cols
    header_h = 34
    cell_h = (grid_h - header_h) / rows

    wd_labels = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"]
    for c, wd in enumerate(wd_labels):
        cx = x + c * cell_w + cell_w / 2
        draw_centered_text(draw, cx, grid_y + header_h / 2, wd, f_wd, 60)

    start_y = grid_y + header_h
    for r_idx, week in enumerate(cal_matrix):
        for c_idx, day in enumerate(week):
            x0 = x + c_idx * cell_w + 2
            y0 = start_y + r_idx * cell_h + 2
            x1 = x + (c_idx + 1) * cell_w - 2
            y1 = start_y + (r_idx + 1) * cell_h - 2
            draw.rectangle([x0, y0, x1, y1], fill=242)

            if day == 0:
                continue

            cx = (x0 + x1) / 2
            cy = y0 + (y1 - y0) * 0.42

            if day == NOW.day:
                rad = min(cell_w, cell_h) * 0.32
                draw.ellipse([cx - rad, cy - rad, cx + rad, cy + rad], fill=0)
                draw_centered_text(draw, cx, cy, str(day), f_num, 255)
            else:
                draw_centered_text(draw, cx, cy, str(day), f_num, 0)

            if day in event_days:
                dot_y = y1 - 10
                dot_r = 5
                draw.ellipse([cx - dot_r, dot_y - dot_r, cx + dot_r, dot_y + dot_r], fill=0)


def draw_timetable_section(draw, x, y, w, en_title, zh_title, events, max_items, title_chars):
    f_en = load_font(FONT_BOLD, 52)
    f_zh = load_font(FONT_BOLD, 30)
    f_time = load_font(FONT_BOLD, 32)
    f_tag = load_font(FONT_BOLD, 24)
    f_body = load_font(FONT_REG, 34)

    draw.line([(x, y), (x + w, y)], fill=0, width=7)

    draw.text((x, y + 12), en_title, font=f_en, fill=0)
    en_bbox = draw.textbbox((x, y + 12), en_title, font=f_en)
    slash_x = en_bbox[2] + 18
    draw.line([(slash_x, y + 70), (slash_x + 36, y + 18)], fill=120, width=2)
    draw.text((slash_x + 42, y + 38), zh_title, font=f_zh, fill=60)

    list_y = y + 88
    draw.line([(x, list_y), (x + w, list_y)], fill=180, width=2)
    list_y += 18

    if not events:
        draw.text((x, list_y + 6), "無排定行程", font=f_body, fill=120)
        return

    for t, lbl, summary in events[:max_items]:
        draw.text((x, list_y + 2), t, font=f_time, fill=0)

        tag_x = x + 110
        tag_bbox = draw.textbbox((0, 0), lbl, font=f_tag)
        tag_w = (tag_bbox[2] - tag_bbox[0]) + 18
        tag_h = 38
        draw.rectangle([tag_x, list_y + 3, tag_x + tag_w, list_y + 3 + tag_h], outline=0, width=2)
        draw_centered_text(draw, tag_x + tag_w / 2, list_y + 3 + tag_h / 2, lbl, f_tag, 0)

        text_x = tag_x + tag_w + 14
        short_s = summary if len(summary) <= title_chars else summary[:title_chars - 1] + "…"
        draw.text((text_x, list_y), short_s, font=f_body, fill=0)

        list_y += 58


def draw_dashboard(width, height, filename, weather, today_ev, tomorrow_ev, month_days, rotate=0):
    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)

    margin = 40
    is_landscape = width > height

    if is_landscape:
        left_w = 530
        right_x = margin + left_w + 45
        right_w = width - right_x - margin

        draw_date_block(draw, margin, 35, left_w, 160)
        draw_weather_block(draw, margin, 215, left_w, weather)
        draw_forecast_vertical(draw, margin, 470, left_w, weather["forecast"])
        draw_calendar_grid(draw, margin, 675, left_w, height - 675 - margin, month_days)

        draw_timetable_section(draw, right_x, 35, right_w, "Today", "今日行程", today_ev, max_items=8, title_chars=13)
        draw_timetable_section(draw, right_x, 650, right_w, "Tomorrow", "明日行程", tomorrow_ev, max_items=8, title_chars=13)
    else:
        top_left_w = 580
        cal_x = margin + top_left_w + 40
        cal_w = width - cal_x - margin

        draw_date_block(draw, margin, 35, top_left_w, 155)
        draw_weather_block(draw, margin, 210, top_left_w, weather)
        draw_calendar_grid(draw, cal_x, 35, cal_w, 415, month_days)

        draw_forecast_horizontal(draw, margin, 470, width - margin * 2, weather["forecast"])

        col_w = (width - margin * 2 - 40) // 2
        right_col_x = margin + col_w + 40
        draw_timetable_section(draw, margin, 600, col_w, "Today", "今日行程", today_ev, max_items=10, title_chars=9)
        draw_timetable_section(draw, right_col_x, 600, col_w, "Tomorrow", "明日行程", tomorrow_ev, max_items=10, title_chars=9)

    if rotate != 0:
        img = img.rotate(rotate, expand=True)

    img.save(filename)


if __name__ == "__main__":
    w = get_weather_and_aqi()
    t_ev, tm_ev, m_days = get_multi_events()
    draw_dashboard(1360, 1264, "dashboard_landscape.png", w, t_ev, tm_ev, m_days, rotate=90)
    draw_dashboard(1264, 1360, "dashboard_portrait.png", w, t_ev, tm_ev, m_days, rotate=0)
