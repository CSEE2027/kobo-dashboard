"""
KOBO ARCHIVE DASHBOARD 產圖程式

流程：抓天氣 / AQI / iCal 行程 → 套 HTML 模板 → Playwright 截圖 → 轉灰階 → 旋轉給 Kobo
輸出：
  dashboard_landscape.png  主畫面（已旋轉，給 Kobo 用）
  weather_landscape.png    天氣頁（已旋轉，給 Kobo 用）
  schedule_landscape.png   行程頁（已旋轉，給 Kobo 用）
  zones.txt                三頁按鈕的點擊範圍（給 Kobo 端腳本用）
  dashboard_portrait.png   主畫面（未旋轉 1680x1264，方便在電腦上預覽）
  index.html               Kobo 開的頁面（含按鈕點擊區）
"""
import os
import html
import json
import calendar
from datetime import datetime, timedelta, date

import pytz
import requests
from PIL import Image

TZ = pytz.timezone("Asia/Taipei")
NOW = datetime.now(TZ)
TODAY = NOW.date()

W, H = 1680, 1264          # 設計尺寸（橫向）
ROTATE = int(os.environ.get("ROTATE", "90"))  # 給 Kobo 的旋轉角度（PIL 逆時針）
AUTO_BACK_SEC = 60         # 行程頁幾秒沒操作自動返回
LAT, LON = 23.4801, 120.4491

WMO_CODES = {
    0: "晴朗", 1: "大致晴朗", 2: "多雲時晴", 3: "陰天",
    45: "起霧", 48: "濃霧", 51: "毛毛雨", 53: "小雨", 55: "細雨",
    61: "小雨", 63: "中雨", 65: "大雨", 80: "短暫陣雨", 81: "陣雨",
    82: "強陣雨", 95: "雷陣雨", 96: "雷陣雨", 99: "強雷陣雨"
}
# 標籤更名：ICAL_URL 裡的標籤寫反時在這裡對調，不必重設 Secret
#   左邊是 ICAL_URL 裡寫的名稱，右邊是要顯示的名稱
LABEL_RENAME = {"CS": "生活", "生活": "CS"}

WD_ZH = ["一", "二", "三", "四", "五", "六", "日"]
WD_EN = ["MON", "TUE", "WED", "THU", "FRI", "SAT", "SUN"]
MON_EN = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]

E = html.escape


def sky_en(desc):
    """把中文天氣轉成標題用的英文字"""
    for k, v in (("雷", "STORMY"), ("雨", "RAINY"), ("霧", "FOGGY"), ("晴", "SUNNY")):
        if k in desc:
            return v
    return "CLOUDY"


# ─────────────────────────── 資料 ───────────────────────────

def get_weather_and_aqi():
    w = {"temp": "--", "feels": "--", "desc": "暫無資料", "max": "--", "min": "--",
         "rain": "--", "sunrise": "--:--", "sunset": "--:--", "forecast": [],
         "aqi": "--", "aqi_level": ""}
    try:
        r = requests.get("https://api.open-meteo.com/v1/forecast", timeout=15, params={
            "latitude": LAT, "longitude": LON,
            "current": "temperature_2m,apparent_temperature,weather_code",
            "daily": "weather_code,temperature_2m_max,temperature_2m_min,precipitation_probability_max,sunrise,sunset",
            "timezone": "Asia/Taipei", "forecast_days": 4,
        }).json()
        cur, d = r["current"], r["daily"]
        w.update({
            "temp": round(cur["temperature_2m"]),
            "feels": round(cur["apparent_temperature"]),
            "desc": WMO_CODES.get(cur["weather_code"], "多雲"),
            "max": round(d["temperature_2m_max"][0]),
            "min": round(d["temperature_2m_min"][0]),
            "rain": d["precipitation_probability_max"][0],
            "sunrise": d["sunrise"][0].split("T")[-1][:5],
            "sunset": d["sunset"][0].split("T")[-1][:5],
        })
        for i in range(1, 4):
            dd = datetime.strptime(d["time"][i], "%Y-%m-%d").date()
            w["forecast"].append({
                "day": f"週{WD_ZH[dd.weekday()]}",
                "desc": WMO_CODES.get(d["weather_code"][i], "多雲"),
                "min": round(d["temperature_2m_min"][i]),
                "max": round(d["temperature_2m_max"][i]),
                "rain": d["precipitation_probability_max"][i],
            })
    except Exception as e:
        print("Open-Meteo 天氣抓取失敗:", e)

    try:
        aq = requests.get("https://air-quality-api.open-meteo.com/v1/air-quality", timeout=15, params={
            "latitude": LAT, "longitude": LON, "current": "us_aqi", "timezone": "Asia/Taipei",
        }).json()
        val = aq.get("current", {}).get("us_aqi")
        if val is not None:
            val = round(val)
            w["aqi"] = val
            w["aqi_level"] = "良好" if val <= 50 else "普通" if val <= 100 else "敏感注意" if val <= 150 else "不健康"
    except Exception as e:
        print("AQI 抓取失敗:", e)
    return w


