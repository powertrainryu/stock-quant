"""'이익률 급락' 효과가 어디서 나오나 — 이익률이 정상 범위인 회사 vs 매출이 거의 없는 회사.

펩트론(-349%→-550%)·프로티나(-249%→-1133%) 처럼 매출이 거의 없는 적자 바이오가
하위 10% 를 채우고 있다면, '이익률 급락' 이라는 이름이 내용과 다르다.
"""
import bisect, statistics as st, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def main():
    C, V, _ = S.load()
    days = list(C.index)
    R, Vv = C.values, V.fillna(1).values
    col = {c: j for j, c in enumerate(C.columns)}
    amt60 = (C * V).rolling(60, min_periods=20).mean()
    mk = {}

    def market(a, b):
        if (a, b) not in mk:
            x, y = R[a], R[b]
            ok = (x > 0) & (y > 0) & (Vv[a] > 0) & (Vv[b] > 0)
            mk[(a, b)] = float(np.clip((y[ok] / x[ok] - 1) * 100, -60, 100).mean())
        return mk[(a, b)]

    by = defaultdict(list)
    for r in config.read_csv(config.DATA_DIR / "qfin.csv"):
        c = r["종목코드"]
        s1, s0, o1, o0 = (num(r[k]) for k in ("매출_당기", "매출_전기", "영익_당기", "영익_전기"))
        if c not in col or not (s1 and s0 and s1 > 0 and s0 > 0) or o1 is None or o0 is None:
            continue
        i = bisect.bisect_right(days, r["접수일"])
        if i + 63 >= len(days):
            continue
        a = amt60.iat[i, col[c]]
        if not (a and a >= 5e8):
            continue
        m1, m0 = o1 / s1 * 100, o0 / s0 * 100
        by[f'{r["연도"]}{r["보고서"]}'].append({"j": col[c], "i": i, "d": r["접수일"], "dm": m1 - m0,
                                                "normal": abs(m1) <= 100 and abs(m0) <= 100})
    groups = defaultdict(list)
    for es in by.values():
        es.sort(key=lambda e: e["dm"])
        cut = es[len(es) // 10]["dm"]
        for e in es:
            if e["dm"] <= cut:
                groups["하위10% 전체"].append(e)
                groups["하위10% · 이익률 ±100% 안(정상)" if e["normal"] else "하위10% · 이익률 ±100% 밖(매출 미미)"].append(e)
        # 정상 범위 회사만 모아 그 안에서 다시 하위 10%
        nm = sorted((e for e in es if e["normal"]), key=lambda e: e["dm"])
        if len(nm) >= 100:
            cut2 = nm[len(nm) // 10]["dm"]
            groups["정상 범위 안에서 다시 하위10%"] += [e for e in nm if e["dm"] <= cut2]
        groups["전체(기준)"] += es

    print("63거래일 뒤 시장 대비 (단순평균, 종목별 -60~+100% 자름)\n")
    for lab, es in groups.items():
        v, yrs = [], defaultdict(list)
        for e in es:
            b = e["i"] + 63
            x, y = R[e["i"], e["j"]], R[b, e["j"]]
            if not (x > 0 and y > 0) or Vv[e["i"], e["j"]] <= 0 or Vv[b, e["j"]] <= 0:
                continue
            ex = float(np.clip((y / x - 1) * 100, -60, 100)) - market(e["i"], b)
            v.append(ex); yrs[e["d"][:4]].append(ex)
        if len(v) < 40:
            continue
        neg = sum(1 for x in yrs.values() if st.mean(x) < 0)
        print(f"  {lab:<32} {len(v):>5}건 평균 {st.mean(v):+5.2f}%p 중앙 {st.median(v):+5.2f} · 나쁜 해 {neg}/{len(yrs)}")
        print(f"  {'':<32} " + " ".join(f"{y[2:]}:{st.mean(x):+.1f}" for y, x in sorted(yrs.items())))


if __name__ == "__main__":
    main()
