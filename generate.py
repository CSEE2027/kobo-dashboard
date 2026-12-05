import os
import calendar
import requests
import pytz
from datetime import datetime, timedelta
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
                weather["aqi_level"] = "敏感注意"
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


def draw_dashed_line(draw, x0, y0, x1, y1, dash=10, gap=8, fill=100, width=2):
    x = x0
    while x < x1:
        end_x = min(x + dash, x1)
        draw.line([(x, y0), (end_x, y1)], fill=fill, width=width)
        x += dash + gap


def draw_polygon_outline(draw, points, fill=255, outline=0, width=3):
    draw.polygon(points, fill=fill)
    closed = points + [points[0]]
    draw.line(closed, fill=outline, width=width)


def truncate_text(draw, text, font, max_width):
    if draw.textlength(text, font=font) <= max_width:
        return text
    ellipsis = "…"
    for i in range(len(text), 0, -1):
        candidate = text[:i] + ellipsis
        if draw.textlength(candidate, font=font) <= max_width:
            return candidate
    return ellipsis


def paste_cat_icon(img, x, y, box_size):
    icon_path = "cat.png"
    if not os.path.exists(icon_path):
        return
    try:
        raw_icon = Image.open(icon_path)
        if raw_icon.mode in ("RGBA", "LA") or (raw_icon.mode == "P" and "transparency" in raw_icon.info):
            rgba = raw_icon.convert("RGBA")
            bg = Image.new("RGBA", rgba.size, (255, 255, 255, 255))
            bg.paste(rgba, mask=rgba.split()[3])
            gray = bg.convert("L")
        else:
            gray = raw_icon.convert("L")

        # 自動裁切周圍純白邊界
        mask = gray.point(lambda p: 255 if p < 235 else 0)
        bbox = mask.getbbox()
        if bbox:
            gray = gray.crop(bbox)

        gray.thumbnail((box_size, box_size), Image.Resampling.LANCZOS)
        paste_x = int(x + (box_size - gray.width) / 2)
        paste_y = int(y + (box_size - gray.height) / 2)
        img.paste(gray, (paste_x, paste_y))
    except Exception as e:
        print("貓咪圖示載入失敗:", e)


def draw_folder_tabs(draw, width):
    f_tab = load_font(FONT_BOLD, 24)
    f_focus = load_font(FONT_BOLD, 28)

    # 第 3 層（最底層）：CHIAYI 與 WEATHER
    draw_polygon_outline(draw, [(64, 150), (64, 58), (470, 58), (496, 26), (694, 26), (720, 58), (1200, 58), (1200, 150)], fill=255, outline=0, width=3)
    draw_centered_text(draw, 595, 44, "CHIAYI", f_tab, 0)

    draw_polygon_outline(draw, [(724, 92), (750, 44), (968, 44), (994, 92)], fill=255, outline=0, width=3)
    draw_centered_text(draw, 859, 68, "WEATHER", f_tab, 0)

    # 第 2 層（中間層）：生活 · CS · Hhome
    draw_polygon_outline(draw, [(50, 150), (50, 96), (780, 96), (806, 62), (1140, 62), (1166, 96), (1214, 96), (1214, 150)], fill=255, outline=0, width=3)
    draw_centered_text(draw, 973, 81, "生活 · CS · Hhome", f_tab, 0)

    # 第 1 層（最前層）：黑底白字日期焦點標籤
    date_tag = f"_ {NOW.strftime('%m.%d')} _"
    draw_polygon_outline(draw, [(100, 138), (126, 94), (374, 94), (400, 138)], fill=0, outline=0, width=3)
    draw_centered_text(draw, 250, 117, date_tag, f_focus, 255)


