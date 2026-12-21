"""텐배거 찾아보기 1단계 — 설명용(12-21). 2017-04 ~ 판단일마다 그 뒤 3년 안 최고 10배 / 1년 안 2배 오른 종목이 몇이었고,
오르기 '직전' 판단일에 어떤 모습이었나(시총·PER·매출 증가·영업이익 변화·흑자 여부·우리 후보였나).
⚠ 결과를 보고 규칙을 만들면 과최적화 — 여기서 나온 공통점은 2단계에서 앞 기간으로만 고르고 뒤 기간으로 검증한다.
  python research/tenbagger_scan.py → backtest/tenbagger_scan.md"""
import json
import statistics as St
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import config

CORP = {str(r["stock_code"]).zfill(6): r["corp_code"] for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}


def fin(y, _c={}):
    if y not in _c:
        p = config.DATA_DIR / "regime_wide" / f"fin_{y}.json"
        _c[y] = json.loads(p.read_text()) if p.exists() else {}
    return _c[y]


def peak_mult(dates, i, c, months):
    """i 판단일 종가 대비 그 뒤 months 달 안 판단일 종가 최고 배수(분할은 시총으로 보정)."""
    a = T.R.day(dates[i]).get(c)
    if not a or a["cap"] <= 0:
        return None
    best = 1.0
    for j in range(i + 1, min(i + months, len(dates) - 1) + 1):
        b = T.R.day(dates[j]).get(c)
        if b:
            sh = b["shares"] / max(a["shares"], 1)
            m = b["close"] / a["close"] * (sh if 0.6 * sh <= a["close"] / max(b["close"], 1) * 1 <= 1.6 * sh and sh >= 1.9 else 1)
            best = max(best, m)
    return best


def feat(c, d, v):
    fy = T.fy_of(d)
    f1, f0 = fin(fy).get(CORP.get(c, ""), {}), fin(fy - 1).get(CORP.get(c, ""), {})
    n, s1, s0, o1, o0 = f1.get("당기순이익"), f1.get("매출액"), f0.get("매출액"), f1.get("영업이익"), f0.get("영업이익")
    return {"cap": v["cap"] / 1e8, "per": v["cap"] / n if n and n > 0 else None,
            "sg": (s1 / s0 - 1) * 100 if s1 and s0 and s0 > 0 else None,
            "turn": bool(o1 is not None and o0 is not None and o0 <= 0 < o1),
            "opup": bool(o1 and o0 and o0 > 0 and o1 > 2 * o0), "profit": bool(n and n > 0)}


def main():
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락", "부실"}, "D"
    dates, snaps = A.setup()
    groups = defaultdict(list)
    seen10 = set()
    for i, d in enumerate(dates[:-1]):
        if i % 6:                       # 반년마다만(계산 시간)
            continue
        sn = snaps[d]
        for c, v in sn.univ.items():
            m3 = peak_mult(dates, i, c, 36)
            if m3 is None:
                continue
            f = feat(c, d, v) | {"cand": c in set(sn.passers), "name": v.get("name", c), "d": d}
            if m3 >= 10:
                groups["10배(3년 안)"].append(f); seen10.add((f["name"]))
            elif m3 >= 3:
                groups["3~10배(3년 안)"].append(f)
            else:
                groups["그 밖"].append(f)
    out = ["# 텐배거 찾아보기 1단계 — 설명용", "", "반년마다 판단일, 그날 대상 종목(시총 500억·거래대금 기준) 전부. 같은 회사가 여러 판단일에 걸리면 여러 번 셈.", "",
           "| 묶음 | 건수 | 시총 중앙(억) | PER 중앙 | 매출 증가 중앙 | 흑자 비율 | 흑자전환 | 영업이익 2배+ | 우리 후보였던 비율 |", "|---|---|---|---|---|---|---|---|---|"]
    for k in ("10배(3년 안)", "3~10배(3년 안)", "그 밖"):
        g = groups[k]
        med = lambda key: St.median([x[key] for x in g if x[key] is not None] or [0])
        rate = lambda key: sum(x[key] for x in g) / len(g) if g else 0
        out.append(f"| {k} | {len(g):,} | {med('cap'):,.0f} | {med('per'):.1f} | {med('sg'):+.0f}% | {rate('profit'):.0%} | {rate('turn'):.0%} | {rate('opup'):.0%} | {rate('cand'):.0%} |")
    out += ["", f"10배 종목(회사): {len(seen10)}개 — " + ", ".join(sorted(seen10)[:40])]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "tenbagger_scan.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
