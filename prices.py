"""시세·시가총액 조회.

소스: 공공데이터포털 '금융위원회_주식시세정보' (공식 API)
  https://apis.data.go.kr/1160100/service/GetStockSecuritiesInfoService

비공식 스크래핑에서 공식 API로 옮긴 이유
  pykrx 는 KRX 가 비로그인 접근을 막으면서 전 함수가 한꺼번에 죽었다.
  FinanceDataReader 도 같은 성격이라 언제든 같은 일이 생길 수 있는데,
  여기가 깨지면 valuation·benchmark·screen 이 전부 멈춘다.

  공식 API 는 그 대신 실시간이 아니다. 기준일 다음 영업일 13시 이후에
  갱신되므로(금요일 데이터는 월요일) 오늘·어제 값이 없을 수 있다.
  일 단위 분석에는 문제가 없다.

FinanceDataReader 는 fallback 으로 남긴다 — 공식 API 가 막히거나
최신 영업일 데이터가 아직 안 올라왔을 때 쓴다.
"""

import csv
import time
from datetime import date, timedelta

import requests

import config

# 12-10 옛 주소(/service/…/getStockPriceInfo)가 "서비스 없음·폐기"(코드 12) → 포털이 안내하는 V2 주소로 옮김(12-11 확인)
BASE = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V2"
PRICE_OP = f"{BASE}/getStockPriceInfo_V2"


def _num(v, cast=int):
    try:
        return cast(str(v).replace(",", "")) if v not in (None, "", "-") else None
    except (TypeError, ValueError):
        return None


def _call(params: dict) -> list[dict]:
    p = {"serviceKey": config.get("DATA_GO_KR_KEY"), "resultType": "json",
         "numOfRows": 1000, "pageNo": 1, **params}
    try:
        body = requests.get(PRICE_OP, params=p, timeout=30).json()
    except Exception:
        return []
    res = body.get("response", {})
    if res.get("header", {}).get("resultCode") != "00":
        return []
    items = res.get("body", {}).get("items", {})
    if not items:
        return []
    got = items.get("item", [])
    return got if isinstance(got, list) else [got]


def _latest_business_day() -> str:
    """공식 API 는 갱신이 하루 늦으므로 최근 영업일을 거슬러 찾는다."""
    d = date.today()
    for _ in range(10):
        d -= timedelta(days=1)
        if d.weekday() < 5:  # 주말 제외
            rows = _call({"basDt": d.strftime("%Y%m%d"), "numOfRows": 1})
            if rows:
                return d.strftime("%Y%m%d")
    raise RuntimeError("최근 영업일 시세를 찾지 못했습니다.")


# ── KRX 패널 우선 ────────────────────────────────────────
# edge.py 가 백테스트용으로 매일 채우는 panel/ 은 KRX 전 종목 일별 시세다.
# 금융위 공공데이터는 T+1 에 그것도 오후에나 올라와서, 저녁에 돌려도 전전
# 영업일 값이 걸리는 일이 잦다(8/4 오전에 8/3 은커녕 8/3 도 없었다).
# 같은 정보를 이미 받아 두고 있으므로 그쪽을 먼저 쓴다. 없거나 오래되면
# 예전처럼 금융위로 떨어진다 — KRX 가 막혀도 도구가 멈추지는 않아야 한다.
PANEL = config.DATA_DIR / "panel"
PANEL_MAX_AGE = 5        # 이보다 오래된 패널은 안 믿고 금융위로 간다(일)


def _panel_row(r: dict) -> dict:
    close = _num(r.get("종가"), float)
    cap = _num(r.get("시총"), float)
    return {
        "종가": close,
        "시가총액": cap,
        # 패널에 상장주식수는 없다. 시총 ÷ 종가로 되돌린다(보통주 기준).
        "상장주식수": round(cap / close) if close else None,
        "거래대금": _num(r.get("거래대금"), float),
        "시장": r.get("시장", ""),
        "종목명": r.get("종목명", ""),
        "기준일": r.get("일자", ""),
    }


def panel_days() -> list[str]:
    return sorted(p.stem for p in PANEL.glob("*.csv")) if PANEL.exists() else []


def panel_day(day: str) -> dict[str, dict]:
    p = PANEL / f"{day}.csv"
    if not p.exists():
        return {}
    with p.open(encoding="utf-8-sig") as f:
        return {r["종목코드"]: _panel_row(r) for r in csv.DictReader(f)}


def panel_latest(max_age: int = PANEL_MAX_AGE) -> tuple[str, dict]:
    """(기준일, 전 종목). 패널이 없거나 오래되면 ('', {})."""
    days = panel_days()
    if not days:
        return "", {}
    last = days[-1]
    try:
        d = date(int(last[:4]), int(last[4:6]), int(last[6:]))
    except ValueError:
        return "", {}
    if (date.today() - d).days > max_age:
        return "", {}
    return last, panel_day(last)


