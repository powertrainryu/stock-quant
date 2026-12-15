"""화면에 뜨는 숫자가 맞는지 스스로 대조한다.

왜 필요한가
  숫자가 틀려도 화면은 멀쩡해 보인다. 실제로 잠정실적 표의 단위(백만원)를
  원으로 읽어 688억이 '0억' 으로 나갔고, 아무도 몇 달 동안 몰랐다.
  값이 '있는지' 가 아니라 '맞는지' 를 보는 점검이 따로 있어야 한다.

어떻게 보나 — 종목 이름을 하나도 안 박아 놨다. 새로 담는 종목에도 그대로 걸린다.
  1) 분기 합 = 연간          단위를 잘못 읽으면 여기서 천 배·백만 배로 어긋난다
  2) 파일 사이 같은 값        survival·report 가 재무제표와 같은 값을 보고 있나
  3) 자기모순                 영업이익 > 매출, 음수 현금, 100% 넘는 희석 같은 것
  4) DART 원본과 대조         --dart 를 붙이면 원본을 다시 받아 맞춰 본다(느림)

실행:  python verify_numbers.py          # 파일끼리만 (빠름, 매일)
       python verify_numbers.py --dart   # DART 원본까지 (느림, 가끔)
"""

import sys
from datetime import date

import config
import universe

EOK = 1e8

# 얼마나 어긋나면 문제로 볼 것인가. 분기 합과 연간은 정정·환율로 조금씩
# 다를 수 있어 넉넉히 둔다. 단위를 잘못 읽으면 1000배로 벌어지므로 이 정도
# 여유로도 반드시 걸린다.
TOL_PCT = 5.0


def num(v):
    try:
        s = str(v).replace(",", "").strip()
        return float(s) if s not in ("", "-", "None") else None
    except (TypeError, ValueError):
        return None


def rows_by_name(fname: str) -> dict[str, dict]:
    return {r.get("종목명", ""): r
            for r in config.read_csv(config.DATA_DIR / fname)}


# 억 단위로 반올림해 적는 칸이 많다. 4.4억이 4억으로 적히면 그것만으로 10%
# 차이가 나므로, 작은 값에서는 비율만 보면 안 된다. 절대 차이도 함께 본다.
MIN_GAP_EOK = 2.0


def off(a, b, tol=TOL_PCT, min_gap_eok: float = 0.0) -> float | None:
    """b 대비 a 가 몇 % 어긋났나. 허용 범위 안이면 None."""
    if a is None or b is None or b == 0:
        return None
    if min_gap_eok and abs(a - b) < min_gap_eok:
        return None                      # 반올림으로 설명되는 차이
    d = (a - b) / abs(b) * 100
    return d if abs(d) > tol else None


def quarters_vs_annual(name: str, year: int) -> list[str]:
    """1Q+2Q+3Q+4Q 가 연간과 맞는가.

    분기 파일의 '매출액'은 그 3개월치다. 4분기는 따로 안 나오므로
    연간에서 3분기 누적을 뺀 값이 곧 4분기다 — 그래서 1~3분기 누적과
    연간만 있으면 검산이 된다.
    """
    out = []
    q3 = rows_by_name(f"financials_{year}_3Q.csv").get(name)
    yr = rows_by_name(f"financials_{year}.csv").get(name)
    if not q3 or not yr:
        return out
    for col in ("매출액", "영업이익"):
        cum = num(q3.get(f"{col.replace('영업이익','영익')}_누적")) or num(q3.get("매출_누적") if col == "매출액" else q3.get("영익_누적"))
        annual = num(yr.get(col))
        if cum is None or annual is None:
            continue
        # 3분기 누적은 연간의 '일부'다. 부호가 같으면 크기가 연간을 넘을 수
        # 없다 — 적자면 누적 손실이 연간 손실보다 작다. 다만 4분기에 방향이
        # 뒤집히는 회사가 있어(적자→흑자) 부호가 다르면 이 검산을 건너뛴다.
        #
        # 여기서 정말 잡고 싶은 건 자릿수 사고다. 단위를 잘못 읽으면 1,000배
        # 또는 100만 배로 벌어진다. 그래서 문턱을 넉넉히 두고 그것만 본다.
        if cum * annual > 0 and abs(cum) > abs(annual) * 3:
            out.append(f"{col}: 3분기 누적 {cum/EOK:,.0f}억 vs 연간 "
                       f"{annual/EOK:,.0f}억 — 자릿수를 볼 것")
    return out


