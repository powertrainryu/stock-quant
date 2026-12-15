"""[11차-b] B2 흔들기 — 신고가 기준 × 거래량 배수, 그리고 매달(겹침) 표본 수.\n\n원래 [11차] 52주 신고가 돌파 — 가격 자체의 신호(이미 오른 것을 제외가 아니라 선택 조건으로).\n  B1 종가 ≥ 52주 최고가×0.95 중 매출증가율 상위10 · B2 B1+20일 거래량 ≥ 60일 평균×1.5 · B3 52주 최고가 대비 -30% 이하(대조)\n\n원래 [10차] '점점' — 조용한 매집·관심 상승·섹터 쏠림, 그리고 추천 규칙에 스파이크 제외.

결과 보기 전에 고정:
  T1 조용한 매집   최근 20일 기관+외인 순매수 > 0, 직전 20일보다 큼(가속), 최근 20일 안 5배 스파이크 없음
  T2 관심 상승     T1 + 최근 20일 거래량 ÷ 직전 60일 평균 ∈ [1.5, 3.0]
  T3 섹터 쏠림     T1 + 같은 업종(우리 자료 안 종목) 순매수 합이 최근 20일 > 직전 20일
  R5 추천+스파이크제외  매출증가율 상위 10 규칙에서 최근 10일 5배 스파이크 종목 제외
후보군(흑자전환−경고−이익률급락) 안에서, 매달 기준일, 3개월 보유. T1~T3 는 매출증가율 상위 10 대신
그 조건을 만족하는 것 중 매출증가율 상위 10. 비교: 현재 규칙 · 안 본/고른 기간 · 무작위 10.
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

    F = np.full(R.shape, np.nan)
    for f in sorted((config.DATA_DIR / "naver_flows").glob("*.csv")):
        j = col.get(f.stem)
        if j is None:
            continue
        for r in config.read_csv(f):
            i = pos.get(r["일자"])
            if i is not None:
                F[i, j] = (float(r["기관수량"] or 0) + float(r["외인수량"] or 0)) * float(r["종가"] or 0)
    F0 = np.nan_to_num(F)
    has = np.isfinite(F)
    usual = pd.DataFrame(np.abs(F0)).rolling(60, min_periods=30).mean().shift(1).values
    spike = (F0 > 0) & (usual > 0) & (F0 >= 5 * usual) & (F0 >= 1e8)
    sp20 = pd.DataFrame(spike.astype(float)).rolling(20).sum().values
    sp10 = pd.DataFrame(spike.astype(float)).rolling(10).sum().values
    f20 = pd.DataFrame(F0).rolling(20).sum().values
    f20p = pd.DataFrame(F0).rolling(20).sum().shift(20).values
    v20 = pd.DataFrame(Vv).rolling(20).mean().values
    v60p = pd.DataFrame(Vv).rolling(60).mean().shift(20).values
    sector = {r["종목코드"]: r.get("업종명", "") for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
    sec_cols = defaultdict(list)
    for c, j in col.items():
        if sector.get(c):
            sec_cols[sector[c]].append(j)
    print(f"수급 있는 종목 {int(has.any(axis=0).sum()):,} · 업종 {len(sec_cols)}", flush=True)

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

    hi252 = pd.DataFrame(np.where(R > 0, R, np.nan)).rolling(252, min_periods=120).max().values
    v20 = pd.DataFrame(Vv).rolling(20).mean().values
    v60 = pd.DataFrame(Vv).rolling(60).mean().shift(20).values
    FR, VM = (0.90, 0.95, 0.98), (1.3, 1.5, 2.0)
    NAMES = ["현재 규칙(매출 상위10)"] + [f"신고가{int(f*100)}%·거래량{v}배" for f in FR for v in VM]
    out = {k: defaultdict(list) for k in NAMES}
    cnt = defaultdict(list)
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
            h = hi252[i0, j]
            vr = (v20[i0, j] / v60[i0, j]) if v60[i0, j] and v60[i0, j] > 0 else None
            pool.append({"x": x, "sg": sg, "frac": (R[i0, j] / h) if h and h > 0 else None, "vr": vr})
        if len(univ) < 100 or len(pool) < 20:
            continue
        base = st.mean(univ)
        top = lambda ps: sorted(ps, key=lambda p: -p["sg"])[:N]
        sel = {"현재 규칙(매출 상위10)": top(pool)}
        for f in FR:
            for v in VM:
                sel[f"신고가{int(f*100)}%·거래량{v}배"] = top([p for p in pool if p["frac"] is not None and p["frac"] >= f
                                                          and p["vr"] is not None and p["vr"] >= v])
        per = "안 본 기간" if d0 < SPLIT + "00" else "고른 기간"
        xs_all = [p["x"] for p in pool]
        rng = random.Random(zlib.crc32(d0.encode()))
        for k, ps in sel.items():
            if len(ps) >= 3:
                sims = [st.mean(rng.sample(xs_all, min(len(ps), len(xs_all)))) - base for _ in range(200)]
                out[k][per].append((d0, [p["x"] - base for p in ps], sims))
                cnt[(k, per)].append(len(ps))

    print("3개월 보유 · 비용 0.4%p · [독립] = 3개월마다 · [매달] = 겹치는 기준일 전부(표본 참고용)\n")
    for per in ("안 본 기간", "고른 기간"):
        print(f"━━ {per} ━━")
        for k in NAMES:
            rows_all = out[k][per]
            rows = rows_all[::HOLD]
            if len(rows_all) < 3:
                print(f"  {k:<20} 표본 {len(rows_all)}회 (부족)")
                continue
            def summ(rs):
                allx = [v for _, xs, _ in rs for v in xs]
                pf = [st.mean(xs) - COST for _, xs, _ in rs]
                agg = [st.mean(r_[2][s_] - COST for r_ in rs) for s_ in range(200)]
                pct = sum(1 for a_ in agg if st.mean(pf) > a_) / 2
                yrs = defaultdict(list)
                for d, xs, _ in rs:
                    yrs[d[:4]].append(st.mean(xs) - COST)
                yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
                return f"회당 {st.mean(pf):+5.1f}%p 적중 {sum(1 for v in allx if v > 0) / len(allx) * 100:3.0f}% 해 {yw}/{len(yrs)} 백분위 {pct:3.0f} ({len(rs)}회·{st.mean(cnt[(k, per)]):.1f}종목)"
            print(f"  {k:<20} [독립] {summ(rows) if len(rows) >= 2 else '부족'}  [매달] {summ(rows_all)}")
        print()


if __name__ == "__main__":
    main()
