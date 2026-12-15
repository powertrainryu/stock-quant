"""경고 공시 표본 외 검증 — 2022-01~2026-09, 네이버 수정주가.

규칙은 운영 필터(recommend.is_bad)와 같은 말·같은 제외어를 쓴다. 같은 종목이
30일 안에 같은 공시를 또 내면(전환청구는 수십 번 나온다) 첫 건만 센다.
피하라는 신호이므로 '실제가 위약보다 나쁘다(0/10)' 가 해마다 반복돼야 한다.
"""
import bisect, random, statistics as st, sys, zlib, datetime as dt
from collections import defaultdict
from pathlib import Path
import numpy as np
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S

RULES = ("전환사채", "유상증자", "전환청구권행사", "최대주주변경")
NOT_BAD = ("종속회사", "자회사", "타법인", "관계회사", "담보제공", "해제", "취소", "철회", "기각")


def main():
    C, V, _ = S.load()
    days = list(C.index)
    R, Vv = C.values, V.fillna(1).values
    col = {c: j for j, c in enumerate(C.columns)}

    def ret(j, a, b):
        x, y = R[a, j], R[b, j]
        if not (x > 0 and y > 0) or Vv[a, j] <= 0 or Vv[b, j] <= 0:
            return None
        return float(np.clip((y / x - 1) * 100, -60, 100))

    mk = {}
    def market(a, b):
        if (a, b) not in mk:
            x, y = R[a], R[b]
            ok = (x > 0) & (y > 0) & (Vv[a] > 0) & (Vv[b] > 0)
            mk[(a, b)] = float(np.clip((y[ok] / x[ok] - 1) * 100, -60, 100).mean())
        return mk[(a, b)]

    rows = []
    for f in ("titles_B_2022.csv", "titles_I_2022.csv", "titles_raw.csv"):
        p = config.DATA_DIR / f
        if p.exists():
            rows += config.read_csv(p)
    rows.sort(key=lambda r: r["일자"])
    last, ev = {}, defaultdict(list)
    for r in rows:
        t = r["제목"].replace(" ", "")
        if any(k in t for k in NOT_BAD):
            continue
        rule = next((k for k in RULES if k in t), None)
        c = r["종목코드"]
        if not rule or c not in col:
            continue
        key = (c, rule)
        if key in last and (dt.date(*map(int, (r["일자"][:4], r["일자"][4:6], r["일자"][6:]))) -
                            dt.date(*map(int, (last[key][:4], last[key][4:6], last[key][6:])))).days < 30:
            continue
        last[key] = r["일자"]
        i = bisect.bisect_right(days, r["일자"])
        if i < len(days):
            ev[rule].append({"j": col[c], "i": i, "d": r["일자"]})
    ev["넷 중 하나"] = [e for k in RULES for e in ev[k]]
    print("사건:", {k: len(v) for k, v in ev.items()},
          f"({rows[0]['일자']}~{rows[-1]['일자']})\n")

    for h in (21, 63):
        print(f"━━ {h}거래일 ━━  (음수 = 시장보다 나쁨)")
        for lab, es in ev.items():
            real, yrs, src = [], defaultdict(list), []
            for e in es:
                b = e["i"] + h
                if b >= len(days):
                    continue
                x = ret(e["j"], e["i"], b)
                if x is None:
                    continue
                v = x - market(e["i"], b)
                real.append(v); yrs[e["d"][:4]].append(v); src.append(e)
            if len(real) < 40:
                continue
            rng = random.Random(zlib.crc32(f"{lab}{h}".encode()))
            plac = []
            for _ in range(10):
                vv = []
                for e in src:
                    lo, hi = max(0, e["i"] - 60), min(len(days) - h - 1, e["i"] + 60)
                    for _t in range(8):
                        k = rng.randint(lo, hi)
                        if abs(k - e["i"]) > 10:
                            break
                    x = ret(e["j"], k, k + h)
                    if x is not None:
                        vv.append(x - market(k, k + h))
                plac.append(st.mean(vv))
            m = st.mean(real)
            worse = sum(1 for p in plac if m < p)
            yb = sum(1 for v in yrs.values() if st.mean(v) < 0)
            print(f"  {lab:<10} {len(real):>5}건 평균{m:+5.2f} 중앙{st.median(real):+5.2f} "
                  f"│ 위약{st.mean(plac):+5.2f} 실제가 더 나쁨 {worse}/10 │ 나쁜 해 {yb}/{len(yrs)}")
            print(f"  {'':<10} 연도별 " + " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(yrs.items())))
        print()


if __name__ == "__main__":
    main()
