"""#13 8개로 추릴 때 거래대금 20억·30억 — 사전등록 IDEAS.md '#13'. python research/liq8_test.py → backtest/idea13_liq8.md"""
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import rank_test as R
import timing_manage as T


def main():
    dates, snaps = R.prep()
    base_passers = {d: list(sn.passers) for d, sn in snaps.items()}
    res = {}
    for mv in (10e8, 20e8, 30e8):
        for d, sn in snaps.items():
            sn.passers = [c for c in base_passers[d] if sn.univ.get(c, {}).get("val", 0) >= mv]
            sn.ok = {c: (c in set(sn.passers)) for c in sn.ok}
        r3 = R.run(dates, snaps, 8, "R3")
        rnd = [R.run(dates, snaps, 8, seed=k) for k in range(40)]
        res[mv] = (r3, St.median(x["cagr"] for x in rnd))
        print(mv, r3["cagr"], r3["mdd"], res[mv][1], flush=True)
    b = res[10e8][0]
    out = ["# #13 8개로 추릴 때 거래 활발 (사전등록: research/IDEAS.md)", "",
           "| 8개 뽑을 때 거래대금 | 연복리 | MDD | 앞/뒤 | 무작위 8개 중앙 | 판정 |", "|---|---|---|---|---|---|"]
    for mv, (r, rm) in res.items():
        c = [r["cagr"] >= b["cagr"] - 1, r["mdd"] >= b["mdd"] - 3, r["cagr"] > rm]
        tag = "기준(4번째 판)" if mv == 10e8 else ("통과" if all(c) else "불합격") + f" ({'/'.join('✅' if x else '❌' for x in c)})"
        out.append(f"| {mv / 1e8:.0f}억+ | {r['cagr']:+.1f}% | {r['mdd']:.1f}% | {r['early']:+.1f} / {r['late']:+.1f}% | {rm:+.1f}% | {tag} |")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea13_liq8.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
