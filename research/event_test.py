"""[17차] 새로 늘어난 '주주환원' 공시가 사도 되는 신호인가 — 로컬 자료만(공시 제목 2022-01~2026-09, 네이버 수정주가).

왜 지금: 2024 밸류업 정책 뒤로 자사주 '소각'·기업가치제고계획 공시가 크게 늘었다. 9월 검증 때 살아남은 유일한
'사라' 신호가 자사주 취득(1개월 +1%p 남짓)이었는데, 소각은 취득보다 강한 약속(주식 수가 실제로 준다)이다.

결과 보기 전에 고정(2026-10-31)
  사건   E1 주식소각결정 · E2 기업가치제고계획(밸류업) · E3 자기주식취득결정(대조 — 이미 아는 값) · E4 현금·현물배당결정
         정정·자회사 건 제외, 같은 종목 같은 사건 90일 안 반복은 첫 건만
  진입   공시 다음 거래일 종가. 60일 평균 거래대금 5억 미만 제외. 폐지 종목 포함.
  잼     21·63 거래일, 시장(전 종목 단순평균) 대비 · 위약 = 같은 종목 ±60거래일 무작위(앞뒤 10일 제외) 10번
  통과   63일 시장 대비가 비용(0.4%p) 빼고 +1%p 이상 · 연도 75% 이상 플러스 · 위약보다 좋음 8/10

결과(2026-10-31) — 넷 다 기준 미달(위약을 못 이김)
  E1 주식소각 650건 63일 +3.1%p(중앙 -1.7)·4/5년·위약 0/10 · E2 밸류업 709건 +5.5(중앙 +0.5)·3/3년·위약 4/10
  E3 자사주취득 477건 +1.7·위약 2/10 · E4 배당결정 4,390건 +1.4·위약 0/10
  → 평균은 플러스지만 '같은 종목 아무 날' 도 그만큼 올랐다 = 공시 날짜가 아니라 '그런 회사' 라서(대형·금융·지주, 2025~26 대형주 장).
    중앙값이 0 근처라 몇 개 대박이 평균을 끌었다. 날짜에 맞춰 사는 신호로 쓰지 말 것.
"""
import bisect
import datetime as dt
import random
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import overhang_test as O

EVENTS = {"E1 주식소각": ("주식소각결정",), "E2 밸류업계획": ("기업가치제고계획",),
          "E3 자사주취득": ("자기주식취득결정",), "E4 배당결정": ("현금ㆍ현물배당결정", "현금·현물배당결정")}
NOT = ("정정", "자회사", "종속회사", "취소", "철회", "신탁계약")


def main():
    C, V = O.load_px()
    days = list(C.index)
    R, Vv = C.values, V.fillna(0).values
    col = {c: j for j, c in enumerate(C.columns)}
    mk = {}

    def market(a, b):
        if (a, b) not in mk:
            x, y = R[a], R[b]
            ok = (x > 0) & (y > 0) & (Vv[a] > 0)
            mk[(a, b)] = float(np.clip((y[ok] / x[ok] - 1) * 100, -60, 100).mean())
        return mk[(a, b)]

    def ex(j, a, h):
        b = a + h
        if a < 0 or b >= len(days):
            return None
        x, y = R[a, j], R[b, j]
        if not x > 0:
            return None
        ret = float(np.clip((y / x - 1) * 100, -60, 100)) if y > 0 else -60.0
        return ret - market(a, b)

    rows = []
    for f in ("titles_I_2022.csv", "titles_B_2022.csv", "titles_raw.csv"):
        rows += config.read_csv(config.DATA_DIR / f)
    rows.sort(key=lambda r: r["일자"])
    last, G = {}, defaultdict(list)
    rng = random.Random(17)
    for r in rows:
        t = r["제목"].replace(" ", "")
        if any(n in t for n in NOT):
            continue
        g = next((k for k, ws in EVENTS.items() if any(w in t for w in ws)), None)
        c = r["종목코드"]
        if not g or c not in col:
            continue
        d = dt.date(int(r["일자"][:4]), int(r["일자"][4:6]), int(r["일자"][6:]))
        if (c, g) in last and (d - last[(c, g)]).days < 90:
            continue
        last[(c, g)] = d
        j = col[c]
        a = bisect.bisect_right(days, r["일자"])          # 다음 거래일
        if a < 70 or a + 63 >= len(days):
            continue
        if not np.nanmean(R[a - 60:a, j] * Vv[a - 60:a, j]) >= 5e8:
            continue
        r21, r63 = ex(j, a, 21), ex(j, a, 63)
        if r63 is None:
            continue
        pl = []
        for _ in range(10):
            for _t in range(20):
                k = a + rng.choice([x for x in range(-60, 61) if abs(x) > 10])
                v = ex(j, k, 63)
                if v is not None:
                    pl.append(v); break
        G[g].append((r["일자"][:4], r21, r63, pl))
    print(f"{'사건':<12}{'건수':>6}{'21일':>8}{'63일':>8}{'중앙63':>8}{'+해':>7}{'위약보다좋음':>10}")
    for g in EVENTS:
        L = G.get(g, [])
        if not L:
            continue
        m63 = st.mean(x[2] for x in L)
        yrs = defaultdict(list)
        for x in L:
            yrs[x[0]].append(x[2])
        pos = sum(1 for v in yrs.values() if len(v) >= 15 and st.mean(v) > 0)
        tot = sum(1 for v in yrs.values() if len(v) >= 15)
        better = sum(1 for t in range(10) if m63 > st.mean(x[3][t] for x in L if len(x[3]) > t))
        print(f"{g:<12}{len(L):>6}{st.mean(x[1] for x in L if x[1] is not None):>+8.1f}{m63:>+8.1f}"
              f"{st.median(x[2] for x in L):>+8.1f}{f'{pos}/{tot}':>7}{f'{better}/10':>10}")
        print("      연도별 63일: " + " · ".join(f"{y} {st.mean(v):+.1f}({len(v)})" for y, v in sorted(yrs.items()) if len(v) >= 15))


if __name__ == "__main__":
    main()
