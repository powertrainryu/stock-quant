"""포트폴리오 기준선 — 종목 수 8·20·30·후보 전체(같은 비중) × 필터 OFF/ON (12-17 형 리뷰).
질문: 이 스크리닝이 좋은 종목을 고르는 힘이 있나, 8개라 운이 좋았나.
공통: Y8-keep+SL20 · 체결 D · 비용 0.25%/쪽 · 같은 초기자본 · 자리 5벌 중앙값.
  8(큰2+6)  지금 규칙        8·20·30 고르게  시총순 같은 간격(큰 칸 없음)     전체  판단일 후보 전부 같은 비중
+ 탈락 종목 이후 성과를 중복 통제해 다시: ① 회사별 평균 먼저 ② 8월 판단일만(12개월 창 안 겹침)
  python research/baseline.py → backtest/baseline.md
"""
import math
import statistics as St
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import ablation as AB

ALL = {"경고공시", "이익률급락", "부실"}
_orig = T.Snap.pick
MODE = ("big", 8)


def _pick(self, off):
    kind, n = MODE
    ok = self.passers
    if kind == "big":
        return _orig(self, off)
    if kind == "all":
        return list(ok)
    if len(ok) <= n:
        return list(ok)
    step = len(ok) / n
    return [ok[int(step * i + step * off)] for i in range(n)]
T.Snap.pick = _pick


def run(kind, n, filt):
    global MODE
    MODE = (kind, n)
    AB.PART = "all"
    T.PIT, T.PIT_ON, T.EXEC = bool(filt), set(filt), "D"
    T.N_PICK, T.N_BIG = (999 if kind == "all" else n), (2 if kind == "big" else 0)
    dates, snaps = A.setup()
    runs, trades, sls, sec, vol = [], 0, 0, defaultdict(float), []
    offs = T.OFFSETS if kind != "all" else T.OFFSETS[:1]
    for off in offs:
        log = []
        cv, tr = T.simulate(snaps, dates, "Y8", "keep", "SL20", off, log=log)
        st = S.stats(cv, dates)
        rets = [cv[i + 1] / cv[i] - 1 for i in range(len(cv) - 1)]
        st["vol"] = St.pstdev(rets) * math.sqrt(12) * 100
        st["tr"] = tr
        runs.append(st)
        for e in log:
            if e[2] == "SELL":
                sls += bool(e[4])
            else:
                sec[A.KSIC2.get(A.ind.get(e[1], ""), "?")] += e[2] / e[4] / len(offs)
    T.N_PICK, T.N_BIG = 8, 2
    tot = sum(sec.values()) or 1
    top = sorted(sec.items(), key=lambda x: -x[1])[:2]
    return runs, sls / len(offs), [(k, v / tot * 100) for k, v in top], dates, snaps


def main():
    out = ["# 포트폴리오 기준선 — 종목 수 × 필터 (Y8-keep+SL20 · 체결 D · 자리 5벌 중앙값)", "",
           "| 구성 | 필터 | 연복리 | MDD | 변동성(연) | Sharpe | Calmar | 앞/뒤(연환산) | 5벌 범위 | 연 회전(거래/년) | 손절(9.5년) | 업종 비중 상위 2 |",
           "|---|---|---|---|---|---|---|---|---|---|---|---|"]
    keep = {}
    for kind, n, name in (("big", 8, "8 (큰2+6, 지금)"), ("even", 8, "8 고르게"), ("even", 20, "20 고르게"),
                          ("even", 30, "30 고르게"), ("all", 0, "후보 전체")):
        for f, fn in ((set(), "OFF"), (ALL, "ON")):
            runs, sl, top, dates, snaps = run(kind, n, f)
            m = lambda k: St.median(r[k] for r in runs)
            yrs = (len(dates) - 1) / 12
            out.append(f"| {name} | {fn} | {m('cagr'):+.1f}% | {m('mdd'):.1f}% | {m('vol'):.0f}% | {m('sharpe'):.2f} | {m('calmar'):.2f} | "
                       f"{m('early'):+.1f} / {m('late'):+.1f}% | {min(r['cagr'] for r in runs):+.1f}~{max(r['cagr'] for r in runs):+.1f}% | "
                       f"{m('tr') / yrs:.0f} | {sl:.0f} | " + " · ".join(f"{k} {v:.0f}%" for k, v in top) + " |")
            print(out[-1], flush=True)
            keep[(name, fn)] = runs
            if (kind, fn) == ("all", "ON"):
                dsnap = (dates, snaps)
    ys = list(keep[("후보 전체", "OFF")][0]["yearly"])
    out += ["", "## 연도별(5벌 중앙)", "", "| 구성 | 필터 | " + " | ".join(map(str, ys)) + " |", "|---|---|" + "---|" * len(ys)]
    for (n, f), runs in keep.items():
        out.append(f"| {n} | {f} | " + " | ".join(f"{St.median(r['yearly'].get(y, 0) for r in runs) * 100:+.0f}%" for y in ys) + " |")
    # 탈락 종목 — 중복 통제
    dates, snaps = dsnap
    idx = {d: i for i, d in enumerate(dates)}
    per_co, aug = defaultdict(lambda: defaultdict(list)), defaultdict(list)
    for d, sn in snaps.items():
        i = idx[d]
        univ = sorted(sn.univ, key=lambda c: -sn.univ[c]["cap"])[:400]
        b12 = St.mean(AB.fwd(dates, i, c, 12) for c in univ) if univ else 1
        groups = [(c, w) for c, w in getattr(sn, "dropped", [])] + [(c, "(남은 후보)") for c in sn.passers]
        for c, w in groups:
            x = (AB.fwd(dates, i, c, 12) - b12) * 100
            per_co[w][c].append(x)
            if d[4:6] == "08":
                aug[w].append(x)
    out += ["", "## 탈락 종목 12개월 뒤 시장 대비(%p) — 중복 통제", "",
            "| 사유 | 회사 수 | 회사별 평균의 평균 | 회사별 평균의 중앙 | 8월 판단일만 건수 | 8월만 평균 | 8월만 중앙 |", "|---|---|---|---|---|---|---|"]
    for w in ("경고공시", "이익률급락", "부실", "(남은 후보)"):
        co = [St.mean(v) for v in per_co[w].values()]
        a = aug[w]
        out.append(f"| {w} | {len(co):,} | {St.mean(co):+.1f} | {St.median(co):+.1f} | {len(a):,} | "
                   f"{(St.mean(a) if a else 0):+.1f} | {(St.median(a) if a else 0):+.1f} |")
    out += ["", "후보 전체: 판단일 후보를 모두 같은 비중으로(자리 흔들기 의미 없어 1벌). 회전 = 거래 수/년(사고팔기 각각 1).",
            "거래비용·체결은 모두 같은 모델(D, 0.25%/쪽+슬리피지 0.3%). 유동성: 후보는 이미 60일 평균 거래대금 5억+ 만."]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "baseline.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
