"""내부자(임원·주요주주) 소유 변동 전 종목 — DART elestock.json, 회사당 1회.

API 에는 장내/장외·스톡옵션 구분이 없다(그건 본문에 있다). 2,600곳 본문을 읽는 건
무리라 우선 이 수준으로 검증하고, 효과가 보이면 그때 더 판다.
끊겨도 이어받는다(done 파일). 한도초과(020)면 즉시 멈춘다.
"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

OUT = config.DATA_DIR / "insiders_hist.csv"
DONE = config.DATA_DIR / "insiders_hist_done.json"
URL = "https://opendart.fss.or.kr/api/elestock.json"
SINCE = "2018-01-01"

cur = {r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
cc = {str(r["stock_code"]).strip(): r["corp_code"]
      for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if str(r.get("stock_code", "")).strip()}
codes = sorted(c for c in cc if c in cur)
rows = config.read_csv(OUT) if OUT.exists() else []
done = set(json.loads(DONE.read_text())) if DONE.exists() else set()
todo = [c for c in codes if c not in done]
print(f"대상 {len(codes)} · 이미 {len(done)} · 받을 것 {len(todo)}", flush=True)

fail = 0
for i, c in enumerate(todo, 1):
    try:
        b = config.fetch_json(URL, {"crtfc_key": config.get("DART_API_KEY"), "corp_code": cc[c]}, timeout=20)
    except config.FetchFailed:
        fail += 1
        continue
    st = b.get("status")
    if st == "020":
        print("  일일 한도 — 멈춥니다", flush=True)
        break
    if st == "000":
        for r in b.get("list", []):
            d = (r.get("rcept_dt") or "").replace("-", "")
            if d and d >= SINCE.replace("-", ""):
                rows.append({"종목코드": c, "접수일": d, "보고자": r.get("repror", ""),
                             "등기": r.get("isu_exctv_rgist_at", ""), "직위": r.get("isu_exctv_ofcps", ""),
                             "주요주주": r.get("isu_main_shrholdr", ""),
                             "소유주식수": (r.get("sp_stock_lmp_cnt") or "").replace(",", ""),
                             "증감": (r.get("sp_stock_lmp_irds_cnt") or "").replace(",", "")})
    done.add(c)
    if i % 200 == 0:
        config.write_csv(OUT, rows)
        DONE.write_text(json.dumps(sorted(done)))
        print(f"  {i}/{len(todo)} · 누적 {len(rows):,}행 · 실패 {fail}", flush=True)
    time.sleep(0.05)
config.write_csv(OUT, rows)
DONE.write_text(json.dumps(sorted(done)))
print(f"끝 — {len(rows):,}행 · 회사 {len(done)} · 실패 {fail}", flush=True)
