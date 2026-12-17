"""종목 수 교차 검증(12-18) — '몇 개가 제일 좋나' 가 아니라 '몇 개면 운에 덜 흔들리나'.
같은 엔진(Y8-keep+SL20·체결 D·실전 제외 조건 ON·비용). N = 5·8·10·15·20·30·50·후보 전체.
두 가지로 고른다
  고르게  시총순 같은 간격(자리 5벌)                       — 지금 방식
  무작위  후보 중 무작위 N개(씨앗 20벌)                    — 고르는 방식 자체의 운을 본다
보는 것: 연복리 중앙·범위(10~90%), MDD 중앙, Sharpe 중앙, 3년 창(12개)마다 '후보 전체' 를 이긴 비율.
⚠ 사후 분석. 여기서 N 을 골라 실전 규칙을 바꾸면 그것도 과최적화다 — 결정은 모의 A·B 로.
  python research/nstocks.py → backtest/nstocks.md
"""
import random
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL

ALL = {"경고공시", "이익률급락", "부실"}
SEED = None
_bl_pick = T.Snap.pick


def _pick(self, off):
    if SEED is None:
        return _bl_pick(self, off)
    n = T.N_PICK
    rng = random.Random(hash((SEED, self.d)) & 0xffffffff)
    ok = list(self.passers)
    return rng.sample(ok, n) if len(ok) > n else ok
T.Snap.pick = _pick


def window_wins(cv, base, dates, yrs=3):
    w, n = 0, 0
    for i in range(0, len(dates) - 12 * yrs, 6):
        j = i + 12 * yrs
        n += 1
        w += (cv[j] / cv[i]) > (base[j] / base[i])
    return w / n if n else 0


def main():
    global SEED
    T.PIT, T.PIT_ON, T.EXEC = True, ALL, "D"
    dates, snaps = A.setup()
    BL.MODE = ("all", 0); T.N_PICK, T.N_BIG = 999, 0; SEED = None
    base, _ = T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)
    bst = S.stats(base, dates)
    out = ["# 종목 수 교차 검증 (Y8-keep+SL20 · 체결 D · 실전 제외 조건 ON)", "",
           "⚠ 사후 분석 — 결정은 모의 A·B 로. '3년 창 승률' = 6개월씩 밀며 3년 구간마다 후보 전체(같은 비중)를 이긴 비율.", "",
           f"기준 · 후보 전체 같은 비중: 연 {bst['cagr']:+.1f}% · MDD {bst['mdd']:.1f}% · Sharpe {bst['sharpe']:.2f}", "",
           "| N | 고르는 법 | 연복리 중앙 | 연복리 10~90% | MDD 중앙 | Sharpe 중앙 | 3년 창 승률 중앙 |",
           "|---|---|---|---|---|---|---|"]
    for n in (5, 8, 10, 15, 20, 30, 50):
        for how in ("고르게", "무작위"):
            T.N_PICK, T.N_BIG = n, 0
            BL.MODE = ("even", n)
            rows, ww = [], []
            trials = T.OFFSETS if how == "고르게" else range(20)
            for t in trials:
                SEED = None if how == "고르게" else t
                cv, _ = T.simulate(snaps, dates, "Y8", "keep", "SL20", t if how == "고르게" else 0.5)
                rows.append(S.stats(cv, dates)); ww.append(window_wins(cv, base, dates))
            SEED = None
            cs = sorted(r["cagr"] for r in rows)
            q = lambda p: cs[min(len(cs) - 1, int(p * len(cs)))]
            out.append(f"| {n} | {how}({len(rows)}벌) | {St.median(cs):+.1f}% | {q(0.1):+.1f} ~ {q(0.9):+.1f}% | "
                       f"{St.median(r['mdd'] for r in rows):.1f}% | {St.median(r['sharpe'] for r in rows):.2f} | {St.median(ww):.0%} |")
            print(out[-1], flush=True)
    T.N_PICK, T.N_BIG = 8, 2
    out += ["", "읽는 법: 범위(10~90%)가 좁을수록 '어떤 종목이 걸리느냐' 운에 덜 흔들린다. 중앙값이 후보 전체보다 확실히 높지 않으면 "
            "그 N 에서 고르는 힘이 따로 있다고 보기 어렵다."]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "nstocks.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
