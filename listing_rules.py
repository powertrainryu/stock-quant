"""상장유지 요건까지 남은 거리 — 시가총액·동전주 기준을 매일 숫자로 따라간다.

근거: 금융위 2026-05-13 보도자료(거래소 상장규정 개정 승인, 상장폐지 개혁방안 2-12 발표분 시행)
  · 시가총액 기준  코스피 300억('26.7.1) → 500억('27.1.1) · 코스닥 200억('26.7.1) → 300억('27.1.1)
  · 동전주        종가 1,000원 미만 신설('26.7.1)
  · 절차(둘 다)    30거래일 연속 미달 → 관리종목 → 이후 90거래일 안에 45거래일 연속 넘지 못하면 상장폐지
  ⚠️ 조문 원문(거래소 상장규정)은 안 읽었다. 우선주·스팩은 기준이 달라 뺀다.
  ⚠️ 이미 관리종목으로 지정됐는지, 지정 뒤 회복 일수는 이 자료로 알 수 없다 — '연속 미달 일수' 만 센다.

함께 재는 것 — 상장주식수 변화(6개월·1년). 전환사채가 주식으로 바뀌거나 증자하면 공시를
안 읽어도 숫자로 늘어난 게 보인다. dilution.py(공시에서 뽑은 희석)와 맞춰 보는 용도.

데이터: 거래소 Open API 일별 전 종목(krx_open). 최근 60영업일 + 6개월·1년 전 하루씩.
결과: DATA_DIR/listing_rules.csv

  python listing_rules.py            # 전 시장 계산·요약
  python listing_rules.py 종목명      # 한 종목
"""
import sys
from datetime import date, datetime, timedelta

import config
import krx_open

OUT = config.DATA_DIR / "listing_rules.csv"
WINDOW = 60          # 연속 미달을 세는 최근 영업일 수(30일 요건 + 여유)
CAP_NOW = {"KOSPI": 300e8, "KOSDAQ": 200e8}      # '26.7.1~
CAP_2027 = {"KOSPI": 500e8, "KOSDAQ": 300e8}     # '27.1.1~
COIN = 1000
DESIG = 30           # 관리종목 지정까지 연속 미달 거래일


def recent_days(n: int) -> list[tuple[str, dict]]:
    """오늘 전 영업일 n개(오래된 것 → 최근). 휴장일은 빈 날이라 건너뛴다."""
    out, d = [], date.today() - timedelta(days=1)
    tries = 0
    while len(out) < n and tries < n * 2 + 20:
        tries += 1
        k = d.strftime("%Y%m%d")
        d -= timedelta(days=1)
        if datetime.strptime(k, "%Y%m%d").weekday() >= 5:
            continue
        rows = krx_open.day_rows(k)
        if rows:
            out.append((k, rows))
    return out[::-1]


def skip(code: str, name: str) -> bool:
    return code[-1] != "0" or "스팩" in name or "리츠" in name


def streak(days, code, test) -> int:
    n = 0
    for _, rows in reversed(days):
        r = rows.get(code)
        if not r or not test(r):
            break
        n += 1
    return n


def build() -> list[dict]:
    days = recent_days(WINDOW)
    if not days:
        raise SystemExit("최근 시세가 없다(거래소 Open API)")
    last_day, last = days[-1]
    d0 = datetime.strptime(last_day, "%Y%m%d")
    _, m6 = krx_open.nearest((d0 - timedelta(days=182)).strftime("%Y%m%d"))
    _, y1 = krx_open.nearest((d0 - timedelta(days=365)).strftime("%Y%m%d"))
    out = []
    for code, r in last.items():
        if skip(code, r["name"]) or r["mk"] not in CAP_NOW:
            continue
        mk = r["mk"]
        cap_s = streak(days, code, lambda x: 0 < x["cap"] < CAP_NOW[mk])
        cap27 = streak(days, code, lambda x: 0 < x["cap"] < CAP_2027[mk])
        coin_s = streak(days, code, lambda x: 0 < x["close"] < COIN)

        def growth(old):
            o = old.get(code)
            return round((r["shares"] / o["shares"] - 1) * 100, 1) if o and o["shares"] > 0 else ""
        flags = []
        plus = lambda k: f"{k}일+" if k >= len(days) else f"{k}일"    # 창(60일) 끝까지 미달이면 그보다 길다
        if cap_s >= DESIG:
            flags.append(f"시총미달{plus(cap_s)}(관리 요건)")
        elif cap_s >= 10:
            flags.append(f"시총미달{plus(cap_s)}")
        if coin_s >= DESIG:
            flags.append(f"동전주{plus(coin_s)}(관리 요건)")
        elif coin_s >= 10:
            flags.append(f"동전주{plus(coin_s)}")
        g1 = growth(y1)
        if g1 != "" and g1 <= -30:
            # 주식병합·감자 — 동전주 요건을 피하려는 병합은 지정 뒤 90거래일 동안 막혀 있다(즉시 폐지 사유)
            flags.append(f"주식수 급감(1년 {g1:+.0f}% — 병합·감자·분할)")
        if cap27 >= 10 and cap_s < 10:
            flags.append("27년 시총기준 미달")
        out.append({"종목코드": code, "종목명": r["name"], "시장": krx_open.MK_KO[mk], "기준일": last_day,
                    "종가": int(r["close"]), "시총억": round(r["cap"] / 1e8),
                    "시총미달연속": cap_s, "27기준미달연속": cap27, "동전주연속": coin_s,
                    "주식수6개월%": growth(m6), "주식수1년%": growth(y1),
                    "경보": " · ".join(flags)})
    out.sort(key=lambda x: (-max(x["시총미달연속"], x["동전주연속"]), x["시총억"]))
    return out


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    rows = build()
    config.write_csv(OUT, rows)
    if args:
        q = args[0].replace(" ", "")
        for r in rows:
            if q in r["종목명"].replace(" ", "") or q == r["종목코드"]:
                print(r)
        return
    n = len(rows)
    a = sum(r["시총미달연속"] >= DESIG for r in rows)
    b = sum(10 <= r["시총미달연속"] < DESIG for r in rows)
    c = sum(r["동전주연속"] >= DESIG for r in rows)
    d = sum(10 <= r["동전주연속"] < DESIG for r in rows)
    e = sum(r["27기준미달연속"] >= 10 and r["시총미달연속"] < 10 for r in rows)
    g = [r for r in rows if r["주식수1년%"] != "" and r["주식수1년%"] >= 30]
    h = [r for r in rows if r["주식수1년%"] != "" and r["주식수1년%"] <= -30]
    print(f"상장유지 요건 거리 · 기준일 {rows[0]['기준일']} · {n}종목(우선주·스팩·리츠 뺌)")
    print(f"  시총 기준 30거래일+ 연속 미달(관리종목 요건)  {a}")
    print(f"  시총 기준 10~29일 연속 미달                  {b}")
    print(f"  동전주 30거래일+ 연속                       {c}")
    print(f"  동전주 10~29일 연속                         {d}")
    print(f"  지금은 넘지만 27년 1월 기준엔 미달(10일+)     {e}")
    print(f"  1년 새 상장주식수 30%+ 늘어남                {len(g)}")
    print(f"  1년 새 상장주식수 30%+ 줄어듦(병합·감자·분할) {len(h)}")
    print(f"→ {OUT}")


if __name__ == "__main__":
    main()
