"""민감도 — 반도체·시총 큰 2칸을 빼고 '종목 선정부터 다시' 돌린다(12-16 형 리뷰).

  기준  지금 규칙(큰 2 + 골고루 6)
  A     반도체·전자(KSIC 26) 편입 금지 — 후보 목록에서 아예 뺀다
  B     큰 2칸 없음 — 8칸 모두 시총순 같은 간격
  C     큰 2칸에서만 반도체 제외(큰 2 = 반도체 아닌 시총 1·2위), 나머지 6칸은 그대로
공통: Y8-keep+SL20 · 체결 D · 8칸 · 자리 5벌(중앙값) · 2017-04~2026-11.
⚠ 백테스트 선정에는 실전(recommend.py)의 '경고 공시·부실 제외' 가 없다(PER·매출·시총·거래대금만) — 알려진 차이.
  python research/sensitivity.py → backtest/sensitivity.md
"""
import math
import statistics as S
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A

SEMI = {c for c, k in A.ind.items() if k == "26"}
MODE = "base"
_orig_init = T.Snap.__init__


def _init(self, *a, **k):
    _orig_init(self, *a, **k)
    if MODE == "A":
        self.passers = [c for c in self.passers if c not in SEMI]
T.Snap.__init__ = _init


def _pick(self, off):
    ok = self.passers
    if MODE == "B":
        big, rest, k = [], ok, T.N_PICK
    elif MODE == "C":
        big = [c for c in ok if c not in SEMI][:T.N_BIG]
        rest, k = [c for c in ok if c not in big], T.N_PICK - T.N_BIG
    else:
        big, rest, k = ok[:T.N_BIG], ok[T.N_BIG:], T.N_PICK - T.N_BIG
    if len(rest) < k:
        return (big + rest)[:T.N_PICK]
    step = len(rest) / k
    return big + [rest[int(step * i + step * off)] for i in range(k)]
T.Snap.pick = _pick


def stats(curve, dates):
    rets = [curve[i + 1] / curve[i] - 1 for i in range(len(curve) - 1)]
    cagr = T.cagr(curve, dates, dates[0], dates[-1])
    mdd = T.mdd(curve)
    sh = S.mean(rets) / S.pstdev(rets) * math.sqrt(12) if S.pstdev(rets) else 0
    return {"cagr": cagr, "mdd": mdd, "sharpe": sh, "calmar": cagr / -mdd if mdd else 0,
            "early": T.cagr(curve, dates, dates[0], "20200331"), "late": T.cagr(curve, dates, T.SPLIT, dates[-1]),
            "yearly": T.yearly(curve, dates)}


def main():
    global MODE
    T.EXEC = "D"
    out = ["# 민감도 — 반도체·큰 2칸 (Y8-keep+SL20 · 체결 D · 8칸 · 자리 5벌 중앙값)", "",
           "종목 선정부터 다시 돌렸다(빠진 자리엔 그때 실제로 들어왔을 종목이 들어감).",
           "⚠ 백테스트 선정에는 실전의 '경고 공시·부실 제외' 가 없다 — 알려진 차이.", ""]
    rows, yrs, contrib = {}, {}, {}
    for MODE, name in (("base", "기준(큰2+골고루6)"), ("A", "A 반도체 편입 금지"), ("B", "B 큰 2칸 없음"), ("C", "C 큰 2칸에서만 반도체 제외")):
        dates, snaps = A.setup()
        runs, sells, sls, names = [], 0, 0, set()
        sec = defaultdict(float)
        for off in T.OFFSETS:
            log = []
            cv, tr = T.simulate(snaps, dates, "Y8", "keep", "SL20", off, log=log)
            runs.append(stats(cv, dates))
            for e in log:
                if e[2] == "SELL":
                    sells += 1; sls += bool(e[4]); continue
                names.add(e[1])
                sec[A.KSIC2.get(A.ind.get(e[1], ""), "?")] += e[2] * (e[3] - 1) / e[4] * 100 / len(T.OFFSETS)
        med = lambda k: S.median(r[k] for r in runs)
        rows[name] = (med("cagr"), med("mdd"), med("sharpe"), med("calmar"), med("early"), med("late"),
                      sells / 5, sls / 5, len(names), min(r["cagr"] for r in runs), max(r["cagr"] for r in runs))
        yrs[name] = {y: S.median(r["yearly"].get(y, 0) for r in runs) * 100 for y in runs[0]["yearly"]}
        tot = (len(dates) - 1) / 12
        contrib[name] = sorted(sec.items(), key=lambda x: -x[1])[:3]
        print(name, rows[name][:6], flush=True)
    out += ["| 실험 | 연복리 | MDD | Sharpe | Calmar | 앞(17~20) | 뒤(20~) | 매도/손절(9.5년) | 거쳐 간 종목 | 5벌 범위 |",
            "|---|---|---|---|---|---|---|---|---|---|"]
    for n, r in rows.items():
        out.append(f"| {n} | {r[0]:+.1f}% | {r[1]:.1f}% | {r[2]:.2f} | {r[3]:.2f} | {r[4]:+.1f}% | {r[5]:+.1f}% | "
                   f"{r[6]:.0f}/{r[7]:.0f} | {r[8]} | {r[9]:+.1f}~{r[10]:+.1f}% |")
    out += ["", "## 연도별 수익(5벌 중앙, 그해 말 대비)", "", "| 실험 | " + " | ".join(str(y) for y in next(iter(yrs.values()))) + " |",
            "|---|" + "---|" * len(next(iter(yrs.values())))]
    for n, y in yrs.items():
        out.append(f"| {n} | " + " | ".join(f"{v:+.0f}%" for v in y.values()) + " |")
    out += ["", "## 업종 기여 상위 3(전 기간 합 %p, 5벌 평균)", ""]
    for n, c in contrib.items():
        out.append(f"- {n}: " + " · ".join(f"{s} {v:+.0f}" for s, v in c))
    out += ["", "앞·뒤는 연환산 복리. Sharpe 는 월수익(무위험 0) 연환산. 반도체 = DART 표준산업분류 26(전자부품·컴퓨터·통신장비) — 삼성전자·SK하이닉스 포함."]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "sensitivity.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