def get_events(days=8):
    """回傳 (by_day, month_days)
    by_day: {date: [(sort_key, time_str, label, summary), ...]}，今天起 days 天
    month_days: 本月有行程的日期數字 set
    """
    import icalendar
    import recurring_ical_events

    by_day = {TODAY + timedelta(i): [] for i in range(days)}
    month_days = set()
    raw = os.environ.get("ICAL_URL", "").strip()
    if not raw:
        return by_day, month_days

    first = TODAY.replace(day=1)
    last = TODAY.replace(day=calendar.monthrange(TODAY.year, TODAY.month)[1])

    for line in raw.splitlines():
        line = line.strip()
        if not line:
            continue
        label, url = (s.strip() for s in line.split("|", 1)) if "|" in line else ("行程", line)
        label = LABEL_RENAME.get(label, label)
        if not url.startswith("http"):
            continue
        try:
            cal = icalendar.Calendar.from_ical(requests.get(url, timeout=20).content)
            rc = recurring_ical_events.of(cal)

            for ev in rc.between(first, last + timedelta(days=1)):
                st = ev.get("DTSTART").dt
                d = (st.astimezone(TZ).date() if st.tzinfo else st.date()) if isinstance(st, datetime) else st
                if d.year == TODAY.year and d.month == TODAY.month:
                    month_days.add(d.day)

            for d in by_day:
                for ev in rc.at(d):
                    summary = str(ev.get("SUMMARY", "無標題"))
                    st = ev.get("DTSTART").dt
                    if isinstance(st, datetime):
                        lt = st.astimezone(TZ) if st.tzinfo else TZ.localize(st)
                        # 跨日行程在後續日期顯示「全天」
                        if lt.date() < d:
                            by_day[d].append(("00:00", "全天", label, summary))
                        else:
                            by_day[d].append((lt.strftime("%H:%M"), lt.strftime("%H:%M"), label, summary))
                    else:
                        by_day[d].append(("00:00", "全天", label, summary))
        except Exception as e:
            print(f"日曆 {label} 讀取失敗:", e)

    for d in by_day:
        by_day[d].sort(key=lambda x: x[0])
    return by_day, month_days


def demo_data():
    """DEMO=1 時使用的範例資料（本地測試版面用）"""
    w = {"temp": 27, "feels": 30, "desc": "陰天", "max": 32, "min": 20, "rain": 4,
         "sunrise": "06:26", "sunset": "17:11", "aqi": 58, "aqi_level": "普通",
         "forecast": [{"day": "週二", "desc": "陰天", "min": 22, "max": 31, "rain": 3},
                      {"day": "週三", "desc": "毛毛雨", "min": 21, "max": 30, "rain": 31},
                      {"day": "週四", "desc": "毛毛雨", "min": 22, "max": 29, "rain": 33}]}
    t = TODAY
    by_day = {t + timedelta(i): [] for i in range(8)}
    by_day[t] = [("09:30", "09:30", "CS", "週會"), ("13:30", "13:30", "CS", "市場減塑現場會勘"),
                 ("15:00", "15:00", "生活", "回覆廠商電話"), ("19:00", "19:00", "生活", "健身房")]
    by_day[t + timedelta(1)] = [("10:00", "10:00", "CS", "環保局進度會議"), ("14:00", "14:00", "生活", "寄包裹"),
                                ("18:00", "18:00", "Hhome", "佐跟蕭鈺樺聚餐")]
    by_day[t + timedelta(2)] = [("00:00", "全天", "Hhome", "繳管理費")]
    by_day[t + timedelta(3)] = [("14:00", "14:00", "CS", "標案評選簡報")]
    by_day[t + timedelta(5)] = [("11:00", "11:00", "生活", "剪頭髮")]
    by_day[t + timedelta(7)] = [("09:00", "09:00", "CS", "月報繳交")]
    return w, by_day, {3, 4, 5, 8, 12, 14, 16, 18, 21, 31}


# ─────────────────────────── 模板（v3 極簡顆粒系列） ───────────────────────────
# 三頁：main（今天＋月曆）、weather（天氣）、schedule（我的行程）
# 版面與「Kobo 桌曆 v3 極簡顆粒系列」設計稿一致；按鈕位置以 data-tap 標記，產圖時自動量測

WIDE = "font-family: Archivo, sans-serif; font-stretch: 125%; font-weight: 800"
CAPS = "font-family: Archivo, sans-serif; font-stretch: 112%; font-weight: 600; text-transform: uppercase; letter-spacing: 2px"
GRAIN_STRENGTH = 0.5   # 顆粒濃度：1 = 原稿，0.5 = 淡一半

