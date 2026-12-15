"""자동차 부품주에 영향이 큰 외부 변수를 받아 저장한다.

부품사 실적은 자기 노력만으로 설명되지 않는다.
  환율    대부분 수출 비중이 높아 원화 약세가 마진에 직접 붙는다
  구리    와이어하네스·모터·전장에 대량으로 들어간다
  알루미늄 경량화 부품의 주재료
  유가    물류비, 그리고 완성차 수요(특히 대형차)에 영향
  코스피  개별 종목이 시장을 이겼는지 보려면 기준선이 필요하다

실행:  python fetch_macro.py [년수]
"""

import sys
import warnings
from datetime import date, timedelta

import config
import prices

warnings.filterwarnings("ignore")

SERIES = {
    "USD/KRW": "원달러",
    "EUR/KRW": "유로원",
    "JPY/KRW": "엔원",
    "HG=F": "구리",
    "ALI=F": "알루미늄",
    "CL=F": "WTI유가",
    "KS11": "코스피",
    "KQ11": "코스닥",      # 중소형주 기준선 — 유니버스와 체급이 비슷하다
    "KS200": "코스피200",  # 대형주 기준선
}


def main() -> None:
    years = int(sys.argv[1]) if len(sys.argv) > 1 else 3
    end = date.today()
    bgn = end - timedelta(days=365 * years)

    rows, failed = [], []
    print(f"{bgn} ~ {end} 외부 변수 수집")
    for symbol, label in SERIES.items():
        try:
            df = prices.history(symbol, bgn.isoformat(), end.isoformat())
        except Exception as e:
            print(f"  {label:<8} 실패 — {type(e).__name__}")
            failed.append(label)
            continue

        for idx, r in df.iterrows():
            rows.append({
                "일자": idx.strftime("%Y-%m-%d"),
                "지표": label,
                "심볼": symbol,
                "종가": float(r["Close"]),
            })
        latest = df["Close"].iloc[-1]
        first = df["Close"].iloc[0]
        change = (latest - first) / first * 100
        print(f"  {label:<8} {len(df):>4}행   {first:>10,.2f} → {latest:>10,.2f}  ({change:+.1f}%)")

    out = config.DATA_DIR / "macro.csv"
    # 못 받은 지표의 지난 이력을 지우지 않는다
    config.write_csv_keeping(out, rows, "지표", failed)

    print(f"\n총 {len(rows):,}행 저장 → {out}")


if __name__ == "__main__":
    main()
