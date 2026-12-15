"""관심 종목의 주요 재무계정을 DART에서 받아 한 표로 정리한다.

연결재무제표(CFS)를 우선 쓰고, 없으면 별도(OFS)로 떨어진다.

분기 보고서는 손익 항목에 세 가지 금액이 함께 온다.
  당기      해당 3개월치
  누적      연초부터의 누적       ← 연간과 비교하려면 이쪽
  전년동기  작년 같은 분기 3개월치 ← YoY 는 이걸로
재무상태표 항목(자산·부채·자본)은 시점 값이라 누적 개념이 없다.

실행:  python fetch_financials.py 2025          # 사업보고서(연간)
       python fetch_financials.py 2026 1Q
       python fetch_financials.py 2026 반기
       python fetch_financials.py 2026 3Q
"""

import sys
import time

import config
import universe

URL = "https://opendart.fss.or.kr/api/fnlttSinglAcnt.json"

PERIODS = {
    "연간": "11011", "사업": "11011", "annual": "11011",
    "1Q": "11013", "1분기": "11013",
    "반기": "11012", "2Q": "11012", "H1": "11012",
    "3Q": "11014", "3분기": "11014",
}

# DART 계정명은 회사·연도마다 표기가 흔들린다("당기순이익" vs "당기순이익(손실)").
# 표준명 → 실제로 나타나는 표기들. 앞에 오는 것부터 우선한다.
ACCOUNT_ALIASES = {
    "매출액": ["매출액", "수익(매출액)", "영업수익"],
    "영업이익": ["영업이익", "영업이익(손실)"],
    "당기순이익": ["당기순이익", "당기순이익(손실)", "당기순손익"],
    "자산총계": ["자산총계"],
    "부채총계": ["부채총계"],
    "자본총계": ["자본총계"],
}

FLOW_ACCOUNTS = {"매출액", "영업이익", "당기순이익"}  # 누적·동기 개념이 있는 항목


def to_num(text: str) -> float | None:
    text = (text or "").replace(",", "").strip()
    if not text or text == "-":
        return None
    try:
        return float(text)
    except ValueError:
        return None


def fetch_one(corp_code: str, year: str, reprt_code: str = "11011") -> dict:
    # config.fetch_json 을 쓴다(그냥 requests 로 받다가 10-15 에 데었다).
    #   · 한 번 끊겼다고 끝나지 않는다 — 0·2·5초 간격으로 세 번 시도한다.
    #     그날은 출구 프록시가 2분쯤 끊겨 재무 5단계가 통째로 날아갔다.
    #   · 실패 메시지에 요청 주소가 안 들어간다. requests 예외는 질의문을
    #     그대로 담아서 daily.log 에 DART 키가 평문으로 적혔다.
    body = config.fetch_json(URL, {
        "crtfc_key": config.get("DART_API_KEY"),
        "corp_code": corp_code,
        "bsns_year": year,
        "reprt_code": reprt_code,
    }, timeout=20)

    if body.get("status") != "000":
        # 013 = 조회 데이터 없음 (미제출·신규상장·결산월 차이 등)
        return {"_error": body.get("message", body.get("status"))}

    items = body.get("list", [])
    prefer = "CFS" if any(i.get("fs_div") == "CFS" for i in items) else "OFS"
    rows = {i["account_nm"].strip(): i for i in items if i.get("fs_div") == prefer}

    out = {"_fs": prefer}
    for std, aliases in ACCOUNT_ALIASES.items():
        for alias in aliases:
            if alias not in rows:
                continue
            row = rows[alias]
            # 분기 보고서에서 frmtrm 은 '작년 같은 분기'다(frmtrm_nm = "제 58 기1분기").
            # 따라서 전기 필드가 그대로 YoY 비교 대상이 된다.
            out[std] = to_num(row.get("thstrm_amount"))
            out[f"{std}_전기"] = to_num(row.get("frmtrm_amount"))
            if std in FLOW_ACCOUNTS:
                out[f"{std}_누적"] = to_num(row.get("thstrm_add_amount"))
            break

    missing = [s for s in ACCOUNT_ALIASES if out.get(s) is None]
    if missing:
        # 표기가 또 바뀌었을 수 있으므로 조용히 넘기지 않는다
        out["_missing"] = missing
        out["_seen"] = sorted(rows)
    return out


def pct(now: float | None, before: float | None) -> float | None:
    if now is None or before in (None, 0):
        return None
    return (now - before) / abs(before) * 100


def r1(v: float | None) -> float | None:
    return round(v, 1) if v is not None else None


