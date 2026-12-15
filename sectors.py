"""종목 → 업종 지수 지도.

왜 필요한가
  "코스닥 +5.8%인데 내 종목 +3%"보다 "코스닥 제약 +8.2%인데 내 종목 +3%"가
  훨씬 정확한 비교다. 같은 장이라도 업종별로 딴판으로 움직인다.

왜 헤더가 아니라 종목별인가
  업종 지수를 화면 위에 늘어놓으면 반도체를 사면 반도체, 2차전지를 사면
  2차전지가 붙어 끝없이 늘어난다. 종목마다 자기 업종만 달고 있으면
  종목이 늘어도 화면은 그대로다.

만드는 법
  KRX 업종지수의 구성종목을 받아 뒤집는다(지수→종목 을 종목→지수 로).
  구성종목 조회가 지수당 몇 초씩 걸려 결과를 파일로 남기고 재사용한다.
  업종은 자주 안 바뀌므로 한 달에 한 번쯤 다시 만들면 된다.

실행:  python sectors.py            # 지도 만들기(몇 분)
       python sectors.py --show     # 내 종목의 업종만 확인
"""

import csv
import sys
import time
import warnings

import config

warnings.filterwarnings("ignore")

# 업종 지수만 쓴다. 규모별(대형/중형/소형)이나 코스피200 계열은 업종이 아니라
# '어느 바구니에 담겼나'라서 같은 종목이 여러 개에 걸리고 비교 대상도 아니다.
SECTOR_RANGES = [
    ("KOSPI", range(1005, 1028)),      # 음식료·담배 ~ 제조
    ("KOSPI", range(1045, 1048)),      # 부동산 · IT서비스 · 오락문화
    ("KOSDAQ", range(2012, 2119)),     # 코스닥 업종 전체
]

# KIS 는 KRX 와 지수 코드 체계가 다르다. 전일 종가를 대조해 확인한 값들.
# (KIS 응답에는 지수 이름이 없어서 코드만으로는 확인할 방법이 없다)
KIS_CODE = {
    "1001": "0001",    # KOSPI 코스피
    "1005": "0005",    # KOSPI 음식료·담배
    "1006": "0006",    # KOSPI 섬유·의류
    "1007": "1007",    # KOSPI 종이·목재
    "1008": "1008",    # KOSPI 화학
    "1010": "0010",    # KOSPI 비금속
    "1012": "0012",    # KOSPI 기계·장비
    "1013": "0013",    # KOSPI 전기전자
    "1015": "0015",    # KOSPI 운송장비·부품
    "1016": "0016",    # KOSPI 유통
    "1017": "0017",    # KOSPI 전기·가스
    "1018": "0018",    # KOSPI 건설
    "1019": "0019",    # KOSPI 운송·창고
    "1024": "0024",    # KOSPI 증권
    "1025": "0025",    # KOSPI 보험
    "1026": "0026",    # KOSPI 일반서비스
    "1027": "0027",    # KOSPI 제조
    "1047": "0030",    # KOSPI 오락·문화
    "2001": "1001",    # KOSDAQ 코스닥
    "2012": "1006",    # KOSDAQ 일반서비스
    "2026": "1010",    # KOSDAQ 건설
    "2027": "1011",    # KOSDAQ 유통
    "2037": "1015",    # KOSDAQ 오락·문화
    "2056": "1019",    # KOSDAQ 음식료·담배
    "2058": "1020",    # KOSDAQ 섬유·의류
    "2062": "1021",    # KOSDAQ 종이·목재
    "2063": "1022",    # KOSDAQ 출판·매체복제
    "2065": "1023",    # KOSDAQ 화학
    "2066": "1024",    # KOSDAQ 제약
    "2067": "1025",    # KOSDAQ 비금속
    "2068": "1026",    # KOSDAQ 금속
    "2070": "1027",    # KOSDAQ 기계·장비
    "2074": "1029",    # KOSDAQ 의료·정밀기기
    "2075": "1030",    # KOSDAQ 운송장비·부품
    "2077": "2028",    # KOSDAQ 기타제조
    "2114": "1032",    # KOSDAQ 통신
    "2118": "1033",    # KOSDAQ IT 서비스
}

