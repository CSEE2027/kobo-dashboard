# kobo-dashboard

Kobo Libra H2O 桌曆（KOBO ARCHIVE DASHBOARD）。GitHub Actions 每小時產圖，Kobo 瀏覽器開 `index.html` 顯示。

## 畫面（v3 極簡顆粒系列）
- **首頁** `dashboard_landscape.png`：日期、天氣四格、月曆（只用橫條標示有行程的日子，不顯示內容）
- **天氣** `weather_landscape.png`：今天詳細資料＋未來三天（顆粒越深越可能下雨）
- **我的行程** `schedule_landscape.png`：今日、明日、近期（第 3～8 天）
- `dashboard_portrait.png`：未旋轉的首頁，方便在電腦上預覽
- `zones.txt`：三頁頁尾按鈕的點擊範圍，Kobo 端腳本使用
- 字型：`fonts/Archivo-VariableFont.ttf`（SIL OFL，見 `fonts/OFL.txt`）＋系統的 Noto Sans CJK

## 按鈕（在 Kobo 上點）
| 位置 | 動作 |
|---|---|
| 主畫面右下「我的行程 ▶」 | 切到行程頁 |
| 主畫面左下「↻ 重整」 | 重新載入最新圖片 |
| 行程頁左上「‹ 返回」 | 回主畫面 |
| 行程頁右上「↻」 | 重新載入最新圖片 |

行程頁 60 秒沒操作會自動回主畫面；頁面每小時自動重整一次。

> 「重整」只會抓 GitHub 上最新的圖，資料本身由 Actions 每小時更新。

## 設定
- `ICAL_URL`（Secret）：一行一個日曆，格式 `標籤|iCal網址`，例如 `CS|https://...`
- `ROTATE`（環境變數，預設 90）：圖片旋轉角度。若 Kobo 上畫面上下顛倒，改成 270

## 本地測試
```bash
pip install -r requirements.txt
python -m playwright install chromium
DEMO=1 python generate.py   # 用範例資料產圖
```

按鈕位置在產圖時自動量測並寫進 `index.html`，改版面不用手動調座標。
