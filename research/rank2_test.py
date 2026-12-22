"""#15 줄 세우는 순서 Q1(최근 분기)·C1(R3+R5 섞기) — 사전등록 IDEAS.md '#15'. python research/rank2_test.py → backtest/idea15_rank2.md"""
import statistics as St
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0]]
import rank_test as RT
import liqshape_test as LS
import timing_manage as T
import config
from turn_test import num

Q = defaultdict(list)          # 종목 → [(접수일, 증가율)]
for r in config.read_csv(config.DATA_DIR / "qfin.csv"):
    if r["보고서"] == "4Q":
        continue
    o1, o0 = num(r["영익_당기"]), num(r["영익_전기"])
    if o1 is None:
        continue
    Q[r["종목코드"]].append((r["접수일"], (o1 / o0 - 1) if o0 and o0 > 0 else None))
for c in Q:
    Q[c].sort(key=lambda x: x[0])

MODE = None
_orig = T.Snap.pick


def qgrow(c, d):
    lo = T.R.DAYS[0]
    xs = [x for x in Q.get(c, []) if PF_minus(d, 120) <= x[0] < d]
    return xs[-1][1] if xs else None


def PF_minus(d, n):
    import pit_filters as PF
    return PF._minus(d, n)


def _pick(self, off):
    if MODE == "Q1" and self.d >= "20180416":
        ok = self.passers
        g = {c: qgrow(c, self.d) for c in ok}
        a = sorted([c for c in ok if g[c] is not None], key=lambda c: -g[c])
        return a + [c for c in ok if g[c] is None]
    if MODE == "C1":
        RT.ORDER = "R3"; r3 = _orig(self, off)
        RT.ORDER = "R5"; r5 = _orig(self, off)
        RT.ORDER = None
        rk = {c: r3.index(c) + r5.index(c) for c in self.passers}
        return sorted(self.passers, key=lambda c: rk[c])
    RT.ORDER = "R3"
    out = _orig(self, off)
    RT.ORDER = None
    return out
T.Snap.pick = _pick


def main():
    global MODE
    dates, snaps = RT.prep()
    for d, sn in snaps.items():
        keep = [c for c in sn.passers if LS.liq(c, d)[0] >= 20e8]
        sn.passers = keep
        sn.ok = {c: (c in set(keep)) for c in sn.ok}
    R = {}
    for m in ("base", "Q1", "C1"):
        MODE = None if m == "base" else m
        R[m] = {n: RT.run(dates, snaps, n) for n in (8, 15)}     # RT.run: ORDER=None → T.Snap.pick 우리 것
        print(m, R[m][8]["cagr"], R[m][15]["cagr"], flush=True)
    MODE = None
    b = R["base"]
    out = ["# #15 줄 세우는 순서 (사전등록: research/IDEAS.md)", "", "| 순서 | 8개 연복리 | MDD | 앞/뒤 | 15개 연복리 | 판정 |", "|---|---|---|---|---|---|"]
    nm = {"base": "기준 R3 영업이익 증가율(연간)", "Q1": "Q1 최근 분기 영업이익 증가율", "C1": "C1 R3+R5(부채) 섞기"}
    for m, r in R.items():
        a = r[8]
        if m == "base":
            tag = "기준"
        else:
            c = [a["cagr"] - b[8]["cagr"] >= 1.5, a["mdd"] >= b[8]["mdd"] - 2, a["early"] > b[8]["early"] and a["late"] > b[8]["late"], r[15]["cagr"] > b[15]["cagr"]]
            tag = ("합격" if all(c) else "불합격") + f" ({'/'.join('✅' if x else '❌' for x in c)})"
        out.append(f"| {nm[m]} | {a['cagr']:+.1f}% | {a['mdd']:.1f}% | {a['early']:+.1f} / {a['late']:+.1f}% | {r[15]['cagr']:+.1f}% | {tag} |")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea15_rank2.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
