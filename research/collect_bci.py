"""백테스트용 과거 공시 제목 — 2016-01 ~ 어제, 유가·코스닥, 주요사항(B)·발행(C)·거래소(I) (12-17).

실전 선정(recommend.py)의 '경고 공시'·'부실 점수' 를 그때 시점 그대로 재현하려고 모은다.
창(29일)마다 끝나면 바로 이어 쓰고 done 목록에 적는다 → 끊겨도 이어서. 한도초과(020)·연속 실패 3회면 멈춤.
  python research/collect_bci.py   → DATA_DIR/titles_bci.csv (+ titles_bci.done)
"""
import csv, sys, time, datetime as dt
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config, risk_scan

URL = "https://opendart.fss.or.kr/api/list.json"
OUT = config.DATA_DIR / "titles_bci.csv"
DONE = config.DATA_DIR / "titles_bci.done"
BGN, END = dt.date(2016, 1, 1), dt.date.today() - dt.timedelta(days=1)
F = ["접수번호", "일자", "종목명", "종목코드", "시장", "유형", "제목"]

done = set(DONE.read_text().split()) if DONE.exists() else set()
new = not OUT.exists()
fo = open(OUT, "a", newline="", encoding="utf-8")
w = csv.DictWriter(fo, fieldnames=F)
if new:
    w.writeheader()
calls, streak, stop, total = 0, 0, False, 0
d = BGN
while d <= END and not stop:
    e = min(d + dt.timedelta(days=29), END)
    for cls, mk in (("Y", "유가"), ("K", "코스닥")):
        for ty in ("B", "C", "I"):
            key = f"{d:%Y%m%d}-{cls}-{ty}"
            if key in done:
                continue
            page, got, ok = 1, [], True
            while True:
                calls += 1
                try:
                    body = config.fetch_json(URL, {"crtfc_key": config.get("DART_API_KEY"),
                                                   "bgn_de": f"{d:%Y%m%d}", "end_de": f"{e:%Y%m%d}",
                                                   "corp_cls": cls, "pblntf_ty": ty, "page_no": page, "page_count": 100})
                except config.FetchFailed as ex:
                    print("  실패", key, ex, flush=True); streak += 1; ok = False; break
                s = body.get("status")
                if s == "013":
                    break
                if s != "000":
                    print("  상태", key, s, body.get("message"), flush=True); streak += 1; ok = False
                    if s == "020":
                        stop = True
                    break
                streak = 0
                for it in body.get("list", []):
                    t = " ".join((it.get("report_nm") or "").split())
                    if risk_scan.is_amendment(t):
                        continue
                    got.append({"접수번호": it.get("rcept_no", ""), "일자": it.get("rcept_dt", ""),
                                "종목명": it.get("corp_name", "").strip(), "종목코드": it.get("stock_code", ""),
                                "시장": mk, "유형": ty, "제목": t})
                if page >= body.get("total_page", 1):
                    break
                page += 1
                time.sleep(0.1)
            if ok:
                w.writerows(got); fo.flush()
                with open(DONE, "a") as fd:
                    fd.write(key + "\n")
                total += len(got)
            if streak >= 3:
                stop = True
            if stop:
                break
        if stop:
            break
    print(f"  {d}~{e} 누적 +{total:,}건 · 호출 {calls:,}", flush=True)
    d = e + dt.timedelta(days=1)
fo.close()
print(f"끝: +{total:,}건 · 호출 {calls:,}" + (" · 중단(다시 돌리면 이어서)" if stop else ""), flush=True)
