"""실적 개선 → 발표 후 주가 — '추천주' 근거가 되는가.

사건   분기·반기·사업보고서 제출(DART 접수일). 다음 거래일 종가에 산다.
       대형주는 잠정실적을 먼저 내므로 보고서 날짜는 늦은 편 — 그래도 실제로
       따라 할 수 있는 날짜라 이걸 쓴다.
신호   흑자전환 · 영업이익률 개선폭 상위/하위 10%(같은 발표 시즌 안에서 순위)
       · 매출 +20% 이상이면서 영업이익 +50% 이상
조건   진입 전 60일 평균 거래대금 5억 미만은 뺀다(실제로 못 산다)
비교   시장 = 전 종목 단순평균(종목별 -60~+100% 로 자름). 위약 = 같은 종목
       공시일 ±60거래일(앞뒤 10일 제외) 무작위 날짜.
통과   비용(0.4%p) 뺀 월 +1%p · 발표 시즌 60% 이상 · 연도 75% 이상 · 위약 9/10
"""
import bisect, random, statistics as st, sys, zlib
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S

COST = 0.4


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def main():
    C, V, _ = S.load()
    days = list(C.index)
    pos = {d: i for i, d in enumerate(days)}
    amt60 = (C * V).rolling(60, min_periods=20).mean()
    R = C.values
    Vv = V.fillna(1).values
    col = {c: j for j, c in enumerate(C.columns)}

    def ret(j, a, b):
        x, y = R[a, j], R[b, j]
        if not (x > 0 and y > 0) or Vv[a, j] <= 0 or Vv[b, j] <= 0:
            return None
        return float(np.clip((y / x - 1) * 100, -60, 100))

    mk = {}
    def market(a, b):
        if (a, b) not in mk:
            x, y = R[a], R[b]
            ok = (x > 0) & (y > 0) & (Vv[a] > 0) & (Vv[b] > 0)
            mk[(a, b)] = float(np.clip((y[ok] / x[ok] - 1) * 100, -60, 100).mean())
        return mk[(a, b)]

    ev = []
    for r in config.read_csv(config.DATA_DIR / "qfin.csv"):
        c = r["종목코드"]
        if c not in col:
            continue
        s1, s0, o1, o0 = (num(r[k]) for k in ("매출_당기", "매출_전기", "영익_당기", "영익_전기"))
        if o1 is None or o0 is None:
            continue
        i = bisect.bisect_right(days, r["접수일"])
        if i >= len(days):
            continue
        a = amt60.iat[i, col[c]] if i < len(amt60) else None
        if not (a and a >= 5e8):
            continue
        m1 = o1 / s1 * 100 if s1 and s1 > 0 else None
        m0 = o0 / s0 * 100 if s0 and s0 > 0 else None
        ev.append({"c": c, "j": col[c], "i": i, "d": r["접수일"], "season": f'{r["연도"]}{r["보고서"]}',
                   "turn": o0 < 0 < o1,
                   "dm": (m1 - m0) if m1 is not None and m0 is not None else None,
                   "boom": bool(s1 and s0 and s0 > 0 and o0 > 0 and s1 / s0 >= 1.2 and o1 / o0 >= 1.5)})
    # 이익률 개선폭 순위는 같은 발표 시즌 안에서 매긴다
    by = defaultdict(list)
    for e in ev:
        if e["dm"] is not None:
            by[e["season"]].append(e)
    for es in by.values():
        es.sort(key=lambda e: e["dm"])
        n = len(es)
        for k, e in enumerate(es):
            e["dec"] = int(k * 10 / n)
    print(f"사건 {len(ev):,}건 · 발표 시즌 {len(by)}개 ({min(by)}~{max(by)})\n")

    def evaluate(label, es, h):
        real, seas, yrs, src = [], defaultdict(list), defaultdict(list), []
        for e in es:
            b = e["i"] + h
            if b >= len(days):
                continue
            x = ret(e["j"], e["i"], b)
            if x is None:
                continue
            v = x - market(e["i"], b)
            real.append(v); seas[e["season"]].append(v); yrs[e["d"][:4]].append(v); src.append(e)
        if len(real) < 40:
            print(f"  {label:<26} {h:>2}일 표본 {len(real)} (부족)"); return
        rng = random.Random(zlib.crc32(f"{label}{h}".encode()))
        plac = []
        for _ in range(10):
            vv = []
            for e in src:
                lo, hi = max(0, e["i"] - 60), min(len(days) - h - 1, e["i"] + 60)
                for _t in range(8):
                    k = rng.randint(lo, hi)
                    if abs(k - e["i"]) > 10:
                        break
                x = ret(e["j"], k, k + h)
                if x is not None:
                    vv.append(x - market(k, k + h))
            plac.append(st.mean(vv))
        mean = st.mean(real)
        net_m = (mean - COST) / (h / 21)
        sw = sum(1 for v in seas.values() if len(v) >= 5 and st.mean(v) > 0)
        stt = sum(1 for v in seas.values() if len(v) >= 5)
        yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
        sm = [st.mean(v) for v in seas.values() if len(v) >= 5]
        t = st.mean(sm) / (st.pstdev(sm) / len(sm) ** .5) if len(sm) > 2 and st.pstdev(sm) else 0
        beat = sum(1 for p in plac if mean > p)
        ok = net_m >= 1 and stt and sw / stt >= .6 and yw / len(yrs) >= .75 and beat >= 9
        print(f"  {label:<26} {h:>2}일 {len(real):>6}건 평균{mean:+5.2f} 중앙{st.median(real):+5.2f} "
              f"│ 월환산(비용뺌){net_m:+5.2f} 시즌{sw}/{stt} 연도{yw}/{len(yrs)} t={t:+.1f} "
              f"│ 위약{st.mean(plac):+5.2f}({beat}/10) {'★통과' if ok else ''}")
        print(f"  {'':<26}     연도별 " + " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(yrs.items())))

    groups = [("전체(기준)", ev),
              ("흑자전환", [e for e in ev if e["turn"]]),
              ("이익률 개선 상위10%", [e for e in ev if e.get("dec") == 9]),
              ("이익률 개선 하위10%", [e for e in ev if e.get("dec") == 0]),
              ("매출+20%·이익+50%", [e for e in ev if e["boom"]]),
              ("상위10% ∩ 흑자전환 제외", [e for e in ev if e.get("dec") == 9 and not e["turn"]])]
    for h in (21, 63):
        print(f"━━ {h}거래일 보유 ━━")
        for lab, es in groups:
            evaluate(lab, es, h)
        print()


if __name__ == "__main__":
    main()
