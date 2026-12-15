"""[15차] A1 수주잔고 증가 · A2 매출구성 변화 — 본문에서 뽑은 숫자. 결과 보기 전 고정:
  A1 후보군 중 수주(잔고, 없으면 총액 — 두 해 같은 종류) 전년 대비 +20% 이상 → 매출 상위10. 대조: 수주 감소.
  A2 후보군 중 어떤 품목의 매출 비중이 전년 대비 +10%p 이상 커진 회사 → 매출 상위10. 대조: 비중 변화 5%p 미만.
후보군·기준일·보유·비교는 지금까지와 같다(3개월, 안 본/고른, 무작위 10).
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

    # 본문에서 뽑은 숫자
    bl = {}
    for r in config.read_csv(config.DATA_DIR / "annual_backlog.csv"):
        if r["수주금액"]:
            bl[(r["종목코드"], int(r["연도"]))] = (float(r["수주금액"]), r["종류"])
    mix = defaultdict(dict)
    for r in config.read_csv(config.DATA_DIR / "annual_mix.csv"):
        mix[(r["종목코드"], int(r["연도"]))][r["품목"]] = float(r["금액"])

    def backlog_growth(c, fy):
        a, b = bl.get((c, fy)), bl.get((c, fy - 1))
        if not a or not b or a[1] != b[1] or b[0] <= 0:
            return None
        return a[0] / b[0] - 1

    def mix_shift(c, fy):
        """어떤 품목의 매출 비중이 가장 크게 늘었나(%p). 둘 다 양수 합계일 때만."""
        a, b = mix.get((c, fy)), mix.get((c, fy - 1))
        if not a or not b:
            return None
        ta, tb = sum(v for v in a.values() if v > 0), sum(v for v in b.values() if v > 0)
        if ta <= 0 or tb <= 0:
            return None
        return max((a.get(k, 0) / ta - b.get(k, 0) / tb) * 100 for k in set(a) | set(b))

    NAMES = ("현재 규칙(매출 상위10)", "A1 수주 +20%↑", "A1대조 수주 감소", "A1 자료 있는 후보 전체",
             "A2 품목 비중 +10%p↑", "A2대조 비중 변화 <5%p", "A2 자료 있는 후보 전체")
    out = {k: defaultdict(list) for k in NAMES}
    cnt = defaultdict(list)
    cover = defaultdict(int)
    for d0 in [d for d in me if "201904" <= d[:6]]:
        i0, k0 = pos[d0], me.index(d0)
        if k0 + HOLD >= len(me):
            continue
        i1 = pos[me[k0 + HOLD]]
        fy = int(d0[:4]) - 1 if int(d0[4:6]) >= 4 else int(d0[:4]) - 2
        univ, pool = [], []
        for c, j in col.items():
            if not (amt60[i0, j] >= 5e8):
                continue
            x = ret(j, i0, i1)
            if x is not None:
                univ.append(x)
            a = ann[fy].get(c)
            if not (a and a[0] is not None and a[1] is not None and a[1] < 0 < a[0] and a[4] <= d0):
                continue
            q = latest_q(c, d0)
            if warned(c, d0) or (q and q.get("dec") == 0) or x is None:
                continue
            o1, o0, s1, s0, _ = a
            sg = (s1 / s0 - 1) if s1 and s0 and s0 > 0 else None
            if sg is None or sg <= 0:
                continue
            pool.append({"x": x, "sg": sg, "bg": backlog_growth(c, fy), "ms": mix_shift(c, fy)})
        if len(univ) < 100 or len(pool) < 20:
            continue
        cover["후보"] += len(pool); cover["수주자료"] += sum(1 for p in pool if p["bg"] is not None)
        cover["구성자료"] += sum(1 for p in pool if p["ms"] is not None)
        base = st.mean(univ)
        top = lambda ps: sorted(ps, key=lambda p: -p["sg"])[:N]
        sel = {"현재 규칙(매출 상위10)": top(pool),
               "A1 수주 +20%↑": top([p for p in pool if p["bg"] is not None and p["bg"] >= 0.2]),
               "A1대조 수주 감소": top([p for p in pool if p["bg"] is not None and p["bg"] < 0]),
               "A1 자료 있는 후보 전체": top([p for p in pool if p["bg"] is not None]),
               "A2 품목 비중 +10%p↑": top([p for p in pool if p["ms"] is not None and p["ms"] >= 10]),
               "A2대조 비중 변화 <5%p": top([p for p in pool if p["ms"] is not None and p["ms"] < 5]),
               "A2 자료 있는 후보 전체": top([p for p in pool if p["ms"] is not None])}
        per = "안 본 기간" if d0 < SPLIT + "00" else "고른 기간"
        xs_all = [p["x"] for p in pool]
        rng = random.Random(zlib.crc32(d0.encode()))
        for k, ps in sel.items():
            if len(ps) >= 3:
                sims = [st.mean(rng.sample(xs_all, min(len(ps), len(xs_all)))) - base for _ in range(200)]
                out[k][per].append((d0, [p["x"] - base for p in ps], sims))
                cnt[(k, per)].append(len(ps))

    print(f"후보 {cover['후보']:,}건 중 수주 자료 있음 {cover['수주자료']:,} · 매출구성 자료 있음 {cover['구성자료']:,}")
    print(f"3개월 보유 · 비용 {COST}%p · 겹치지 않게 {HOLD}개월마다\n")
    for per in ("안 본 기간", "고른 기간"):
        print(f"━━ {per} ━━")
        for k in NAMES:
            rows = out[k][per][::HOLD]
            if len(rows) < 3:
                print(f"  {k:<22} 표본 {len(rows)}회 (부족)"); continue
            allx = [v for _, xs, _ in rows for v in xs]
            pf = [st.mean(xs) - COST for _, xs, _ in rows]
            agg = [st.mean(r[2][s_] - COST for r in rows) for s_ in range(200)]
            pct = sum(1 for a in agg if st.mean(pf) > a) / 2
            yrs = defaultdict(list)
            for d, xs, _ in rows:
                yrs[d[:4]].append(st.mean(xs) - COST)
            yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
            print(f"  {k:<22} 평균 {st.mean(cnt[(k, per)]):4.1f}종목 · 적중률 {sum(1 for v in allx if v > 0) / len(allx) * 100:4.1f}% "
                  f"· 회당 {st.mean(pf):+5.1f}%p · 이긴 해 {yw}/{len(yrs)} · 무작위 백분위 {pct:.0f} · {len(rows)}회")
        print()


if __name__ == "__main__":
    main()
