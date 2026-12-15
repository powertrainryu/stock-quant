"""[16차] '몇 종목만 계속 보며 사고팔기' — 종목마다 맞는 타이밍 규칙이 있고, 그게 앞으로도 맞나.

사용자 가설(10-31): 업종마다 한 종목씩 5종목을 정해 놓고 그 종목만 계속 사고팔면 '이때 사고 이때 판다' 가 보인다.

결과 보기 전에 고정
  대상   2018~2022 내내 상장·60일 평균 거래대금 20억+ 였던 종목(현재 상장, 네이버 수정주가)
  규칙   (매일 종가 판단, 다음 날 종가 체결, 한 번 사고팔 때 비용 0.5%p = 수수료·세금·호가)
         R1 추세     종가 > 60일 평균이면 보유, 아니면 현금
         R2 눌림     20일 수익률 ≤ -10% 면 사고, +10% 오르거나 20거래일 지나면 판다
         R3 박스권   1년 범위 아래 20% 에서 사고, 위 20% 에서 판다
         R4 RSI      14일 RSI < 30 에서 사고, > 70 에서 판다
         비교 = 같은 종목 그냥 들고 있기(B&H)
  배우기 2018-2021 에서 종목마다 B&H 대비 가장 좋았던 규칙을 고른다 = '그 종목을 파서 찾은 패턴'
  시험   2022-2026.09 에 그 규칙을 그대로 쓴다. 통과 = 고른 규칙이 B&H 를 이기는 종목 비율 > 55% 이고
         평균 연 초과수익 > 0, 그리고 '아무 규칙이나 무작위로 고른 것' 보다 낫다.
  5종목  업종마다 1종목씩 5종목 묶음을 무작위 1,000번 → 묶음 성적 분포(운으로 얼마나 흔들리나)

결과(2026-10-31) — 채택 안 함
  살아남은 종목만(1,151): 종목별로 배운 규칙 시험기간 +1.4%p/년·이긴 종목 63% (무작위 규칙 +0.8%p) → 겉보기 통과.
    그러나 2022·2024 하락장이라 '덜 들고 있기' 가 섞임. 노출 맞춘 위약 대비 타이밍 효과 R3 +4.2·R2 +2.6·R4 +2.2·R1 -5.7%p.
  폐지 종목 넣으면(1,250, 폐지 78): B&H 대비 R1 -15.8 · R2 눌림 -8.6 · R3 박스권 +0.1 · R4 -2.9%p.
    '떨어지면 산다' 는 계속 떨어져 폐지되는 종목에서 크게 진다(R2 폐지 종목 -69%p).
  → 종목을 파서 찾은 패턴은 무작위 규칙보다 연 0.6%p 낫는 정도, 폐지까지 넣으면 그냥 들고 있기와 같거나 못하다.
"""
import random
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S

COST = 0.005
SPLIT = "20220101"


def positions(c: np.ndarray) -> dict:
    n = len(c)
    s = pd.Series(c)
    out = {}
    ma = s.rolling(60).mean().values
    out["R1 추세"] = np.where(c > ma, 1.0, 0.0)
    r20 = s.pct_change(20).values
    p = np.zeros(n); hold = 0; buy = 0.0
    for t in range(n):
        if not hold and r20[t] <= -0.10:
            hold, buy, d = 1, c[t], 0
        elif hold:
            d += 1
            if c[t] >= buy * 1.10 or d >= 20:
                hold = 0
        p[t] = hold
    out["R2 눌림"] = p
    lo, hi = s.rolling(250).min().values, s.rolling(250).max().values
    pos = (c - lo) / np.where(hi > lo, hi - lo, np.nan)
    p = np.zeros(n); hold = 0
    for t in range(n):
        if not hold and pos[t] <= 0.2:
            hold = 1
        elif hold and pos[t] >= 0.8:
            hold = 0
        p[t] = hold
    out["R3 박스권"] = p
    d = s.diff()
    up, dn = d.clip(lower=0).rolling(14).mean(), (-d.clip(upper=0)).rolling(14).mean()
    rsi = (100 - 100 / (1 + up / dn.replace(0, np.nan))).values
    p = np.zeros(n); hold = 0
    for t in range(n):
        if not hold and rsi[t] < 30:
            hold = 1
        elif hold and rsi[t] > 70:
            hold = 0
        p[t] = hold
    out["R4 RSI"] = p
    return out


