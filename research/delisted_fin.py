"""상장폐지 종목의 연간 실적(사업보고서) 2018~2025 — DART fnlttMultiAcnt.

qfin.csv 와 같은 칸으로 DATA_DIR/qfin_delisted.csv 에 둔다(보고서 = 4Q).
"""
import sys, time
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

OUT = config.DATA_DIR / "qfin_delisted.csv"
URL = "https://opendart.fss.or.kr/api/fnlttMultiAcnt.json"
SALES = ("매출액", "수익(매출액)", "영업수익", "매출")
OP = ("영업이익", "영업이익(손실)")
cur = {r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
corps = [r["corp_code"] for r in config.read_csv(config.DATA_DIR / "corp_codes.csv")
         if str(r.get("stock_code", "")).strip() and str(r["stock_code"]).strip() not in cur]
batches = [corps[i:i + 100] for i in range(0, len(corps), 100)]
rows, calls = [], 0
for year in range(2018, 2026):
    got = {}
    for b in batches:
        calls += 1
        try:
            body = config.fetch_json(URL, {"crtfc_key": config.get("DART_API_KEY"), "corp_code": ",".join(b),
                                           "bsns_year": str(year), "reprt_code": "11011"}, timeout=25)
        except config.FetchFailed as e:
            print(f"  {year} 실패 {e}", flush=True); continue
        if body.get("status") == "020":
            print("  일일 한도 — 멈춥니다", flush=True); break
        for r in body.get("list", []):
            sc = (r.get("stock_code") or "").strip()
            nm = (r.get("account_nm") or "").replace(" ", "")
            kind = "매출" if nm in SALES else ("영익" if nm in OP else None)
            if not sc or not kind:
                continue
            g = got.setdefault(sc, {})
            if g.get(f"{kind}_fs") == "CFS" and r.get("fs_div") != "CFS":
                continue
            g[f"{kind}_fs"] = r.get("fs_div")
            g[f"{kind}_당기"], g[f"{kind}_전기"] = r.get("thstrm_amount", ""), r.get("frmtrm_amount", "")
            g["접수일"] = (r.get("rcept_no") or "")[:8]
        time.sleep(0.1)
    for sc, g in got.items():
        if g.get("영익_당기") is not None and g.get("접수일"):
            rows.append({"종목코드": sc, "연도": year, "보고서": "4Q", "접수일": g["접수일"],
                         "매출_당기": g.get("매출_당기", ""), "매출_전기": g.get("매출_전기", ""),
                         "영익_당기": g.get("영익_당기", ""), "영익_전기": g.get("영익_전기", "")})
    print(f"  {year}: {len(got)}개사 · 호출 {calls}", flush=True)
config.write_csv(OUT, rows)
print(f"끝 — {len(rows):,}행", flush=True)