PAGE_HEAD = """<!DOCTYPE html><html lang="zh-Hant"><head><meta charset="utf-8">
<style>
@font-face{font-family:Archivo;src:url("fonts/Archivo-VariableFont.ttf") format("truetype");font-weight:100 900;font-stretch:62% 125%}
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1680px;height:1264px;background:#fff;color:#000;overflow:hidden;
 font-family:'Noto Sans CJK TC','Noto Sans TC','Noto Sans CJK JP',sans-serif}
a{color:#000;text-decoration:none}
</style></head><body><div style="width:1680px;height:1264px;position:relative;overflow:hidden">
"""
PAGE_TAIL = "</div></body></html>"

_gid = [0]


def _soft(v):
    """灰階值 0~1（0=黑）依 GRAIN_STRENGTH 調淡"""
    v = 1 - (1 - v) * GRAIN_STRENGTH
    c = round(v * 255)
    return f"#{c:02x}{c:02x}{c:02x}"


def grain(x, y, w, h, cx=0.5, cy=0.5, r=0.5, core=0.0, seed=7):
    """顆粒網點漸層：雜訊與漸層相加後二值化，中心密、往外淡出到純白"""
    _gid[0] += 1
    i = _gid[0]
    return (f'<svg width="{w}" height="{h}" viewBox="0 0 {w} {h}" style="position:absolute;left:{x}px;top:{y}px;z-index:0">'
            f'<defs><radialGradient id="g{i}" cx="{cx}" cy="{cy}" r="{r}"><stop offset="0" stop-color="{_soft(core)}"/>'
            f'<stop offset="0.3" stop-color="{_soft(0.2)}"/><stop offset="1" stop-color="#ffffff"/></radialGradient>'
            f'<filter id="f{i}" x="0" y="0" width="100%" height="100%" color-interpolation-filters="sRGB">'
            f'<feTurbulence type="fractalNoise" baseFrequency="0.85" numOctaves="3" seed="{seed}" result="n"/>'
            '<feColorMatrix in="n" type="matrix" values="0.9 0.9 0.9 0 -0.85 0.9 0.9 0.9 0 -0.85 0.9 0.9 0.9 0 -0.85 0 0 0 0 1" result="ng"/>'
            '<feComposite in="SourceGraphic" in2="ng" operator="arithmetic" k1="0" k2="1" k3="1" k4="-0.5" result="s"/>'
            '<feComponentTransfer in="s"><feFuncR type="discrete" tableValues="0 1"/><feFuncG type="discrete" tableValues="0 1"/>'
            '<feFuncB type="discrete" tableValues="0 1"/><feFuncA type="discrete" tableValues="1 1"/></feComponentTransfer>'
            f'</filter></defs><rect width="{w}" height="{h}" fill="url(#g{i})" filter="url(#f{i})"/></svg>')


def rule(x, y, w, t=3):
    return f'<div style="position:absolute;left:{x}px;top:{y}px;width:{w}px;height:{t}px;background:#000;z-index:2"></div>'


def small(t, size=20):
    return f'<span style="{CAPS};font-size:{size}px;line-height:1.35">{E(t)}</span>'


def header(cols, top=48):
    cells = "".join(f'<div style="display:flex;flex-direction:column;gap:4px;min-width:0">{c}</div>' for c in cols)
    return (rule(64, top, 1552) + rule(64, top + 104, 1552)
            + f'<div style="position:absolute;left:64px;top:{top + 16}px;width:1552px;display:grid;'
              f'grid-template-columns:1.3fr 0.8fr 1fr 1fr;gap:32px;z-index:3">{cells}</div>')


def tag(label):
    k = label == "Hhome"
    return (f'<span style="flex:none;display:inline-flex;align-items:center;height:36px;padding:0 12px;border:3px solid #000;'
            f'border-radius:999px;background:{"#000" if k else "#fff"};color:{"#fff" if k else "#000"};font-size:19px;font-weight:900">{E(label)}</span>')


ICON_CYCLE = ('<svg viewBox="0 0 24 24" style="width:26px;height:26px" fill="none" stroke="#000" stroke-width="2.4" '
              'stroke-linecap="round" stroke-linejoin="round"><path d="M19.5 12a7.5 7.5 0 1 1-2.2-5.3"/><path d="M19.5 4.5v4.5H15"/></svg>')


def mark(kind):
    if kind == "square":
        return '<span style="width:22px;height:22px;flex:none;background:#000"></span>'
    if kind == "cycle":
        return (f'<span style="width:40px;height:40px;flex:none;border:3px solid #000;border-radius:50%;display:flex;'
                f'align-items:center;justify-content:center">{ICON_CYCLE}</span>')
    return '<span style="width:26px;height:26px;flex:none;border:3px solid #000;border-radius:50%"></span>'