def main() -> None:
    year = sys.argv[1] if len(sys.argv) > 1 else config.last_fiscal_year()
    period = sys.argv[2] if len(sys.argv) > 2 else "연간"

    if period not in PERIODS:
        sys.exit(f"기간은 {', '.join(sorted(set(PERIODS)))} 중 하나여야 합니다.")
    reprt_code = PERIODS[period]
    quarterly = reprt_code != "11011"

    matched, _, _ = universe.resolve()
    rows, skipped, failed = [], [], []

    for i, corp in enumerate(matched, 1):
        # 한 종목 조회가 끝내 실패해도 나머지는 받는다. 예전에는 예외가
        # 그대로 올라가 첫 종목에서 죽었고, 17종목 재무가 통째로 그날
        # 자리를 비웠다(10-15 ProxyError). 실패한 종목은 '자료 없음' 이
        # 아니라 '못 받음' 으로 세어, 지난 값을 그대로 지킨다.
        try:
            data = fetch_one(corp["corp_code"], year, reprt_code)
        except config.FetchFailed as e:
            print(f'  [{i:2}/{len(matched)}] {corp["corp_name"]}  … 조회 실패 ({e})')
            failed.append(corp["corp_name"])
            continue
        print(f'  [{i:2}/{len(matched)}] {corp["corp_name"]}', end="")

        if "_error" in data:
            print(f'  … 건너뜀 ({data["_error"]})')
            skipped.append(corp["corp_name"])
            continue
        if "_missing" in data:
            print(f'  ⚠ 계정 못 찾음: {", ".join(data["_missing"])}')
            print(f'      실제 계정명: {", ".join(data["_seen"])}')
        else:
            print()

        sales, profit = data.get("매출액"), data.get("영업이익")
        row = {
            "종목코드": corp["stock_code"],
            "종목명": corp["corp_name"],
            "기준": data["_fs"],
            "매출액": sales,
            "영업이익": profit,
            "당기순이익": data.get("당기순이익"),
            "자본총계": data.get("자본총계"),
            "영업이익률%": round(profit / sales * 100, 2) if sales and profit else None,
            "부채비율%": r1(d / e * 100) if (d := data.get("부채총계")) and (e := data.get("자본총계")) else None,
        }

        if quarterly:
            # 분기는 전년 동기와 비교해야 계절성에 속지 않는다
            row["매출_누적"] = data.get("매출액_누적")
            row["영익_누적"] = data.get("영업이익_누적")
            row["매출YoY%"] = r1(pct(sales, data.get("매출액_전기")))
            row["영익YoY%"] = r1(pct(profit, data.get("영업이익_전기")))
        else:
            row["매출증감%"] = r1(pct(sales, data.get("매출액_전기")))
            row["영익증감%"] = r1(pct(profit, data.get("영업이익_전기")))

        rows.append(row)
        time.sleep(0.1)  # DART 부하 배려

    if not rows:
        # '아직 제출 전' 과 '통신이 막혀 한 건도 못 받음' 은 다른 일이다.
        # 둘을 같이 조용히 끝내면, 네트워크가 끊긴 날이 '아무 일 없는 날'로
        # 보인다 — 이 도구에서 제일 자주 난 사고(모르는 것을 없는 것으로).
        if failed:
            print(f"{year} {period}: {len(failed)}건 전부 조회 실패 — 파일은 그대로 둡니다.")
            print(f"  못 받은 종목: {', '.join(failed)}")
            sys.exit(1)
        # 아직 안 낸 분기를 '실패' 로 적으면 안 된다. 2026 반기는 8월 14일이
        # 마감이라 그전에는 늘 비는데, 매일 ✗ 가 찍히면 진짜 실패를 흘려보게
        # 된다. 아무 일도 안 일어난 것이므로 조용히 끝낸다.
        print(f"{year} {period}: 아직 제출 전입니다 — 파일은 그대로 둡니다.")
        return

    suffix = "" if not quarterly else f"_{period}"
    out = config.DATA_DIR / f"financials_{year}{suffix}.csv"
    # 못 받은 종목의 지난 재무를 지우면 안 된다. 재무는 위험점수·밸류에이션·
    # 추세·생존이 전부 딛고 서는 값이라, 한 종목이 빠지면 그 종목 화면이
    # 통째로 비어 보인다. 실패한 것만 지난 값으로 남긴다.
    config.write_csv_keeping(out, rows, "종목명", skipped + failed)

    growth_key = "매출YoY%" if quarterly else "매출증감%"
    rows.sort(key=lambda r: (r["영업이익률%"] is None, -(r["영업이익률%"] or 0)))

    label = "전년동기 대비" if quarterly else "전기 대비"
    print(f"\n{year} {period} · 영업이익률 순 · 금액 단위 억원 · 증감은 {label}\n")
    print(f'{"종목명":<16}{"매출액":>10}{"영업이익":>10}{"이익률%":>9}{"매출증감%":>10}{"부채비율%":>10}')
    print("─" * 65)
    for r in rows:
        f = lambda v, d=0: f"{v:,.{d}f}" if v is not None else "-"
        print(f'{r["종목명"]:<16}{f((r["매출액"] or 0)/1e8):>10}{f((r["영업이익"] or 0)/1e8):>10}'
              f'{f(r["영업이익률%"],1):>9}{f(r[growth_key],1):>10}{f(r["부채비율%"],1):>10}')

    print(f"\n{len(rows)}건 저장 → {out}")
    if skipped:
        print(f"미수집 {len(skipped)}건 (보고서 미제출 등): {', '.join(skipped)}")
    if failed:
        # 지난 값은 지켰지만 오늘 값은 못 받았다. 종료 코드로 알린다 —
        # 매일 작업이 이걸 보고 ✗ 를 찍고 한 번 더 시도한다.
        print(f"조회 실패 {len(failed)}건 (지난 값 유지): {', '.join(failed)}")
        sys.exit(1)


if __name__ == "__main__":
    main()