OUT = config.DATA_DIR / "sectors.csv"


def build() -> list[dict]:
    if not config.setup_krx():
        raise SystemExit("KRX 계정이 필요합니다 (secrets.env 의 KRX_ID/KRX_PW).")
    from pykrx import stock

    # 먼저 전부 받아 둔 뒤에 고른다.
    # 코스닥 업종에는 대분류(제조·일반서비스)와 세부업종(제약·화학)이 같이 있어
    # 한 종목이 둘 다에 들어간다. 먼저 만난 쪽을 쓰면 펩트론이 '제조'가 되고
    # 알테오젠이 '일반서비스'가 된다 — 비교 대상으로 아무 쓸모가 없다.
    # 그래서 그 종목이 속한 지수 중 '구성종목이 가장 적은 것' = 가장 구체적인
    # 업종을 고른다.
    catalog, failed = [], []
    for market, rng in SECTOR_RANGES:
        available = set(stock.get_index_ticker_list(market=market))
        for n in rng:
            t = str(n)
            if t not in available:
                continue
            try:
                name = stock.get_index_ticker_name(t)
                members = stock.get_index_portfolio_deposit_file(t)
            except Exception:
                print(f"  {t} 조회 실패")
                failed.append(t)
                continue
            catalog.append((t, name, market, list(members)))
            print(f"  {t} {name:<20}{market:<7}{len(members):>5}종목")
            time.sleep(0.3)

    best: dict[str, tuple] = {}
    for t, name, market, members in catalog:
        for code in members:
            cur = best.get(code)
            if cur is None or len(members) < cur[3]:
                best[code] = (t, name, market, len(members))

    rows = [{"종목코드": code, "업종코드": t, "업종명": name, "시장": market,
             "구성종목수": n, "KIS코드": KIS_CODE.get(t, "")}
            for code, (t, name, market, n) in sorted(best.items())]
    return rows, failed


def load() -> dict[str, dict]:
    if not OUT.exists():
        return {}
    with OUT.open(encoding="utf-8-sig") as f:
        return {r["종목코드"]: r for r in csv.DictReader(f)}


def main() -> None:
    if "--show" in sys.argv:
        import universe
        smap = load()
        if not smap:
            raise SystemExit("먼저 python sectors.py 를 실행하세요.")
        matched, _, _ = universe.resolve()
        print(f'{"종목명":<16}{"업종":<24}{"KIS":<7}')
        print("─" * 50)
        for c in matched:
            s = smap.get(c["stock_code"])
            print(f'{c["corp_name"]:<16}{(s["업종명"] if s else "분류 없음"):<24}'
                  f'{(s["KIS코드"] if s else "-"):<7}')
        return

    rows, failed = build()
    if not rows:
        raise SystemExit("업종 구성종목을 받지 못했습니다.")
    if failed:
        # 업종은 '그 종목이 속한 지수 중 가장 작은 것' 으로 정한다. 일부 지수를
        # 못 받은 채로 덮어쓰면 없어지는 게 아니라 '더 큰 업종' 으로 바뀐다 —
        # 펩트론이 제약이 아니라 제조가 되는 식이라, 업종 대비 비교가 통째로
        # 어긋난다. 빠진 게 있으면 지난 분류를 그대로 둔다.
        print(f"\n⚠ 업종 지수 {len(failed)}개를 못 받았습니다({', '.join(failed[:5])}). "
              f"반쪽 분류로 덮어쓰면 업종이 잘못 바뀌므로 지난 파일을 그대로 둡니다.")
        return
    config.write_csv(OUT, rows)
    have_kis = sum(1 for r in rows if r["KIS코드"])
    print(f"\n{len(rows):,}종목 분류 → {OUT}")
    print(f"실시간 조회 가능한 업종에 속한 종목 {have_kis:,}개 "
          f"(KIS 코드를 확인한 업종만)")


if __name__ == "__main__":
    main()