def fbtn(act, en, zh, arrow="→", kind="circle"):
    """頁尾的一格按鈕（data-tap 給 Kobo 量測點擊範圍）"""
    return (f'<a data-tap="{act}" style="display:flex;flex-direction:column;justify-content:space-between;height:146px;'
            f'padding:18px 26px;border-left:3px solid #000;min-width:0">'
            f'<span style="display:flex;align-items:center;gap:14px">{mark(kind)}{small(en)}</span>'
            f'<span style="display:flex;align-items:baseline;justify-content:space-between;gap:12px">'
            f'<span style="font-size:40px;font-weight:900;white-space:nowrap">{zh}</span>'
            f'<span style="{WIDE};font-size:48px;line-height:1">{arrow}</span></span></a>')


def finfo(top, bottom):
    return (f'<div style="display:flex;flex-direction:column;justify-content:space-between;height:146px;'
            f'padding:18px 26px 18px 0;min-width:0">{small(top)}<span style="{WIDE};font-size:34px;line-height:1.1">{E(bottom)}</span></div>')


HINT = ('<p style="position:absolute;left:64px;top:1228px;width:1552px;display:flex;justify-content:space-between;'
        'font-size:17px;font-weight:400;letter-spacing:1px;color:#666;z-index:6">'
        '<span>按一下電源鍵喚醒（前光會亮）・60 秒內可點頁尾按鈕</span>'
        '<span>上鍵：換頁／按住調亮度　下鍵：重整／按住結束看板</span></p>')


def footer(cells, cols="1fr 1.25fr 1fr 1fr"):
    return (rule(64, 1066, 1552) + rule(64, 1215, 1552)
            + f'<div style="position:absolute;left:64px;top:1069px;width:1552px;display:grid;grid-template-columns:{cols};z-index:6">'
            + "".join(cells) + '</div>' + HINT)


def page(body):
    return PAGE_HEAD + body + PAGE_TAIL


def mini_cal(month_days, num=38):
    weeks = calendar.Calendar(firstweekday=6).monthdayscalendar(TODAY.year, TODAY.month)
    rowh = 76 if len(weeks) <= 5 else 64
    cells = "".join(
        f'<div style="display:flex;justify-content:center;align-items:center;{CAPS};font-size:20px;height:44px;'
        f'{"color:#fff;background:#000;" if i in (0, 6) else ""}">{d}</div>'
        for i, d in enumerate(["SUN", "MON", "TUE", "WED", "THU", "FRI", "SAT"]))
    for week in weeks:
        for d in week:
            if d == 0:
                cells += '<div style="border-top:2px solid #000"></div>'
                continue
            ev = d in month_days
            if d == TODAY.day:
                n = (f'<span style="width:66px;height:66px;border-radius:50%;background:#000;color:#fff;display:flex;'
                     f'align-items:center;justify-content:center;font-family:Archivo,sans-serif;font-weight:800;font-size:{num}px">{d}</span>')
            else:
                n = (f'<span style="font-family:Archivo,sans-serif;font-weight:{800 if ev else 500};'
                     f'font-size:{num}px;line-height:1">{d}</span>')
            bar = ('<span style="width:50px;height:12px;border-radius:6px;background:#000;margin-top:6px"></span>'
                   if ev else '<span style="height:18px"></span>')
            cells += (f'<div style="border-top:2px solid #000;display:flex;flex-direction:column;align-items:center;'
                      f'justify-content:center;height:{rowh}px">{n}{bar}</div>')
    return f'<div style="display:grid;grid-template-columns:repeat(7,minmax(0,1fr))">{cells}</div>'


def _wd(d):
    return f"週{WD_ZH[d.weekday()]}"


