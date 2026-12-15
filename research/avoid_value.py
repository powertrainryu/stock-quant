"""[15차] '피하기' 를 수익률로 — 경고 신호가 겹친 종목만 빼고 샀다면 얼마나 나았나.

결과 보기 전에 고정(2026-10-31)
  자료   공시 제목 2022-01~2026-09(titles_I_2022·titles_B_2022·titles_raw, 거래소·주요사항) — 네트워크 안 씀
         신호 = risk_scan.classify 와 같은 말(정정본 제외). 한 키워드 = 한 종류. 직전 365일에 뜬 종류 수.
  기준일 2023-01 ~ 2026-06 매달 첫 거래일. 그날 60일 평균 거래대금 5억 이상·가격 있는 종목 전부(폐지 종목 포함).
  잼     63 거래일 뒤 수익률(-60~+100% 자름), 그날 대상 전체 평균 대비.
  묶음   0종류 · 1종류 · 2종류 · 3종류+ · 'CRITICAL 공시 있음'
  통과   2종류+ 묶음이 해마다(4/4) 대상 평균보다 낮고, '2종류+ 뺀 나머지' 가 대상 전체보다 해마다 높으면
         → 그 차이(연환산)를 '피하기의 값' 으로 화면·README 에 적는다.
한계   제목 자료가 2022-01 부터라 2023 기준일의 '직전 365일' 은 꽉 차지만 2022 는 못 쓴다.
       재무 신호(적자·자본잠식)는 넣지 않았다 — 공시만으로 잰 하한값이다.
"""
import bisect
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import risk_scan as rs
import overhang_test as O


def main():
    ev = defaultdict(list)           # 종목코드 → [(일자, 종류, tier)]
    for f in ("titles_I_2022.csv", "titles_B_2022.csv", "titles_raw.csv"):
        for r in config.read_csv(config.DATA_DIR / f):
            t = r["제목"]
            if rs.is_amendment(t):
                continue
            for tier, _, kw in rs.classify(t):
                ev[r["종목코드"]].append((r["일자"], kw, tier))
    for c in ev:
        ev[c].sort()
    C, V = O.load_px()
    days = list(C.index)
    R, Vv = C.values, V.fillna(0).values
    cols = list(C.columns)
    months = sorted({d[:6] for d in days if "202301" <= d[:6] <= "202606"})
    out = defaultdict(lambda: defaultdict(list))     # 연도 → 묶음 → [초과수익]
    allx = defaultdict(list)
    for m in months:
        a = next(i for i, d in enumerate(days) if d[:6] == m)
        b = a + 63
        if b >= len(days) or a < 60:
            continue
        d0 = days[a]
        lo = str(int(d0[:4]) - 1) + d0[4:]
        turn = np.nanmean(R[a - 60:a] * Vv[a - 60:a], axis=0)
        rows = []
        for j, c in enumerate(cols):
            x, y = R[a, j], R[b, j]
            if not (x > 0) or not (turn[j] >= 5e8):
                continue
            # 폐지돼 가격이 끊긴 종목은 -60%(자른 하한)로 센다 — 빼면 피하기의 값이 작게 나온다
            ret = float(np.clip((y / x - 1) * 100, -60, 100)) if y > 0 else -60.0
            e = ev.get(c, [])
            i0, i1 = bisect.bisect_left(e, (lo,)), bisect.bisect_left(e, (d0,))
            win = e[i0:i1]
            kinds = {k for _, k, _ in win}
            crit = any(t == "CRITICAL" for _, _, t in win)
            rows.append((ret, len(kinds), crit))
        if len(rows) < 200:
            continue
        mean = st.mean(r[0] for r in rows)
        y = m[:4]
        for ret, n, crit in rows:
            g = "3종류+" if n >= 3 else f"{n}종류"
            out[y][g].append(ret - mean)
            if n >= 2:
                out[y]["2종류+"].append(ret - mean)
            else:
                out[y]["2종류+ 뺀 나머지"].append(ret - mean)
            if crit:
                out[y]["CRITICAL 있음"].append(ret - mean)
            allx[g].append(ret - mean)
        allx["_n"].append(len(rows))
    groups = ("0종류", "1종류", "2종류", "3종류+", "2종류+", "2종류+ 뺀 나머지", "CRITICAL 있음")
    print(f"기준일 {len(allx['_n'])}개 · 한 번에 평균 {st.mean(allx['_n']):.0f}종목 · 63거래일 뒤 '대상 평균 대비'(%p)\n")
    print(f"{'묶음':<16}" + "".join(f"{y:>12}" for y in sorted(out)) + f"{'전체':>10}{'비중':>7}")
    for g in groups:
        line = f"{g:<16}"
        tot = []
        for y in sorted(out):
            L = out[y].get(g, [])
            tot += L
            line += f"{(st.mean(L) if L else float('nan')):>+8.1f}({len(L):>4})" if L else f"{'-':>12}"
        share = len(tot) / sum(len(out[y].get(k, [])) for y in out for k in ("0종류", "1종류", "2종류", "3종류+")) * 100
        print(line + f"{st.mean(tot):>+10.2f}{share:>6.1f}%")
    keep = [x for y in out for x in out[y]["2종류+ 뺀 나머지"]]
    print(f"\n→ 2종류+ 를 빼고 사면 3개월마다 대상 평균보다 {st.mean(keep):+.2f}%p · 연으로 약 {st.mean(keep) * 4:+.1f}%p")


if __name__ == "__main__":
    main()
