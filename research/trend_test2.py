"""아이디어 #1 교차검증 추가 시험(사전등록: IDEAS.md '#1 추가 시험') — V0 대조·V2 고친 것·슬리피지 1.5%·이동평균 6/8/12.
  python research/trend_test2.py → backtest/idea1_trend_check.md"""
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL


def run(snaps, dates, tr, n=10, slip=0.3):
    T.TREND, T.TREND_N, T.SLIP = tr, n, slip
    rs = [S.stats(T.simulate(snaps, dates, "Y8", "keep", "SL20", off)[0], dates) for off in T.OFFSETS]
    return St.median(r["cagr"] for r in rs), St.median(r["mdd"] for r in rs), St.median(r["sharpe"] for r in rs)


def main():
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락"}, "D"
    dates, snaps = A.setup()
    T.TREND_IDX = T.bench(dates, snaps)
    BL.MODE = ("even", 30); T.N_PICK, T.N_BIG = 30, 0
    rows = [("기준(필터 없음)", None, 10, 0.3), ("V0 대조(현금화 없이 같은 때 통째 교체)", "V0", 10, 0.3),
            ("V1 전부 현금", "V1", 10, 0.3), ("V2 절반 현금(고친 것)", "V2", 10, 0.3),
            ("기준 · 슬리피지 1.5%", None, 10, 1.5), ("V1 · 슬리피지 1.5%", "V1", 10, 1.5),
            ("V1 · 이동평균 6개월", "V1", 6, 0.3), ("V1 · 이동평균 8개월", "V1", 8, 0.3), ("V1 · 이동평균 12개월", "V1", 12, 0.3)]
    out = ["# 아이디어 #1 교차검증 추가 시험 (사전등록: research/IDEAS.md)", "",
           "| 실험 | 연복리 | MDD | Sharpe |", "|---|---|---|---|"]
    R = {}
    for name, tr, n, sl in rows:
        R[name] = run(snaps, dates, tr, n, sl)
        out.append(f"| {name} | {R[name][0]:+.1f}% | {R[name][1]:.1f}% | {R[name][2]:.2f} |"); print(out[-1], flush=True)
    T.TREND, T.TREND_N, T.SLIP = None, 10, 0.3
    b, v0, v1 = R["기준(필터 없음)"], R["V0 대조(현금화 없이 같은 때 통째 교체)"], R["V1 전부 현금"]
    ok_v0 = v1[0] > v0[0] and v1[1] > v0[1]
    sturdy = all(R[k][1] - b[1] > 10 for k in R if k.startswith("V1 ·") and "슬리피지" not in k) and \
        R["V1 · 슬리피지 1.5%"][1] - R["기준 · 슬리피지 1.5%"][1] > 10
    out += ["", f"- V0 대조 판정: V1 이 V0 보다 연복리·MDD 모두 나음 → {'✅ 추세 필터 효과로 본다' if ok_v0 else '❌ 갈아탄 효과일 수 있음'}",
            f"- 튼튼함 판정: 이동평균 6/8/12·슬리피지 1.5% 모두 MDD 10%p+ 개선 → {'✅' if sturdy else '❌'}"]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea1_trend_check.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
