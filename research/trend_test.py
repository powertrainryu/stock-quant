"""아이디어 #1 시장 추세 필터 시험 — 사전등록은 research/IDEAS.md (12-18). 결과 보고 규칙·합격선 안 바꾼다.
  python research/trend_test.py → backtest/idea1_trend.md
"""
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL


def main():
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락"}, "D"     # 모의 B 와 같은 제외 조건
    dates, snaps = A.setup()
    idx = T.bench(dates, snaps)                     # 전체 상장 같은 비중(그날까지 값만 쓴다)
    T.TREND_IDX = idx
    BL.MODE = ("even", 30); T.N_PICK, T.N_BIG = 30, 0
    res = {}
    for name, tr in (("기준(추세 필터 없음)", None), ("V1 하락이면 전부 현금", "V1"), ("V2 하락이면 절반 현금", "V2")):
        T.TREND = tr
        runs = []
        for off in T.OFFSETS:
            cv, _ = T.simulate(snaps, dates, "Y8", "keep", "SL20", off)
            st = S.stats(cv, dates)
            st["mdd_e"] = T.mdd(cv[:next(i for i, d in enumerate(dates) if d >= "20200401")])
            st["mdd_l"] = T.mdd(cv[next(i for i, d in enumerate(dates) if d >= "20200401") - 1:])
            runs.append(st)
        res[name] = runs
        print(name, flush=True)
    T.TREND = None
    m = lambda r, k: St.median(x[k] for x in r)
    b = res["기준(추세 필터 없음)"]
    down_months = sum(idx[i] < sum(idx[i - 10:i]) / 10 for i in range(10, len(idx) - 1))
    out = ["# 아이디어 #1 — 시장 추세 필터 (사전등록: research/IDEAS.md)", "",
           f"30종목 고르게 · 경고 공시·이익률 급락 제외 · Y8-keep+SL20 · 체결 D · 자리 5벌 중앙값. 하락 추세 판정 달: {down_months}/{len(idx) - 11}", "",
           "| 실험 | 연복리 | MDD | MDD 앞(17~20) | MDD 뒤(20~) | Sharpe | Calmar |", "|---|---|---|---|---|---|---|"]
    for n, r in res.items():
        out.append(f"| {n} | {m(r, 'cagr'):+.1f}% | {m(r, 'mdd'):.1f}% | {m(r, 'mdd_e'):.1f}% | {m(r, 'mdd_l'):.1f}% | {m(r, 'sharpe'):.2f} | {m(r, 'calmar'):.2f} |")
    out += ["", "## 합격선 판정(사전등록 그대로)", ""]
    for n in ("V1 하락이면 전부 현금", "V2 하락이면 절반 현금"):
        r = res[n]
        c1 = m(r, "mdd") - m(b, "mdd") > 10
        c2 = m(b, "cagr") - m(r, "cagr") <= 2
        c3 = m(r, "mdd_e") > m(b, "mdd_e") and m(r, "mdd_l") > m(b, "mdd_l")
        out.append(f"- {n}: ① MDD 10%p+ 개선 {'✅' if c1 else '❌'} · ② 연복리 손해 2%p 이내 {'✅' if c2 else '❌'} · "
                   f"③ 두 구간 모두 MDD 개선 {'✅' if c3 else '❌'} → **{'합격' if c1 and c2 and c3 else '불합격'}**")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea1_trend.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
