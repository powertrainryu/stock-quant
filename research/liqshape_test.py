"""#14 거래 모양 — 사전등록 IDEAS.md '#14'. python research/liqshape_test.py → backtest/idea14_liqshape.md"""
import bisect
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import rank_test as RT
import timing_manage as T


def window(d, n):
    i = bisect.bisect_right(T.R.DAYS, d)
    return T.R.DAYS[max(0, i - n):i]


def liq(c, d, cache={}):
    if (c, d) in cache:
        return cache[(c, d)]
    w60 = window(d, 60)
    vals = [T.R.day(x).get(c, {}).get("val", 0) for x in w60]
    v5 = vals[-5:]
    a60 = sum(vals) / len(vals) if vals else 0
    out = (a60, sum(v < 10e8 for v in vals) / len(vals) if vals else 1, (sum(v5) / len(v5)) if v5 else 0)
    cache[(c, d)] = out
    return out


def main():
    dates, snaps = RT.prep()
    base = {d: list(sn.passers) for d, sn in snaps.items()}
    # 60일 평균 계산(판단일마다 후보만)
    for d in base:
        for c in base[d]:
            liq(c, d)
    print("거래대금 창 계산 끝", flush=True)
    res = {}
    for name in ("기준(60일 평균 20억+)", "V1 꾸준한 거래", "V2 급증 직후 제외"):
        for d, sn in snaps.items():
            keep = []
            for c in base[d]:
                a60, lowfrac, a5 = liq(c, d)
                if a60 < 20e8:
                    continue
                if name.startswith("V1") and lowfrac > 0.30:
                    continue
                if name.startswith("V2") and a60 > 0 and a5 >= 5 * a60:
                    continue
                keep.append(c)
            sn.passers = keep
            sn.ok = {c: (c in set(keep)) for c in sn.ok}
        res[name] = RT.run(dates, snaps, 8, "R3")
        print(name, res[name]["cagr"], flush=True)
    b = res["기준(60일 평균 20억+)"]
    out = ["# #14 거래 모양 (사전등록: research/IDEAS.md)", "", "| 실험(영업이익 증가율 순 8개) | 연복리 | MDD | 앞/뒤 | 판정 |", "|---|---|---|---|---|"]
    for n, r in res.items():
        if n.startswith("기준"):
            tag = "기준"
        else:
            c = [r["cagr"] >= b["cagr"] - 0.5, r["mdd"] >= b["mdd"] - 1, r["early"] >= b["early"] - 1 and r["late"] >= b["late"] - 1]
            tag = ("통과" if all(c) else "불합격") + f" ({'/'.join('✅' if x else '❌' for x in c)})"
        out.append(f"| {n} | {r['cagr']:+.1f}% | {r['mdd']:.1f}% | {r['early']:+.1f} / {r['late']:+.1f}% | {tag} |")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea14_liqshape.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
