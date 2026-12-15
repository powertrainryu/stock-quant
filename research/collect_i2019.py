"""진짜 표본 외 검증용(규칙을 고를 때 안 본 기간): 2019-01~2021-12 유가·코스닥 거래소공시(I) 제목 수집(최대주주변경·전환청구 등).

재시도 루프 없음 — 한도초과(020)나 연속 실패 3회면 그 자리에서 멈추고
받은 만큼 저장한다.
"""
import sys, time, datetime as dt
sys.path.insert(0, str(__import__("pathlib").Path.home() / ".side/app"))
import config, risk_scan

URL = "https://opendart.fss.or.kr/api/list.json"
OUT = config.DATA_DIR / "titles_I_2019.csv"
BGN, END = dt.date(2019, 1, 1), dt.date(2021, 12, 31)

rows, seen, fails, streak, calls = [], set(), [], 0, 0
stop = False
d = BGN
while d <= END and not stop:
    e = min(d + dt.timedelta(days=29), END)
    for cls, mk in (("Y", "유가"), ("K", "코스닥")):
        for ty in ("I",):
            page, n0 = 1, len(rows)
            while True:
                calls += 1
                try:
                    body = config.fetch_json(URL, {
                        "crtfc_key": config.get("DART_API_KEY"),
                        "bgn_de": d.strftime("%Y%m%d"), "end_de": e.strftime("%Y%m%d"),
                        "corp_cls": cls, "pblntf_ty": ty,
                        "page_no": page, "page_count": 100})
                except config.FetchFailed as ex:
                    fails.append(f"{d}/{mk}/{ty}/p{page}: {ex}")
                    streak += 1
                    break
                s = body.get("status")
                if s == "013":
                    break
                if s != "000":
                    fails.append(f"{d}/{mk}/{ty}: {s} {body.get('message')}")
                    streak += 1
                    if s == "020":          # 일일 한도 — 더 두드리지 않는다
                        stop = True
                    break
                streak = 0
                for it in body.get("list", []):
                    t = " ".join((it.get("report_nm") or "").split())
                    if risk_scan.is_amendment(t):
                        continue
                    rc = it.get("rcept_no", "")
                    if rc in seen:
                        continue
                    seen.add(rc)
                    rows.append({"접수번호": rc, "일자": it.get("rcept_dt", ""),
                                 "종목명": it.get("corp_name", "").strip(),
                                 "종목코드": it.get("stock_code", ""),
                                 "시장": mk, "유형": ty, "제목": t})
                if page >= body.get("total_page", 1):
                    break
                page += 1
                time.sleep(0.1)
            print(f"  {d}~{e} {mk} {ty} +{len(rows)-n0:,}건", flush=True)
            if streak >= 3:
                stop = True
            if stop:
                break
        if stop:
            break
    d = e + dt.timedelta(days=1)

config.write_csv(OUT, rows)
print(f"\n저장 {OUT.name} {len(rows):,}건 · 호출 {calls:,}회 · 실패 {len(fails)}건"
      + (" · 중단됨" if stop else ""))
for f in fails[:10]:
    print("  실패:", f)
