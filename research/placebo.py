"""위약 테스트: 같은 종목·같은 보유기간, 진입일만 무작위.

계약공시가 원인이면 실제 공시일 진입만 초과수익이 나고 무작위 날짜는 0이어야
한다. 무작위도 똑같이 나오면 '계약'이 아니라 '그 종목/그 시기'가 원인이다.
탈락(상장폐지·거래정지) 건수도 같이 센다.
"""
import json, random, statistics as st, sys
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
from sweep_local import load_panel, sectors, ret, bench
import config
import datetime as dt

BIG = 0.20
def d2(s): return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def main():
    px, days = load_panel()
    idx = {d: i for i, d in enumerate(days)}
    sec = sectors()
    amt = json.loads((config.DATA_DIR / "picks_amount.json").read_text(encoding="utf-8"))
    rows = [r for r in config.read_csv(config.DATA_DIR / "picks_raw.csv")
            if r["접수번호"] in amt]
    real = []
    for r in rows:
        nxt = [d for d in days if d > r["일자"]]
        if nxt and (d2(nxt[0]) - d2(r["일자"])).days <= 7:
            r["entry"] = nxt[0]
            real.append(r)

    cache = {}
    def excess(code, e, h):
        if idx[e] + h >= len(days):
            return None, False
        x = days[idx[e] + h]
        mine = ret(px, code, e, x)
        if mine is None:
            return None, px[e].get(code) is not None   # 진입가는 있는데 청산가 없음 = 탈락
        k = (e, x)
        if k not in cache:
            cache[k] = bench(px, e, x, px[e].keys())
        return (None, False) if cache[k] is None else (mine - cache[k], False)

    for h, label in ((21, "1개월"), (63, "3개월"), (126, "6개월")):
        actual, gone = [], 0
        for r in real:
            v, g = excess(r["종목코드"], r["entry"], h)
            gone += g
            if v is not None:
                actual.append(v)
        if len(actual) < 30:
            continue

        # 위약: 같은 종목을 무작위 날짜에 진입. 실제 공시일 ±10거래일은 피한다.
        rng = random.Random(11)
        trials = []
        valid = [d for d in days if idx[d] + h < len(days)]
        for _ in range(20):
            pl = []
            for r in real:
                for _try in range(5):
                    e = rng.choice(valid)
                    if abs(idx[e] - idx[r["entry"]]) > 10:
                        break
                v, _ = excess(r["종목코드"], e, h)
                if v is not None:
                    pl.append(v)
            if len(pl) >= 30:
                trials.append(st.median(pl) * 100)

        a = st.median(actual) * 100
        lo, hi = min(trials), max(trials)
        pm = st.median(trials)
        beat = sum(1 for t in trials if a > t)
        print(f"{label}  실제공시 {len(actual)}건 시장대비 {a:+5.1f}%p")
        print(f"       위약(무작위 날짜) 20회 중앙값 {pm:+5.1f}%p · 범위 {lo:+.1f}~{hi:+.1f}%p")
        print(f"       실제가 위약을 이긴 횟수 {beat}/20 · 청산가 없는 탈락 {gone}건")
        verdict = ("계약 효과 있음" if beat >= 19 else
                   "계약 효과 없음 — 종목/시기 효과" if beat <= 14 else "애매")
        print(f"       → {verdict}\n")


if __name__ == "__main__":
    main()
