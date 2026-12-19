"""거래대금 기준 튼튼함 — 사전등록 IDEAS.md. python research/liq_test.py → backtest/liq_check.md"""
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import persist_test as P


def main():
    R = {}
    for cfg in ("b1", "all"):
        for v in (None, 10e8, 20e8, 30e8):
            R[(cfg, v)] = P.run("base", cfg, minval=v); print(cfg, v, R[(cfg, v)], flush=True)
    out = ["# 거래대금 기준 튼튼함 (사전등록: research/IDEAS.md)", "", "| 판 | 60일 평균 거래대금 | 연복리 | MDD | Sharpe |", "|---|---|---|---|---|"]
    for (cfg, v), r in R.items():
        out.append(f"| {'B1(30)' if cfg == 'b1' else '후보 전체'} | {'5억(지금)' if v is None else f'{v / 1e8:.0f}억+'} | {r['cagr']:+.1f}% | {r['mdd']:.1f}% | {r['sharpe']:.2f} |")
    ok = all(R[(c, v)]["cagr"] - R[(c, None)]["cagr"] >= -0.5 and R[(c, v)]["mdd"] >= R[(c, None)]["mdd"]
             for c in ("b1", "all") for v in (10e8, 20e8, 30e8))
    out += ["", f"**튼튼함: {'통과' if ok else '불합격'}** (모든 판·기준에서 연복리 −0.5%p 이내·MDD 안 나빠짐)"]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "liq_check.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
