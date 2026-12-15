"""상장폐지 종목 가격 — 네이버 차트는 폐지 종목의 과거도 준다(셀리버리 2018-11~2025-03 확인).

corp_codes 에 종목코드가 남아 있는데 지금 상장 목록(sectors.csv)에 없는 것이 대상.
2018년 이전 폐지는 빈 결과 → 건너뜀. DATA_DIR/delisted_px 에 같은 형식으로 둔다.
"""
import re, sys, time
from pathlib import Path
import requests
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

OUT = config.DATA_DIR / "delisted_px"
OUT.mkdir(exist_ok=True)
URL = "https://fchart.stock.naver.com/sise.nhn"
ITEM = re.compile(r'data="(\d{8})\|[^|]*\|[^|]*\|[^|]*\|([^|]*)\|([^"]*)"')
S = requests.Session(); S.headers["User-Agent"] = "Mozilla/5.0"
cur = {r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
codes = sorted({str(r["stock_code"]).strip() for r in config.read_csv(config.DATA_DIR / "corp_codes.csv")
                if str(r.get("stock_code", "")).strip() and str(r["stock_code"]).strip() not in cur})
cnt = {"ok": 0, "old": 0, "fail": 0, "skip": 0}
for i, c in enumerate(codes, 1):
    f = OUT / f"{c}.csv"
    if f.exists():
        cnt["skip"] += 1; continue
    try:
        t = S.get(URL, params={"symbol": c, "timeframe": "day", "count": 2300, "requestType": 0}, timeout=15).text
        rows = [(d, p, v) for d, p, v in ITEM.findall(t) if d >= "20180101"]
        if not rows:
            cnt["old"] += 1
        else:
            f.write_text("Date,Close,Volume\n" + "".join(f"{d},{p},{v or 0}\n" for d, p, v in rows))
            cnt["ok"] += 1
    except Exception:
        cnt["fail"] += 1
    time.sleep(0.1)
    if i % 300 == 0:
        print(f"  {i}/{len(codes)} {cnt}", flush=True)
print(f"끝 {len(codes)} {cnt}", flush=True)