def draw_calendar_grid(draw, x, y, w, h, event_days):
    calendar.setfirstweekday(calendar.SUNDAY)
    cal_matrix = calendar.monthcalendar(NOW.year, NOW.month)

    f_month = load_font(FONT_BOLD, 30)
    f_sub = load_font(FONT_BOLD, 20)
    f_wd = load_font(FONT_BOLD, 18)
    f_num = load_font(FONT_BOLD, 26)

    draw.text((x, y - 4), f"{NOW.year} . {NOW.month:02d}", font=f_month, fill=0)
    sub_w = draw.textlength("CALENDAR", font=f_sub)
    draw.text((x + w - sub_w, y + 6), "CALENDAR", font=f_sub, fill=90)

    grid_y = y + 40
    grid_h = h - 40
    cols = 7
    rows = len(cal_matrix)
    cell_w = w / cols
    header_h = 28
    cell_h = (grid_h - header_h) / rows

    wd_labels = ["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"]
    for c, wd in enumerate(wd_labels):
        cx = x + c * cell_w + cell_w / 2
        draw_centered_text(draw, cx, grid_y + header_h / 2, wd, f_wd, 60)

    start_y = grid_y + header_h
    for r_idx, week in enumerate(cal_matrix):
        for c_idx, day in enumerate(week):
            x0 = x + c_idx * cell_w
            y0 = start_y + r_idx * cell_h
            x1 = x + (c_idx + 1) * cell_w
            y1 = start_y + (r_idx + 1) * cell_h

            draw.rectangle([x0, y0, x1, y1], fill=248 if day else 255, outline=180, width=1)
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
                dot_y = y1 - 8
                dot_r = 4
                draw.ellipse([cx - dot_r, dot_y - dot_r, cx + dot_r, dot_y + dot_r], fill=0)

    # 月曆外框
    draw.rectangle([x, start_y, x + w, start_y + rows * cell_h], outline=0, width=2)


def draw_timetable_column(draw, x, y, w, en_title, zh_title, events, max_items):
    f_en = load_font(FONT_BOLD, 44)
    f_zh = load_font(FONT_BOLD, 24)
    f_time = load_font(FONT_BOLD, 26)
    f_tag = load_font(FONT_BOLD, 20)
    f_body = load_font(FONT_REG, 28)

    # 頂部粗黑條
    draw.line([(x, y), (x + w, y)], fill=0, width=6)

    # 英文主標 + 斜線 + 中文副標
    draw.text((x, y + 10), en_title, font=f_en, fill=0)
    en_bbox = draw.textbbox((x, y + 10), en_title, font=f_en)
    slash_x = en_bbox[2] + 14
    draw.line([(slash_x, y + 58), (slash_x + 30, y + 16)], fill=120, width=2)
    draw.text((slash_x + 36, y + 32), zh_title, font=f_zh, fill=60)

    list_y = y + 72
    draw.line([(x, list_y), (x + w, list_y)], fill=160, width=2)
    list_y += 16

    if not events:
        draw.text((x, list_y + 4), "無排定行程", font=f_body, fill=120)
        return

    for t, lbl, summary in events[:max_items]:
        draw.text((x, list_y + 2), t, font=f_time, fill=0)

        tag_x = x + 90
        tag_bbox = draw.textbbox((0, 0), lbl, font=f_tag)
        tag_w = (tag_bbox[2] - tag_bbox[0]) + 16
        tag_h = 34
        draw.rectangle([tag_x, list_y + 2, tag_x + tag_w, list_y + 2 + tag_h], outline=0, width=2)
        draw_centered_text(draw, tag_x + tag_w / 2, list_y + 2 + tag_h / 2, lbl, f_tag, 0)

        text_x = tag_x + tag_w + 12
        avail_w = (x + w) - text_x
        short_s = truncate_text(draw, summary, f_body, avail_w)
        draw.text((text_x, list_y), short_s, font=f_body, fill=0)

        list_y += 50


def draw_drawer_footer(draw, width, height, weather):
    # 梯形抽屜外框
    drawer_top = 964
    drawer_bot = 1196
    pts = [(22, drawer_top), (width - 22, drawer_top), (64, drawer_bot), (width - 64, drawer_bot)]
    poly = [pts[0], pts[1], pts[3], pts[2]]
    draw_polygon_outline(draw, poly, fill=255, outline=0, width=3)

    # 抽屜三線幾何手把
    cx = width // 2
    for idx, hy in enumerate([982, 995, 1008]):
        hw = 74 - idx * 6
        draw.rounded_rectangle([cx - hw, hy, cx + hw, hy + 8], radius=4, outline=0, width=2)

    # 抽屜內：未來三天預報三欄表
    box_x0, box_y0 = 92, 1032
    box_x1, box_y1 = width - 92, 1168
    draw.rectangle([box_x0, box_y0, box_x1, box_y1], outline=0, width=2)

    f_day = load_font(FONT_BOLD, 30)
    f_info = load_font(FONT_REG, 26)
    col_w = (box_x1 - box_x0) / 3

    for i, item in enumerate(weather["forecast"][:3]):
        cx0 = box_x0 + i * col_w
        if i > 0:
            draw.line([(cx0, box_y0), (cx0, box_y1)], fill=0, width=2)
        center_x = cx0 + col_w / 2
        draw_centered_text(draw, center_x, box_y0 + 42, f"{item['day']}  {item['desc']}", f_day, 0)
        draw_centered_text(draw, center_x, box_y0 + 96, f"{item['min']}°-{item['max']}°   雨 {item['rain']}%", f_info, 40)

    # 底部極簡資訊列
    f_foot = load_font(FONT_REG, 22)
    draw.text((64, 1212), "CHIAYI CITY  |  KOBO ARCHIVE DASHBOARD", font=f_foot, fill=80)
    right_txt = f"UPD {NOW.strftime('%H:%M')}   AUTO 15M"
    rw = draw.textlength(right_txt, font=f_foot)
    draw.text((width - 64 - rw, 1212), right_txt, font=f_foot, fill=60)


