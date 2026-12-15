"""분기 실적(매출·영업이익) 전 종목 2018~ — DART fnlttMultiAcnt(100개사씩).

한 번 부르면 이번 기간과 작년 같은 기간이 같이 온다. 접수번호 앞 8자리가
보고서를 낸 날이다. 끊겨도 (연도·보고서) 단위로 이어 받는다.
분기(1Q·반기·3Q)는 3개월 값, 사업보고서는 1년 값 — 둘 다 작년 같은 기간과 견줄 수 있다.
"""
import json, sys, time
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

OUT = config.DATA_DIR / "qfin.csv"
DONE = config.DATA_DIR / "qfin_done.json"
URL = "https://opendart.fss.or.kr/api/fnlttMultiAcnt.json"
REPORTS = [("11013", "1Q"), ("11012", "2Q"), ("11014", "3Q"), ("11011", "4Q")]
SALES = ("매출액", "수익(매출액)", "영업수익", "매출")
OP = ("영업이익", "영업이익(손실)")

codes = sorted({r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")})
cc = {str(r.get("stock_code", "")).strip(): r["corp_code"]
      for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if str(r.get("stock_code", "")).strip()}
corps = [cc[c] for c in codes if c in cc]
batches = [corps[i:i + 100] for i in range(0, len(corps), 100)]
rows = config.read_csv(OUT) if OUT.exists() else []
done = set(json.loads(DONE.read_text())) if DONE.exists() else set()
calls = 0
print(f"회사 {len(corps)} · 묶음 {len(batches)} · 이미 받은 기간 {len(done)}", flush=True)

for year in range(2018, 2027):
    for rc, q in REPORTS:
        key = f"{year}{q}"
        if key in done:
            continue
        got, empty, stop = {}, 0, False
        for b in batches:
            calls += 1
            try:
                body = config.fetch_json(URL, {"crtfc_key": config.get("DART_API_KEY"),
                                               "corp_code": ",".join(b), "bsns_year": str(year),
                                               "reprt_code": rc}, timeout=25)
            except config.FetchFailed as e:
                print(f"  {key} 실패 {e} — 이 기간은 다음에 다시", flush=True)
                stop = True
                break
            st = body.get("status")
            if st == "020":
                print("  일일 한도 — 멈춥니다", flush=True)
                sys.exit(0)
            if st == "013":
                empty += 1
                continue
            for r in body.get("list", []):
                sc = (r.get("stock_code") or "").strip()
                nm = (r.get("account_nm") or "").replace(" ", "")
                kind = "매출" if nm in SALES else ("영익" if nm in OP else None)
                if not sc or not kind:
                    continue
                g = got.setdefault(sc, {})
                # 연결(CFS)이 있으면 연결, 없으면 별도(OFS)
                if g.get(f"{kind}_fs") == "CFS" and r.get("fs_div") != "CFS":
                    continue
                g[f"{kind}_fs"] = r.get("fs_div")
                g[f"{kind}_당기"] = r.get("thstrm_amount", "")
                g[f"{kind}_전기"] = r.get("frmtrm_amount", "")
                g["접수일"] = (r.get("rcept_no") or "")[:8]
            time.sleep(0.1)
        if stop:
            break
        for sc, g in got.items():
            if g.get("영익_당기") is not None and g.get("접수일"):
                rows.append({"종목코드": sc, "연도": year, "보고서": q, "접수일": g["접수일"],
                             "매출_당기": g.get("매출_당기", ""), "매출_전기": g.get("매출_전기", ""),
                             "영익_당기": g.get("영익_당기", ""), "영익_전기": g.get("영익_전기", "")})
        if got:                      # 아직 안 나온 기간(빈 응답)은 끝난 것으로 치지 않는다
            done.add(key)
            config.write_csv(OUT, rows)
            DONE.write_text(json.dumps(sorted(done)))
        print(f"  {key}: {len(got)}개사 (빈 묶음 {empty}) · 누적 {len(rows):,}행 · 호출 {calls}", flush=True)
print(f"끝 — {len(rows):,}행 · 호출 {calls}", flush=True)
