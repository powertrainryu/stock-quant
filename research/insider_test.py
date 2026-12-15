"""[8차] 내부자 매수 — 자료가 2024-09~2026-09 뿐이라 표본 외 검증 불가.\n  G1 최근 6개월 임원 순증 · G2 등기임원 순증 · G3 주요주주 제외 임원만 · G4 순증 2건 이상\n  2년을 앞/뒤 1년으로 쪼개 같은 방향인지만 본다. 통과해도 "참고" 수준.\n\n원래: [7차] 수급(기관·외국인 순매수)을 후보 거르개로 — 새 자료(flows_hist.csv, 2019~2026).\n\n  F1 기관60>0 · F2 기관60>0∧외인60>0 · F3 기관20>0 · F4 순매수/거래대금 상위50% · F5 둘 중 하나라도>0\n원래: [5차] 교집합

결과 보기 전에 고정한 다섯 가지(후보군에 적용, 3개월 보유, 비용 0.4%p)
  I1 매출증가율 상위20% ∩ 전환폭 상위20%         (전환폭 = (올해 영업이익-작년)÷올해 매출)
  I2 매출증가율 상위20% ∩ 2년 연속 매출 성장
  I3 매출증가율 상위20% ∩ 영업이익률 상위 절반
  I4 전환폭 상위 10 (단독 — 안 본 기간에서 처음 잰다)
  I5 매출증가율 상위20% ∩ 직전 12개월 주가 하위 절반
비교 기준: 현재 방식(매출증가율 상위 10). 안 본 기간에서 이겨야 채택.
"""
import bisect, statistics as st, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S
from turn_test import load_all, num
from final_test import WARN, NOT_BAD, minus_days

COST, HOLD, SPLIT = 0.4, 3, "202204"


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

    ins = defaultdict(list)                     # 종목 → [(접수일, 증감, 등기, 주요주주)]
    for r in config.read_csv(config.DATA_DIR / "insiders_hist.csv"):
        try:
            chg = float(r["증감"] or 0)
        except ValueError:
            continue
        ins[r["종목코드"]].append((r["접수일"], chg, r["등기"], r["주요주주"]))
    for c in ins:
        ins[c].sort()

    def buys(c, d0, months=6):
        lo = minus_days(d0, 30 * months)
        return [x for x in ins.get(c, ()) if lo <= x[0] <= d0 and x[1] > 0]

    NAMES = ("현재 방식(매출 상위10)", "G1 임원 순증 있음", "G2 등기임원 순증",
             "G3 주요주주 제외 임원만", "G4 순증 2건 이상")
    out = {k: defaultdict(list) for k in NAMES}
    cnt = defaultdict(list)
    for d0 in [d for d in me if "202410" <= d[:6]]:          # 자료가 있는 구간만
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
            bs = buys(c, d0)
            pool.append({"x": x, "sg": sg,
                         "any": bool(bs),
                         "reg": any("비등기" not in e and e for _, _, e, _ in bs),
                         "exec_only": any(m in ("-", "") for _, _, _, m in bs),
                         "many": len(bs) >= 2})
        if len(univ) < 100 or len(pool) < 20:
            continue
        base = st.mean(univ)
        top10 = lambda ps: sorted(ps, key=lambda p: -p["sg"])[:10]
        sel = {"현재 방식(매출 상위10)": top10(pool),
               "G1 임원 순증 있음": top10([p for p in pool if p["any"]]),
               "G2 등기임원 순증": top10([p for p in pool if p["reg"]]),
               "G3 주요주주 제외 임원만": top10([p for p in pool if p["exec_only"]]),
               "G4 순증 2건 이상": top10([p for p in pool if p["many"]])}
        per = "앞 1년(2024-10~2025-09)" if d0 < "20251001" else "뒤 1년(2025-10~)"
        for k, ps in sel.items():
            if len(ps) >= 3:
                out[k][per].append((d0, [p["x"] - base for p in ps]))
                cnt[(k, per)].append(len(ps))

    print(f"3개월 보유 · 비용 {COST}%p · 겹치지 않게 {HOLD}개월마다\n")
    for per in ("앞 1년(2024-10~2025-09)", "뒤 1년(2025-10~)"):
        print(f"━━ {per} ━━")
        for k in NAMES:
            rows = out[k][per][::1]
            if len(rows) < 3:
                continue
            allx = [v for _, xs in rows for v in xs]
            pf = [st.mean(xs) - COST for _, xs in rows]
            yrs = defaultdict(list)
            for d, xs in rows:
                yrs[d[:4]].append(st.mean(xs) - COST)
            yw = sum(1 for v in yrs.values() if st.mean(v) > 0)
            print(f"  {k:<20} 평균 {st.mean(cnt[(k, per)]):4.1f}종목 · 적중률 {sum(1 for v in allx if v > 0) / len(allx) * 100:4.1f}% "
                  f"· 회당 {st.mean(pf):+5.1f}%p · 이긴 해 {yw}/{len(yrs)} · {len(rows)}회")
        print()


if __name__ == "__main__":
    main()
