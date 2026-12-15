"""계약공시 종목의 보유기간별 성과 — KRX 로그인 없이 로컬 패널로만 계산.

시장/업종 중앙값과 같은 창(entry~exit)에서 비교한다. 창이 겹치는 건은
독립표본이 아니므로 월별 승패도 같이 낸다.
"""
import csv, json, statistics as st, sys
from collections import defaultdict
from pathlib import Path

sys.path.insert(0, str(Path.home() / ".side/app"))
import config

PANEL = config.DATA_DIR / "panel"
BIG = 0.20


def load_panel():
    """{일자: {코드: 종가}} 와 정렬된 거래일 목록."""
    px, days = {}, []
    for f in sorted(PANEL.glob("*.csv")):
        row = {}
        with f.open(encoding="utf-8-sig") as fh:
            for r in csv.DictReader(fh):
                try:
                    c = float(r["종가"])
                except (TypeError, ValueError):
                    continue
                if c > 0:
                    row[r["종목코드"]] = c
        if row:
            px[f.stem] = row
            days.append(f.stem)
    return px, days


def sectors():
    m = {}
    with (config.DATA_DIR / "sectors.csv").open(encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            m[r["종목코드"]] = r["업종명"]
    return m


def ret(px, code, d0, d1):
    a, b = px[d0].get(code), px[d1].get(code)
    return None if not a or not b else b / a - 1.0


def bench(px, d0, d1, codes):
    """같은 창에서 codes 집합의 수익률 중앙값."""
    v = [r for c in codes if (r := ret(px, c, d0, d1)) is not None]
    return st.median(v) if len(v) >= 20 else None


def main():
    px, days = load_panel()
    idx = {d: i for i, d in enumerate(days)}
    sec = sectors()
    by_sec = defaultdict(list)
    for c, s in sec.items():
        by_sec[s].append(c)

    amt = json.loads((config.DATA_DIR / "picks_amount.json").read_text(encoding="utf-8"))
    rows = [r for r in config.read_csv(config.DATA_DIR / "picks_raw.csv")
            if r["접수번호"] in amt]
    print(f"패널 {len(days)}거래일 {days[0]}~{days[-1]} · 금액확보 계약 {len(rows):,}건\n")

    # 공시일 다음 거래일 종가에 진입(공시는 장마감 후가 흔하다).
    # 공시일이 패널 시작 전이면 진입일이 몇 달 뒤로 밀려 전혀 다른 거래가
    # 되므로, 공시 후 7일 안에 거래일이 없으면 버린다.
    import datetime as dt
    def d2(s):
        return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))
    dropped = 0
    for r in rows:
        nxt = [d for d in days if d > r["일자"]]
        e = nxt[0] if nxt else None
        if e and (d2(e) - d2(r["일자"])).days > 7:
            e = None
        r["entry"] = e
        dropped += e is None
    print(f"진입일이 공시 후 7일을 넘겨 제외: {dropped:,}건 → 측정대상 {len(rows)-dropped:,}건\n")

    cache = {}
    for h, label in ((5, "5일 단타"), (10, "10일"), (21, "1개월"),
                     (63, "3개월 중타"), (126, "6개월 장타")):
        cohort = []
        for r in rows:
            e = r["entry"]
            if not e or idx[e] + h >= len(days):
                continue
            x = days[idx[e] + h]
            code = r["종목코드"]
            mine = ret(px, code, e, x)
            if mine is None:
                continue
            key = (e, x)
            if key not in cache:
                cache[key] = bench(px, e, x, px[e].keys())
            mkt = cache[key]
            if mkt is None:
                continue
            s_name = sec.get(code, "")
            skey = (e, x, s_name)
            if skey not in cache:
                cache[skey] = bench(px, e, x, by_sec.get(s_name, []))
            sct = cache[skey]
            cohort.append({
                "월": r["일자"][:6],
                "초과_시장": mine - mkt,
                "초과_업종": (mine - sct) if sct is not None else None,
                "비중": amt[r["접수번호"]],
                "수익": mine,
            })

        if len(cohort) < 30:
            print(f"{label} · 표본 {len(cohort)}건 — 패널 기간이 짧아 측정 불가\n")
            continue

        def line(tag, sub):
            if len(sub) < 30:
                return f"  {tag:<8} 표본 {len(sub)}건 (부족)"
            m = st.median(x["초과_시장"] for x in sub) * 100
            sv = [x["초과_업종"] for x in sub if x["초과_업종"] is not None]
            s = st.median(sv) * 100 if len(sv) >= 30 else float("nan")
            raw = st.median(x["수익"] for x in sub) * 100
            win = sum(1 for x in sub if x["초과_시장"] > 0) / len(sub) * 100
            return (f"  {tag:<8} {len(sub):>4}건 · 실수익 {raw:+5.1f}% · "
                    f"시장대비 {m:+4.1f}%p · 업종대비 {s:+4.1f}%p · 이긴비율 {win:.0f}%")

        months = defaultdict(list)
        for x in cohort:
            months[x["월"]].append(x["초과_시장"])
        won = sum(1 for v in months.values() if len(v) >= 5 and st.median(v) > 0)
        tot = sum(1 for v in months.values() if len(v) >= 5)

        print(f"{label}  (진입=공시 다음날 종가)")
        print(line("전체", cohort))
        print(line("큰계약", [x for x in cohort if x["비중"] is not None and x["비중"] >= BIG]))
        print(line("작은계약", [x for x in cohort if x["비중"] is not None and x["비중"] < BIG]))
        print(f"  월별 시장초과 승: {won}/{tot}개월\n")


if __name__ == "__main__":
    main()