def ann_excess(c, p, a, b):
    """[a,b) 구간 연 수익률 차이(규칙 - B&H), %p. 판단은 다음 날 체결(p 를 하루 밀어 씀)."""
    r = np.diff(c[a:b]) / c[a:b - 1]
    pos = p[a:b - 1]
    pos = np.concatenate([[0.0], pos[:-1]])           # 어제 정한 걸 오늘 들고 있다
    trades = np.abs(np.diff(np.concatenate([[0.0], pos])))
    strat = np.prod(1 + pos * r - trades * COST)
    bh = np.prod(1 + r)
    yrs = len(r) / 250
    return ((strat ** (1 / yrs)) - (bh ** (1 / yrs))) * 100, bh ** (1 / yrs) * 100 - 100


def main():
    C, V, _ = S.load()
    days = list(C.index)
    a0 = days.index(next(d for d in days if d >= "20180102"))
    sp = days.index(next(d for d in days if d >= SPLIT))
    sec = {r["종목코드"]: r["업종명"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
    res = {}
    for code in C.columns:
        c = C[code].values.astype(float)
        v = V[code].values.astype(float) if code in V else None
        if np.isnan(c[a0:]).any() or v is None:
            continue
        turn = np.nanmean((c * v)[a0:sp])
        if turn < 2e9 or code not in sec:
            continue
        P = positions(c)
        isx = {k: ann_excess(c, p, a0 + 250, sp)[0] for k, p in P.items()}   # 1년은 지표 준비 기간
        oos = {k: ann_excess(c, p, sp, len(c))[0] for k, p in P.items()}
        best = max(isx, key=isx.get)
        res[code] = {"업종": sec[code], "고른규칙": best, "배운성적": isx[best], "시험성적": oos[best],
                     "규칙별시험": oos}
    n = len(res)
    print(f"대상 {n}종목 · 배우기 2019-2021 · 시험 2022-01~2026-09 · 비용 0.5%p/회\n")
    print("규칙별(모든 종목에 같은 규칙) 시험기간 연 초과수익(규칙 - 그냥 들고 있기):")
    for k in ("R1 추세", "R2 눌림", "R3 박스권", "R4 RSI"):
        L = [x["규칙별시험"][k] for x in res.values()]
        print(f"   {k:<8} 평균 {st.mean(L):+6.1f}%p · 중앙 {st.median(L):+6.1f} · B&H 이긴 종목 {sum(1 for x in L if x > 0) / n * 100:4.0f}%")
    L = [x["시험성적"] for x in res.values()]
    rnd = [random.Random(i).choice(list(x["규칙별시험"].values())) for i, x in enumerate(res.values())]
    print(f"\n종목마다 '배우기 기간에 제일 잘 맞던 규칙' 을 골라 시험기간에 쓰면:")
    print(f"   평균 {st.mean(L):+6.1f}%p · 중앙 {st.median(L):+6.1f} · B&H 이긴 종목 {sum(1 for x in L if x > 0) / n * 100:4.0f}%")
    print(f"   (비교) 규칙을 무작위로 고르면: 평균 {st.mean(rnd):+6.1f}%p · 이긴 종목 {sum(1 for x in rnd if x > 0) / n * 100:4.0f}%")
    b = [x["배운성적"] for x in res.values()]
    print(f"   배우기 기간에 보였던 성적: 평균 {st.mean(b):+6.1f}%p (→ 시험에서 얼마나 줄었나가 '패턴이 진짜냐' 의 답)")
    bysec = defaultdict(list)
    for code, x in res.items():
        bysec[x["업종"]].append(code)
    secs = [s for s, v in bysec.items() if v]
    rng = random.Random(16)
    port = []
    for _ in range(1000):
        pick = [rng.choice(bysec[s]) for s in rng.sample(secs, 5)]
        port.append(st.mean(res[c]["시험성적"] for c in pick))
    port.sort()
    print(f"\n업종 다른 5종목 묶음(무작위 1,000번) · '배운 규칙' 시험기간 연 초과수익:")
    print(f"   중앙 {st.median(port):+5.1f}%p · 이긴 묶음 {sum(1 for x in port if x > 0) / 10:4.1f}% · 하위10% {port[100]:+5.1f} · 상위10% {port[900]:+5.1f}")


if __name__ == "__main__":
    main()
