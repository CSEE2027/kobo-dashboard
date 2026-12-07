"""
KOBO ARCHIVE DASHBOARD 產圖程式

流程：抓天氣 / AQI / iCal 行程 → 套 HTML 模板 → Playwright 截圖 → 轉灰階 → 旋轉給 Kobo
輸出：
  dashboard_landscape.png  主畫面（已旋轉，給 Kobo 用）
  schedule_landscape.png   行程頁（已旋轉，給 Kobo 用）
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


# ─────────────────────────── 模板 ───────────────────────────

BASE_CSS = """
*{box-sizing:border-box;margin:0;padding:0}
html,body{width:1680px;height:1264px;background:#fff;color:#000;
 font-family:'Inter','Noto Sans CJK TC','Noto Sans CJK JP',sans-serif;overflow:hidden}
b{font-weight:800}
.lt{background:#cdcdcd}.md{background:#a3a3a3}.bk{background:#000;color:#fff}
.pill{display:inline-flex;align-items:center;gap:10px;border:3px solid #000;border-radius:999px;
 padding:0 30px;height:64px;font-size:28px;white-space:nowrap}
.card{border:3px solid #000;border-radius:48px}
.ul{border-bottom:3px solid #000}
.btn{display:inline-flex;align-items:center;gap:10px;height:60px;padding:0 26px;border-radius:999px;
 background:#000;color:#fff;font-size:26px;font-weight:700;white-space:nowrap}
.btn.o{background:#fff;color:#000;border:3px solid #000}
.tag{display:inline-flex;align-items:center;height:38px;padding:0 14px;border:2.5px solid #000;
 border-radius:999px;font-size:20px;font-weight:700;flex:none}
.tag.k{background:#000;color:#fff}
.ev{display:flex;align-items:center;gap:16px;white-space:nowrap;overflow:hidden}
.ev .tm{font-weight:800;width:92px;flex:none}
.ev .sm{overflow:hidden;text-overflow:ellipsis;min-width:0}
.more{font-size:24px;color:#444;padding-top:14px}
.empty{font-size:28px;color:#777;padding:22px 0}
"""


def page(css, body):
    return f"<!DOCTYPE html><html><head><meta charset='utf-8'><style>{BASE_CSS}{css}</style></head><body>{body}</body></html>"


def tag(label):
    return f"<span class='tag {'k' if label == 'Hhome' else ''}'>{E(label)}</span>"


def ev_rows(items, limit, fs=28, pad=20, show_date=None):
    if not items:
        return "<div class='empty'>無排定行程</div>"
    out = ""
    for it in items[:limit]:
        if show_date:
            out += f"<div class='dt'>{E(it[0])}</div>"
            it = it[1:]
        t, lbl, s = it
        out += (f"<div class='ev ul' style='font-size:{fs}px;padding:{pad}px 0'>"
                f"<span class='tm'>{E(t)}</span>{tag(lbl)}<span class='sm'>{E(s)}</span></div>")
    if len(items) > limit:
        out += f"<div class='more'>＋{len(items) - limit} 件未顯示</div>"
    return out


def cal_table(month_days):
    rows = calendar.Calendar(firstweekday=6).monthdayscalendar(TODAY.year, TODAY.month)
    h = "<table class='cal'><tr>" + "".join(f"<th>{d}</th>" for d in "日一二三四五六") + "</tr>"
    for r in rows:
        h += "<tr>"
        for i, d in enumerate(r):
            if d == 0:
                h += "<td></td>"
                continue
            c = []
            if d == TODAY.day:
                c.append("t")
            if d in month_days:
                c.append("d")
            if i in (0, 6) and d != TODAY.day:
                c.append("we")
            h += f"<td class='{' '.join(c)}'><span class='n'>{d}</span></td>"
        h += "</tr>"
    return h + "</table>"


MAIN_CSS = """
.wrap{display:grid;grid-template-columns:720px minmax(0,1fr);gap:48px;padding:48px 60px;height:100%}
.l{display:flex;flex-direction:column}
.tg{font-size:24px;letter-spacing:4px}
.date{display:flex;align-items:flex-end;gap:26px;margin-top:14px}
.date .d{font-size:330px;font-weight:800;line-height:.78;letter-spacing:-14px}
.date .w{display:flex;flex-direction:column;padding-bottom:4px}
.date .w b{font-size:130px;line-height:1;letter-spacing:4px}
.date .w span{font-size:30px;letter-spacing:3px;margin-top:14px}
.sub{font-size:44px;letter-spacing:-1px;margin-top:30px;white-space:nowrap}
.pills{display:flex;gap:16px;margin-top:22px}
.tr{display:flex;align-items:flex-end;gap:26px;margin-top:40px}
.temp{font-size:180px;font-weight:800;line-height:.8;letter-spacing:-7px}
.rows{margin-top:30px}
.rows .r{display:flex;align-items:center;font-size:32px;padding:20px 4px}
.rows .r span:first-child{width:190px;color:#555;font-size:26px;letter-spacing:2px}
.rows .r b{flex:1}
.fcs{display:flex;gap:18px;margin-top:34px}
.fcc{flex:1;min-width:0;height:96px;border-radius:999px;border:3px solid #000;display:flex;align-items:center;
 justify-content:center;gap:12px;font-size:24px;white-space:nowrap}
.fcc b{font-size:30px}
.foot{margin-top:auto;display:flex;align-items:center;gap:20px;font-size:22px;letter-spacing:1px}
.rp{border:3px solid #000;border-radius:56px;padding:36px 42px 30px;display:flex;flex-direction:column;position:relative}
.knob{position:absolute;top:-16px;right:60px;width:44px;height:44px;border-radius:50%;background:#000}
.cal{width:100%;border-collapse:collapse;table-layout:fixed}
.cal th{font-size:28px;font-weight:700;padding-bottom:16px}
.cal td{text-align:center;vertical-align:middle;position:relative;height:var(--rh);font-size:50px;font-weight:700}
.cal td .n{display:inline-flex;width:92px;height:92px;border-radius:50%;align-items:center;justify-content:center}
.cal td.t .n{background:#000;color:#fff}
.cal td.we{color:#6b6b6b}
.cal td.d::after{content:'';position:absolute;left:50%;bottom:4px;width:11px;height:11px;margin-left:-5.5px;border-radius:50%;background:#000}
.sbtn{margin-top:auto;height:132px;border-radius:999px;background:#cdcdcd;border:3px solid #000;display:flex;
 align-items:center;padding:0 18px 0 16px;gap:22px}
.sbtn .c{width:96px;height:96px;border-radius:50%;background:#fff;border:3px solid #000;display:flex;
 align-items:center;justify-content:center;font-size:30px;font-weight:800;flex:none}
.sbtn .tri{width:96px;height:96px;border-radius:50%;background:#000;color:#fff;display:flex;align-items:center;
 justify-content:center;font-size:40px;margin-left:auto;flex:none}
"""


def build_main(w, month_days):
    n_weeks = len(calendar.Calendar(firstweekday=6).monthdayscalendar(TODAY.year, TODAY.month))
    row_h = 124 if n_weeks <= 5 else 110
    fc = "".join(
        f"<div class='fcc {['lt', 'md', ''][i]}'><span>{E(f['day'])}</span><b>{f['max']}°</b><span>雨{f['rain']}%</span></div>"
        for i, f in enumerate(w["forecast"][:3]))
    aqi = f"AQI <b>{w['aqi']}</b> {E(w['aqi_level'])}".strip()
    body = f"""
<div class='wrap'>
 <div class='l'>
  <div class='tg'>● ◐ ○ &nbsp;CHIAYI@ – <b>#DESKCAL</b></div>
  <div class='date'><div class='d'>{TODAY.day}</div><div class='w'><b>週{WD_ZH[TODAY.weekday()]}</b>
   <span>{MON_EN[TODAY.month - 1]} {TODAY.year} · {WD_EN[TODAY.weekday()]}</span></div></div>
  <div class='sub'>{sky_en(w['desc'])} SEA<b>SON.</b> / CHIAYI <b>CITY</b></div>
  <div class='pills'><span class='pill bk'>{E(w['desc'])}</span><span class='pill lt'>{aqi}</span>
   <span class='pill md'>降雨 <b>{w['rain']}%</b></span></div>
  <div class='tr'><div class='temp'>{w['temp']}°</div><div style='font-size:28px;padding-bottom:6px'>NOW<br><b>體感 {w['feels']}°</b></div></div>
  <div class='rows'>
   <div class='r ul'><span>溫差</span><b>{w['min']}° – {w['max']}°</b><span>↗</span></div>
   <div class='r ul'><span>日出 / 日落</span><b>{w['sunrise']} — {w['sunset']}</b><span>↗</span></div>
  </div>
  <div class='fcs'>{fc}</div>
  <div class='foot'><span class='btn o' data-tap='refresh' style='height:56px;font-size:22px'>↻ 重整</span>
   <span>UPD <b>{NOW.strftime('%H:%M')}</b> AUTO 1H ｜ KOBO ARCHIVE</span></div>
 </div>
 <div class='rp' style='--rh:{row_h}px'><div class='knob'></div>
  <div style='display:flex;justify-content:space-between;align-items:baseline;margin-bottom:14px'>
   <span style='font-size:44px;font-weight:800'>{TODAY.year} . {TODAY.month:02d}</span><span style='font-size:30px'>CALEN<b>DAR</b></span></div>
  {cal_table(month_days)}
  <div class='sbtn' data-tap='schedule'><div class='c'>行</div>
   <div style='font-size:24px;line-height:1.4;white-space:nowrap'>TAP TO <b>OPEN</b>:<br><span style='font-size:36px;font-weight:800'>我的行程</span></div>
   <div class='tri'>▶</div></div>
 </div>
</div>"""
    return page(MAIN_CSS, body)


SCHED_CSS = """
.wrap{padding:44px 56px}
.bar{height:84px;border:3px solid #000;border-radius:999px;display:flex;align-items:center;padding:0 12px;gap:22px;font-size:30px}
.dots{display:flex;gap:10px}.dots i{width:22px;height:22px;border-radius:50%;border:3px solid #000;display:block}
.main{margin-top:22px;height:1070px;padding:36px 48px 0;position:relative}
.hl{font-size:62px;letter-spacing:-1px;line-height:1}
.pills{display:flex;gap:18px;margin-top:24px}
.grid{display:grid;grid-template-columns:470px 520px 402px;gap:40px;margin-top:32px;height:744px}
.col{padding:28px 34px;display:flex;flex-direction:column;overflow:hidden}
.h{display:flex;align-items:baseline;gap:12px;padding-bottom:10px;border-bottom:5px solid #000}
.h b{font-size:42px}.h span{font-size:22px}
.play{height:150px;border-radius:999px;display:flex;align-items:center;padding:0 22px 0 18px;gap:20px}
.play .c{width:112px;height:112px;border-radius:50%;background:#fff;border:3px solid #000;display:flex;flex-direction:column;
 align-items:center;justify-content:center;flex:none;line-height:1}
.play .tx{font-size:24px;line-height:1.45;white-space:nowrap;overflow:hidden;min-width:0;flex:1}
.play .tx .s{display:block;overflow:hidden;text-overflow:ellipsis}
.play .tri{width:96px;height:96px;border-radius:50%;background:#000;color:#fff;display:flex;align-items:center;
 justify-content:center;font-size:34px;flex:none}
.list{margin-top:24px;height:570px;position:relative;overflow:visible}
.knob{position:absolute;top:-14px;right:-14px;width:40px;height:40px;border-radius:50%;background:#000}
.circ{width:220px;height:220px;border-radius:50%;border:3px solid #000;display:flex;flex-direction:column;align-items:center;
 justify-content:center;margin:0 auto 10px;line-height:1}
.dt{font-size:20px;letter-spacing:2px;color:#555;margin-top:12px}
.side{position:absolute;right:-74px;top:330px;display:flex;flex-direction:column;gap:24px}
.side i{display:block;width:48px;height:48px;border-radius:50%;border:3px solid #000;background:#fff}
.foot{position:absolute;left:48px;right:48px;bottom:32px;display:flex;font-size:22px;letter-spacing:1px}
"""


def build_schedule(by_day):
    tmr = TODAY + timedelta(1)
    today_ev = [(t, l, s) for _, t, l, s in by_day.get(TODAY, [])]
    tmr_ev = [(t, l, s) for _, t, l, s in by_day.get(tmr, [])]
    later = []
    for d in sorted(by_day):
        if d > tmr:
            for _, t, l, s in by_day[d]:
                later.append((f"{d.month:02d}/{d.day:02d} {WD_ZH[d.weekday()]}", t, l, s))
    labels = []
    for evs in by_day.values():
        for x in evs:
            if x[2] not in labels:
                labels.append(x[2])

    # 下一個行程：今天、時間 >= 現在
    now_s = NOW.strftime("%H:%M")
    upcoming = [x for x in by_day.get(TODAY, []) if x[1] != "全天" and x[0] >= now_s]
    if upcoming:
        nxt_t, nxt_s = upcoming[0][1], upcoming[0][3]
        follow = f"接著 {upcoming[1][1]} {upcoming[1][3]}" if len(upcoming) > 1 else "今天最後一個行程"
        cap = "NEXT"
    elif tmr_ev:
        nxt_t, nxt_s = tmr_ev[0][0], tmr_ev[0][2]
        follow = "今日行程已結束"
        cap = "明日"
    else:
        nxt_t, nxt_s, follow, cap = "--", "沒有接下來的行程", "好好休息", "NEXT"

    body = f"""
<div class='wrap'>
 <div class='bar'><span class='btn' data-tap='back' style='height:62px'>‹ 返回</span>
  <div class='dots'><i class='bk'></i><i class='lt'></i><i class='md'></i></div>
  CHIAYI@ – <b>#MYSCHEDULE</b>
  <span style='margin-left:auto;font-size:26px'>今日・明日・近期</span>
  <span class='btn o' data-tap='refresh' style='height:62px'>↻</span></div>
 <div class='card main'>
  <div class='hl'><b>{TODAY.day} 週{WD_ZH[TODAY.weekday()]}</b> / MY SCHEDULE SEA<b>SON.</b></div>
  <div class='pills'><span class='pill bk'>今日 <b>{len(today_ev)}</b> 件</span><span class='pill lt'>明日 <b>{len(tmr_ev)}</b> 件</span>
   <span class='pill md'>近期 <b>{len(later)}</b> 件</span>{f"<span class='pill bk'>by <b>{E('・'.join(labels))}</b></span>" if labels else ''}</div>
  <div class='grid'>
   <div class='card col'><div class='h'><b>Today</b><span>今日行程</span></div>{ev_rows(today_ev, 7)}</div>
   <div>
    <div class='card play lt'><div class='c'><span style='font-size:20px'>{cap}</span><span style='font-size:28px;font-weight:800;margin-top:6px'>{E(nxt_t)}</span></div>
     <div class='tx'>PLAYING <b>NEXT</b>:<span class='s' style='font-size:34px;font-weight:800'>{E(nxt_s)}</span><span class='s ul'>{E(follow)}</span></div>
     <div class='tri'>▶</div></div>
    <div class='card col list'><div class='knob'></div>
     <div class='h'><b>Tomorrow</b><span>明日・週{WD_ZH[tmr.weekday()]}</span></div>{ev_rows(tmr_ev, 5)}</div>
   </div>
   <div style='position:relative'>
    <div class='circ md'><span style='font-size:24px;letter-spacing:3px;font-weight:600'>LATER</span><span style='font-size:44px;font-weight:800;margin-top:10px'>近期</span></div>
    {ev_rows(later, 5, fs=26, pad=8, show_date=True)}
    <div class='side'><i></i><i class='md'></i><i class='lt'></i></div>
   </div>
  </div>
  <div class='foot'><span>點「‹ 返回」回主畫面 ・ <b>{AUTO_BACK_SEC} 秒</b>沒操作自動返回</span>
   <span style='margin-left:auto'>UPD {NOW.strftime('%H:%M')} ｜ CHIAYI CITY | <b>KOBO ARCHIVE</b> DASHBOARD</span></div>
 </div>
</div>"""
    return page(SCHED_CSS, body)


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
            pg.set_content(html_str, wait_until="load")
            pg.wait_for_timeout(300)
            pad = 16  # 點擊區比按鈕外擴一點，手指比較好按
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
var SRC = {main: "dashboard_landscape.png", schedule: "schedule_landscape.png"};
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
  if (name === "schedule") { backTimer = setTimeout(function () { show("main"); }, AUTO_BACK); }
}

function act(a) {
  if (a === "schedule") show("schedule");
  else if (a === "back") show("main");
  else if (a === "refresh") {
    $("msg").style.display = "block";
    // 整頁重新載入，連按鈕位置一起更新
    window.location.replace(window.location.pathname + "?r=" + new Date().getTime() + (cur === "schedule" ? "#schedule" : ""));
  }
}

$("board").onload = function () { $("msg").style.display = "none"; };
$("board").onerror = function () { $("msg").innerHTML = "載入失敗，請重整"; };
window.onresize = fit;
fit();
show(window.location.hash === "#schedule" ? "schedule" : "main", true);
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
        "schedule": (build_schedule(by_day), "schedule_landscape.png", None),
    })
    write_index(zones)
    write_zones_txt(zones)
    print("完成：", json.dumps(zones, ensure_ascii=False))
