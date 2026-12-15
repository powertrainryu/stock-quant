"""'계약공시 내는 회사' 유니버스가 시장을 이긴 게 규모 효과인지 확인.

같은 업종·비슷한 시총(±30%)이면서 그 시점에 계약공시가 없던 종목을 대조군으로
같은 창에서 비교한다. 대조군과 차이가 없으면 규모/업종 효과일 뿐이다.
"""
import csv, json, statistics as st, sys
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config
import datetime as dt

H = 126
def d2(s): return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def load():
    px, cap, days = {}, {}, []
    for f in sorted((config.DATA_DIR / "panel").glob("*.csv")):
        p, c = {}, {}
        with f.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                try:
                    v = float(r["종가"]); m = float(r["시총"] or 0)
                except (TypeError, ValueError):
                    continue
                if v > 0:
                    p[r["종목코드"]] = v
                    if m > 0:
                        c[r["종목코드"]] = m
        if p:
            px[f.stem], cap[f.stem] = p, c
            days.append(f.stem)
    return px, cap, days


def main():
    px, cap, days = load()
    idx = {d: i for i, d in enumerate(days)}
    sec = {}
    with (config.DATA_DIR / "sectors.csv").open(encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            sec[r["종목코드"]] = r["업종명"]
    by_sec = defaultdict(list)
    for c, s in sec.items():
        by_sec[s].append(c)

    raw = config.read_csv(config.DATA_DIR / "picks_raw.csv")
    # 계약 이력이 있는 모든 종목(금액 미확보 포함) — 대조군에서 빼기 위해
    filed = defaultdict(list)
    for r in raw:
        filed[r["종목코드"]].append(r["일자"])

    amt = json.loads((config.DATA_DIR / "picks_amount.json").read_text(encoding="utf-8"))
    cases = []
    for r in raw:
        if r["접수번호"] not in amt:
            continue
        nxt = [d for d in days if d > r["일자"]]
        if not nxt or (d2(nxt[0]) - d2(r["일자"])).days > 7:
            continue
        e = nxt[0]
        if idx[e] + H >= len(days):
            continue
        cases.append((r["종목코드"], e))

    def ret(code, e, x):
        a, b = px[e].get(code), px[x].get(code)
        return None if not a or not b else b / a - 1.0

    mine_v, ctrl_v, matched = [], [], 0
    from collections import defaultdict as dd
    per = dd(list)
    for code, e in cases:
        x = days[idx[e] + H]
        mine = ret(code, e, x)
        base = cap[e].get(code)
        if mine is None or not base:
            continue
        lo, hi = base * 0.7, base * 1.3
        # 같은 업종 + 시총 ±30% + 진입 직전 6개월 계약공시 없음
        peers = []
        w0 = (d2(e) - dt.timedelta(days=190)).strftime("%Y%m%d")
        w1 = e   # 진입 시점까지의 과거 이력만 사용(미래 공시는 알 수 없다)
        for p in by_sec.get(sec.get(code, ""), []):
            if p == code:
                continue
            m = cap[e].get(p)
            if not m or not (lo <= m <= hi):
                continue
            if any(w0 <= d <= w1 for d in filed.get(p, ())):
                continue
            v = ret(p, e, x)
            if v is not None:
                peers.append(v)
        if len(peers) < 3:
            continue
        matched += 1
        mine_v.append(mine)
        ctrl_v.append(st.median(peers))
        per[e[:4] + "-" + str((int(e[4:6]) - 1) // 3 + 1) + "Q"].append(mine - st.median(peers))

    diff = [a - b for a, b in zip(mine_v, ctrl_v)]
    print(f"6개월 · 시총±30%·동일업종·무계약 대조군 매칭 성공 {matched}건 "
          f"(전체 {len(cases)}건)")
    print(f"  계약종목  중앙값 {st.median(mine_v)*100:+5.1f}%")
    print(f"  대조군    중앙값 {st.median(ctrl_v)*100:+5.1f}%")
    print(f"  차이      {st.median(diff)*100:+5.1f}%p · 이긴비율 "
          f"{sum(1 for d in diff if d>0)/len(diff)*100:.0f}%")
    print("\n  진입분기별 (대조군 대비):")
    for q in sorted(per):
        v = per[q]
        if len(v) < 20:
            print(f"    {q}  {len(v):>3}건 — 표본부족")
            continue
        print(f"    {q}  {len(v):>3}건  {st.median(v)*100:+5.1f}%p  "
              f"이긴비율 {sum(1 for d in v if d>0)/len(v)*100:.0f}%")


if __name__ == "__main__":
    main()
