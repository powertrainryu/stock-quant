"""#4 자사주 깊이 보기(12-18) — 규칙을 새로 고르는 게 아니라 '왜·어디서' 를 이해하는 분석(시도 수엔 '설명용' 으로만 기록).
  ① 공시 뒤 경과 시간별(0~3·3~6·6~12·12~24개월·없음) 다음 12개월 시장(후보 평균) 대비 성과
  ② 1회 vs 2회+(2년 안) 자사주 회사
  ③ 자사주 회사의 특징: 시총·업종(금융/지주 비중)
  ④ 해마다: 자사주 회사(365일) − 후보 평균, 다음 12개월
  python research/buyback_deep.py → backtest/idea4_deep.md
"""
import statistics as St
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import ablation as AB
import pit_filters as PF
from buyback_test import BAD


def bb_dates(c, d):
    out = []
    for dd, t, _n in PF._between(c, PF._minus(d, 730), d):
        f = t.replace(" ", "")
        if "자기주식취득결정" in f and not any(b in f for b in BAD):
            out.append(dd)
    return out


def months_between(a, b):
    return (int(b[:4]) - int(a[:4])) * 12 + int(b[4:6]) - int(a[4:6])


def main():
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락"}, "D"
    dates, snaps = A.setup()
    idx = {d: i for i, d in enumerate(dates)}
    buck = defaultdict(list); rep = defaultdict(list); year = defaultdict(lambda: defaultdict(list))
    caps = defaultdict(list); fin = defaultdict(int); cnt = defaultdict(int)
    for d, sn in snaps.items():
        i = idx[d]
        if i + 12 >= len(dates):
            continue
        rets = {c: AB.fwd(dates, i, c, 12) for c in sn.passers}
        if len(rets) < 20:
            continue
        avg = St.mean(rets.values())
        for c, r in rets.items():
            ex = (r - avg) * 100
            bd = bb_dates(c, d)
            if bd:
                m = months_between(bd[-1], d)
                k = "0~3개월" if m < 3 else "3~6개월" if m < 6 else "6~12개월" if m < 12 else "12~24개월"
                rep["2회+" if len(bd) >= 2 else "1회"].append(ex)
            else:
                k = "2년 안 없음"
            buck[k].append(ex)
            grp = "자사주(1년)" if bd and months_between(bd[-1], d) < 12 else "그 밖"
            year[d[:4]][grp].append(ex)
            caps[grp].append(sn.univ.get(c, {}).get("cap", 0) / 1e8)
            cnt[grp] += 1
            fin[grp] += A.ind.get(c, "")[:2] in ("64", "65", "66")
    out = ["# #4 자사주 깊이 보기 — 설명용(새 규칙 고르기 아님)", "",
           "값 = 다음 12개월 수익 − 같은 날 후보 평균(%p). 판단일×종목(같은 회사 여러 번 셈).", "",
           "## ① 마지막 자사주 공시 뒤 경과 시간", "", "| 경과 | 건수 | 평균 | 중앙 | 후보 평균 이긴 비율 |", "|---|---|---|---|---|"]
    for k in ("0~3개월", "3~6개월", "6~12개월", "12~24개월", "2년 안 없음"):
        v = buck[k]
        if v:
            out.append(f"| {k} | {len(v):,} | {St.mean(v):+.1f} | {St.median(v):+.1f} | {sum(x > 0 for x in v) / len(v):.0%} |")
    out += ["", "## ② 2년 안 자사주 횟수", "", "| 횟수 | 건수 | 평균 | 중앙 |", "|---|---|---|---|"]
    for k in ("1회", "2회+"):
        v = rep[k]
        out.append(f"| {k} | {len(v):,} | {St.mean(v):+.1f} | {St.median(v):+.1f} |")
    out += ["", "## ③ 특징", "", "| 묶음 | 건수 | 시총 중앙(억) | 금융·지주 비중 |", "|---|---|---|---|"]
    for g in ("자사주(1년)", "그 밖"):
        out.append(f"| {g} | {cnt[g]:,} | {St.median(caps[g]):,.0f} | {fin[g] / cnt[g]:.0%} |")
    out += ["", "## ④ 해마다 (자사주 1년 − 그 밖, 평균 %p)", "", "| 판단 연도 | 자사주 | 그 밖 | 차이 |", "|---|---|---|---|"]
    for y in sorted(year):
        a, b = year[y]["자사주(1년)"], year[y]["그 밖"]
        if a and b:
            out.append(f"| {y} | {St.mean(a):+.1f} | {St.mean(b):+.1f} | {St.mean(a) - St.mean(b):+.1f} |")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea4_deep.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
