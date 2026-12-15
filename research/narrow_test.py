"""후보(흑자전환−경고−이익률급락)를 10개로 줄이는 기준 — 결과 보기 전에 네 가지만 정했다.

  지속성     가장 최근 분기(120일 안 제출)도 영업이익 흑자
  지속·개선  최근 분기 영업이익이 작년 같은 분기보다 큼(흑자)
  전환 폭    (올해 영업이익 − 작년) ÷ 올해 매출 이 큰 순
  매출 동반  매출 증가율이 큰 순(매출이 줄었으면 뺌)
비교  같은 후보군에서 무작위 10개(200번) · 지금 화면 순서(거래대금 상위 10)
      기준일 2022-04~ 매달, 3개월 보유, 폐지 종목 포함(분기 자료는 현재 상장만).
판단  10개면 운이 크다 — 해마다 후보군 평균을 이기는지(4/5)와 무작위 10개 대비
      전략 백분위(95)를 같이 본다.
"""
import bisect, random, statistics as st, sys, zlib, datetime as dt
from collections import defaultdict
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S
from turn_test import load_all, num
from final_test import WARN, NOT_BAD, minus_days

COST, N, H = 0.4, 10, 3


def main():
    C, V, live = load_all()
    days = list(C.index)
    pos = {d: i for i, d in enumerate(days)}
    me = S.month_ends(days)
    R, Vv = C.values, V.fillna(0).values
    col = {c: j for j, c in enumerate(C.columns)}
    amt60 = (C * V).rolling(60, min_periods=20).mean().values
    ok = (R > 0) & (Vv > 0)
    last_ok = np.full(R.shape, -1, dtype=int)
    for i in range(R.shape[0]):
        last_ok[i] = np.where(ok[i], i, last_ok[i - 1] if i else -1)

    def ret(j, a, b):
        if not ok[a, j]:
            return None
        k = last_ok[b, j]
        return None if k < a else float(np.clip((R[k, j] / R[a, j] - 1) * 100, -100, 100))

    warn = defaultdict(list)
    for f in ("titles_B_2022.csv", "titles_I_2022.csv", "titles_raw.csv"):
        p = config.DATA_DIR / f
        if p.exists():
            for r in config.read_csv(p):
                t = r["제목"].replace(" ", "")
                if any(k in t for k in WARN) and not any(k in t for k in NOT_BAD):
                    warn[r["종목코드"]].append(r["일자"])
    for k in warn:
        warn[k].sort()

    def warned(c, d0):
        ds = warn.get(c)
        if not ds:
            return False
        i = bisect.bisect_left(ds, minus_days(d0, 90))
        return i < len(ds) and ds[i] <= d0

    ann = defaultdict(dict)
    qrows, season = defaultdict(list), defaultdict(list)
    for f in ("qfin.csv", "qfin_delisted.csv"):
        p = config.DATA_DIR / f
        if not p.exists():
            continue
        for r in config.read_csv(p):
            s1, s0, o1, o0 = (num(r[k]) for k in ("매출_당기", "매출_전기", "영익_당기", "영익_전기"))
            if r["보고서"] == "4Q":
                ann[int(r["연도"])][r["종목코드"]] = (o1, o0, s1, s0, r["접수일"])
            if f == "qfin.csv" and o1 is not None and o0 is not None:
                m1 = o1 / s1 * 100 if s1 and s1 > 0 else None
                m0 = o0 / s0 * 100 if s0 and s0 > 0 else None
                e = {"d": r["접수일"], "o1": o1, "o0": o0,
                     "dm": (m1 - m0) if m1 is not None and m0 is not None else None}
                qrows[r["종목코드"]].append(e)
                if e["dm"] is not None:
                    season[f'{r["연도"]}{r["보고서"]}'].append(e)
    for es in season.values():
        es.sort(key=lambda e: e["dm"])
        for k, e in enumerate(es):
            e["dec"] = int(k * 10 / len(es))
    for c in qrows:
        qrows[c].sort(key=lambda e: e["d"])

    def latest_q(c, d0):
        qs = qrows.get(c)
        if not qs:
            return None
        i = bisect.bisect_right([e["d"] for e in qs], d0) - 1
        return qs[i] if i >= 0 and qs[i]["d"] >= minus_days(d0, 120) else None

    SEL = ("거래대금 상위10(지금 화면)", "지속성", "지속·개선", "전환 폭", "매출 동반")
    res = {k: [] for k in SEL}
    pool_ex, n_pool = [], []
    for d0 in [d for d in me if "202204" <= d[:6]]:
        i0, k0 = pos[d0], me.index(d0)
        if k0 + H >= len(me):
            continue
        i1 = pos[me[k0 + H]]
        fy = int(d0[:4]) - 1 if int(d0[4:6]) >= 4 else int(d0[:4]) - 2
        univ, pool = [], []
        for c, j in col.items():
            if not (amt60[i0, j] >= 5e8):
                continue
            x = ret(j, i0, i1)
            if x is None:
                continue
            univ.append(x)
            a = ann[fy].get(c)
            if not (a and a[0] is not None and a[1] is not None and a[1] < 0 < a[0] and a[4] <= d0):
                continue
            q = latest_q(c, d0)
            if warned(c, d0) or (q and q.get("dec") == 0):
                continue
            o1, o0, s1, s0, _ = a
            pool.append({"x": x, "amt": amt60[i0, j],
                         "persist": bool(q and q["o1"] > 0),
                         "qgrow": bool(q and q["o1"] > 0 and q["o1"] > q["o0"]),
                         "jump": (o1 - o0) / s1 if s1 and s1 > 0 else None,
                         "sg": (s1 / s0 - 1) if s1 and s0 and s0 > 0 else None})
        if len(univ) < 100 or len(pool) < 2 * N:
            continue
        base = st.mean(univ)
        pm = st.mean(p["x"] for p in pool) - base
        pool_ex.append((d0, pm)); n_pool.append(len(pool))
        byamt = sorted(pool, key=lambda p: -p["amt"])
        picks = {
            "거래대금 상위10(지금 화면)": byamt[:N],
            "지속성": [p for p in byamt if p["persist"]][:N],
            "지속·개선": [p for p in byamt if p["qgrow"]][:N],
            "전환 폭": sorted([p for p in pool if p["jump"] is not None], key=lambda p: -p["jump"])[:N],
            "매출 동반": sorted([p for p in pool if p["sg"] is not None and p["sg"] > 0], key=lambda p: -p["sg"])[:N],
        }
        rng = random.Random(zlib.crc32(d0.encode()))
        xs = [p["x"] for p in pool]
        sims = [st.mean(rng.sample(xs, N)) - base for _ in range(200)]
        for k, p in picks.items():
            if len(p) >= 5:
                res[k].append((d0, st.mean(q["x"] for q in p) - base, pm, sims, len(p)))

    print(f"후보군 평균 {st.mean(n_pool):.0f}종목에서 10개 고르기 · 3개월 보유 · 기준일 {len(pool_ex)}개\n")
    nonov = pool_ex[::H]
    yrs = defaultdict(list)
    for d, x in nonov:
        yrs[d[:4]].append(x - COST)
    print(f"  {'후보군 전체(기준)':<24} 월환산(비용뺌) {st.mean(x - COST for _, x in nonov) / H:+5.2f}%p · "
          + " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(yrs.items())))
    for k, rows in res.items():
        nv = rows[::H]
        if not nv:
            continue
        ex = [x - COST for _, x, _, _, _ in nv]
        vs_pool = [x - p for _, x, p, _, _ in nv]
        agg = [st.mean(r[3][s] - COST for r in nv) for s in range(200)]
        pct = sum(1 for a in agg if st.mean(ex) > a) / 2
        y2 = defaultdict(list)
        for d, x, p, _, _ in nv:
            y2[d[:4]].append(x - p)
        yw = sum(1 for v in y2.values() if st.mean(v) > 0)
        print(f"  {k:<24} 월환산(비용뺌) {st.mean(ex) / H:+5.2f}%p · 후보군보다 {st.mean(vs_pool) / H:+5.2f}%p/월 "
              f"· 후보군 이긴 해 {yw}/{len(y2)} · 무작위10 대비 백분위 {pct:.0f} · 평균 {st.mean(r[4] for r in rows):.0f}개")
        print(f"  {'':<24} 후보군 대비 연도별 " + " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(y2.items())))


if __name__ == "__main__":
    main()
