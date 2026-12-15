"""[9차] 수급 스파이크 — '수준' 이 아니라 '변화'. 결과 보기 전에 고정한 다섯 가지.

  S1 그날 기관+외인 순매수 ≥ 최근 60일 일평균(절대값)의 5배, 플러스, 1억 이상 → 다음날 종가 매수
  S2 S1 + 후보군(흑자전환−경고−이익률급락) 소속
  S3 S1 + 아직 안 오른 종목(직전 20일 수익률이 시장 평균 이하)
  S4 5일 연속 기관+외인 순매수 플러스(지속)
  S5 스파이크 10배 이상
같은 종목 20 거래일 안 반복 신호는 첫 건만. 60일 평균 거래대금 5억 이상만.
판정 21·63일 보유 · 시장 대비 · 위약(같은 종목 ±60일 무작위, 앞뒤 10일 제외) · 안 본/고른 기간.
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

COST, SPLIT = 0.4, "202204"
MULT, MULT_BIG, FLOOR = 5.0, 10.0, 1e8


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

    # 날짜별 수급 행렬 (기관+외인, 원)
    F = np.full(R.shape, np.nan)
    fdir = config.DATA_DIR / "flows_daily"
    n_files = 0
    for f in sorted(fdir.glob("*.csv")):
        i = pos.get(f.stem)
        if i is None:
            continue
        n_files += 1
        for r in config.read_csv(f):
            j = col.get(r["종목코드"])
            if j is not None:
                F[i, j] = float(r.get("기관") or 0) + float(r.get("외인") or 0)
    ndir = config.DATA_DIR / "naver_flows"                 # 네이버(수량×종가 ≈ 금액)
    n_stocks = 0
    for f in sorted(ndir.glob("*.csv")):
        j = col.get(f.stem)
        if j is None:
            continue
        n_stocks += 1
        for r in config.read_csv(f):
            i = pos.get(r["일자"])
            if i is not None and np.isnan(F[i, j]):
                F[i, j] = (float(r["기관수량"] or 0) + float(r["외인수량"] or 0)) * float(r["종가"] or 0)
    print(f"수급: KRX {n_files}일 · 네이버 {n_stocks}종목 · 수급 있는 종목 {int(np.isfinite(F).any(axis=0).sum()):,}", flush=True)
    absF = np.abs(np.nan_to_num(F))
    usual = pd.DataFrame(absF).rolling(60, min_periods=30).mean().shift(1).values   # 그날은 뺀다
    pos5 = pd.DataFrame(np.nan_to_num(F) > 0).rolling(5).sum().values

    def ret(j, a, b):
        if a >= R.shape[0] or not ok[a, j]:
            return None
        k = last_ok[b, j]
        return None if k < a else float(np.clip((R[k, j] / R[a, j] - 1) * 100, -100, 100))

    mk = {}
    def market(a, b):
        if (a, b) not in mk:
            good = (amt60[a] >= 5e8) & ok[a]
            xs = [ret(j, a, b) for j in np.where(good)[0]]
            xs = [x for x in xs if x is not None]
            mk[(a, b)] = st.mean(xs) if len(xs) >= 100 else None
        return mk[(a, b)]

    # 후보군(기준일별) — S2 용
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

    pool_at = {}
    for d0 in [d for d in me if "201901" <= d[:6]]:
        fy = int(d0[:4]) - 1 if int(d0[4:6]) >= 4 else int(d0[:4]) - 2
        s = set()
        for c in col:
            a = ann[fy].get(c)
            if not (a and a[0] is not None and a[1] is not None and a[1] < 0 < a[0] and a[4] <= d0):
                continue
            q = latest_q(c, d0)
            if warned(c, d0) or (q and q.get("dec") == 0):
                continue
            s.add(c)
        pool_at[d0] = s
    forms = sorted(pool_at)

    def in_pool(c, d):
        k = bisect.bisect_right(forms, d) - 1
        return k >= 0 and c in pool_at[forms[k]]

    # 사건 찾기
    codes = list(C.columns)
    events = {k: [] for k in ("S1 5배 스파이크", "S2 S1+후보군", "S3 S1+안 오른 것", "S4 5일 연속 순매수", "S5 10배 스파이크")}
    last_ev = {}
    start = pos.get("20190401", 0)
    for i in range(max(start, 61), R.shape[0] - 1):
        d = days[i]
        m20 = None
        row = F[i]
        cand = np.where((row > 0) & (usual[i] > 0) & (row >= MULT * usual[i]) & (row >= FLOOR) & (amt60[i] >= 5e8))[0]
        cand5 = np.where((pos5[i] >= 5) & (amt60[i] >= 5e8))[0]
        for j in set(cand) | set(cand5):
            c = codes[j]
            key = (j, "spike") if j in cand else (j, "run")
            if last_ev.get(j, -99) > i - 20:
                continue
            last_ev[j] = i
            ev = {"j": j, "c": c, "i": i, "d": d}
            if j in cand:
                events["S1 5배 스파이크"].append(ev)
                if row[j] >= MULT_BIG * usual[i][j]:
                    events["S5 10배 스파이크"].append(ev)
                if in_pool(c, d):
                    events["S2 S1+후보군"].append(ev)
                r20 = ret(j, max(0, i - 20), i)
                if m20 is None:
                    m20 = market(max(0, i - 20), i)
                if r20 is not None and m20 is not None and r20 <= m20:
                    events["S3 S1+안 오른 것"].append(ev)
            if j in cand5:
                events["S4 5일 연속 순매수"].append(ev)
    print("사건 수:", {k: len(v) for k, v in events.items()}, "\n", flush=True)

    for H in (21, 63):
        print(f"━━ {H}거래일 보유 (다음날 종가 매수, 비용 {COST}%p) ━━")
        for per in ("안 본 기간", "고른 기간"):
            print(f"  [{per}]")
            for name, evs in events.items():
                sub = [e for e in evs if (e["d"] < SPLIT + "00") == (per == "안 본 기간")]
                real, yrs, src = [], defaultdict(list), []
                for e in sub:
                    a, b = e["i"] + 1, e["i"] + 1 + H
                    if b >= R.shape[0]:
                        continue
                    x, m = ret(e["j"], a, b), market(a, b)
                    if x is None or m is None:
                        continue
                    real.append(x - m); yrs[e["d"][:4]].append(x - m); src.append(e)
                if len(real) < 40:
                    print(f"    {name:<18} 표본 {len(real)} (부족)")
                    continue
                rng = random.Random(zlib.crc32(f"{name}{H}{per}".encode()))
                plac = []
                for _ in range(10):
                    vv = []
                    for e in src:
                        lo, hi = max(61, e["i"] - 60), min(R.shape[0] - H - 2, e["i"] + 60)
                        for _t in range(8):
                            k = rng.randint(lo, hi)
                            if abs(k - e["i"]) > 10:
                                break
                        x, m = ret(e["j"], k + 1, k + 1 + H), market(k + 1, k + 1 + H)
                        if x is not None and m is not None:
                            vv.append(x - m)
                    if vv:
                        plac.append(st.mean(vv))
                mean = st.mean(real) - COST
                beat = sum(1 for p in plac if mean > p)
                yw = sum(1 for v in yrs.values() if st.mean(v) - COST > 0)
                print(f"    {name:<18} {len(real):>5}건 · 적중 {sum(1 for v in real if v > 0) / len(real) * 100:4.1f}% "
                      f"· 평균 {mean:+5.2f}%p · 중앙 {st.median(real) - COST:+5.2f} · 위약 {st.mean(plac):+5.2f}({beat}/10) "
                      f"· 이긴 해 {yw}/{len(yrs)}")
        print()


if __name__ == "__main__":
    main()
