"""최종 규칙 통째 검증 — 부품이 아니라 화면에 넣을 규칙 그대로.

R1 turnaround     전년 영업손실 → 당해 영업이익(사업보고서 접수 뒤)
R2 R1 − 경고      최근 90일 전환사채·유상증자·전환청구권행사·최대주주변경
R3 R2 − 이익률급락  최근 분기 이익률 개선폭 하위 10%(같은 발표 시즌 순위)
R4 실적급증 − 경고  최근 30일 안에 낸 분기 실적이 매출 +20%·영업이익 +50%

기준일 2022-04 ~ (경고 공시 자료가 2022-01 부터라 90일 여유). 매달, 3·6개월 보유.
60일 평균 거래대금 5억 이상. 폐지 종목 포함(가격이 끊기면 마지막 가격으로 정산).
R4 는 폐지 종목의 분기 실적이 없어 지금 상장 종목만 — 편향이 남는다.
통과: 비용(0.4%p) 뺀 월 +1%p · 기간 60% · 연도 75% · 무작위 전략 200개 중 백분위 95
      · 매달 평균 5종목 이상(적으면 실제로 쓸 수 없다)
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

COST = 0.4
WARN = ("전환사채", "유상증자", "전환청구권행사", "최대주주변경")
NOT_BAD = ("종속회사", "자회사", "타법인", "관계회사", "담보제공", "해제", "취소", "철회", "기각")


def minus_days(d, n):
    return (dt.date(int(d[:4]), int(d[4:6]), int(d[6:])) - dt.timedelta(days=n)).strftime("%Y%m%d")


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

    # 경고 공시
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

    # 연간(turnaround) · 분기(이익률 급락·실적 급증)
    ann = defaultdict(dict)
    qrows = defaultdict(list)
    season = defaultdict(list)
    for f in ("qfin.csv", "qfin_delisted.csv"):
        p = config.DATA_DIR / f
        if not p.exists():
            continue
        for r in config.read_csv(p):
            s1, s0, o1, o0 = (num(r[k]) for k in ("매출_당기", "매출_전기", "영익_당기", "영익_전기"))
            if r["보고서"] == "4Q":
                ann[int(r["연도"])][r["종목코드"]] = (o1, o0, r["접수일"])
            if f == "qfin.csv" and o1 is not None and o0 is not None:
                m1 = o1 / s1 * 100 if s1 and s1 > 0 else None
                m0 = o0 / s0 * 100 if s0 and s0 > 0 else None
                e = {"c": r["종목코드"], "d": r["접수일"],
                     "dm": (m1 - m0) if m1 is not None and m0 is not None else None,
                     "boom": bool(s1 and s0 and s0 > 0 and o0 > 0 and s1 / s0 >= 1.2 and o1 / o0 >= 1.5)}
                qrows[r["종목코드"]].append(e)
                if e["dm"] is not None:
                    season[f'{r["연도"]}{r["보고서"]}'].append(e)
    for es in season.values():
        es.sort(key=lambda e: e["dm"])
        for k, e in enumerate(es):
            e["dec"] = int(k * 10 / len(es))
    for c in qrows:
        qrows[c].sort(key=lambda e: e["d"])

    def latest_q(c, d0, within):
        qs = qrows.get(c)
        if not qs:
            return None
        ds = [e["d"] for e in qs]
        i = bisect.bisect_right(ds, d0) - 1
        return qs[i] if i >= 0 and qs[i]["d"] >= minus_days(d0, within) else None

    res = {k: defaultdict(list) for k in ("R1 turnaround", "R2 R1−경고", "R3 R2−이익률급락", "R4 실적급증−경고")}
    for d0 in [d for d in me if "202204" <= d[:6]]:
        i0, k0 = pos[d0], me.index(d0)
        fy = int(d0[:4]) - 1 if int(d0[4:6]) >= 4 else int(d0[:4]) - 2
        univ = []
        for c, j in col.items():
            if not (amt60[i0, j] >= 5e8):
                continue
            a = ann[fy].get(c)
            turn = bool(a and a[0] is not None and a[1] is not None and a[1] < 0 < a[0] and a[2] <= d0)
            q = latest_q(c, d0, 120)
            q30 = latest_q(c, d0, 30)
            univ.append((c, j, turn, warned(c, d0), bool(q and q.get("dec") == 0), bool(q30 and q30["boom"]), c in live))
        for H in (3, 6):
            if k0 + H >= len(me):
                continue
            i1 = pos[me[k0 + H]]
            rows = [(u, x) for u in univ if (x := ret(u[1], i0, i1)) is not None]
            if len(rows) < 100:
                continue
            xs = [x for _, x in rows]
            base = st.mean(xs)
            picks = {
                "R1 turnaround": [x for u, x in rows if u[2]],
                "R2 R1−경고": [x for u, x in rows if u[2] and not u[3]],
                "R3 R2−이익률급락": [x for u, x in rows if u[2] and not u[3] and not u[4]],
                "R4 실적급증−경고": [x for u, x in rows if u[5] and not u[3] and u[6]],
            }
            for k, p in picks.items():
                if len(p) < 3:
                    continue
                rng = random.Random(zlib.crc32(f"{k}{d0}{H}".encode()))
                sims = [st.mean(rng.sample(xs, len(p))) - base for _ in range(200)]
                res[k][H].append((d0, st.mean(p) - base, len(p), sims))

    for H in (3, 6):
        print(f"━━ {H}개월 보유 · 기준일 2022-04~ 매달 (겹치지 않게 {H}개월마다 셈) ━━")
        for k, by in res.items():
            rows = by[H]
            if not rows:
                continue
            nonov = rows[::H]
            ex = [x - COST for _, x, _, _ in nonov]
            agg = [st.mean(r[3][s] - COST for r in nonov) for s in range(200)]
            pct = sum(1 for a in agg if st.mean(ex) > a) / 2
            yrs = defaultdict(list)
            for d, x, _, _ in nonov:
                yrs[d[:4]].append(x - COST)
            m = st.mean(ex) / H
            pr = sum(1 for v in ex if v > 0) / len(ex) * 100
            yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
            n = st.mean(r[2] for r in rows)
            t = st.mean(ex) / ((st.pstdev(ex) or 1) / len(ex) ** .5)
            okk = m >= 1 and pr >= 60 and yw / len(yrs) >= .75 and pct >= 95 and n >= 5
            print(f"  {k:<16} 매달 평균 {n:4.1f}종목 · {len(ex)}회 · 월환산(비용뺌) {m:+5.2f}%p 앞선 {pr:3.0f}% "
                  f"연도 {yw}/{len(yrs)} t={t:+.1f} 무작위 백분위 {pct:.0f} {'★통과' if okk else ''}")
            print(f"  {'':<16} 연도별 " + " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(yrs.items())))
        print()


if __name__ == "__main__":
    main()