def build_main(w, month_days):
    aqi = f"AQI {w['aqi']}"
    b = [grain(40, 330, 980, 720, cx=0.55, cy=0.58, r=0.5, seed=11)]
    b.append(header([
        f'<span style="{WIDE};font-size:30px;line-height:1">KOBO<br>ARCHIVE</span>',
        f'<span style="{WIDE};font-size:52px;line-height:1">{TODAY.year}</span>',
        small("嘉義市 · Chiayi City", 22) + small(f"{w['desc']} · {w['temp']}°C · {aqi}"),
        small(f"UPD {NOW.strftime('%H:%M')}", 22) + small("Auto update · 1H")]))
    b.append('<div style="position:absolute;left:60px;top:236px;width:820px;height:250px;border:3px solid #000;'
             'border-radius:50%;transform:rotate(-9deg);z-index:2"></div>')
    b.append(f'<div style="position:absolute;left:110px;top:214px;z-index:3;display:flex;flex-direction:column;gap:6px">'
             + small(f"{calendar.month_name[TODAY.month]} · {calendar.day_name[TODAY.weekday()]}", 22)
             + f'<div style="display:flex;align-items:baseline;gap:28px"><span style="{WIDE};font-size:230px;line-height:0.9">{TODAY.day}</span>'
             + f'<span style="font-size:120px;font-weight:900;line-height:1">{_wd(TODAY)}</span></div></div>')
    b.append('<div style="position:absolute;left:96px;top:640px;width:36px;height:36px;border:3px solid #000;border-radius:50%;background:#fff;z-index:3"></div>')
    b.append('<div style="position:absolute;left:880px;top:960px;width:22px;height:22px;background:#000;z-index:3"></div>')
    b.append(f'<div style="position:absolute;left:1010px;top:184px;width:606px;z-index:3;display:flex;flex-direction:column;gap:12px">'
             f'<div style="display:flex;justify-content:space-between;align-items:baseline"><span style="{WIDE};font-size:46px">'
             f'{TODAY.month} / {MON_EN[TODAY.month - 1]}</span><span style="display:flex;align-items:center;gap:10px;font-size:22px;font-weight:700">'
             f'<span style="width:40px;height:12px;border-radius:6px;background:#000"></span>有行程</span></div>'
             + mini_cal(month_days) + '</div>')

    def cell(label, val, sub, bg=None):
        tint = f"background:{bg};padding:12px 16px 8px;" if bg else "padding:12px 0 8px;"
        return (f'<div style="border-top:3px solid #000;{tint}display:flex;flex-direction:column;gap:2px;min-width:0">'
                f'{small(label)}<span style="{WIDE};font-size:50px;line-height:1.05">{E(str(val))}</span>'
                f'<span style="font-size:24px;font-weight:700">{E(sub)}</span></div>')
    b.append('<div style="position:absolute;left:1010px;top:760px;width:606px;display:grid;grid-template-columns:repeat(2,minmax(0,1fr));'
             'column-gap:32px;row-gap:14px;z-index:3">'
             + cell("Now 現在", f"{w['temp']}°", w["desc"]) + cell("Feels 體感", f"{w['feels']}°", f"溫差 {w['min']}–{w['max']}°", bg="#eeeeee")
             + cell("Air 空氣", aqi, f"{w['aqi_level']} · 降雨 {w['rain']}%") + cell("Sun 日出日落", w["sunrise"], f"日落 {w['sunset']}")
             + '</div>')
    b.append(footer([finfo("Last update · Auto 1H", f"UPD {NOW.strftime('%H:%M')}"),
                     fbtn("schedule", "My schedule", "我的行程", kind="square"),
                     fbtn("weather", "Weather", "天氣"),
                     fbtn("refresh", "Update", "重整", arrow="", kind="cycle")]))
    return page("\n".join(b))


def build_weather(w):
    b = [header([f'<span style="{WIDE};font-size:30px;line-height:1">WEATHER<br>天氣</span>',
                  f'<span style="{WIDE};font-size:52px;line-height:1">{TODAY.day} {_wd(TODAY)}</span>',
                  small("嘉義市 · Chiayi City", 22) + small("Open-Meteo · hourly"),
                  small("Next 3 days", 22) + small("濃淡 = 降雨機率")])]
    b.append(f'<div style="position:absolute;left:64px;top:196px;width:560px;z-index:3;display:flex;flex-direction:column;gap:4px">'
             f'<span style="{WIDE};font-size:60px;line-height:1.05">Weather<br>this week</span>'
             f'<span style="{WIDE};font-size:210px;line-height:0.9;margin-top:40px">{w["temp"]}°</span>'
             f'<span style="font-size:52px;font-weight:900;white-space:nowrap">{E(w["desc"])}</span></div>')

    def block(lines, top):
        return (f'<div style="position:absolute;left:64px;top:{top}px;width:520px;z-index:3;display:flex;flex-direction:column">'
                + "".join(f'<span style="display:flex;justify-content:space-between;align-items:baseline;border-bottom:2px solid #000;padding:6px 0">'
                          f'{small(k, 22)}<span style="{WIDE};font-size:40px">{E(str(v))}</span></span>' for k, v in lines) + '</div>')
    b.append(block([("Feels 體感", f"{w['feels']}°"), ("Range 溫差", f"{w['min']}–{w['max']}°")], 640))
    b.append(block([(f"AQI {w['aqi_level'] or '--'}", w["aqi"]), ("Rain 降雨", f"{w['rain']}%")], 790))
    b.append(block([("Sunrise 日出", w["sunrise"]), ("Sunset 日落", w["sunset"])], 940))
    pos = [0.38, 0.52, 0.46]
    for k, f in enumerate(w["forecast"][:3]):
        x = 700 + k * 312
        try:
            rain = float(f["rain"])
        except (TypeError, ValueError):
            rain = 0
        darkness = max(0.3, min(1.0, 0.4 + rain / 50))     # 越可能下雨越黑
        b.append(grain(x, 176, 306, 870, cx=0.1, cy=pos[k], r=0.95, core=1 - darkness, seed=20 + k))
        d = TODAY + timedelta(k + 1)
        rain_label = small(f"Rain 降雨 {f['rain']}%", 22)
        b.append(f'<div style="position:absolute;left:{x}px;top:176px;width:306px;z-index:3;background:#fff;border-bottom:3px solid #000;'
                 f'padding:14px 18px;display:flex;justify-content:space-between;align-items:baseline">'
                 f'<span style="{WIDE};font-size:38px">{WD_EN[d.weekday()]}</span><span style="font-size:30px;font-weight:900">{f["day"]}</span></div>')
        b.append(f'<div style="position:absolute;left:{x}px;top:856px;width:306px;height:190px;z-index:3;background:#fff;border-top:3px solid #000;'
                 f'padding:12px 18px;display:flex;flex-direction:column;gap:2px">'
                 f'<span style="display:flex;align-items:baseline;gap:10px"><span style="{WIDE};font-size:72px;line-height:1">{f["max"]}°</span>'
                 f'<span style="{WIDE};font-size:32px">/ {f["min"]}°</span></span>'
                 f'<span style="font-size:28px;font-weight:900">{E(f["desc"])}</span>{rain_label}</div>')
    b.append(footer([finfo("Weather · 天氣", f"{TODAY.day} {_wd(TODAY)}"),
                     fbtn("main", "Back home", "返回首頁", arrow="←"),
                     fbtn("schedule", "My schedule", "我的行程", kind="square"),
                     fbtn("refresh", "Update", "重整", arrow="", kind="cycle")]))
    return page("\n".join(b))


