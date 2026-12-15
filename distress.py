"""부실 탐지기(확정판, 2026-11-11) — 전 시장 종목에 점수를 매긴다.

어떻게 정했나 (research/detector_data.py → detector_fit.py → detector_card.py)
  2015~ 부실 상장폐지 회사(사유일 1년·6개월·3개월 전) vs 같은 크기 생존사 vs 그날의 아무 회사.
  공시 제목 423종류·재무·시세 788개 조건을 전부 시험했고, 2021 전으로 고르고 2021~ 로 시험했다.
  · 자료가 낼 수 있는 상한(부스팅 모델) 시험 AUC 0.896 — 이 점수표 0.887. 더 짜내도 거의 안 오른다.
  · 학습·시험 '양쪽' 에서 짝(같은 크기 생존사) 대비 3배 넘게 가른 신호 묶음만 남겼다.

점수표 (시험 2021~, 6개월 전, 폐지 잡음 / 같은 크기 생존사 헛경보 / 아무 회사 헛경보)
  +3  돈 끌어오기 반복   1년 안 유상증자·전환사채 발행·증권발행결과 중 하나가 2건+      58 /  6 / 10 %
  +2  소액공모           1년 안 소액공모(10억 미만 공모) 서류                           27 /  2 /  2
  +2  최대주주 변경       1년 안 최대주주 변경(양수도 계약 포함)                          35 /  7 /  7
  +2  불성실공시          1년 안 불성실공시법인 지정·지정 예고                            29 /  4 /  5
  +2  주총 표 대결        1년 안 의결권 대리행사 권유 2건+ 또는 3년 안 경영권분쟁         45 / 12 / 11
  +1  주식수 급증         6개월 새 상장주식수 +25%                                       21 /  3 /  5
  +1  동전주             최근 60거래일 중 30일+ 종가 1,000원 미만                         27 /  7 /  7
  −3  현금배당            1년 안 현금·현물배당 결정 (망한 회사 1% · 아무 회사 55%)
  문턱  4점+ 주의   잡음 63% · 헛경보 6.5% / 5.1%
        6점+ 위험   잡음 44% · 헛경보 2.6% / 3.8%
  부실 폐지는 한 해 상장사의 0.7% 남짓이라, '위험' 이 떠도 1년 안에 실제 폐지되는 건 13곳 중 1곳 꼴이다
  (기저율의 약 10배). 판정이 아니라 '먼저 들여다볼 목록' 이다.

자료
  공시   DART 공시 목록(전 시장, 날짜 구간) 최근 400일 — DATA_DIR/distress_filings.csv 에 이어 쌓는다
  분쟁   risk_scan 의 risk_signals_raw.csv(경영권분쟁, 3년)
  시세   거래소 Open API 일별(krx_open) — 상장주식수·종가

  python distress.py              # 전 시장 계산 → DATA_DIR/distress.csv
  python distress.py 종목명        # 한 종목 자세히
"""
import sys
import time
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

import config
import krx_open

URL = "https://opendart.fss.or.kr/api/list.json"
FILINGS = config.DATA_DIR / "distress_filings.csv"
OUT = config.DATA_DIR / "distress.csv"
KEEP_DAYS = 400
WANT = {"유상증자결정", "전환사채권발행결정", "증권발행결과", "소액공모공시서류", "소액공모실적보고서",
        "최대주주변경", "최대주주변경을수반하는주식양수도계약체결", "불성실공시법인지정",
        "불성실공시법인지정예고", "의결권대리행사권유참고서류", "현금ㆍ현물배당결정"}
# 무상증자는 점수가 아니라 '주식수 급증' 을 가려 내는 데만 쓴다(11-26 알테오젠: 7월 무상증자로
# 주식수 6개월 +30% 가 희석 신호로 잡혔다 — 무상증자는 지분이 줄지 않는다).
# 학습 때 없던 종류라 점수표에는 넣지 않는다.
BONUS = {"무상증자결정", "유무상증자결정"}
WANT |= BONUS
CAUTION, DANGER = 4, 6


def norm_title(t: str) -> str | None:
    """research/detector_data.norm_title 과 같아야 한다(학습 때와 같은 이름으로 센다)."""
    import re
    import risk_scan as rs
    if rs.is_amendment(t) or "첨부" in t:
        return None
    t = re.sub(r"\[[^\]]*\]", "", t).strip()
    m = re.match(r"(주요사항보고서|증권신고서|투자설명서|기타)\((.+)\)$", t)
    if m:
        t = m.group(2)
    t = re.sub(r"\(.*?\)", "", t)
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"\d{4}\.\d{2}", "", t)
    return t[:30] or None


