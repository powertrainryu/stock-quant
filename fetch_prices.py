"""관심 종목의 일별 주가를 받아 한 파일로 저장한다.

추세·변동성·상대강도처럼 스냅샷으로는 안 보이는 것들의 재료가 된다.

실행:  python fetch_prices.py [년수]
       python fetch_prices.py 3
"""

import sys
from datetime import date, timedelta

import config
import prices
import universe


def main() -> None:
    years = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    end = date.today()
    bgn = end - timedelta(days=365 * years)

    matched, _, _ = universe.resolve()
    rows, failed = [], []

    print(f"{bgn} ~ {end} 주가 수집 ({len(matched)}종목)")
    for i, corp in enumerate(matched, 1):
        code = corp["stock_code"]
        try:
            df = prices.history(code, bgn.isoformat(), end.isoformat())
        except Exception as e:
            print(f'  [{i:2}/{len(matched)}] {corp["corp_name"]:<16} 실패 — {type(e).__name__}')
            failed.append(corp["corp_name"])
            continue

        for idx, r in df.iterrows():
            rows.append({
                "일자": idx.strftime("%Y-%m-%d"),
                "종목코드": code,
                "종목명": corp["corp_name"],
                "시가": int(r["Open"]),
                "고가": int(r["High"]),
                "저가": int(r["Low"]),
                "종가": int(r["Close"]),
                "거래량": int(r["Volume"]),
            })
        print(f'  [{i:2}/{len(matched)}] {corp["corp_name"]:<16} {len(df):>4}일')

    out = config.DATA_DIR / "prices_daily.csv"
    # 못 받은 종목의 지난 시세를 지우면 안 된다 — 차트·PBR 백분위가 통째로 빈다.
    config.write_csv_keeping(out, rows, "종목명", failed)

    print(f"\n총 {len(rows):,}행 저장 → {out}")


if __name__ == "__main__":
    main()
