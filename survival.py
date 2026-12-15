"""생존 지표 — 버틸 기간과 상장유지 요건.

적자 기업(특히 바이오)에는 PER·PBR 이 의미가 없다. 대신 물어야 할 것은
'이 회사가 얼마나 버티는가'와 '상장을 유지할 수 있는가'다.

버틸 기간 = 지금 가진 현금 / 한 달에 까먹는 돈
    돈이 떨어지면 회사는 둘 중 하나를 한다 — 유상증자·CB 로 또 찍어서
    기존 주주 지분을 희석시키거나, 그마저 못 하면 관리종목·상폐로 간다.
    그래서 이 숫자가 적자 기업의 첫 번째 질문이다.

두 가지로 계산한다
    영업 기준    현금 / 영업활동에서 빠져나간 돈
    투자 포함    현금 / (영업 + 투자활동에서 빠져나간 돈)

    영업만 보면 설비투자를 하는 회사의 자금 압박을 놓친다. 펩트론이 그 예로,
    영업 기준 30개월이지만 자기자본의 2.5배(890억) 규모 공장 투자가
    예정돼 있어 실제로는 추가 조달이 불가피하다.

    반대로 투자 포함 기준은 조달한 돈을 예금·금융상품으로 옮긴 것까지
    까먹은 것으로 세어, 영업 흑자인 회사도 위험해 보이게 만든다
    (알테오젠 영업CF +1,241억인데 투자 포함으로는 48개월).
    그래서 위험 점수에는 영업 기준을 쓴다.

    다만 재무제표의 투자활동현금흐름은 '이미 집행된' 금액이다.
    앞으로 나갈 투자 계획은 신규시설투자 공시에만 있으므로,
    여기 숫자가 작다고 안전한 것은 아니다 — deepdive.py 로 공시를 볼 것.

상장유지 요건 (2026년 기준, 요약)
                     코스피        코스닥
    매출액           50억 미만     30억 미만      → 관리종목
    영업손실          요건 없음     4년 연속       → 관리종목 / 5년 상장적격성 심사
    자본잠식          50% 이상      50% 이상       → 관리종목

    ※ 기술성장기업(기술특례상장)은 매출액·영업손실 요건이 일정 기간 유예된다.
      바이오 상당수가 여기 해당하므로, 요건에 걸려도 곧바로 위험은 아니다.
      이 스크립트는 특례 여부를 판별하지 못하므로 반드시 직접 확인할 것.

실행:  python survival.py
"""

import csv
import time

import requests

import config
import universe

URL_ALL = "https://opendart.fss.or.kr/api/fnlttSinglAcntAll.json"
YEARS = ["2023", "2024", "2025"]

CASH_ACCOUNTS = ["현금및현금성자산", "단기금융상품"]
# 현금흐름표 계정 이름은 회사마다 다르게 적는다. 한 가지 표기만 찾다가
# 12종목 중 4곳(SK하이닉스·우리산업·에이비엘바이오·엘앤씨바이오)의 현금흐름이
# 통째로 비었고, 그 바람에 '버틸 기간'이 안 나왔다.
#   알테오젠      영업활동현금흐름
#   SK하이닉스    영업활동 현금흐름            (띄어쓰기)
#   우리산업      영업활동으로 인한 현금흐름     (풀어 쓴 표기)
CF_OP = "영업활동현금흐름"
CF_INV = "투자활동현금흐름"


def _cf_kind(account_nm: str) -> str | None:
    """계정 이름이 영업/투자 현금흐름인지. 띄어쓰기·'으로 인한'을 걷어내고 본다."""
    t = "".join(account_nm.split()).replace("으로인한", "")
    if t == CF_OP:
        return CF_OP
    if t == CF_INV:
        return CF_INV
    return None


def to_num(text: str) -> float | None:
    text = (text or "").replace(",", "").strip()
    if not text or text == "-":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def fetch_all(corp_code: str, year: str) -> dict:
    """전체 재무제표에서 현금·현금흐름만 추린다."""
    for fs_div in ("CFS", "OFS"):
        try:
            body = config.session().get(URL_ALL, timeout=30, params={
                "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
                "bsns_year": year, "reprt_code": "11011", "fs_div": fs_div,
            }).json()
        except Exception:
            return {}
        if body.get("status") != "000":
            continue

        out = {"_fs": fs_div}
        for item in body.get("list", []):
            nm = item.get("account_nm", "").strip()
            if nm in CASH_ACCOUNTS and item.get("sj_nm") == "재무상태표":
                out[nm] = to_num(item.get("thstrm_amount"))
            elif (kind := _cf_kind(nm)) and item.get("sj_nm") == "현금흐름표":
                out[kind] = to_num(item.get("thstrm_amount"))
        return out
    return {}


