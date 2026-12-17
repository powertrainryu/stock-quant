"""기존 vs PIT 필터(실전 제외 조건) — 실전 규칙 Y8-keep+SL20 · 체결 D · 8칸 · 자리 5벌 중앙값 (12-17).
  python research/compare_pit.py → backtest/pit_compare.md"""
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S


def run(pit):
    T.PIT, T.EXEC = pit, "D"
    T.STATS.clear(); T.STATS.update({"dead": 0, "split": 0, "halt": 0})
    dates, snaps = A.setup()
    runs, names, sells, sls = [], set(), 0, 0
    for off in T.OFFSETS:
        log = []
        cv, _ = T.simulate(snaps, dates, "Y8", "keep", "SL20", off, log=log)
        runs.append(S.stats(cv, dates))
        for e in log:
            if e[2] == "SELL":
                sells += 1; sls += bool(e[4])
            else:
                names.add(e[1])
    pas = St.mean(len(s.passers) for s in snaps.values())
    return runs, names, sells / 5, sls / 5, pas, dict(T.STATS)


def main():
    S.MODE = "base"
    res = {"기존": run(False), "PIT 필터": run(True)}
    m = lambda runs, k: St.median(r[k] for r in runs)
    out = ["# 기존 vs PIT 필터 (Y8-keep+SL20 · 체결 D · 8칸 · 자리 5벌 중앙값)", "",
           "| 항목 | 기존 | PIT 필터 |", "|---|---|---|"]
    for lab, k, f in (("연복리", "cagr", "{:+.1f}%"), ("MDD", "mdd", "{:.1f}%"), ("Sharpe", "sharpe", "{:.2f}"),
                      ("Calmar", "calmar", "{:.2f}"), ("앞 2017-04~2020-03(연환산)", "early", "{:+.1f}%"),
                      ("뒤 2020-04~(연환산)", "late", "{:+.1f}%")):
        out.append(f"| {lab} | " + " | ".join(f.format(m(v[0], k)) for v in res.values()) + " |")
    out.append("| 5벌 연복리 범위 | " + " | ".join(f"{min(r['cagr'] for r in v[0]):+.1f} ~ {max(r['cagr'] for r in v[0]):+.1f}%" for v in res.values()) + " |")
    out.append("| 매도 / 손절 (9.5년) | " + " | ".join(f"{v[2]:.0f} / {v[3]:.0f}" for v in res.values()) + " |")
    out.append("| 거쳐 간 종목(5벌 합집합) | " + " | ".join(str(len(v[1])) for v in res.values()) + " |")
    out.append("| 판단일 평균 후보 수 | " + " | ".join(f"{v[4]:.0f}" for v in res.values()) + " |")
    ys = list(res["기존"][0][0]["yearly"])
    out += ["", "## 연도별 수익(5벌 중앙)", "", "| | " + " | ".join(map(str, ys)) + " |", "|---|" + "---|" * len(ys)]
    for n, v in res.items():
        out.append(f"| {n} | " + " | ".join(f"{St.median(r['yearly'].get(y, 0) for r in v[0]) * 100:+.0f}%" for y in ys) + " |")
    st = res["PIT 필터"][5]
    tot = st.get("pit_후보", 1)
    out += ["", f"## 탈락 사유 (판단일×후보 {tot:,}건 기준, 판단일마다 한 번 셈)", "", "| 사유 | 건수 | 비율 |", "|---|---|---|"]
    for k in ("경고공시", "이익률급락", "부실"):
        out.append(f"| {k} | {st.get('pit_' + k, 0):,} | {st.get('pit_' + k, 0) / tot * 100:.1f}% |")
    out += ["", "## '모름'(안전으로 치지 않고 따로 셈)", "",
            f"- 분기 이익률 자료 前 판단일(2018-04 전): {st.get('pit_이익률모름(자료前)', 0):,}건({st.get('pit_이익률모름(자료前)', 0) / tot * 100:.1f}%) — 이 구간은 이익률 급락 조건이 적용되지 않았다",
            f"- 분기 자료가 아예 없는 종목: {st.get('pit_이익률모름(종목없음)', 0):,}건({st.get('pit_이익률모름(종목없음)', 0) / tot * 100:.1f}%)",
            "- 공시 제목 자료는 2016-01~ 라 모든 판단일의 90일·1년 창을 덮는다",
            "", "## 재현 한계", "", "- 부실 점수 중 '주총 표 대결'(+2)·상장유지요건은 과거 자료 없어 빠짐. 동전주는 판단일·한 달 전 종가로 근사",
            "- 실전은 저녁에 돌아 판단일 당일 공시도 보지만, 백테스트는 다음 날부터(더 보수적)",
            "- 실전 규칙이 안 잡는 비슷한 공시(다음 시험 후보, 지금 규칙엔 안 넣음): 신주인수권부사채(BW)·교환사채(EB) 발행, 전환가액 조정(리픽싱)"]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "pit_compare.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
