"""스크리닝 단계별 효과 — 같은 엔진·같은 규칙(Y8-keep+SL20·체결 D·후보 전체 같은 비중)으로 '후보 풀' 만 바꾼다(12-17 형 리뷰).
  0 전체 상장(시총 500억·거래대금 기준만)  1 기본 스크리닝(PER<15·매출+10%)  2 +경고공시  3 +이익률급락  4 +둘 다
⚠ 같은 과거 자료로 본 사후 비교다. 단계마다 시장 노출(시총·업종)이 달라 차이를 '순수 알파' 로 읽으면 안 된다.
  python research/stages.py → backtest/stages.md
"""
import math
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL

BL.MODE = ("all", 0)


def run(univ, filt):
    T.PIT, T.PIT_ON, T.EXEC = bool(filt), set(filt), "D"
    T.N_PICK, T.N_BIG = 999, 0
    BL.MODE = ("all", 0)
    dates, snaps = A.setup()
    if univ:
        for sn in snaps.values():
            sn.passers = sorted(sn.univ, key=lambda c: -sn.univ[c]["cap"])
            sn.ok = {c: True for c in sn.univ}
    cv, tr = T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)
    st = S.stats(cv, dates)
    rets = [cv[i + 1] / cv[i] - 1 for i in range(len(cv) - 1)]
    st["vol"] = St.pstdev(rets) * math.sqrt(12) * 100
    st["n"] = St.mean(len(s.passers) for s in snaps.values())
    st["cap"] = St.median(St.median(s.univ[c]["cap"] for c in s.passers) / 1e8 for s in snaps.values() if s.passers)
    return st


def main():
    rows = [("0 전체 상장(유동성 기준만)", True, set()), ("1 기본 스크리닝", False, set()),
            ("2 기본 + 경고 공시", False, {"경고공시"}), ("3 기본 + 이익률 급락", False, {"이익률급락"}),
            ("4 기본 + 둘 다", False, {"경고공시", "이익률급락"})]
    out = ["# 스크리닝 단계별 (후보 전체 같은 비중 · Y8-keep+SL20 · 체결 D)", "",
           "⚠ 사후 비교 — 단계마다 시총·업종 노출이 달라 차이를 순수 알파로 읽지 말 것.", "",
           "| 단계 | 연복리 | MDD | 변동성 | Sharpe | Calmar | 앞/뒤(연환산) | 평균 종목 수 | 종목 시총 중앙(억) |",
           "|---|---|---|---|---|---|---|---|---|"]
    for name, u, f in rows:
        s = run(u, f)
        out.append(f"| {name} | {s['cagr']:+.1f}% | {s['mdd']:.1f}% | {s['vol']:.0f}% | {s['sharpe']:.2f} | {s['calmar']:.2f} | "
                   f"{s['early']:+.1f} / {s['late']:+.1f}% | {s['n']:.0f} | {s['cap']:,.0f} |")
        print(out[-1], flush=True)
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "stages.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
