"""진짜 표본 외 검증 + 가상 성적표 — 추천 10 규칙이 운으로 맞은 게 아닌가.

규칙(recommend.py 그대로, 한 글자도 안 바꿈)
  흑자전환(전년 영업손실 → 당해 영업이익, 사업보고서 접수 뒤)
  − 최근 90일 전환사채·유상증자·전환청구권행사·최대주주변경
  − 최근 분기 이익률 변화가 그 시즌 하위 10%
  − 60일 평균 거래대금 5억 미만
  → 매출 증가율(>0) 상위 10
규칙은 2022-04 이후 자료로 골랐다(narrow_test). 2019-04~2022-03 은 고를 때 보지 않은
기간이다 — 코로나 폭락·2021 과열장. 여기서 통해야 '이 기간에만 맞은 규칙' 이 아니다.
출력  기간별 성적 · DATA_DIR/backtest_picks.csv(달마다 10종목·수익률)
      · DATA_DIR/backtest_curve.csv(3개월마다 갈아탄 누적, 비용 0.4%p 포함)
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

COST, N = 0.4, 10
SPLIT = "202204"                     # 이 앞은 규칙을 고를 때 보지 않은 기간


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
    idx = {}
    for sym in ("KS11", "KQ11"):
        df = pd.read_csv(config.DATA_DIR / "sector_px" / f"{sym}.csv", index_col=0, dtype={0: str})
        idx[sym] = {str(k): float(v) for k, v in df["Close"].items()}
    names = {str(r["stock_code"]).strip(): r["corp_name"]
             for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if str(r.get("stock_code", "")).strip()}

    def ret(j, a, b):
        if not ok[a, j]:
            return None
        k = last_ok[b, j]
        return None if k < a else float(np.clip((R[k, j] / R[a, j] - 1) * 100, -100, 100))

    def iret(sym, a, b):
        x, y = idx[sym].get(days[a]), idx[sym].get(days[b])
        return (y / x - 1) * 100 if x and y else None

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
    first_warn = min((d[0] for d in warn.values() if d), default="99999999")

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

    forms = [d for d in me if "201904" <= d[:6] and minus_days(d, 90) >= first_warn]
    print(f"경고 공시 자료 시작 {first_warn} · 기준일 {forms[0]}~{forms[-1]} ({len(forms)}개)\n")
    ledger, stats, pool3 = [], defaultdict(list), {}
    for d0 in forms:
        i0, k0 = pos[d0], me.index(d0)
        fy = int(d0[:4]) - 1 if int(d0[4:6]) >= 4 else int(d0[:4]) - 2
        pool = []
        for c, j in col.items():
            if not (amt60[i0, j] >= 5e8):
                continue
            a = ann[fy].get(c)
            if not (a and a[0] is not None and a[1] is not None and a[1] < 0 < a[0] and a[4] <= d0):
                continue
            q = latest_q(c, d0)
            if warned(c, d0) or (q and q.get("dec") == 0):
                continue
            o1, o0, s1, s0, _ = a
            pool.append((c, j, (s1 / s0 - 1) if s1 and s0 and s0 > 0 else None))
        picks = sorted([p for p in pool if p[2] is not None and p[2] > 0], key=lambda p: -p[2])[:N]
        for H in (3, 6):
            if k0 + H >= len(me):
                continue
            i1 = pos[me[k0 + H]]
            univ = [x for c, j in col.items() if amt60[i0, j] >= 5e8 and (x := ret(j, i0, i1)) is not None]
            if len(univ) < 100 or len(pool) < 20 or len(picks) < 5:
                continue
            base = st.mean(univ)
            px = [(c, ret(j, i0, i1)) for c, j, _ in picks]
            px = [(c, x) for c, x in px if x is not None]
            pl = [x for _, j, _ in pool if (x := ret(j, i0, i1)) is not None]
            rng = random.Random(zlib.crc32(f"{d0}{H}".encode()))
            sims = [st.mean(rng.sample(pl, min(N, len(pl)))) - base for _ in range(200)]
            pm = st.mean(x for _, x in px)
            stats[(d0 < SPLIT[:6] + "00" and "안 본 기간" or "고른 기간", H)].append(
                (d0, pm - base, st.mean(pl) - base, sims))
            if H == 3:
                pool3[d0] = st.mean(pl)
                ks, kq = iret("KS11", i0, i1), iret("KQ11", i0, i1)
                for c, x in px:
                    ledger.append({"뽑은달": d0[:6], "기준일": d0, "종목코드": c, "종목명": names.get(c, c),
                                   "수익률3개월": f"{x:.1f}", "전종목평균": f"{base:.1f}",
                                   "코스피": f"{ks:.1f}" if ks is not None else "",
                                   "코스닥": f"{kq:.1f}" if kq is not None else "",
                                   "상장유지": "Y" if c in live else "폐지"})

    for H in (3, 6):
        print(f"━━ {H}개월 보유 (겹치지 않게 {H}개월마다 셈, 비용 0.4%p 뺌) ━━")
        for per in ("안 본 기간", "고른 기간"):
            rows = stats[(per, H)]
            if not rows:
                continue
            nv = rows[::H]
            ex = [x - COST for _, x, _, _ in nv]
            vp = [x - p for _, x, p, _ in nv]
            agg = [st.mean(r[3][s] - COST for r in nv) for s in range(200)]
            pct = sum(1 for a in agg if st.mean(ex) > a) / 2
            yrs = defaultdict(list)
            for d, x, p, _ in nv:
                yrs[d[:4]].append((x - COST, x - p))
            print(f"  [{per}] {rows[0][0][:6]}~{rows[-1][0][:6]} · {len(nv)}회")
            print(f"     추천10  월 {st.mean(ex) / H:+5.2f}%p (시장 대비) · 후보군보다 {st.mean(vp) / H:+5.2f}%p/월 "
                  f"· 시장 이긴 비율 {sum(1 for v in ex if v > 0) / len(ex) * 100:.0f}% · 무작위10 대비 백분위 {pct:.0f}")
            print(f"     후보군  월 {st.mean(p - COST for _, _, p, _ in nv) / H:+5.2f}%p (시장 대비)")
            print("     연도별(추천10 시장대비 / 후보군 대비): "
                  + " ".join(f"{y[2:]}:{st.mean(a for a, _ in v):+.1f}/{st.mean(b for _, b in v):+.1f}"
                             for y, v in sorted(yrs.items())))
        print()

    # 3개월마다 갈아탄 누적 — '그때부터 따라 샀다면'
    nv = sorted({r["기준일"] for r in ledger})[::3]
    curve, eq, mk, ks, kq, pc = [], 1.0, 1.0, 1.0, 1.0, 1.0
    for d in nv:
        rs = [r for r in ledger if r["기준일"] == d]
        pr = st.mean(float(r["수익률3개월"]) for r in rs) - COST
        eq *= 1 + pr / 100
        pc *= 1 + (pool3.get(d, 0) - COST) / 100
        mk *= 1 + float(rs[0]["전종목평균"]) / 100
        ks *= 1 + float(rs[0]["코스피"] or 0) / 100
        kq *= 1 + float(rs[0]["코스닥"] or 0) / 100
        curve.append({"기준일": d, "추천10": f"{(eq - 1) * 100:.1f}", "후보전체": f"{(pc - 1) * 100:.1f}",
                      "전종목평균": f"{(mk - 1) * 100:.1f}",
                      "코스피": f"{(ks - 1) * 100:.1f}", "코스닥": f"{(kq - 1) * 100:.1f}",
                      "구간": "안 본 기간" if d < SPLIT + "00" else "고른 기간"})
    config.write_csv(config.DATA_DIR / "backtest_picks.csv", ledger)
    config.write_csv(config.DATA_DIR / "backtest_curve.csv", curve)
    if curve:
        last = curve[-1]
        print(f"누적(3개월마다 갈아탐, 비용 포함) {curve[0]['기준일']}~ : 추천10 {last['추천10']}% · 후보전체 {last['후보전체']}% · "
              f"전종목평균 {last['전종목평균']}% · 코스피 {last['코스피']}% · 코스닥 {last['코스닥']}%")
    print(f"장부 {len(ledger)}행 → backtest_picks.csv · 곡선 {len(curve)}점 → backtest_curve.csv")


if __name__ == "__main__":
    main()
