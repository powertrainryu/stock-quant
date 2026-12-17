"""필터 하나씩 켜고 끄기 + 큰 2칸 / 골고루 6칸 × 필터 OFF·ON + 탈락 종목의 이후 성과 (12-17 형 리뷰).
⚠ 사후 분석이다 — 여기서 좋은 조합을 골라 규칙으로 채택하면 그건 새 과최적화다(결과는 설명용).
공통: Y8-keep+SL20 · 체결 D · 자리 5벌 중앙값.
  python research/ablation.py → backtest/ablation.md
"""
import statistics as St
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S

ALL = {"경고공시", "이익률급락", "부실"}
_orig_pick = T.Snap.pick
PART = "all"


def _pick(self, off):
    ok = self.passers
    if PART == "big":                       # 전 자본을 큰 2칸에만
        return ok[:2]
    if PART == "six":                       # 큰 2 를 뺀 나머지에서 같은 간격 6
        rest, k = ok, 6                     # run() 에서 이미 큰 2 를 뺐다
        if len(rest) < k:
            return rest
        step = len(rest) / k
        return [rest[int(step * i + step * off)] for i in range(k)]
    return _orig_pick(self, off)
T.Snap.pick = _pick


def run(filters, part="all"):
    global PART
    PART = part
    T.PIT, T.PIT_ON, T.EXEC = bool(filters), set(filters), "D"
    T.N_PICK = {"all": 8, "big": 2, "six": 6}[part]
    dates, snaps = A.setup()
    if part == "six":                       # 큰 2 는 목록에서 아예 뺀다(채울 때도 안 씀)
        for sn in snaps.values():
            sn.passers = sn.passers[2:]
    runs, sells, sls, sec = [], 0, 0, defaultdict(float)
    for off in T.OFFSETS:
        log = []
        cv, _ = T.simulate(snaps, dates, "Y8", "keep", "SL20", off, log=log)
        runs.append(S.stats(cv, dates))
        for e in log:
            if e[2] == "SELL":
                sells += 1; sls += bool(e[4])
            else:
                sec[A.KSIC2.get(A.ind.get(e[1], ""), "?")] += e[2] * (e[3] - 1) / e[4] * 100 / 5
    T.N_PICK = 8
    return runs, sells / 5, sls / 5, sorted(sec.items(), key=lambda x: -x[1])[:3], dates, snaps


def row(name, r):
    runs, se, sl, top = r[0], r[1], r[2], r[3]
    m = lambda k: St.median(x[k] for x in runs)
    return (f"| {name} | {m('cagr'):+.1f}% | {m('mdd'):.1f}% | {m('sharpe'):.2f} | {m('calmar'):.2f} | "
            f"{m('early'):+.1f} / {m('late'):+.1f}% | {min(x['cagr'] for x in runs):+.1f}~{max(x['cagr'] for x in runs):+.1f}% | "
            f"{se:.0f}/{sl:.0f} | " + " · ".join(f"{s} {v:+.0f}" for s, v in top) + " |")


HEAD = ["| 실험 | 연복리 | MDD | Sharpe | Calmar | 앞/뒤(연환산) | 5벌 범위 | 매도/손절 | 업종 기여 상위 3(합 %p) |",
        "|---|---|---|---|---|---|---|---|---|"]


def fwd(dates, i, c, n):
    """판단일 i 부터 n달 수익(배수). 중간에 폐지면 그때 값."""
    v = 1.0
    for j in range(i, min(i + n, len(dates) - 1)):
        r, how = T.step_ret(c, dates[j], dates[j + 1])
        v *= r
        if how == "dead":
            break
    return v


def main():
    out = ["# 필터 분해 · 큰 2 / 골고루 6 (Y8-keep+SL20 · 체결 D · 자리 5벌 중앙값)", "",
           "⚠ **사후 분석**이다. 여기서 가장 좋은 조합을 골라 규칙으로 쓰면 새 과최적화 — 설명용으로만 본다.", "",
           "## 1. 필터 하나씩 (8칸 전체)", ""] + HEAD
    res = {}
    for name, f in (("기준(필터 없음)", set()), ("A 경고 공시만", {"경고공시"}), ("B 이익률 급락만", {"이익률급락"}),
                    ("C 부실 점수만", {"부실"}), ("D 셋 다(실전)", ALL)):
        res[name] = run(f)
        out.append(row(name, res[name])); print(out[-1], flush=True)
    out += ["", "## 2. 큰 2칸 / 골고루 6칸 × 필터 (각자 전 자본으로 따로 굴림 — 합이 8칸 결과와 같지 않다)", ""] + HEAD
    for part, pn in (("big", "큰 2칸만"), ("six", "골고루 6칸만")):
        for f, fn in ((set(), "필터 OFF"), (ALL, "필터 ON")):
            r = run(f, part)
            out.append(row(f"{pn} · {fn}", r)); print(out[-1], flush=True)
    # 3. 탈락 종목의 이후 성과 — 필터 ON 판단일 기준
    dates, snaps = res["D 셋 다(실전)"][4], res["D 셋 다(실전)"][5]
    idx = {d: i for i, d in enumerate(dates)}
    agg = defaultdict(lambda: {"3": [], "12": []})
    for d, sn in snaps.items():
        i = idx[d]
        univ = sorted(sn.univ, key=lambda c: -sn.univ[c]["cap"])
        base3 = St.mean(fwd(dates, i, c, 3) for c in univ[:400]) if univ else 1
        base12 = St.mean(fwd(dates, i, c, 12) for c in univ[:400]) if univ else 1
        for c, why in getattr(sn, "dropped", []):
            agg[why]["3"].append((fwd(dates, i, c, 3) - base3) * 100)
            agg[why]["12"].append((fwd(dates, i, c, 12) - base12) * 100)
        kept = sn.passers
        for c in kept:
            agg["(남은 후보)"]["3"].append((fwd(dates, i, c, 3) - base3) * 100)
            agg["(남은 후보)"]["12"].append((fwd(dates, i, c, 12) - base12) * 100)
    out += ["", "## 3. 필터로 탈락한 종목의 이후 성과 (시장=그날 대상 종목 같은 비중 평균 대비, %p)", "",
            "| 사유 | 건수(판단일×종목) | 3개월 평균 | 3개월 중앙 | 12개월 평균 | 12개월 중앙 | 12개월 시장 이긴 비율 |",
            "|---|---|---|---|---|---|---|"]
    for k, v in agg.items():
        a3, a12 = v["3"], v["12"]
        out.append(f"| {k} | {len(a3):,} | {St.mean(a3):+.1f} | {St.median(a3):+.1f} | {St.mean(a12):+.1f} | {St.median(a12):+.1f} | "
                   f"{sum(x > 0 for x in a12) / len(a12) * 100:.0f}% |")
    out += ["", "시장 기준은 계산 시간 때문에 그날 대상 종목 중 시총순 앞 400개 평균. 같은 종목이 여러 판단일에 걸리면 여러 번 센다."]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "ablation.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
