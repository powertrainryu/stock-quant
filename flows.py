"""투자자별 수급 — 기관·외국인이 사고 있나 팔고 있나.

수급은 후행 지표라 이걸로 종목을 고르면 안 된다. 공시 시점엔 이미
가격에 반영돼 있다. 다만 '이미 고른 종목을 지금 사도 되나'를 볼 때는
쓸모가 있다 — 기관이 대량으로 팔고 있는 중에 들어가면 한동안 눌린다.

보는 것
  순매수 추세   최근 20일 / 60일 기관·외국인 누적 순매수
  방향 일치     둘 다 사면 강하고, 엇갈리면 약하다
  개인 쏠림     개인만 사고 기관·외국인이 파는 구간은 대체로 나쁘다

실행:  python flows.py [일수]
"""

import sys
import time
import warnings
from datetime import date, timedelta

import config
import universe

warnings.filterwarnings("ignore")


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 90

    if not config.setup_krx():
        raise SystemExit("~/.side/secrets.env 에 KRX_ID / KRX_PW 를 넣어주세요.")
    from pykrx import stock

    end = date.today()
    bgn = end - timedelta(days=days)
    bgn_s, end_s = bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    matched, _, _ = universe.resolve()
    rows, failed = [], []

    print(f"{bgn} ~ {end} · {len(matched)}종목 수급 수집\n")
    for i, corp in enumerate(matched, 1):
        code, name = corp["stock_code"], corp["corp_name"]
        try:
            df = stock.get_market_trading_value_by_date(bgn_s, end_s, code)
        except Exception as e:
            print(f'  [{i:2}/{len(matched)}] {name:<16} 실패 ({type(e).__name__})')
            failed.append(name)
            continue
        if df is None or df.empty:
            print(f'  [{i:2}/{len(matched)}] {name:<16} 데이터 없음')
            continue

        def total(col, n=None):
            s = df[col] if col in df.columns else None
            if s is None:
                return 0.0
            return float(s.tail(n).sum() if n else s.sum())

        inst20, frgn20 = total("기관합계", 20), total("외국인합계", 20)
        inst60, frgn60 = total("기관합계", 60), total("외국인합계", 60)
        indiv20 = total("개인", 20)

        # 기관·외국인이 같은 방향이면 신호가 강하다
        agree = "동반매수" if inst20 > 0 and frgn20 > 0 else (
                "동반매도" if inst20 < 0 and frgn20 < 0 else "엇갈림")
        # 개인만 사는 구간은 대체로 좋지 않다
        retail_only = indiv20 > 0 and inst20 < 0 and frgn20 < 0

        rows.append({
            "종목명": name, "종목코드": code, "그룹": corp["group"],
            "기관20일억": round(inst20 / 1e8), "외인20일억": round(frgn20 / 1e8),
            "기관60일억": round(inst60 / 1e8), "외인60일억": round(frgn60 / 1e8),
            "방향": agree, "개인쏠림": "Y" if retail_only else "",
        })
        print(f'  [{i:2}/{len(matched)}] {name:<16} 기관 {inst20/1e8:>+7,.0f}억  외인 {frgn20/1e8:>+7,.0f}억  {agree}')
        time.sleep(0.1)

    if not rows:
        raise SystemExit("수집된 데이터가 없습니다.")

    out = config.DATA_DIR / "flows.csv"
    # 못 받은 종목은 지난 수급을 남긴다 — 지우면 '자료 없음' 과 구분이 안 된다.
    config.write_csv_keeping(out, rows, "종목명", failed)

    rows.sort(key=lambda r: -(r["기관20일억"] + r["외인20일억"]))
    print(f"\n최근 20일 기관+외국인 순매수 순\n")
    print(f'{"종목명":<16}{"기관20":>9}{"외인20":>9}{"기관60":>9}{"외인60":>9}  방향')
    print("─" * 70)
    for r in rows:
        flag = "  ← 개인만 매수" if r["개인쏠림"] else ""
        print(f'{r["종목명"]:<16}{r["기관20일억"]:>+9,}{r["외인20일억"]:>+9,}'
              f'{r["기관60일억"]:>+9,}{r["외인60일억"]:>+9,}  {r["방향"]}{flag}')

    print(f"\n{len(rows)}건 저장 → {out}  (단위: 억원)")
    print("\n수급은 후행 지표다. 종목 선정이 아니라 '지금 들어가도 되나' 판단에만 쓸 것.")


if __name__ == "__main__":
    main()
