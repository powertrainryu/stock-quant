"""DART 전체 기업코드를 받아 상장사만 추려 저장한다.

DART API는 회사 조회에 corp_code(8자리)를 쓰는데, 종목코드와 다르다.
이 대응표를 한 번 받아두면 이후 모든 조회의 출발점이 된다.
자주 바뀌지 않으므로 한 달에 한 번 정도만 다시 받으면 된다.

실행:  python fetch_corp_codes.py
"""

import io
import zipfile
import xml.etree.ElementTree as ET

import requests

import config

URL = "https://opendart.fss.or.kr/api/corpCode.xml"
OUT = config.DATA_DIR / "corp_codes.csv"


def fetch() -> list[dict[str, str]]:
    res = config.session().get(URL, params={"crtfc_key": config.get("DART_API_KEY")}, timeout=30)
    res.raise_for_status()

    # 정상 응답은 ZIP, 오류는 XML로 온다
    if not res.content.startswith(b"PK"):
        msg = ET.fromstring(res.text).findtext("message", "알 수 없는 오류")
        raise RuntimeError(f"DART 오류: {msg}")

    with zipfile.ZipFile(io.BytesIO(res.content)) as z:
        raw = z.read(z.namelist()[0])

    companies = []
    for el in ET.fromstring(raw).iter("list"):
        stock_code = (el.findtext("stock_code") or "").strip()
        if not stock_code:  # 비상장사 제외
            continue
        companies.append({
            "corp_code": (el.findtext("corp_code") or "").strip(),
            "corp_name": (el.findtext("corp_name") or "").strip(),
            "stock_code": stock_code,
            "modify_date": (el.findtext("modify_date") or "").strip(),
        })
    return companies


def main() -> None:
    companies = fetch()

    # open("w") 로 바로 쓰면 여는 순간 파일이 0바이트가 된다. 이 파일은
    # 이름↔코드 대조표라 비면 종목을 하나도 못 찾는다 — 받는 도중 끊기면
    # 도구 전체가 멈춘다. 임시 파일에 다 쓰고 한 번에 바꿔치기한다.
    config.write_csv(OUT, [{"corp_code": c.get("corp_code", ""),
                            "corp_name": c.get("corp_name", ""),
                            "stock_code": c.get("stock_code", ""),
                            "modify_date": c.get("modify_date", "")}
                           for c in companies])

    print(f"상장사 {len(companies):,}건 저장 → {OUT}")


if __name__ == "__main__":
    main()
