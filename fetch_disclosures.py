"""관심 종목의 DART 공시 목록을 받아 저장한다.

※ 더는 쓰지 않는다. deepdive.py 가 목록·본문·해석을 한 번에 하므로 이쪽이
  만들던 disclosures.csv 는 읽는 코드가 없다. 손으로 목록만 훑고 싶을 때만
  쓰고, 자동 실행에는 넣지 말 것.

공시는 '무슨 일이 일어났는지'가 재무보다 먼저 나타나는 곳이다.
여기서는 목록만 받고, 본문 분석은 다음 단계에서 붙인다.

실행:  python fetch_disclosures.py [일수]
       python fetch_disclosures.py 90     # 최근 90일
"""

import sys
import time
from datetime import date, timedelta

import requests

import config
import universe

URL = "https://opendart.fss.or.kr/api/list.json"
PAGE_SIZE = 100


def fetch_one(corp_code: str, bgn: str, end: str) -> list[dict]:
    """한 회사의 기간 내 공시를 전부(페이지 넘겨가며) 가져온다."""
    out, page = [], 1
    while True:
        res = config.session().get(URL, timeout=20, params={
            "crtfc_key": config.get("DART_API_KEY"),
            "corp_code": corp_code,
            "bgn_de": bgn,
            "end_de": end,
            "page_no": page,
            "page_count": PAGE_SIZE,
        })
        res.raise_for_status()
        body = res.json()

        if body.get("status") == "013":  # 조회 결과 없음
            return out
        if body.get("status") != "000":
            raise RuntimeError(f"DART 오류: {body.get('message')}")

        out.extend(body.get("list", []))
        if page >= body.get("total_page", 1):
            return out
        page += 1
        time.sleep(0.1)


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 90
    end = date.today()
    bgn = end - timedelta(days=days)
    bgn_s, end_s = bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    matched, _, _ = universe.resolve()
    rows = []

    print(f"{bgn} ~ {end} 공시 수집 ({len(matched)}종목)")
    for i, corp in enumerate(matched, 1):
        items = fetch_one(corp["corp_code"], bgn_s, end_s)
        for it in items:
            rows.append({
                "접수일": it.get("rcept_dt", ""),
                "종목코드": corp["stock_code"],
                "종목명": corp["corp_name"],
                "보고서명": (it.get("report_nm") or "").strip(),
                "제출인": (it.get("flr_nm") or "").strip(),
                "비고": (it.get("rm") or "").strip(),
                "접수번호": it.get("rcept_no", ""),
                "링크": f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={it.get("rcept_no", "")}',
            })
        print(f'  [{i:2}/{len(matched)}] {corp["corp_name"]:<16} {len(items):>3}건')
        time.sleep(0.1)

    rows.sort(key=lambda r: r["접수일"], reverse=True)

    out = config.DATA_DIR / "disclosures.csv"
    config.write_csv(out, rows)

    print(f"\n총 {len(rows):,}건 저장 → {out}")


if __name__ == "__main__":
    main()
