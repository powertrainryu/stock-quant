"""종목별 표준산업분류 코드(DART company.json) → DATA_DIR/induty.csv.

KRX 업종 26개는 반도체·2차전지·전자부품을 '전기전자' 하나로 묶는다. 표준산업
분류 앞 세 자리로 묶으면 '반도체 제조', '선박 건조' 처럼 실제 섹터에 가깝다.
중간에 끊겨도 이어서 받는다. 한도초과(020)면 즉시 멈춘다.
"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

OUT = config.DATA_DIR / "induty.csv"
URL = "https://opendart.fss.or.kr/api/company.json"
done = {r["종목코드"]: r for r in config.read_csv(OUT)} if OUT.exists() else {}
cc = {str(r.get("stock_code", "")).strip(): r["corp_code"]
      for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if str(r.get("stock_code", "")).strip()}
codes = sorted({r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")})
todo = [c for c in codes if c not in done and c in cc]
print(f"대상 {len(codes)} · 이미 {len(done)} · 받을 것 {len(todo)} · corp_code 없음 {sum(1 for c in codes if c not in cc)}", flush=True)
fail = 0
for i, c in enumerate(todo, 1):
    try:
        b = config.fetch_json(URL, {"crtfc_key": config.get("DART_API_KEY"), "corp_code": cc[c]}, timeout=15)
    except config.FetchFailed:
        fail += 1
        continue
    if b.get("status") == "020":
        print("  일일 한도 — 멈춥니다", flush=True)
        break
    if b.get("status") == "000":
        done[c] = {"종목코드": c, "종목명": b.get("stock_name") or b.get("corp_name", ""),
                   "업종코드": b.get("induty_code", "")}
    if i % 300 == 0:
        config.write_csv(OUT, list(done.values()))
        print(f"  {i}/{len(todo)} · 실패 {fail}", flush=True)
    time.sleep(0.05)
config.write_csv(OUT, list(done.values()))
print(f"끝 — {len(done)}종목 · 실패 {fail}", flush=True)
