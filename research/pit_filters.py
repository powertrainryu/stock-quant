"""실전 선정의 '빼는 조건' 을 과거 판단일 기준으로 재현(12-17 형 리뷰: 백테스트와 실전 조건 맞추기).

recommend.py 와 같은 것
  경고 공시   판단일 전 90일 안 전환사채·유상증자·전환청구권행사·최대주주변경(final_test.WARN, NOT_BAD 제외)
  이익률 급락 판단일 전 120일 안 낸 최근 분기, 영업이익률 개선폭이 그 시즌 하위 10%(qfin.csv, 2018-04~ 만 있음)
  부실 점수   distress.py 점수표 — 1년 안 공시 횟수 + 6개월 주식수 + 동전주(판단일 종가로 근사) − 현금배당. 4점+ 제외
빠진 것(자료 없음): 주총 표 대결(의결권 대리행사 권유·경영권분쟁) +2 · 상장유지요건(시총미달). 동전주는 '60일 중 30일'
  대신 판단일·한 달 전 종가 둘 다 1,000원 미만으로 근사.
공시는 접수일 '다음 날' 부터 쓴다(그날 장 마감 뒤 접수 대비) — 판단일 당일 공시는 안 본다.
"""
import csv
import sys
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
from bisect import bisect_left
from collections import defaultdict
from datetime import datetime, timedelta
import config
import distress
import recommend   # 경고 공시 판정은 실전 함수(rule_of) 그대로 — 띄어쓰기 지우고 BAD/NOT_BAD

_T = None


def _titles():
    global _T
    if _T is None:
        by = defaultdict(list)
        p = config.DATA_DIR / "titles_bci.csv"
        for r in csv.DictReader(open(p, encoding="utf-8")):
            c = (r["종목코드"] or "").strip()
            if c:
                by[c].append((r["일자"], r["제목"], distress.norm_title(r["제목"]) or ""))
        for c in by:                              # 같은 날 같은 공시(이름 정규화 기준)는 한 번만 센다
            by[c] = sorted(set(by[c]))
        _T = by
    return _T


def _between(c, a, b):
    """a <= 일자 < b — 실전처럼 a(=판단일-N일) 포함, b(판단일) 당일은 빼고 다음 날부터."""
    xs = _titles().get(c, [])
    i = bisect_left(xs, (a,))
    out = []
    while i < len(xs) and xs[i][0] < b:
        out.append(xs[i]); i += 1
    return out


def _minus(d, n):
    return (datetime.strptime(d, "%Y%m%d") - timedelta(days=n)).strftime("%Y%m%d")


COVER = "20160101"          # titles_bci 시작 — 이보다 앞을 봐야 하면 '모름'


def warned(c, d):
    """실전과 같은 90일. 실전은 판단일 당일 공시도 보지만(저녁에 돌므로) 여기선 다음 날부터 — 보수적."""
    return any(recommend.is_bad(t) for _, t, _n in _between(c, _minus(d, 90), d))


def distress_pts(c, d, row_now, row_6m, row_1m):
    k = defaultdict(int)
    for _, _t, n in _between(c, _minus(d, 365), d):
        k[n] += 1
    bonus6 = any(n in distress.BONUS for _, _t, n in _between(c, _minus(d, 182), d))
    pts = 0
    if max(k["유상증자결정"], k["전환사채권발행결정"], k["증권발행결과"]) >= 2:
        pts += 3
    if k["소액공모공시서류"] + k["소액공모실적보고서"]:
        pts += 2
    if k["최대주주변경"] + k["최대주주변경을수반하는주식양수도계약체결"]:
        pts += 2
    if k["불성실공시법인지정"] + k["불성실공시법인지정예고"]:
        pts += 2
    if row_6m and row_6m.get("shares", 0) > 0 and row_now["shares"] / row_6m["shares"] - 1 >= 0.25 and not bonus6:
        pts += 1
    if 0 < row_now["close"] < 1000 and row_1m and 0 < row_1m.get("close", 0) < 1000:
        pts += 1
    if k["현금ㆍ현물배당결정"]:
        pts -= 3
    return pts


_Q = None


def _qrows():
    """종목 → [(접수일, 그 시즌 경계 이하인가)] — 실전(recommend.py)과 같게: 시즌 표본 300곳+면 하위 10% 값,
    적으면 과거 경계 -14%p. qfin 은 2018-04 부터라 그 전 판단일은 '모름'."""
    global _Q
    if _Q is None:
        from turn_test import num
        rows, season = defaultdict(list), defaultdict(list)
        for r in config.read_csv(config.DATA_DIR / "qfin.csv"):
            s1, s0, o1, o0 = (num(r[k]) for k in ("매출_당기", "매출_전기", "영익_당기", "영익_전기"))
            if None in (o1, o0) or not s1 or not s0 or s1 <= 0 or s0 <= 0:
                continue
            season[r["연도"] + r["보고서"]].append((r["종목코드"], r["접수일"], o1 / s1 * 100 - o0 / s0 * 100))
        for es in season.values():
            vals = sorted(e[2] for e in es)
            cut = vals[len(vals) // 10] if len(vals) >= 300 else recommend.MARGIN_CUT
            for c, d, v in es:
                rows[c].append((d, v <= cut))
        for c in rows:
            rows[c].sort()
        _Q = rows
    return _Q


QCOVER = "20180416"


def margin_drop(c, d):
    """True/False, 자료가 덮지 못하는 판단일이면 None('모름' — 안전으로 치지 않고 따로 센다)."""
    if _minus(d, 120) < QCOVER:
        return None
    return any(flag for q, flag in _qrows().get(c, []) if _minus(d, 120) <= q < d)
