"""[2차] 개수와 손절 — 거르개 다섯 개가 안 본 기간에서 전부 실패한 뒤.

원래: 추천 10을 더 잘 고르는 거르개 — 결과 보기 전에 다섯 개만 정했다.

거르개(후보군에 적용한 뒤, 늘 하던 대로 매출 증가율 상위 10)
  A 지속성      최근 분기(120일 안 제출)도 영업이익 흑자
  B 과열 제외   직전 3개월 주가 상승률 상위 20% 제외
  C 변동성 제외 최근 60일 일간 변동성 상위 20% 제외
  D 극단매출 제외 매출 증가율 300% 이상 제외(분할·일회성)
  E 얇은종목 제외 60일 평균 거래대금 20억 미만 제외
판단
  **적중률(시장을 이긴 종목 비율)**을 먼저 본다 — "10개 중 5개만 좋다"가 사용자의 불만.
  그다음 중앙값 초과수익. 그리고 **안 본 기간(2019-04~2022-03)과 고른 기간 양쪽에서**
  기본형보다 나아야 채택한다. 한쪽만 좋으면 그건 그 기간 이야기다.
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

COST, N, H = 0.4, 10, 3
SPLIT = "202204"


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
    # 최근 60일 일간 변동성
    with np.errstate(all="ignore"):
        rets = np.diff(np.log(np.where(R > 0, R, np.nan)), axis=0, prepend=np.nan)
    vol60 = np.full(R.shape, np.nan)
    for i in range(60, R.shape[0]):
        vol60[i] = np.nanstd(rets[i - 60:i], axis=0)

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
                qrows[r["종목코드"]].append({"d": r["접수일"], "o1": o1, "o0": o0,
                                            "dm": (m1 - m0) if m1 is not None and m0 is not None else None})
                if qrows[r["종목코드"]][-1]["dm"] is not None:
                    season[f'{r["연도"]}{r["보고서"]}'].append(qrows[r["종목코드"]][-1])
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

    def ret(j, a, b):
        if not ok[a, j]:
            return None
        k = last_ok[b, j]
        return None if k < a else float(np.clip((R[k, j] / R[a, j] - 1) * 100, -100, 100))

    # 결과 보기 전에 고정: 개수 3가지 × 손절 3가지
    NS, STOPS = (5, 10, 20), (None, -15.0, -25.0)

    def path_ret(j, a, b, stop):
        """보유 중 종가 기준으로 손절선을 건드리면 그날 팔고 끝낸다."""
        if not ok[a, j]:
            return None
        p0 = R[a, j]
        for k in range(a + 1, b + 1):
            if not ok[k, j]:
                continue
            x = (R[k, j] / p0 - 1) * 100
            if stop is not None and x <= stop:
                return float(np.clip(x, -100, 100))
        k = last_ok[b, j]
        return None if k < a else float(np.clip((R[k, j] / p0 - 1) * 100, -100, 100))

    out = {(n, stp): defaultdict(list) for n in NS for stp in STOPS}
    for d0 in [d for d in me if "201904" <= d[:6]]:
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
            if x is not None:
                univ.append(x)
            a2 = ann[fy].get(c)
            if not (a2 and a2[0] is not None and a2[1] is not None and a2[1] < 0 < a2[0] and a2[4] <= d0):
                continue
            q = latest_q(c, d0)
            if warned(c, d0) or (q and q.get("dec") == 0) or x is None:
                continue
            o1, o0, s1, s0, _ = a2
            sg = (s1 / s0 - 1) if s1 and s0 and s0 > 0 else None
            if sg is None or sg <= 0:
                continue
            pool.append({"j": j, "sg": sg})
        if len(univ) < 100 or len(pool) < 20:
            continue
        base = st.mean(univ)
        per = "안 본 기간" if d0 < SPLIT + "00" else "고른 기간"
        ranked = sorted(pool, key=lambda p: -p["sg"])
        for n in NS:
            sel = ranked[:n]
            if len(sel) < 5:
                continue
            for stp in STOPS:
                xs = [v for p in sel if (v := path_ret(p["j"], i0, i1, stp)) is not None]
                if xs:
                    out[(n, stp)][per].append((d0, [v - base for v in xs]))

    print(f"3개월 보유 · 겹치지 않게 {H}개월마다 · 비용 {COST}%p 뺌 (손절해도 같은 비용)\n")
    for per in ("안 본 기간", "고른 기간"):
        print(f"━━ {per} ━━")
        for n in NS:
            for stp in STOPS:
                rows = out[(n, stp)][per][::H]
                if len(rows) < 3:
                    continue
                allx = [v for _, xs in rows for v in xs]
                hit = sum(1 for v in allx if v > 0) / len(allx) * 100
                med = st.median(allx) - COST
                pf = [st.mean(xs) - COST for _, xs in rows]
                yrs = defaultdict(list)
                for d, xs in rows:
                    yrs[d[:4]].append(st.mean(xs) - COST)
                yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
                lab = f"{n}개" + ("" if stp is None else f" · 손절 {stp:.0f}%")
                print(f"  {lab:<18} 적중률 {hit:4.1f}% · 중앙 {med:+5.1f}%p · 회당평균 {st.mean(pf):+5.1f}%p "
                      f"· 이긴 해 {yw}/{len(yrs)}")
        print()


if __name__ == "__main__":
    main()