def market_day(bas_dt: str) -> dict[str, dict]:
    """하루치 전 종목. 한 종목씩 묻지 않고 페이지로 통째 받는다.

    시장 폭(오른 종목 비율)처럼 '전체가 어땠나'를 볼 때 쓴다.
    관심 종목 몇 개로 시장 폭을 계산하면 그 몇 개를 잰 것이지 시장이 아니다.
    """
    out, page = {}, 1
    while True:
        rows = _call({"basDt": bas_dt, "numOfRows": 1000, "pageNo": page})
        if not rows:
            break
        for r in rows:
            code = (r.get("srtnCd") or "").strip().lstrip("A")
            if not code:
                continue
            out[code] = {
                "종목명": r.get("itmsNm", ""), "종목코드": code,
                "종가": _num(r.get("clpr")), "등락률": _num(r.get("fltRt"), float),
                "시장": r.get("mrktCtg", ""),
                "거래대금": _num(r.get("trPrc")), "시총": _num(r.get("mrktTotAmt")),
                "거래량": _num(r.get("trqu")),
            }
        if len(rows) < 1000:
            break
        page += 1
    return out


def business_days_back(n: int) -> str:
    """n 영업일 전(공휴일은 못 거르므로 데이터가 있는 날까지 거슬러 확인)."""
    d = date.today()
    found = 0
    while found <= n:
        d -= timedelta(days=1)
        if d.weekday() >= 5:
            continue
        if _call({"basDt": d.strftime("%Y%m%d"), "numOfRows": 1}):
            found += 1
    return d.strftime("%Y%m%d")


def snapshot(codes: list[str]) -> dict[str, dict]:
    """종목코드 → {종가, 시가총액, 상장주식수, 거래대금, 시장, 기준일}.

    KRX 패널이 최신이면 그걸 쓴다 — 하루 빠르고 호출도 안 든다.
    패널이 없거나 오래됐을 때만 금융위 공공데이터로 간다.
    """
    day, pan = panel_latest()
    if pan:
        got = {c: pan[c] for c in codes if c in pan}
        if got:
            return got

    bas_dt = _latest_business_day()
    out = {}
    for code in codes:
        rows = _call({"basDt": bas_dt, "likeSrtnCd": code, "numOfRows": 5})
        row = next((r for r in rows if r.get("srtnCd") == code), None)
        if not row:
            continue
        out[code] = {
            "종가": _num(row.get("clpr")),
            "시가총액": _num(row.get("mrktTotAmt")),
            "상장주식수": _num(row.get("lstgStCnt")),
            "거래대금": _num(row.get("trPrc")),      # 유동성 필터용
            "시장": row.get("mrktCtg", ""),          # KOSPI / KOSDAQ
            "기준일": row.get("basDt", ""),
        }
        time.sleep(0.05)

    if not out:  # 공식 API 가 막혔을 때만 비공식으로 우회
        return _snapshot_fallback(codes)
    return out


def _snapshot_fallback(codes: list[str]) -> dict[str, dict]:
    import FinanceDataReader as fdr
    listing = fdr.StockListing("KRX")
    wanted = listing[listing["Code"].isin(codes)]
    return {
        row["Code"]: {
            "종가": int(row["Close"]) if row["Close"] else None,
            "시가총액": int(row["Marcap"]) if row["Marcap"] else None,
            "상장주식수": int(row["Stocks"]) if row["Stocks"] else None,
            "거래대금": int(row["Amount"]) if row.get("Amount") else None,
            "시장": row.get("Market", ""),
            "기준일": "",
        }
        for _, row in wanted.iterrows()
    }


def history(code: str, start: str, end: str):
    """일별 OHLCV. start/end 는 'YYYY-MM-DD'.

    공식 API 는 기간 조회에 basDt_bgn/basDt_end 를 쓴다.
    지수·환율·원자재는 여기 없으므로 FinanceDataReader 를 그대로 쓴다
    (fetch_macro.py 가 그 경로다).
    """
    if not code.isdigit():          # 지수·환율·원자재 심볼
        import FinanceDataReader as fdr
        return fdr.DataReader(code, start, end)

    rows = _call({
        "likeSrtnCd": code,
        "beginBasDt": start.replace("-", ""),
        "endBasDt": end.replace("-", ""),
        "numOfRows": 3000,
    })
    rows = [r for r in rows if r.get("srtnCd") == code]
    if not rows:
        import FinanceDataReader as fdr
        return fdr.DataReader(code, start, end)

    import pandas as pd
    df = pd.DataFrame([{
        "Date": pd.to_datetime(r["basDt"]),
        "Open": _num(r.get("mkp")), "High": _num(r.get("hipr")),
        "Low": _num(r.get("lopr")), "Close": _num(r.get("clpr")),
        "Volume": _num(r.get("trqu")), "Amount": _num(r.get("trPrc")),
    } for r in rows])
    return df.set_index("Date").sort_index()
