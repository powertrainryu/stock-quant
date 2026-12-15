"""turnaround 생존편향 측정 — 같은 규칙을 '지금 상장만' vs '폐지 포함' 으로.

규칙(단순판): 전년 영업손실 → 당해 영업이익 (사업보고서). 사업보고서 접수 뒤,
그 해 4월부터 다음 해 3월까지 매달 기준일. 60일 평균 거래대금 5억 이상만.
폐지 종목은 가격이 끊긴 날의 마지막 가격으로 정산한다(정리매매가 = 실제 손실).
두 결과의 차이가 곧 생존편향의 크기다.
통과: 비용(0.4%p) 뺀 월 +1%p · 기간 60% · 연도 75% · 무작위 전략 200개 중 백분위 95.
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


def load_all():
    C, V, _ = S.load()
    live = set(C.columns)
    d = config.DATA_DIR / "delisted_px"
    extra_c, extra_v = {}, {}
    for f in d.glob("*.csv"):
        df = pd.read_csv(f, index_col=0, dtype={0: str})
        df.index = df.index.astype(str)
        extra_c[f.stem], extra_v[f.stem] = df["Close"], df["Volume"]
    if extra_c:
        C = pd.concat([C, pd.DataFrame(extra_c).reindex(C.index)], axis=1)
        V = pd.concat([V, pd.DataFrame(extra_v).reindex(V.index)], axis=1)
    return C, V, live


def main():
    C, V, live = load_all()
    days = list(C.index)
    pos = {d: i for i, d in enumerate(days)}
    me = S.month_ends(days)
    R, Vv = C.values, V.fillna(0).values
    col = {c: j for j, c in enumerate(C.columns)}
    amt60 = (C * V).rolling(60, min_periods=20).mean().values
    # 마지막으로 거래된 날(가격 있고 거래량>0) — 폐지·정지 뒤에는 그 가격으로 정산
    last_ok = np.full(R.shape, -1, dtype=int)
    ok = (R > 0) & (Vv > 0)
    for i in range(R.shape[0]):
        last_ok[i] = np.where(ok[i], i, last_ok[i - 1] if i else -1)

    def ret(j, a, b):
        if not ok[a, j]:
            return None
        k = last_ok[b, j]
        if k < a:
            return None
        return float(np.clip((R[k, j] / R[a, j] - 1) * 100, -100, 100))

    ann = defaultdict(dict)
    for f in ("qfin.csv", "qfin_delisted.csv"):
        p = config.DATA_DIR / f
        if not p.exists():
            continue
        for r in config.read_csv(p):
            if r["보고서"] == "4Q":
                ann[int(r["연도"])][r["종목코드"]] = (num(r["영익_당기"]), num(r["영익_전기"]), r["접수일"])
    n_del = sum(1 for y in ann.values() for c in y if c not in live)
    print(f"연간 실적 {sum(len(v) for v in ann.values()):,}건 (폐지 종목 {n_del:,}) · 가격 {C.shape[1]:,}종목 "
          f"(폐지 {C.shape[1] - len(live):,})\n")

    res = {tag: defaultdict(list) for tag in ("지금 상장만", "폐지 포함")}
    for fy in range(2018, 2026):
        forms = [d for d in me if f"{fy + 1}04" <= d[:6] <= f"{fy + 2}03"]
        for d0 in forms:
            i0 = pos[d0]
            k0 = me.index(d0)
            base_rows = []
            for c, (o1, o0, rd) in ann[fy].items():
                j = col.get(c)
                if j is None or o1 is None or o0 is None or rd > d0:
                    continue
                if not (amt60[i0, j] >= 5e8):
                    continue
                base_rows.append((c, j, o0 < 0 < o1))
            for H in (3, 6):
                if k0 + H >= len(me):
                    continue
                i1 = pos[me[k0 + H]]
                for tag in res:
                    univ = [(t, x) for c, j, t in base_rows
                            if (tag == "폐지 포함" or c in live) and (x := ret(j, i0, i1)) is not None]
                    if len(univ) < 50:
                        continue
                    xs = [x for _, x in univ]
                    pick = [x for t, x in univ if t]
                    if len(pick) < 5:
                        continue
                    base = st.mean(xs)
                    rng = random.Random(zlib.crc32(f"{tag}{d0}{H}".encode()))
                    sims = [st.mean(rng.sample(xs, len(pick))) - base for _ in range(200)]
                    res[tag][H].append((d0, st.mean(pick) - base, len(pick), sims))

    for H in (3, 6):
        print(f"━━ {H}개월 보유 ━━")
        for tag, by in res.items():
            rows = by[H]
            if not rows:
                continue
            nonov = rows[::H]
            ex = [x - COST for _, x, _, _ in nonov]
            agg = [st.mean(r[3][k] - COST for r in nonov) for k in range(200)]
            pct = sum(1 for a in agg if st.mean(ex) > a) / 2
            yrs = defaultdict(list)
            for d, x, _, _ in nonov:
                yrs[d[:4]].append(x - COST)
            m = st.mean(ex) / H
            pr = sum(1 for v in ex if v > 0) / len(ex) * 100
            yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
            t = st.mean(ex) / ((st.pstdev(ex) or 1) / len(ex) ** .5)
            okk = m >= 1 and pr >= 60 and yw / len(yrs) >= .75 and pct >= 95
            print(f"  {tag:<8} 평균 {st.mean(r[2] for r in rows):4.0f}종목 · {len(ex)}회 · 월환산(비용뺌) {m:+5.2f}%p "
                  f"앞선 {pr:3.0f}% 연도 {yw}/{len(yrs)} t={t:+.1f} 무작위 백분위 {pct:.0f} {'★통과' if okk else ''}")
            print(f"  {'':<8} 연도별 " + " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(yrs.items())))
        print()


if __name__ == "__main__":
    main()