def draw_square_dashboard(filename, weather, today_ev, tomorrow_ev, month_days, rotate=0):
    width, height = 1264, 1264
    img = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(img)

    # 1. 頂部檔案櫃層疊標籤
    draw_folder_tabs(draw, width)

    # 2. 中間主檔案頁外框
    draw.rectangle([38, 138, width - 38, 964], fill=255, outline=0, width=3)

    # 2-A. 左上：黑底白字日期塊 + 氣溫 + AQI + 貓咪圖示
    lx = 66
    # 日期黑底橫幅
    draw.rectangle([lx, 162, 650, 244], fill=0)
    f_banner = load_font(FONT_BOLD, 54)
    f_wd = load_font(FONT_BOLD, 34)
    draw.text((lx + 22, 168), NOW.strftime("%Y.%m.%d"), font=f_banner, fill=255)

    # 白底黑字圓形星期
    r = 28
    wcx, wcy = 604, 203
    draw.ellipse([wcx - r, wcy - r, wcx + r, wcy + r], fill=255)
    draw_centered_text(draw, wcx, wcy, WEEKDAYS_ZH[NOW.weekday()], f_wd, 0)

    # 即時氣溫與天氣描述
    f_temp = load_font(FONT_BOLD, 108)
    f_desc = load_font(FONT_BOLD, 34)
    f_aqi = load_font(FONT_BOLD, 24)
    f_detail = load_font(FONT_REG, 26)

    draw.text((lx, 256), f"{weather['temp']}°", font=f_temp, fill=0)

    mx = 258
    draw.text((mx, 274), weather["desc"], font=f_desc, fill=0)

    aqi_txt = f"AQI {weather['aqi']} {weather['aqi_level']}".strip()
    abbox = draw.textbbox((0, 0), aqi_txt, font=f_aqi)
    aw, ah = abbox[2] - abbox[0], abbox[3] - abbox[1]
    draw.rectangle([mx, 326, mx + aw + 20, 326 + ah + 16], fill=0)
    draw.text((mx + 10, 332), aqi_txt, font=f_aqi, fill=255)

    # 貼上咖啡杯貓咪圖示（在多雲時晴與 AQI 右側留白處）
    paste_cat_icon(img, 488, 256, 152)

    # 詳細天氣與日出日落
    draw.line([(lx, 422), (650, 422)], fill=160, width=2)
    draw.text((lx, 434), f"體感 {weather['feels']}°   溫差 {weather['min']}°-{weather['max']}°   降雨 {weather['rain']}%", font=f_detail, fill=20)
    draw.text((lx, 474), f"日出 {weather['sunrise']}   日落 {weather['sunset']}", font=f_detail, fill=70)

    # 2-B. 右上：當月細格月曆
    draw_calendar_grid(draw, 686, 162, 512, 348, month_days)

    # 中段虛線分隔
    draw_dashed_line(draw, 66, 532, width - 66, 532, dash=10, gap=8, fill=100, width=2)

    # 2-C. 下半部：今日與明日行程表（兩欄 Timetable 風格）
    col_w = 544
    draw_timetable_column(draw, 66, 554, col_w, "Today", "今日行程", today_ev, max_items=6)
    draw_timetable_column(draw, 654, 554, col_w, "Tomorrow", "明日行程", tomorrow_ev, max_items=6)

    # 3. 底部抽屜與未來三天預報
    draw_drawer_footer(draw, width, height, weather)

    if rotate != 0:
        img = img.rotate(rotate, expand=True)

    img.save(filename)


if __name__ == "__main__":
    w = get_weather_and_aqi()
    t_ev, tm_ev, m_days = get_multi_events()
    # 直式與橫式皆採用 1264x1264 正方形比例，橫式預先旋轉 90 度
    draw_square_dashboard("dashboard_portrait.png", w, t_ev, tm_ev, m_days, rotate=0)
    draw_square_dashboard("dashboard_landscape.png", w, t_ev, tm_ev, m_days, rotate=90)
