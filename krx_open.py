"""KRX Open API(openapi.krx.co.kr) — 거래소가 허락한 공식 창구. 2026-11-11 승인.

2026-10-31 KRX 정보데이터시스템(KDM)이 pykrx 자동 로그인을 '자동화 프로그램 접속' 으로 막았다
(~/.side/KRX_OFF, 그대로 유지). 거래소가 일괄 데이터용으로 열어 둔 길이 이 Open API 다.
  · 인증키 secrets.env 의 KRX_OPENAPI_KEY, 헤더 AUTH_KEY
  · 하루 1만 회 한도 · 비상업 · 서비스별 이용 승인(유가증권·코스닥 일별매매정보 / 종목기본정보 등)
  · 수급(기관·외국인)·공매도는 이 API 에 없다 — 그건 계속 비어 있다

여기서 쓰는 것: 그날 전 종목 종가·시가총액·거래대금·상장주식수 (2015년치까지 확인됨).
한 번 받은 날은 DATA_DIR/krx_open/ 에 남겨 다시 부르지 않는다(과거 값은 바뀌지 않는다).
⚠️ 당일·전날치는 다음 영업일 아침 전까지 빈 배열이 온다 — '막힘' 이 아니다. 빈 날은 저장하지 않는다.

  python krx_open.py 20261109        # 그날 받아서 종목 수만 찍기(시험)
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta

import config

BASE = "https://data-dbg.krx.co.kr/svc/apis/sto/"
SVC = {"KOSPI": "stk_bydd_trd", "KOSDAQ": "ksq_bydd_trd"}
MK_KO = {"KOSPI": "유가증권", "KOSDAQ": "코스닥"}
CACHE = config.DATA_DIR / "krx_open"
DAY_CAP = int(os.environ.get("KRX_DAY_CAP", 3000))   # 하루 한도 1만 회 중 이 도구 몫. 과거치 일괄 받기만 7천까지 올려 쓴다
GAP = 0.25              # 호출 사이 간격(몰아치지 않는다)
_mem: dict[str, dict] = {}


class KrxOpenError(RuntimeError):
    pass


def _key() -> str:
    k = config.get("KRX_OPENAPI_KEY")
    if not k:
        raise KrxOpenError("KRX_OPENAPI_KEY 없음 (~/.side/secrets.env)")
    return k


def _count() -> int:
    """오늘 이 도구가 부른 횟수 — 한도 지키기용 기록."""
    p = CACHE / "_calls.json"
    today = datetime.now().strftime("%Y%m%d")
    try:
        d = json.loads(p.read_text())
    except (OSError, ValueError):
        d = {}
    n = d.get(today, 0) + 1
    if n > DAY_CAP:
        raise KrxOpenError(f"오늘 KRX Open API {DAY_CAP}회를 다 썼다 — 내일 다시")
    CACHE.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps({today: n}))
    return n


def _call(svc: str, day: str) -> list[dict]:
    _count()
    req = urllib.request.Request(f"{BASE}{svc}?basDd={day}", headers={"AUTH_KEY": _key()})
    for attempt in range(3):            # 출구 프록시가 잠깐 502 를 줄 때가 있다(11-11) — 세 번까지만
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                body = json.loads(r.read())
            break
        except urllib.error.HTTPError as e:
            raise KrxOpenError(f"{svc} {day}: HTTP {e.code}") from None
        except (urllib.error.URLError, OSError, ValueError) as e:
            if attempt == 2:
                raise KrxOpenError(f"{svc} {day}: {type(e).__name__} {str(e)[:80]}") from None
            time.sleep(5 * (attempt + 1))
    time.sleep(GAP)
    return body.get("OutBlock_1") or []


def day_rows(day: str) -> dict:
    """그날 {종목코드: {시장, 이름, 종가, 시총, 거래대금, 상장주식수}}. 휴장일·아직 안 나온 날은 {}."""
    if day in _mem:
        return _mem[day]
    p = CACHE / f"{day}.json"
    if p.exists():
        _mem[day] = json.loads(p.read_text())
        return _mem[day]
    out = {}
    for mk, svc in SVC.items():
        for r in _call(svc, day):
            try:
                out[r["ISU_CD"]] = {"mk": mk, "name": r["ISU_NM"], "close": float(r["TDD_CLSPRC"] or 0),
                                    "cap": float(r["MKTCAP"] or 0), "val": float(r["ACC_TRDVAL"] or 0),
                                    "shares": float(r["LIST_SHRS"] or 0), "sect": r.get("SECT_TP_NM", "")}
            except (KeyError, ValueError):
                continue
    # 빈 날: 휴장일이면 영원히 빈 날이지만, 아직 안 나온 최근 날일 수도 있다 → 열흘 지난 날만 '빈 날' 로 저장
    old = datetime.strptime(day, "%Y%m%d") < datetime.now() - timedelta(days=10)
    if out or old:
        CACHE.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False))
    _mem[day] = out
    return out


def nearest(day: str, back: int = 7) -> tuple[str, dict]:
    """그날 또는 그 전 가장 가까운 영업일 (pykrx get_nearest_business_day_in_a_week(prev=True) 자리)."""
    d = datetime.strptime(day, "%Y%m%d")
    for i in range(back + 1):
        k = (d - timedelta(days=i)).strftime("%Y%m%d")
        if (d - timedelta(days=i)).weekday() >= 5:
            continue
        rows = day_rows(k)
        if rows:
            return k, rows
    raise KrxOpenError(f"{day} 전 {back}일 안에 시세가 없다")


def caps_on(day: str) -> dict:
    """{종목코드: (시장 한글명, 시가총액)} — verify_wide.caps_on 과 같은 모양."""
    _, rows = nearest(day)
    return {c: (MK_KO[v["mk"]], v["cap"]) for c, v in rows.items()}


def names_on(day: str) -> dict:
    """{공백 뺀 종목 이름: 종목코드}."""
    _, rows = nearest(day)
    return {v["name"].replace(" ", ""): c for c, v in rows.items()}


def price_change(bgn: str, end: str) -> dict:
    """{종목코드: 기간 등락률 %} — pykrx get_market_price_change 자리.
    두 날(각각 그날 또는 그 전 영업일)의 종가로 잰다. 수정주가가 아니라서 액면분할·무상증자가
    끼면 틀어진다 → 상장주식수가 절반 아래·두 배 위로 바뀐 종목은 뺀다."""
    _, a = nearest(bgn)
    _, b = nearest(end)
    out = {}
    for c, r0 in a.items():
        r1 = b.get(c)
        if not r1 or r0["close"] <= 0 or r0["shares"] <= 0:
            continue
        if not 0.5 <= r1["shares"] / r0["shares"] <= 2:
            continue
        out[c] = (r1["close"] / r0["close"] - 1) * 100
    return out


def listed_now() -> set:
    """가장 최근 영업일에 거래된 코스피·코스닥 종목코드."""
    _, rows = nearest(datetime.now().strftime("%Y%m%d"), back=10)
    return set(rows)


if __name__ == "__main__":
    d = sys.argv[1] if len(sys.argv) > 1 else (datetime.now() - timedelta(days=1)).strftime("%Y%m%d")
    k, rows = nearest(d)
    mk = {m: sum(1 for v in rows.values() if v["mk"] == m) for m in SVC}
    print(f"{k}: 코스피 {mk['KOSPI']} · 코스닥 {mk['KOSDAQ']} 종목")

OHLC = CACHE.parent / "krx_ohlc"


def ohlc_rows(day: str) -> dict:
    """그날 {종목코드: {open, high, low, close, chg(등락률%)}} — 체결 모델(다음 날 시가·하한가)용(12-16).
    day_rows 와 같은 서비스·같은 호출 한도. 휴장일·아직 안 나온 날은 {}."""
    key = "ohlc" + day
    if key in _mem:
        return _mem[key]
    p = OHLC / f"{day}.json"
    if p.exists():
        _mem[key] = json.loads(p.read_text())
        return _mem[key]
    out = {}
    for mk, svc in SVC.items():
        for r in _call(svc, day):
            try:
                out[r["ISU_CD"]] = {"open": float(r["TDD_OPNPRC"] or 0), "high": float(r["TDD_HGPRC"] or 0),
                                    "low": float(r["TDD_LWPRC"] or 0), "close": float(r["TDD_CLSPRC"] or 0),
                                    "chg": float(r["FLUC_RT"] or 0)}
            except (KeyError, ValueError):
                continue
    old = datetime.strptime(day, "%Y%m%d") < datetime.now() - timedelta(days=10)
    if out or old:
        OHLC.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(out, ensure_ascii=False))
    _mem[key] = out
    return out
