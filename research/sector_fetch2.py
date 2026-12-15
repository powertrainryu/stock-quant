"""섹터 검증용 가격 — 네이버 차트 서버에서 직접 받기(수정주가).

FinanceDataReader 도 같은 곳(fchart)에서 받지만, 재부팅 직후처럼 디스크가
느릴 때는 첫 호출마다 내부 모듈을 불러오느라 종목당 25초가 걸렸다.
requests 하나로 직접 받는다. 이미 받은 종목은 건너뛴다.
"""
import re, sys, time
from pathlib import Path
import requests
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

CACHE = config.DATA_DIR / "sector_px"
CACHE.mkdir(exist_ok=True)
URL = "https://fchart.stock.naver.com/sise.nhn"
ITEM = re.compile(r'data="(\d{8})\|[^|]*\|[^|]*\|[^|]*\|([^|]*)\|([^"]*)"')
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0"


def fetch(symbol, name):
    f = CACHE / f"{name}.csv"
    if f.exists():
        return "skip"
    r = S.get(URL, params={"symbol": symbol, "timeframe": "day",
                           "count": 2300, "requestType": 0}, timeout=15)
    rows = [(d, c, v) for d, c, v in ITEM.findall(r.text) if d >= "20180101"]
    if not rows:
        return "empty"
    with f.open("w") as fh:
        fh.write("Date,Close,Volume\n")
        fh.writelines(f"{d},{c},{v or 0}\n" for d, c, v in rows)
    return "ok"


codes = sorted({r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")})
todo = [("KOSPI", "KS11"), ("KOSDAQ", "KQ11")] + [(c, c) for c in codes]
cnt = {"ok": 0, "skip": 0, "empty": 0, "fail": 0}
for i, (sym, name) in enumerate(todo, 1):
    try:
        cnt[fetch(sym, name)] += 1
    except Exception:
        cnt["fail"] += 1
    time.sleep(0.1)
    if i % 400 == 0:
        print(f"  {i}/{len(todo)} {cnt}", flush=True)
print(f"끝 {len(todo)} {cnt}", flush=True)
