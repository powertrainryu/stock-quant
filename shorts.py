"""공매도 — 하락에 베팅하는 물량이 얼마나 되는가.

두 가지를 같이 받는다. 성격이 다르다.
  거래량 비중   그날 거래 중 공매도가 차지한 비율. 하루짜리라 노이즈가 크다
  잔고 비중     아직 갚지 않고 남아 있는 공매도 물량 / 상장주식수.
                실제로 걸려 있는 베팅의 크기라 이쪽이 본체다

잔고는 T+2 로 늦게 공시되므로 거래량보다 며칠 늦다.

읽는 법 — 공매도는 방향 예측이 아니라 '압력'이다
  높다  하락에 베팅하는 물량이 많다. 반등해도 되갚을 물량이 얹혀 눌린다
  낮다  그것만으로 좋은 신호는 아니다. 애초에 못 빌리는 종목일 수도 있다

공매도가 많다고 나쁜 회사인 것도 아니다. 헤지·차익거래 물량이 섞이고,
지수 편입 종목일수록 구조적으로 높다. 다른 축과 같이 봐야 한다.

실행:  python shorts.py            # 관심 종목 + 전체 상위
"""

import warnings

import config
import universe

warnings.filterwarnings("ignore")

HIGH = 10.0        # 이보다 높으면 표시


def fetch(day: str | None = None) -> dict[str, dict]:
    if not config.setup_krx():
        print("KRX 계정이 없어 공매도를 받을 수 없습니다 (secrets.env 의 KRX_ID/KRX_PW).")
        return {}
    from pykrx import stock

    if not day:
        try:
            day = stock.get_nearest_business_day_in_a_week()
        except Exception:
            from datetime import date, timedelta
            d = date.today()
            while d.weekday() >= 5:
                d -= timedelta(days=1)
            day = d.strftime("%Y%m%d")

    out, failed = {}, []
    for market in ("KOSPI", "KOSDAQ"):
        try:
            df = stock.get_shorting_volume_by_ticker(day, market=market)
        except Exception as e:
            print(f"  {market} 실패 — {type(e).__name__}")
            failed.append(market)
            continue
        for code, row in df.iterrows():
            try:
                ratio = float(row["비중"])
            except (KeyError, TypeError, ValueError):
                continue
            out[str(code)] = {
                "종목코드": str(code), "시장": market,
                "공매도비중%": round(ratio, 2),
                "공매도량": int(row.get("공매도", 0) or 0),
                "잔고비중%": None, "잔고수량": None, "잔고기준일": "",
                "기준일": day,
            }

    # 잔고는 T+2 로 공시돼 거래량보다 며칠 늦다. 없는 날은 거슬러 찾는다.
    add_balance(out, day)
    return out, failed


def _n(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def add_balance(out: dict, day: str, look_back: int = 8) -> str:
    """공매도 잔고를 붙인다. 성공한 기준일을 돌려준다(못 받으면 빈 문자열).

    pykrx 의 get_shorting_balance_by_ticker 는 쓰지 않는다. KRX 가 응답 컬럼명을
    바꿔(BAL_QTY·BAL_RTO 등) 상위 함수가 이름을 못 찾고 빈 표를 돌려준다.
    내부 클래스를 직접 불러 원 응답을 그대로 읽는다.

    잔고는 거래량보다 늦게 공시된다(T+2). 그래서 거슬러 올라가며 찾는다.
    """
    from datetime import datetime, timedelta
    from pykrx.website.krx.market.core import 전종목_공매도_잔고

    fetcher = 전종목_공매도_잔고()
    d = datetime.strptime(day, "%Y%m%d")
    for _ in range(look_back):
        ymd = d.strftime("%Y%m%d")
        got = 0
        for mkt in (1, 2):                       # 1:KOSPI 2:KOSDAQ
            try:
                df = fetcher.fetch(ymd, mkt)
            except Exception:
                continue
            for _, row in df.iterrows():
                tgt = out.get(str(row.get("ISU_CD", "")).strip())
                if tgt is None:
                    continue
                ratio, qty = _n(row.get("BAL_RTO")), _n(row.get("BAL_QTY"))
                if ratio is None:
                    continue
                tgt["잔고비중%"] = round(ratio, 2)
                tgt["잔고수량"] = int(qty) if qty is not None else None
                tgt["잔고기준일"] = ymd
                got += 1
        if got:
            return ymd
        d -= timedelta(days=1)
    print("  잔고는 받지 못했습니다(공시 지연 또는 KRX 차단). 거래량 비중만 저장합니다.")
    return ""


def main() -> None:
    data, failed = fetch()
    if not data:
        return
    day = next(iter(data.values()))["기준일"]

    path = config.DATA_DIR / "shorts.csv"
    rows = list(data.values())
    # 코스피만 받고 코스닥이 실패하면, 그대로 쓸 경우 코스닥 종목이 통째로
    # 사라진다 — 공매도 비중이 '0' 도 아니고 아예 없는 것처럼 보인다.
    config.write_csv_keeping(path, rows, "시장", failed)

    avg = sum(r["공매도비중%"] for r in rows) / len(rows)
    print(f"{len(rows):,}종목 · 기준일 {day} · 평균 비중 {avg:.2f}%")

    matched, _, _ = universe.resolve()
    mine = [(c["corp_name"], data.get(c["stock_code"])) for c in matched
            if c["group"] in ("보유", "관심")]
    have_bal = [r for r in rows if r.get("잔고비중%") is not None]
    if have_bal:
        avg_b = sum(r["잔고비중%"] for r in have_bal) / len(have_bal)
        print(f"잔고 {len(have_bal):,}종목 · 기준일 {have_bal[0]['잔고기준일']} · 평균 {avg_b:.2f}%")

    print(f"\n내 종목")
    print(f'{"종목명":<18}{"거래량비중%":>12}{"잔고비중%":>11}{"잔고수량":>12}')
    print("─" * 55)
    for name, d in mine:
        if not d:
            print(f'{name:<18}{"자료 없음":>12}')
            continue
        bal = d.get("잔고비중%")
        mark = "  ⚠ 잔고 높음" if (bal is not None and bal >= HIGH) else ""
        print(f'{name:<18}{d["공매도비중%"]:>12.2f}'
              f'{(f"{bal:.2f}" if bal is not None else "-"):>11}'
              f'{(f"{d['잔고수량']:,}" if d.get("잔고수량") else "-"):>12}{mark}')

    key = "잔고비중%" if have_bal else "공매도비중%"
    top = sorted((r for r in rows if r.get(key) is not None),
                 key=lambda r: -r[key])[:10]
    print(f"\n전체 {key} 상위 10 (참고 — 대형주는 차익거래로 구조적으로 높다)")
    for r in top:
        print(f'  {r["종목코드"]}  {r["시장"]:<7}{r[key]:>7.2f}%')

    print(f"\n저장 → {path}")
    print("\n공매도는 방향 예측이 아니라 압력이다. 헤지·차익 물량이 섞이고")
    print("지수 편입 종목일수록 구조적으로 높으므로 단독으로 읽지 말 것.")


if __name__ == "__main__":
    main()