def build_schedule(by_day):
    tmr = TODAY + timedelta(1)
    today_ev = [(t, l, s) for _, t, l, s in by_day.get(TODAY, [])]
    tmr_ev = [(t, l, s) for _, t, l, s in by_day.get(tmr, [])]
    later = [(f"{d.month:02d}/{d.day:02d} {WD_ZH[d.weekday()]}", l, s)
             for d in sorted(by_day) if d > tmr for _, t, l, s in by_day[d]]
    now_s = NOW.strftime("%H:%M")
    upcoming = [x for x in by_day.get(TODAY, []) if x[1] != "全天" and x[0] >= now_s]
    nxt_key = upcoming[0][0] if upcoming else None
    if upcoming:
        nxt_top, nxt_sub = f"Next up {upcoming[0][1]}", f"下一個 · {upcoming[0][3]}"
    elif tmr_ev:
        nxt_top, nxt_sub = f"Tomorrow {tmr_ev[0][0]}", f"明日第一個 · {tmr_ev[0][2]}"
    else:
        nxt_top, nxt_sub = "Next up --", "今天沒有接下來的行程"

    b = [grain(1060, 150, 620, 920, cx=1.0, cy=0.5, r=0.62, seed=33)]
    b.append(header([f'<span style="{WIDE};font-size:30px;line-height:1">MY<br>SCHEDULE</span>',
                     f'<span style="{WIDE};font-size:52px;line-height:1">{TODAY.day} {_wd(TODAY)}</span>',
                     small(f"今日 {len(today_ev)} · 明日 {len(tmr_ev)} · 近期 {len(later)}", 22) + small("Today · Next · Later"),
                     small(nxt_top, 22) + small(nxt_sub)]))
    b.append('<div style="position:absolute;left:40px;top:214px;width:860px;height:190px;border:3px solid #000;border-radius:50%;transform:rotate(-7deg);z-index:2"></div>')
    b.append(f'<span style="position:absolute;left:90px;top:220px;{WIDE};font-size:110px;line-height:1.2;z-index:3">Schedule</span>')
    b.append('<div style="position:absolute;left:1490px;top:236px;width:40px;height:40px;border:3px solid #000;border-radius:50%;background:#fff;z-index:3"></div>')

    rows = ""
    raw_today = by_day.get(TODAY, [])
    for (key, t, l, s) in raw_today[:5]:
        nxt = key == nxt_key and t != "全天"
        rows += (f'<div style="display:flex;align-items:center;gap:18px;padding:18px 0;border-bottom:2px solid #000;white-space:nowrap;min-width:0">'
                 f'<span style="width:22px;height:22px;flex:none;background:{"#000" if nxt else "#fff"};border:3px solid #000"></span>'
                 f'<span style="flex:none;width:176px;{WIDE};font-size:40px">{E(t)}</span>{tag(l)}'
                 f'<span style="font-size:32px;font-weight:700;overflow:hidden;text-overflow:ellipsis;min-width:0">{E(s)}</span>'
                 + (f'<span style="margin-left:auto;flex:none">{small("Next")}</span>' if nxt else "") + '</div>')
    if not raw_today:
        rows = '<div style="padding:22px 0;font-size:30px;color:#666">今天沒有排定行程</div>'
    elif len(raw_today) > 5:
        rows += f'<div style="padding:12px 0;font-size:24px;font-weight:700">＋{len(raw_today) - 5} 件</div>'
    b.append(f'<div style="position:absolute;left:64px;top:470px;width:700px;z-index:3;display:flex;flex-direction:column">'
             f'<div style="display:flex;justify-content:space-between;align-items:baseline;border-bottom:3px solid #000;padding-bottom:8px">'
             f'<span style="{WIDE};font-size:40px">Today</span>{small(f"今日 · {len(today_ev)}", 22)}</div>{rows}</div>')

    tm = "".join(f'<div style="display:flex;flex-direction:column;gap:4px;padding:14px 0;border-bottom:2px solid #000">'
                 f'<span style="display:flex;align-items:center;gap:14px"><span style="{WIDE};font-size:38px">{E(t)}</span>{tag(l)}</span>'
                 f'<span style="font-size:28px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{E(s)}</span></div>'
                 for t, l, s in tmr_ev[:3]) or '<div style="padding:18px 0;font-size:26px;color:#666">沒有排定行程</div>'
    if len(tmr_ev) > 3:
        tm += f'<div style="padding-top:10px;font-size:22px;font-weight:700">＋{len(tmr_ev) - 3} 件</div>'
    b.append(f'<div style="position:absolute;left:830px;top:470px;width:470px;z-index:3;background:#fff;border:3px solid #000;padding:20px 26px">'
             f'<div style="display:flex;justify-content:space-between;align-items:baseline;border-bottom:3px solid #000;padding-bottom:8px">'
             f'<span style="{WIDE};font-size:36px">Tomorrow</span>{small(f"明日 · {_wd(tmr)}", 20)}</div>{tm}</div>')

    lt = "".join(f'<div style="display:flex;flex-direction:column;gap:4px;padding:8px 0;border-top:2px solid #000">'
                 f'<span style="display:flex;align-items:center;gap:10px">{small(d)}{tag(l)}</span>'
                 f'<span style="font-size:24px;font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis">{E(s)}</span></div>'
                 for d, l, s in later[:3]) or '<div style="padding:10px 0;font-size:22px;color:#666">沒有排定行程</div>'
    if len(later) > 3:
        lt += f'<div style="padding-top:6px;font-size:20px;font-weight:700">＋{len(later) - 3} 件</div>'
    b.append(f'<div style="position:absolute;left:1340px;top:676px;width:276px;z-index:3;background:#fff;border:3px solid #000;padding:14px 16px">'
             f'{small("Later 近期", 22)}{lt}</div>')
    b.append(footer([finfo(f"{AUTO_BACK_SEC} 秒後自動回首頁", "Auto back"),
                     fbtn("main", "Back home", "返回首頁", arrow="←", kind="square"),
                     fbtn("weather", "Weather", "天氣"),
                     fbtn("refresh", "Update", "重整", arrow="", kind="cycle")]))
    return page("\n".join(b))