def cross_files(name: str) -> list[str]:
    """같은 값을 여러 파일이 들고 있다. 서로 어긋나면 어느 한쪽이 틀린 것."""
    out = []
    fin = rows_by_name(f"financials_{date.today().year - 1}.csv").get(name) or {}
    sv = rows_by_name("survival.csv").get(name) or {}
    rp = rows_by_name("report.csv").get(name) or {}

    sales_fin = num(fin.get("매출액"))
    sales_sv = num(sv.get("매출액억"))
    if sales_fin is not None and sales_sv is not None:
        d = off(sales_sv, sales_fin / EOK, min_gap_eok=MIN_GAP_EOK)
        if d is not None:
            out.append(f"매출액: survival {sales_sv:,.0f}억 ≠ 재무제표 {sales_fin/EOK:,.0f}억 ({d:+.0f}%)")

    for col in ("영업CF억", "유동성억"):
        a, b = num(sv.get(col)), num(rp.get(col))
        if a is not None and b is not None and off(b, a, min_gap_eok=MIN_GAP_EOK) is not None:
            out.append(f"{col}: survival {a:,.0f} ≠ report {b:,.0f}")
    return out


def sanity(name: str) -> list[str]:
    """숫자 자체가 말이 되는가."""
    out = []
    fin = rows_by_name(f"financials_{date.today().year - 1}.csv").get(name) or {}
    sv = rows_by_name("survival.csv").get(name) or {}
    dl = rows_by_name("dilution.csv").get(name) or {}

    sales, op = num(fin.get("매출액")), num(fin.get("영업이익"))
    if sales is not None and op is not None and sales > 0 and op > sales:
        out.append(f"영업이익({op/EOK:,.0f}억)이 매출({sales/EOK:,.0f}억)보다 큼")

    cash = num(sv.get("유동성억"))
    if cash is not None and cash < 0:
        out.append(f"보유 현금이 음수({cash:,.0f}억)")

    dil = num(dl.get("누적희석%"))
    if dil is not None and dil > 200:
        out.append(f"누적 희석률이 {dil:,.0f}% — 계산을 다시 볼 것")

    # 억 단위로 적는 칸에 원 단위가 들어가면 자릿수가 터진다.
    for col, cap in (("매출액억", 5e7), ("유동성억", 5e7), ("영업CF억", 5e7)):
        v = num(sv.get(col))
        if v is not None and abs(v) > cap:
            out.append(f"{col}={v:,.0f} — 억이 아니라 원으로 들어간 듯")
    return out


def from_dart(name: str, corp_code: str, year: int) -> list[str]:
    """DART 원본을 다시 받아 맞춰 본다. 우리 파싱이 틀렸는지 보는 마지막 관문."""
    out = []
    try:
        body = config.fetch_json(
            "https://opendart.fss.or.kr/api/fnlttSinglAcnt.json",
            {"crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
             "bsns_year": str(year), "reprt_code": "11011"})
    except config.FetchFailed as e:
        return [f"(DART 조회 실패 — 판단 보류: {e})"]
    if body.get("status") != "000":
        return []

    want = {"매출액": None, "영업이익": None}
    for it in body.get("list", []):
        nm = it.get("account_nm", "").strip()
        if nm in want and want[nm] is None:
            want[nm] = num(it.get("thstrm_amount"))
    fin = rows_by_name(f"financials_{year}.csv").get(name) or {}
    for col, dart_v in want.items():
        ours = num(fin.get(col))
        d = off(ours, dart_v)
        if d is not None:
            out.append(f"{col}: 우리 {ours/EOK:,.0f}억 ≠ DART {dart_v/EOK:,.0f}억 ({d:+.0f}%)")
    return out


def main() -> None:
    use_dart = "--dart" in sys.argv
    year = date.today().year - 1
    matched, _, _ = universe.resolve()

    rows, bad = [], 0
    print(f"{len(matched)}종목 숫자 검증"
          + (" (DART 원본 대조 포함)" if use_dart else "") + "\n")
    for corp in matched:
        name = corp["corp_name"]
        issues = (quarters_vs_annual(name, year) + cross_files(name) + sanity(name))
        if use_dart:
            issues += from_dart(name, corp["corp_code"], year)
        held = [i for i in issues if i.startswith("(")]
        real = [i for i in issues if not i.startswith("(")]
        mark = "★" if real else (" " if not held else "·")
        print(f" {mark} {name:<14} " + ("이상 없음" if not issues else issues[0]))
        for extra in issues[1:]:
            print(f"                  {extra}")
        bad += len(real)
        rows.append({"종목명": name, "이상건수": len(real),
                     "내용": " | ".join(real), "보류": " | ".join(held)})

    config.write_csv(config.DATA_DIR / "verify_numbers.csv", rows)
    print(f"\n이상 {bad}건 / {len(matched)}종목")
    if not bad:
        print("숫자끼리 앞뒤가 맞습니다.")


if __name__ == "__main__":
    main()
