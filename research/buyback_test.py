"""아이디어 #4 주주환원 기울이기 — 사전등록 research/IDEAS.md '#4'. python research/buyback_test.py → backtest/idea4_buyback.md"""
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL
import pit_filters as PF

BAD = ("신탁", "해지", "종속회사", "자회사", "취소", "철회")


def has(c, d, kinds):
    for _, t, _n in PF._between(c, PF._minus(d, 365), d):
        f = t.replace(" ", "")
        if any(k in f for k in kinds) and not any(b in f for b in BAD):
            return True
    return False


def main():
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락"}, "D"
    BL.MODE = ("all", 0); T.N_PICK, T.N_BIG = 999, 0
    out = ["# 아이디어 #4 주주환원 기울이기 (사전등록: research/IDEAS.md)", "",
           "| 실험 | 연복리 | MDD | Sharpe | 앞/뒤(연환산) | 판단일 평균 종목 수 |", "|---|---|---|---|---|---|"]
    R = {}
    for name, kinds in (("기준(후보 전체)", None), ("A 자사주 취득", ("자기주식취득결정",)),
                        ("B 자사주 또는 현금배당", ("자기주식취득결정", "현금ㆍ현물배당결정", "현금·현물배당결정"))):
        dates, snaps = A.setup()
        if kinds:
            for d, sn in snaps.items():
                sel = [c for c in sn.passers if has(c, d, kinds)]
                if len(sel) >= 10:
                    sn.passers = sel
                    sn.ok = {c: (c in set(sel)) for c in sn.ok}
        cv, _ = T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)
        st = S.stats(cv, dates)
        st["n"] = St.mean(len(s.passers) for s in snaps.values())
        R[name] = st
        out.append(f"| {name} | {st['cagr']:+.1f}% | {st['mdd']:.1f}% | {st['sharpe']:.2f} | {st['early']:+.1f} / {st['late']:+.1f}% | {st['n']:.0f} |")
        print(out[-1], flush=True)
    b = R["기준(후보 전체)"]
    out += ["", "## 합격선 판정(사전등록 그대로)", ""]
    for n in ("A 자사주 취득", "B 자사주 또는 현금배당"):
        r = R[n]
        c1, c2 = r["cagr"] - b["cagr"] >= 2, r["mdd"] - b["mdd"] >= -3
        c3 = r["early"] > b["early"] and r["late"] > b["late"]
        out.append(f"- {n}: ① +2%p {'✅' if c1 else '❌'} · ② MDD 3%p 이내 {'✅' if c2 else '❌'} · ③ 두 구간 {'✅' if c3 else '❌'} → **{'합격' if c1 and c2 and c3 else '불합격'}**")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea4_buyback.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
