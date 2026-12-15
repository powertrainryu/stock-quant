"""섹터 검증용 — 전 종목 수정주가(네이버, FinanceDataReader) 2018~ 받기.

KRX 는 막혀 있어 업종지수를 못 받는다. 종목 가격으로 업종 수익률을 직접 만든다.
캐시는 OneDrive 밖(DATA_DIR/sector_px). 이미 받은 종목은 건너뛴다.
"""
import sys, time, warnings
from pathlib import Path
warnings.filterwarnings("ignore")
sys.path.insert(0, str(Path.home() / ".side/app"))
import config
import FinanceDataReader as fdr

CACHE = config.DATA_DIR / "sector_px"
CACHE.mkdir(exist_ok=True)
START, END = "2018-01-01", "2026-09-14"

codes = sorted({r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")})
todo = ["KS11", "KQ11"] + codes
ok = fail = skip = 0
for i, c in enumerate(todo, 1):
    f = CACHE / f"{c}.csv"
    if f.exists():
        skip += 1
        continue
    try:
        df = fdr.DataReader(c, START, END)
        if df.empty:
            fail += 1
            continue
        df = df[[k for k in ("Close", "Volume") if k in df.columns]]
        df.index = df.index.strftime("%Y%m%d")
        df.to_csv(f)
        ok += 1
    except Exception:
        fail += 1
    time.sleep(0.12)
    if i % 300 == 0:
        print(f"  {i}/{len(todo)} 받음 {ok} · 실패 {fail} · 건너뜀 {skip}", flush=True)
print(f"끝 — 대상 {len(todo)} · 받음 {ok} · 실패 {fail} · 건너뜀 {skip}", flush=True)