def load_annual() -> dict[str, dict[str, dict]]:
    out = {}
    for year in YEARS:
        path = config.DATA_DIR / f"financials_{year}.csv"
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                out.setdefault(r["종목코드"], {})[year] = r
    return out


def main() -> None:
    annual = load_annual()
    matched, _, _ = universe.resolve()
    market = {}
    try:
        import FinanceDataReader as fdr
        listing = fdr.StockListing("KRX")
        market = dict(zip(listing["Code"], listing["Market"]))
    except Exception:
        print("시장 구분을 못 받아 코스닥 기준으로 계산합니다.")

    rows = []
    for i, corp in enumerate(matched, 1):
        code, name = corp["stock_code"], corp["corp_name"]
        mkt = market.get(code, "KOSDAQ")
        is_kosdaq = "KOSPI" not in str(mkt).upper()

        fins = annual.get(code, {})
        # 연속 영업손실 (최근 연도부터 거슬러 올라가며)
        streak = 0
        for year in reversed(YEARS):
            r = fins.get(year)
            if not r:
                break
            op = to_num(r.get("영업이익"))
            if op is not None and op < 0:
                streak += 1
            else:
                break

        latest = fins.get(YEARS[-1], {})
        sales = to_num(latest.get("매출액"))
        sales_floor = 30e8 if is_kosdaq else 50e8

        cash = fetch_all(corp["corp_code"], YEARS[-1])
        liquid = sum(v for k, v in cash.items() if k in CASH_ACCOUNTS and v)
        ocf = cash.get(CF_OP)
        icf = cash.get(CF_INV)
        runway = round(liquid / abs(ocf) * 12, 1) if (ocf and ocf < 0 and liquid) else None
        # 순현금흐름(영업 + 투자)이 마이너스일 때만 소진이다.
        # 영업 흑자를 0으로 지우고 투자만 세면 넥센타이어처럼 영업으로 벌어
        # 투자하는 흑자 기업이 '12개월 뒤 고갈'로 찍힌다(실제로 겪은 오류).
        net_cf = (ocf or 0) + (icf or 0)
        runway_all = round(liquid / abs(net_cf) * 12, 1) if (net_cf < 0 and liquid) else None

        flags = []
        if streak >= 4:
            flags.append(f"영업손실{streak}년연속")
        elif streak >= 2:
            flags.append(f"적자{streak}년")
        if sales is not None and sales < sales_floor:
            flags.append(f"매출액요건미달({sales/1e8:.0f}억)")
        if runway is not None and runway < 12:
            flags.append(f"{runway:.0f}개월치 현금(영업 기준)")
        if runway_all is not None and runway_all < 18:
            flags.append(f"{runway_all:.0f}개월치 현금(투자 포함)")

        rows.append({
            "종목명": name, "종목코드": code, "그룹": corp["group"],
            "시장": "코스닥" if is_kosdaq else "코스피",
            "매출액억": round(sales / 1e8) if sales else None,
            "적자연속": streak,
            "유동성억": round(liquid / 1e8) if liquid else None,
            "영업CF억": round(ocf / 1e8) if ocf else None,
            "투자CF억": round(icf / 1e8) if icf else None,
            "런웨이개월": runway,
            "총런웨이개월": runway_all,
            "경보": " · ".join(flags),
        })
        print(f'  [{i:2}/{len(matched)}] {name}', end="")
        print(f'  ⚠ {" · ".join(flags)}' if flags else "")
        time.sleep(0.1)

    out = config.DATA_DIR / "survival.csv"
    config.write_csv(out, rows)

    alert = [r for r in rows if r["경보"]]
    alert.sort(key=lambda r: (r["런웨이개월"] is None, r["런웨이개월"] or 999, -r["적자연속"]))

    print(f"\n경보 {len(alert)}건 / 전체 {len(rows)}종목\n")
    if alert:
        print(f'{"종목명":<16}{"시장":<7}{"매출액":>8}{"적자":>5}{"유동성":>9}{"영업CF":>9}{"투자CF":>9}{"영업런":>8}{"총런":>7}  경보')
        print("─" * 118)
        for r in alert:
            f_ = lambda v, s="": f"{v:,}{s}" if v is not None else "-"
            print(f'{r["종목명"][:14]:<16}{r["시장"]:<7}{f_(r["매출액억"]):>8}{r["적자연속"]:>5}'
                  f'{f_(r["유동성억"]):>9}{f_(r["영업CF억"]):>9}{f_(r["투자CF억"]):>9}'
                  f'{f_(r["런웨이개월"],"M"):>8}{f_(r["총런웨이개월"],"M"):>7}  {r["경보"]}')

    print(f"\n{len(rows)}건 저장 → {out}")
    print("\n기술특례상장 기업은 매출액·영업손실 요건이 유예된다. 바이오 상당수가")
    print("해당하므로, 요건 미달이 곧 위험은 아니다 — 특례 여부는 직접 확인할 것.")


if __name__ == "__main__":
    main()