# ─────────────────────────── 截圖與點擊區 ───────────────────────────

def rotate_rect(x0, y0, x1, y1):
    """把設計座標的矩形換成旋轉後圖片上的百分比 (left, top, width, height)"""
    if ROTATE == 90:      # 逆時針 90°
        L, T, R, B, IW, IH = y0, W - x1, y1, W - x0, H, W
    elif ROTATE == 270:   # 順時針 90°
        L, T, R, B, IW, IH = H - y1, x0, H - y0, x1, H, W
    else:
        L, T, R, B, IW, IH = x0, y0, x1, y1, W, H
    return [round(L / IW * 100, 2), round(T / IH * 100, 2),
            round((R - L) / IW * 100, 2), round((B - T) / IH * 100, 2)]


def render(pages):
    from playwright.sync_api import sync_playwright
    zones = {}
    with sync_playwright() as p:
        browser = p.chromium.launch()
        pg = browser.new_page(viewport={"width": W, "height": H})
        for key, (html_str, out_name, preview_name) in pages.items():
            # 寫成 repo 裡的暫存檔再開啟，才能讀到 fonts/ 裡的字型
            tmp_html = f"_page_{key}.html"
            with open(tmp_html, "w", encoding="utf-8") as fh:
                fh.write(html_str)
            pg.goto("file://" + os.path.abspath(tmp_html), wait_until="load")
            pg.evaluate("document.fonts.ready")
            os.remove(tmp_html)
            pg.wait_for_timeout(500)
            pad = 0   # 頁尾按鈕已經很大，不外擴，避免相鄰兩格重疊
            zs = []
            for el in pg.query_selector_all("[data-tap]"):
                b = el.bounding_box()
                zs.append({"act": el.get_attribute("data-tap"),
                           "r": rotate_rect(max(b["x"] - pad, 0), max(b["y"] - pad, 0),
                                            min(b["x"] + b["width"] + pad, W), min(b["y"] + b["height"] + pad, H))})
            zones[key] = zs
            tmp = f"_{key}.png"
            pg.screenshot(path=tmp)
            img = Image.open(tmp).convert("L").point(lambda v: round(v / 17) * 17)  # 16 階灰
            os.remove(tmp)
            if preview_name:
                img.save(preview_name)
            if ROTATE:
                img = img.rotate(ROTATE, expand=True)
            img.save(out_name)
        browser.close()
    return zones


