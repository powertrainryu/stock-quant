"""#4 튼튼함 시험 — 사전등록 IDEAS.md '#4 튼튼함'. python research/buyback_test2.py → backtest/idea4_buyback_check.md"""
import random
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL
import pit_filters as PF
from buyback_test import BAD


def has(c, d, days):
    for _, t, _n in PF._between(c, PF._minus(d, days), d):
        f = t.replace(" ", "")
        if "자기주식취득결정" in f and not any(b in f for b in BAD):
            return True
    return False


def run(days=365, rnd=None, slip=0.3):
    T.SLIP = slip
    dates, snaps = A.setup()
    for d, sn in snaps.items():
        sel = [c for c in sn.passers if has(c, d, days)]
        if len(sel) >= 10:
            if rnd is not None:
                sel = random.Random(hash((rnd, d)) & 0xffffffff).sample(sn.passers, len(sel))
            sn.passers = sel
            sn.ok = {c: (c in set(sel)) for c in sn.ok}
    st = S.stats(T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)[0], dates)
    T.SLIP = 0.3
    return st


def base(slip=0.3):
    T.SLIP = slip
    dates, snaps = A.setup()
    st = S.stats(T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)[0], dates)
    T.SLIP = 0.3
    return st


def main():
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락"}, "D"
    BL.MODE = ("all", 0); T.N_PICK, T.N_BIG = 999, 0
    b, a = base(), run()
    rs = [run(rnd=k) for k in range(20)]
    rc = sorted(r["cagr"] for r in rs)
    pct = sum(x < a["cagr"] for x in rc) / len(rc)
    w180, w730 = run(180), run(730)
    b15, a15 = base(1.5), run(slip=1.5)
    out = ["# #4 튼튼함 시험 (사전등록: research/IDEAS.md)", "",
           "| 시험 | 연복리 | MDD | 판정 |", "|---|---|---|---|",
           f"| 기준(후보 전체) | {b['cagr']:+.1f}% | {b['mdd']:.1f}% | |",
           f"| A 자사주(365일) | {a['cagr']:+.1f}% | {a['mdd']:.1f}% | |",
           f"| 무작위 같은 개수 20벌 | 중앙 {St.median(rc):+.1f}% (범위 {rc[0]:+.1f}~{rc[-1]:+.1f}) | 중앙 {St.median(r['mdd'] for r in rs):.1f}% | A 가 {pct:.0%} 위 → {'✅' if pct >= 0.9 else '❌'} |",
           f"| 창 180일 | {w180['cagr']:+.1f}% | {w180['mdd']:.1f}% | {'✅' if w180['cagr'] - b['cagr'] >= 2 else '❌'} |",
           f"| 창 730일 | {w730['cagr']:+.1f}% | {w730['mdd']:.1f}% | {'✅' if w730['cagr'] - b['cagr'] >= 2 else '❌'} |",
           f"| 슬리피지 1.5%: 기준 / A | {b15['cagr']:+.1f}% / {a15['cagr']:+.1f}% | {b15['mdd']:.1f}% / {a15['mdd']:.1f}% | {'✅' if a15['cagr'] - b15['cagr'] >= 2 else '❌'} |"]
    ok = pct >= 0.9 and w180["cagr"] - b["cagr"] >= 2 and w730["cagr"] - b["cagr"] >= 2 and a15["cagr"] - b15["cagr"] >= 2
    out += ["", f"**튼튼함: {'통과' if ok else '불합격 → 보류'}**"]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea4_buyback_check.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
