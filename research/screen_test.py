"""발굴(재무 스크리닝) 재검증 — 수정주가 · 매달 기준일 · 무작위 대비.

앞 검증(verify_regime)은 KRX 로 1년에 한 번(8월) 네 국면만 쟀다. KRX 가 막혀
네이버 수정주가(sector_px)로 바꾸고, 사업보고서 마감(3월 말) 뒤 매달 기준일을 잡는다.
기준일 시총 = 파일 시총 × (기준일 가격 ÷ 파일 만든 날 가격). 수정주가라 분할이 반영된다.
PER·PBR 은 그 시총으로 다시 계산한다(파일 값은 파일 만든 날 시세 — 미래 정보).
한계: 현재 상장 종목만(상장폐지 빠짐) · market_scan 은 이미 유동성으로 거른 표본.
통과: 비용(0.4%p) 뺀 월 +1%p · 기간 60% · 연도 75% · 무작위 대비 백분위 95.
"""
import bisect, random, statistics as st, sys, zlib, datetime as dt
from collections import defaultdict
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import shortlist as SL
import sector_test as S

COST = 0.4


def num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def loss(v):
    return str(v).strip() in ("True", "1", "Y", "예")


def main():
    C, V, _ = S.load()
    days = list(C.index)
    pos = {d: i for i, d in enumerate(days)}
    me = S.month_ends(days)
    R, Vv = C.values, V.fillna(1).values
    col = {c: j for j, c in enumerate(C.columns)}

    def ret(j, a, b):
        x, y = R[a, j], R[b, j]
        if not (x > 0 and y > 0) or Vv[a, j] <= 0 or Vv[b, j] <= 0:
            return None
        return float(np.clip((y / x - 1) * 100, -60, 100))

    res = {k: defaultdict(list) for k in SL.PROFILES}
    for fy in range(2021, 2026):
        now, was = (config.DATA_DIR / f"market_scan_{y}.csv" for y in (fy, fy - 1))
        if not now.exists() or not was.exists():
            continue
        fdate = dt.date.fromtimestamp(now.stat().st_mtime).strftime("%Y%m%d")
        fi = bisect.bisect_right(days, fdate) - 1
        prev = {r["종목코드"]: loss(r.get("적자")) for r in config.read_csv(was)}
        scan = config.read_csv(now)
        forms = [d for d in me if f"{fy + 1}04" <= d[:6] <= f"{fy + 2}03"]
        for d0 in forms:
            i0 = pos[d0]
            rows = []
            for f in scan:
                j = col.get(f["종목코드"])
                if j is None:
                    continue
                p0, pf = R[i0, j], R[fi, j]
                c0, per, pbr = num(f["시총억"]), num(f["PER"]), num(f["PBR"])
                if not (p0 > 0 and pf > 0 and c0):
                    continue
                ct = c0 * p0 / pf
                net = c0 / per if per and per > 0 else None
                eq = c0 / pbr if pbr and pbr > 0 else None
                rows.append({"j": j, "종목명": f["종목명"],
                             "PER": ct / net if net else None, "PBR": ct / eq if eq else None,
                             "이익률": num(f["영업이익률%"]), "부채비율": num(f["부채비율%"]),
                             "적자": loss(f.get("적자")), "전년적자": prev.get(f["종목코드"], False)})
            k0 = me.index(d0)
            for H in (3, 6):
                if k0 + H >= len(me):
                    continue
                i1 = pos[me[k0 + H]]
                univ = [(r, x) for r in rows if (x := ret(r["j"], i0, i1)) is not None]
                if len(univ) < 50:
                    continue
                xs = [x for _, x in univ]
                base = st.mean(xs)
                for key, prof in SL.PROFILES.items():
                    pick = [x for r, x in univ if prof["조건"](r)]
                    if len(pick) < 5:
                        continue
                    pm = st.mean(pick)
                    rng = random.Random(zlib.crc32(f"{key}{d0}{H}".encode()))
                    sims = [st.mean(rng.sample(xs, len(pick))) for _ in range(200)]
                    res[key][H].append((d0, pm - base, sum(1 for s in sims if pm > s) / 2,
                                        len(pick), [v - base for v in sims]))

    for H in (3, 6):
        print(f"━━ {H}개월 보유 (기준일 매달, 겹치지 않게 {H}개월마다 한 번씩 셈) ━━")
        for key, by in res.items():
            rows = by[H]
            if not rows:
                continue
            nonov = rows[::H]
            ex = [x - COST for _, x, _, _, _ in nonov]
            agg = [st.mean(r[4][k] - COST for r in nonov) for k in range(200)]
            pct_agg = sum(1 for a in agg if st.mean(ex) > a) / 2
            yrs = defaultdict(list)
            for d, x, _, _, _ in nonov:
                yrs[d[:4]].append(x - COST)
            m = st.mean(ex) / H
            pos_r = sum(1 for v in ex if v > 0) / len(ex) * 100
            yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
            sd = st.pstdev(ex) or 1
            t = st.mean(ex) / (sd / len(ex) ** .5)
            pct = st.mean(r[2] for r in rows)
            n = st.mean(r[3] for r in rows)
            ok = m >= 1 and pos_r >= 60 and yw / len(yrs) >= .75 and pct_agg >= 95
            print(f"  {key:<11} 평균 {n:4.0f}종목 · {len(ex)}회 · 월환산(비용뺌) {m:+5.2f}%p "
                  f"앞선비율 {pos_r:3.0f}% 연도 {yw}/{len(yrs)} t={t:+.1f} "
                  f"무작위 전략 200개 중 백분위 {pct_agg:.0f} (기준일별 평균 {pct:.0f}) {'★통과' if ok else ''}")
            print(f"  {'':<11} 연도별 " + " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(yrs.items()))
                  + f" · 전체 기준일(겹침 포함) 평균 {st.mean(r[1] for r in rows):+.1f}%p")
        print()


if __name__ == "__main__":
    main()