def fetch(bgn: date, end: date, want: set[str] = WANT, ty: str | None = None) -> list[dict] | None:
    """[bgn, end] 전 시장 공시 중 want 만. 한 페이지라도 못 받으면 None(반쪽 저장 금지).
    ty 를 주면 그 공시유형(B=주요사항보고)만 받는다 — 한 종류만 메울 때 쪽수를 줄인다."""
    out, d = [], bgn
    while d <= end:
        e = min(d + timedelta(days=29), end)
        for cls in ("Y", "K"):
            page = 1
            while True:
                q = {"crtfc_key": config.get("DART_API_KEY"),
                     "bgn_de": d.strftime("%Y%m%d"), "end_de": e.strftime("%Y%m%d"),
                     "corp_cls": cls, "page_no": page, "page_count": 100}
                if ty:
                    q["pblntf_ty"] = ty
                try:
                    b = config.fetch_json(URL, q)
                except config.FetchFailed as ex:
                    print(f"  {d}~{e} {cls} {page}쪽 실패 ({ex})")
                    return None
                if b.get("status") == "013":
                    break
                if b.get("status") != "000":
                    print(f"  DART 오류 {b.get('status')} {b.get('message')}")
                    return None
                for it in b.get("list", []):
                    k = norm_title((it.get("report_nm") or "").strip())
                    if k in want and it.get("stock_code"):
                        out.append({"접수번호": it.get("rcept_no", ""), "일자": it.get("rcept_dt", ""),
                                    "종목코드": it["stock_code"], "종목명": it.get("corp_name", ""), "종류": k})
                if page >= b.get("total_page", 1):
                    break
                page += 1
                time.sleep(0.05)
        print(f"  공시 {d}~{e} 누적 {len(out):,}건", flush=True)
        d = e + timedelta(days=1)
    return out


def update_filings() -> list[dict]:
    rows = config.read_csv(FILINGS) if FILINGS.exists() else []
    today = date.today()
    oldest_need = today - timedelta(days=KEEP_DAYS)
    if rows:
        newest = datetime.strptime(max(r["일자"] for r in rows), "%Y%m%d").date()
        oldest = datetime.strptime(min(r["일자"] for r in rows), "%Y%m%d").date()
        spans = [(newest - timedelta(days=2), today)]
        if oldest > oldest_need + timedelta(days=5):
            spans.append((oldest_need, oldest))
    else:
        spans = [(oldest_need, today)]
    seen = {r["접수번호"] for r in rows}
    for b, e in spans:
        got = fetch(b, e)
        if got is None:
            print("  공시를 다 못 받았다 — 지난 자료로 계산한다")
            continue
        rows += [r for r in got if r["접수번호"] not in seen]
        seen |= {r["접수번호"] for r in got}
    # 무상증자는 11-26 에 추가한 종류라 그 전 구간이 비어 있다. 한 번만 주요사항보고(B)로 400일을 메운다.
    # 받아 온 게 0건이어도 표시를 남겨야 매일 다시 메우지 않는다.
    mark = config.DATA_DIR / ".distress_bonus_backfilled"
    if not mark.exists():
        got = fetch(oldest_need, today, BONUS, "B")
        if got is None:
            print("  무상증자 이력을 다 못 받았다 — 다음 실행 때 다시 메운다")
        else:
            rows += [r for r in got if r["접수번호"] not in seen]
            seen |= {r["접수번호"] for r in got}
            mark.write_text(f"{today} {len(got)}건\n")
            print(f"  무상증자 이력 메움 {len(got)}건")
    cut = oldest_need.strftime("%Y%m%d")
    rows = sorted((r for r in rows if r["일자"] >= cut), key=lambda r: r["일자"])
    config.write_csv(FILINGS, rows)
    return rows


def recent_days(n: int) -> list[tuple[str, dict]]:
    out, d = [], date.today() - timedelta(days=1)
    while len(out) < n and d > date.today() - timedelta(days=n * 2 + 30):
        if d.weekday() < 5:
            rows = krx_open.day_rows(d.strftime("%Y%m%d"))
            if rows:
                out.append((d.strftime("%Y%m%d"), rows))
        d -= timedelta(days=1)
    return out[::-1]


