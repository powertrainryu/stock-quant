"""[14차] B1 발표일 무반응 · B2 업계 전염 · C1 시장 위험 온도 — 한 번에(가격 자료 1회 로드).

결과 보기 전 고정:
  B1 후보군 중 사업보고서 접수일 이틀 반응(시장 대비)이 ±1% 이내 → 매출 상위10. 대조 +3%↑ / -3%↓.
  B2 같은 표준산업(3자리)에서 그 해 흑자전환 ≥3곳인 업종의 후보만 → 매출 상위10.
  C1 월별 경고 공시 종목 수 ÷ 거래대금 5억+ 종목 수, 직전 12개월 대비 z. z>1(뜨거움) / z<-1(차가움) / 중간에서
     이후 3개월 시장(동일가중) 수익률과 후보 규칙(매출 상위10) 시장 대비 성적.
"""
import bisect, random, statistics as st, sys, zlib
from collections import defaultdict
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S
from turn_test import load_all, num
from final_test import WARN, NOT_BAD, minus_days

COST, HOLD, SPLIT, N = 0.4, 3, "202204", 10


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

    mkt_cache = {}
    def market(a, b):
        if (a, b) not in mkt_cache:
            good = (amt60[a] >= 5e8) & ok[a]
            xs = [x for j in np.where(good)[0] if (x := ret(j, a, b)) is not None]
            mkt_cache[(a, b)] = st.mean(xs) if len(xs) >= 100 else None
        return mkt_cache[(a, b)]

    warn = defaultdict(list)
    for f in ("titles_B_2019.csv", "titles_I_2019.csv", "titles_B_2022.csv", "titles_I_2022.csv", "titles_raw.csv"):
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
                e = {"d": r["접수일"], "dm": (m1 - m0) if m1 is not None and m0 is not None else None}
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

    ind = {r["종목코드"]: (r.get("업종코드") or "")[:3] for r in config.read_csv(config.DATA_DIR / "induty.csv")}
    # 업종별 그 해 흑자전환 수
    turn_by_ind = defaultdict(lambda: defaultdict(int))
    for fy, d in ann.items():
        for c, (o1, o0, _, _, _) in d.items():
            if o1 is not None and o0 is not None and o0 < 0 < o1 and ind.get(c):
                turn_by_ind[fy][ind[c]] += 1

    def reaction(c, j, filed):
        """접수일 전날 종가 → 접수 다음 거래일 종가, 시장 대비(%)."""
        k = bisect.bisect_left(days, filed)
        if k < 1 or k + 1 >= len(days):
            return None
        x, m = ret(j, k - 1, k + 1), market(k - 1, k + 1)
        return None if x is None or m is None else x - m

    NAMES = ("현재 규칙(매출 상위10)", "B1 발표 무반응(±1%)", "B1대조 반응 +3%↑", "B1대조 반응 -3%↓",
             "B2 업계 흑자전환 3곳+", "B2대조 업계 흑자전환 1곳뿐")
    out = {k: defaultdict(list) for k in NAMES}
    cnt = defaultdict(list)
    temp_rows = []          # C1: (d0, z, 시장3개월, 규칙초과)
    warn_month = defaultdict(set)
    for c, ds in warn.items():
        for d in ds:
            warn_month[d[:6]].add(c)
    for d0 in [d for d in me if "201904" <= d[:6]]:
        i0, k0 = pos[d0], me.index(d0)
        if k0 + HOLD >= len(me):
            continue
        i1 = pos[me[k0 + HOLD]]
        fy = int(d0[:4]) - 1 if int(d0[4:6]) >= 4 else int(d0[:4]) - 2
        univ, pool = [], []
        n_liq = 0
        for c, j in col.items():
            if not (amt60[i0, j] >= 5e8):
                continue
            n_liq += 1
            x = ret(j, i0, i1)
            if x is not None:
                univ.append(x)
            a = ann[fy].get(c)
            if not (a and a[0] is not None and a[1] is not None and a[1] < 0 < a[0] and a[4] <= d0):
                continue
            q = latest_q(c, d0)
            if warned(c, d0) or (q and q.get("dec") == 0) or x is None:
                continue
            o1, o0, s1, s0, filed = a
            sg = (s1 / s0 - 1) if s1 and s0 and s0 > 0 else None
            if sg is None or sg <= 0:
                continue
            pool.append({"x": x, "sg": sg, "react": reaction(c, j, filed),
                         "peers": turn_by_ind[fy].get(ind.get(c, ""), 0) if ind.get(c) else None})
        if len(univ) < 100 or len(pool) < 20:
            continue
        base = st.mean(univ)
        top = lambda ps: sorted(ps, key=lambda p: -p["sg"])[:N]
        sel = {"현재 규칙(매출 상위10)": top(pool),
               "B1 발표 무반응(±1%)": top([p for p in pool if p["react"] is not None and abs(p["react"]) <= 1.0]),
               "B1대조 반응 +3%↑": top([p for p in pool if p["react"] is not None and p["react"] >= 3.0]),
               "B1대조 반응 -3%↓": top([p for p in pool if p["react"] is not None and p["react"] <= -3.0]),
               "B2 업계 흑자전환 3곳+": top([p for p in pool if p["peers"] is not None and p["peers"] >= 3]),
               "B2대조 업계 흑자전환 1곳뿐": top([p for p in pool if p["peers"] == 1])}
        per = "안 본 기간" if d0 < SPLIT + "00" else "고른 기간"
        xs_all = [p["x"] for p in pool]
        rng = random.Random(zlib.crc32(d0.encode()))
        for k, ps in sel.items():
            if len(ps) >= 3:
                sims = [st.mean(rng.sample(xs_all, min(len(ps), len(xs_all)))) - base for _ in range(200)]
                out[k][per].append((d0, [p["x"] - base for p in ps], sims))
                cnt[(k, per)].append(len(ps))
        # C1
        m0 = d0[:6]
        hist = []
        for back in range(1, 13):
            y, mo = int(m0[:4]), int(m0[4:])
            mo -= back
            while mo <= 0:
                mo += 12; y -= 1
            hist.append(len(warn_month.get(f"{y}{mo:02d}", ())))
        cur = len(warn_month.get(m0, ()))
        if len(hist) == 12 and st.pstdev(hist) > 0:
            z = (cur - st.mean(hist)) / st.pstdev(hist)
            temp_rows.append((d0, z, base, st.mean(p["x"] for p in sel["현재 규칙(매출 상위10)"]) - base))

    print(f"3개월 보유 · 비용 {COST}%p · 겹치지 않게 {HOLD}개월마다\n")
    for per in ("안 본 기간", "고른 기간"):
        print(f"━━ {per} ━━")
        for k in NAMES:
            rows = out[k][per][::HOLD]
            if len(rows) < 3:
                print(f"  {k:<24} 표본 {len(rows)}회 (부족)"); continue
            allx = [v for _, xs, _ in rows for v in xs]
            pf = [st.mean(xs) - COST for _, xs, _ in rows]
            agg = [st.mean(r[2][s_] - COST for r in rows) for s_ in range(200)]
            pct = sum(1 for a in agg if st.mean(pf) > a) / 2
            yrs = defaultdict(list)
            for d, xs, _ in rows:
                yrs[d[:4]].append(st.mean(xs) - COST)
            yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
            print(f"  {k:<24} 평균 {st.mean(cnt[(k, per)]):4.1f}종목 · 적중률 {sum(1 for v in allx if v > 0) / len(allx) * 100:4.1f}% "
                  f"· 회당 {st.mean(pf):+5.1f}%p · 이긴 해 {yw}/{len(yrs)} · 무작위 백분위 {pct:.0f} · {len(rows)}회")
        print()

    print("━━ C1 시장 위험 온도 (월별 경고 공시 종목 수, 직전 12개월 대비 z) ━━")
    for per, f in (("안 본 기간", lambda d: d < SPLIT + "00"), ("고른 기간", lambda d: d >= SPLIT + "00")):
        rows = [r for r in temp_rows if f(r[0])][::HOLD]
        for lab, g in (("뜨거움 z>1", lambda z: z > 1), ("보통", lambda z: -1 <= z <= 1), ("차가움 z<-1", lambda z: z < -1)):
            sub = [r for r in rows if g(r[1])]
            if len(sub) < 2:
                print(f"  [{per}] {lab:<10} 표본 {len(sub)}회 (부족)"); continue
            print(f"  [{per}] {lab:<10} {len(sub):>2}회 · 이후 3개월 시장 {st.mean(r[2] for r in sub):+5.1f}% "
                  f"· 후보 규칙 시장 대비 {st.mean(r[3] for r in sub) - COST:+5.1f}%p")
    print(f"  (z 계산된 기준일 {len(temp_rows)}개)")


if __name__ == "__main__":
    main()