INDEX_TMPL = """<!DOCTYPE html>
<html lang="zh-TW">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>KOBO ARCHIVE DASHBOARD</title>
<style>
html,body{margin:0;padding:0;width:100%;height:100%;background:#fff;overflow:hidden}
#box{position:relative;width:100%;margin:0 auto}
#board{display:block;width:100%;height:auto}
.z{position:absolute;display:block;background:transparent;-webkit-tap-highlight-color:rgba(0,0,0,0)}
#msg{display:none;position:absolute;left:50%;top:50%;width:360px;margin-left:-180px;margin-top:-50px;line-height:100px;
 background:#000;color:#fff;font:bold 40px sans-serif;text-align:center;border-radius:50px}
</style>
</head>
<body>
<div id="box">
  <img id="board" alt="dashboard">
  <div id="zones"></div>
  <div id="msg">更新中…</div>
</div>
<script>
var ZONES = __ZONES__;
var SRC = {main: "dashboard_landscape.png", weather: "weather_landscape.png", schedule: "schedule_landscape.png"};
var AUTO_BACK = __AUTOBACK__ * 1000;
var cur = "main", backTimer = null;

function stamp() { return Math.floor(new Date().getTime() / 60000); }
function $(id) { return document.getElementById(id); }

function fit() {
  // 圖片比例跟螢幕不同時，以高度為準置中
  var box = $("box"), vw = window.innerWidth, vh = window.innerHeight, ratio = __RATIO__;
  if (vw * ratio > vh) { box.style.width = Math.floor(vh / ratio) + "px"; }
  else { box.style.width = vw + "px"; }
}

function drawZones(name) {
  var html = "", z = ZONES[name] || [];
  for (var i = 0; i < z.length; i++) {
    var r = z[i].r;
    html += '<a class="z" href="#" data-act="' + z[i].act + '" style="left:' + r[0] + '%;top:' + r[1] +
            '%;width:' + r[2] + '%;height:' + r[3] + '%"></a>';
  }
  $("zones").innerHTML = html;
  var links = $("zones").getElementsByTagName("a");
  for (var j = 0; j < links.length; j++) {
    links[j].onclick = function () { act(this.getAttribute("data-act")); return false; };
  }
}

function show(name, force) {
  cur = name;
  $("msg").style.display = "block";
  $("board").src = SRC[name] + "?t=" + (force ? new Date().getTime() : stamp());
  drawZones(name);
  if (backTimer) { clearTimeout(backTimer); backTimer = null; }
  if (name !== "main") { backTimer = setTimeout(function () { show("main"); }, AUTO_BACK); }
}

function act(a) {
  if (a === "main" || a === "weather" || a === "schedule") show(a);
  else if (a === "refresh") {
    $("msg").style.display = "block";
    // 整頁重新載入，連按鈕位置一起更新
    window.location.replace(window.location.pathname + "?r=" + new Date().getTime() + (cur !== "main" ? "#" + cur : ""));
  }
}

$("board").onload = function () { $("msg").style.display = "none"; };
$("board").onerror = function () { $("msg").innerHTML = "載入失敗，請重整"; };
window.onresize = fit;
fit();
show(SRC[window.location.hash.slice(1)] ? window.location.hash.slice(1) : "main", true);
// 每小時自動重整一次（行程頁會先回主畫面）
setTimeout(function () { window.location.replace(window.location.pathname + "?r=" + new Date().getTime()); }, 3600 * 1000);
</script>
</body>
</html>
"""


def write_zones_txt(zones):
    """給 Kobo 端 fbink 腳本用：每行「頁面 動作 左 上 右 下」，單位是旋轉後圖片的像素"""
    iw, ih = (H, W) if ROTATE in (90, 270) else (W, H)
    lines = []
    for page_name, zs in zones.items():
        for z in zs:
            l, t, w_, h_ = z["r"]
            lines.append(f"{page_name} {z['act']} {round(l * iw / 100)} {round(t * ih / 100)} "
                         f"{round((l + w_) * iw / 100)} {round((t + h_) * ih / 100)}")
    with open("zones.txt", "w", encoding="utf-8") as f:
        f.write("\n".join(lines) + "\n")


def write_index(zones):
    ratio = (W / H) if ROTATE in (90, 270) else (H / W)  # 高 / 寬
    s = (INDEX_TMPL.replace("__ZONES__", json.dumps(zones, ensure_ascii=False))
         .replace("__AUTOBACK__", str(AUTO_BACK_SEC))
         .replace("__RATIO__", f"{ratio:.5f}"))
    with open("index.html", "w", encoding="utf-8") as f:
        f.write(s)


if __name__ == "__main__":
    if os.environ.get("DEMO") == "1":
        weather, by_day, month_days = demo_data()
    else:
        weather = get_weather_and_aqi()
        by_day, month_days = get_events()

    zones = render({
        "main": (build_main(weather, month_days), "dashboard_landscape.png", "dashboard_portrait.png"),
        "weather": (build_weather(weather), "weather_landscape.png", None),
        "schedule": (build_schedule(by_day), "schedule_landscape.png", None),
    })
    write_index(zones)
    write_zones_txt(zones)
    print("完成：", json.dumps(zones, ensure_ascii=False))