def score_all(filings: list[dict]) -> list[dict]:
    days = recent_days(60)
    last_day, last = days[-1]
    _, m6 = krx_open.nearest((datetime.strptime(last_day, "%Y%m%d") - timedelta(days=182)).strftime("%Y%m%d"))
    asof = datetime.strptime(last_day, "%Y%m%d")
    c1 = (asof - timedelta(days=365)).strftime("%Y%m%d")
    c6 = (asof - timedelta(days=182)).strftime("%Y%m%d")
    cnt = defaultdict(Counter)
    bonus6 = set()          # 6개월 안 무상증자 — 주식수 급증을 희석으로 세지 않는다
    for r in filings:
        if c1 <= r["일자"] <= last_day:
            cnt[r["종목코드"]][r["종류"]] += 1
        if r["종류"] in BONUS and c6 <= r["일자"] <= last_day:
            bonus6.add(r["종목코드"])
    c3 = (asof - timedelta(days=365 * 3)).strftime("%Y%m%d")
    fight = {r["종목코드"] for r in config.read_csv(config.DATA_DIR / "risk_signals_raw.csv")
             if r.get("키워드") == "경영권분쟁" and c3 <= r["일자"] <= last_day and r.get("종목코드")}
    out = []
    for code, v in last.items():
        if code[-1] != "0" or "스팩" in v["name"]:
            continue
        k = cnt.get(code, Counter())
        pts, why = 0, []
        n_raise = max(k["유상증자결정"], k["전환사채권발행결정"], k["증권발행결과"])
        if n_raise >= 2:
            pts += 3; why.append(f"돈 끌어오기 반복(유증{k['유상증자결정']}·CB{k['전환사채권발행결정']}·발행결과{k['증권발행결과']})")
        if k["소액공모공시서류"] + k["소액공모실적보고서"]:
            pts += 2; why.append("소액공모")
        if k["최대주주변경"] + k["최대주주변경을수반하는주식양수도계약체결"]:
            pts += 2; why.append("최대주주 변경")
        if k["불성실공시법인지정"] + k["불성실공시법인지정예고"]:
            pts += 2; why.append("불성실공시")
        if k["의결권대리행사권유참고서류"] >= 2 or code in fight:
            pts += 2; why.append("주총 표 대결" if k["의결권대리행사권유참고서류"] >= 2 else "경영권분쟁(3년)")
        o = m6.get(code)
        if o and o["shares"] > 0 and v["shares"] / o["shares"] - 1 >= 0.25:
            g = (v["shares"] / o["shares"] - 1) * 100
            if code in bonus6:
                why.append(f"주식수 6개월 +{g:.0f}%(무상증자 — 점수 제외)")
            else:
                pts += 1; why.append(f"주식수 6개월 +{g:.0f}%")
        coin = sum(1 for _, rows in days if 0 < rows.get(code, {}).get("close", 0) < 1000)
        if coin >= 30:
            pts += 1; why.append(f"동전주 {coin}/60일")
        if k["현금ㆍ현물배당결정"]:
            pts -= 3; why.append("현금배당(−3)")
        out.append({"종목코드": code, "종목명": v["name"], "시장": krx_open.MK_KO[v["mk"]], "기준일": last_day,
                    "시총억": round(v["cap"] / 1e8), "부실점수": pts,
                    "부실등급": "위험" if pts >= DANGER else ("주의" if pts >= CAUTION else "정상"),
                    "근거": " · ".join(why)})
    out.sort(key=lambda r: (-r["부실점수"], r["시총억"]))
    return out


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    filings = update_filings()
    rows = score_all(filings)
    config.write_csv(OUT, rows)
    if args:
        q = args[0].replace(" ", "")
        for r in rows:
            if q in r["종목명"].replace(" ", "") or q == r["종목코드"]:
                print(r)
        return
    n = Counter(r["부실등급"] for r in rows)
    print(f"부실 탐지 · 기준일 {rows[0]['기준일']} · {len(rows)}종목 — 위험 {n['위험']} · 주의 {n['주의']} · 정상 {n['정상']}")
    for r in rows[:15]:
        print(f"  {r['부실점수']:>2}점 {r['부실등급']}  {r['종목명'][:12]:<14}{r['시총억']:>7,}억  {r['근거']}")
    print(f"→ {OUT}")


if __name__ == "__main__":
    main()
