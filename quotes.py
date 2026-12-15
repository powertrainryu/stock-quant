"""실시간 시세 — 한국투자증권(KIS) API.

금융위 공공데이터 시세는 다음 영업일 13시에 갱신되므로 '현재가'가 없다.
KIS 는 호출 시점의 값을 바로 준다. 모의투자(vps) 키로도 시세 조회는 되므로
주문 권한이 없는 키만 두고 쓴다 — 이 도구는 조회만 한다.

거래 시간 (NXT 포함)
  프리마켓    08:00~08:50
  정규장      09:00~15:30
  애프터마켓   15:40~20:00
KRX 만 조회하면 프리·애프터마켓 거래가 안 보이므로 통합(UN) 으로 받는다.

토큰은 24시간짜리이고 발급 요청에 분당 제한이 있어 파일에 캐시한다.

실행:  python quotes.py 196170 087010      # 종목코드
       python quotes.py --watch            # universe 의 보유·관심 종목
"""

import csv
import json
import sys
import time
from datetime import datetime

import requests

import config

VPS = "https://openapivts.koreainvestment.com:29443"      # 모의투자
PROD = "https://openapi.koreainvestment.com:9443"          # 실전

# 시장 구분. 2025년 대체거래소 NXT(넥스트레이드)가 생기면서 거래가 둘로 나뉜다.
#   J   KRX 만
#   NX  NXT 만
#   UN  통합 — KRX + NXT 최우선 호가와 합산 거래량
# KRX 만 보면 NXT 물량을 통째로 놓친다(알테오젠 거래량 30만 vs 통합 47만).
MARKET_DIV = "UN"
TOKEN_FILE = config.DATA_DIR / ".kis_token.json"


def base_url() -> str:
    try:
        return VPS if config.get("KIS_ENV").lower() == "vps" else PROD
    except (ValueError, FileNotFoundError):
        return VPS


def _keys() -> tuple[str, str]:
    return config.get("KIS_APP_KEY"), config.get("KIS_APP_SECRET")


def token() -> str | None:
    """24시간 토큰. 발급 요청에 분당 제한이 있어 캐시해 두고 재사용한다."""
    if TOKEN_FILE.exists():
        try:
            saved = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
            if saved.get("expires", 0) > time.time() + 300:
                return saved["token"]
        except Exception:
            pass

    try:
        key, secret = _keys()
    except (ValueError, FileNotFoundError):
        return None

    try:
        r = requests.post(f"{base_url()}/oauth2/tokenP", timeout=20, json={
            "grant_type": "client_credentials", "appkey": key, "appsecret": secret})
        if not r.ok:
            print(f"  토큰 발급 실패: {r.status_code} {r.text[:100]}")
            return None
        tok = r.json()["access_token"]
    except Exception as e:
        print(f"  토큰 발급 오류: {type(e).__name__}")
        return None

    TOKEN_FILE.write_text(json.dumps(
        {"token": tok, "expires": time.time() + 23 * 3600}), encoding="utf-8")
    TOKEN_FILE.chmod(0o600)
    return tok


def num(v, cast=int):
    try:
        return cast(str(v).replace(",", "")) if v not in ("", None) else None
    except (TypeError, ValueError):
        return None


def quote(code: str, tok: str) -> dict | None:
    """한 종목의 현재가."""
    key, secret = _keys()
    try:
        r = requests.get(
            f"{base_url()}/uapi/domestic-stock/v1/quotations/inquire-price",
            timeout=15,
            headers={"authorization": f"Bearer {tok}", "appkey": key,
                     "appsecret": secret, "tr_id": "FHKST01010100", "custtype": "P"},
            params={"FID_COND_MRKT_DIV_CODE": MARKET_DIV, "FID_INPUT_ISCD": code})
        o = (r.json() or {}).get("output") or {}
    except Exception:
        return None
    if not o:
        return None
    return {
        "종목코드": code,
        "현재가": num(o.get("stck_prpr")),
        "전일대비": num(o.get("prdy_vrss")),
        "등락률": num(o.get("prdy_ctrt"), float),
        "시가": num(o.get("stck_oprc")),
        "고가": num(o.get("stck_hgpr")),
        "저가": num(o.get("stck_lwpr")),
        "거래량": num(o.get("acml_vol")),
        "거래대금": num(o.get("acml_tr_pbmn")),
        "시총억": num(o.get("hts_avls")),
        "PER": num(o.get("per"), float),
        "PBR": num(o.get("pbr"), float),
        "52주최고": num(o.get("w52_hgpr")),
        "52주최저": num(o.get("w52_lwpr")),
        # 날짜도 같이 남긴다. 시각만 두면 주말·장 시작 전에 지난 영업일 값이
        # 방금 받은 것처럼 보인다(거래대금이 하루 늦게 보이던 것과 같은 문제).
        "조회일": datetime.now().strftime("%Y%m%d"),
        "조회시각": datetime.now().strftime("%H:%M"),
    }


# 모의투자(vps)는 초당 호출 제한이 빡빡해 간헐적으로 빈 응답이 온다.
# 간격을 두고 한 번 더 시도한다 — 실패를 조용히 넘기면 종목이 사라진 것처럼 보인다.
CALL_GAP = 0.6
RETRY_GAP = 1.5


def fetch(codes: list[str]) -> dict[str, dict]:
    """여러 종목. 실패한 것만 한 번 더 시도한다."""
    tok = token()
    if not tok:
        return {}
    out, failed = {}, []
    for c in codes:
        q = quote(c, tok)
        (out.setdefault(c, q) if q else failed.append(c))
        time.sleep(CALL_GAP)

    for c in failed:              # 재시도
        time.sleep(RETRY_GAP)
        q = quote(c, tok)
        if q:
            out[c] = q
        else:
            print(f"  {c} 시세 조회 실패")
    return out


# 지수 — 종목과 조회 방식이 다르다(시장구분 'U', 전용 tr_id).
INDICES = (("코스피", "0001"), ("코스닥", "1001"))
INDEX_PATH = "/uapi/domestic-stock/v1/quotations/inquire-index-price"


def index_quotes(tok: str | None = None) -> list[dict]:
    """코스피·코스닥 현재 지수. 내 종목이 빠질 때 장 탓인지 보려면 이게 필요하다."""
    tok = tok or token()
    if not tok:
        return []
    key, secret = _keys()
    out = []
    for name, iscd in INDICES:
        # 모의투자 키는 호출이 몰리면 간헐적으로 빈 응답을 준다. 한 번 실패했다고
        # 넘어가면 그 지수가 화면에서 통째로 사라진다(코스닥이 그렇게 빠졌다).
        o = {}
        for attempt in range(3):
            try:
                r = requests.get(base_url() + INDEX_PATH, timeout=15,
                                 headers={"authorization": f"Bearer {tok}", "appkey": key,
                                          "appsecret": secret, "tr_id": "FHPUP02100000",
                                          "custtype": "P"},
                                 params={"FID_COND_MRKT_DIV_CODE": "U",
                                         "FID_INPUT_ISCD": iscd})
                o = (r.json() or {}).get("output") or {}
            except Exception:
                o = {}
            if o.get("bstp_nmix_prpr"):
                break
            time.sleep(RETRY_GAP * (attempt + 1))
        if not o.get("bstp_nmix_prpr"):
            print(f"  {name} 지수 조회 실패 — 직전 값을 유지합니다")
            continue
        out.append({
            "지수": name,
            "현재지수": num(o.get("bstp_nmix_prpr"), float),
            "전일대비": num(o.get("bstp_nmix_prdy_vrss"), float),
            "등락률": num(o.get("bstp_nmix_prdy_ctrt"), float),
            # 지수 응답에 그 시장의 상승·하락 종목 수가 같이 온다. 추가 호출이
            # 필요 없고, '지수는 올랐는데 종목은 빠졌나'를 바로 알려준다.
            "상승종목": num(o.get("ascn_issu_cnt")),
            "하락종목": num(o.get("down_issu_cnt")),
            "보합종목": num(o.get("stnr_issu_cnt")),
            "상한가": num(o.get("uplm_issu_cnt")),
            "하한가": num(o.get("lslm_issu_cnt")),
            "연중고점": num(o.get("dryy_bstp_nmix_hgpr"), float),
            "연중고점일": (o.get("dryy_bstp_nmix_hgpr_date") or "").strip(),
            "고점대비%": num(o.get("dryy_hgpr_vrss_prpr_rate"), float),
            "조회일": datetime.now().strftime("%Y%m%d"),
            "조회시각": datetime.now().strftime("%H:%M"),
        })
        time.sleep(CALL_GAP)
    return out


def sector_quotes(codes: list[str], tok: str | None = None) -> list[dict]:
    """보유·관심 종목이 속한 업종 지수만 조회한다.

    전 업종을 다 받을 필요가 없다. 내 종목이 걸린 업종만 보면 되고, 종목이
    늘어도 같은 업종이면 호출은 안 늘어난다.
    """
    import sectors
    smap = sectors.load()
    if not smap:
        return []
    want = {}
    for c in codes:
        s = smap.get(c)
        if s and s.get("KIS코드"):
            want[s["KIS코드"]] = s["업종명"]
    if not want:
        return []

    tok = tok or token()
    if not tok:
        return []
    key, secret = _keys()
    out = []
    for iscd, name in want.items():
        try:
            r = requests.get(base_url() + INDEX_PATH, timeout=15,
                             headers={"authorization": f"Bearer {tok}", "appkey": key,
                                      "appsecret": secret, "tr_id": "FHPUP02100000",
                                      "custtype": "P"},
                             params={"FID_COND_MRKT_DIV_CODE": "U", "FID_INPUT_ISCD": iscd})
            o = (r.json() or {}).get("output") or {}
        except Exception:
            o = {}
        if o.get("bstp_nmix_prpr"):
            out.append({
                "KIS코드": iscd, "업종명": name,
                "현재지수": num(o.get("bstp_nmix_prpr"), float),
                "등락률": num(o.get("bstp_nmix_prdy_ctrt"), float),
                "상승종목": num(o.get("ascn_issu_cnt")),
                "하락종목": num(o.get("down_issu_cnt")),
                "조회일": datetime.now().strftime("%Y%m%d"),
                "조회시각": datetime.now().strftime("%H:%M"),
            })
        time.sleep(CALL_GAP)
    return out


def save_sectors(codes: list[str], tok: str | None = None) -> list[dict]:
    rows = sector_quotes(codes, tok)
    rows = _merge_previous(rows, config.DATA_DIR / "sector_quotes.csv", "KIS코드")
    if not rows:
        return []
    path = config.DATA_DIR / "sector_quotes.csv"
    config.write_csv(path, rows)
    return rows


def fx_usdkrw() -> dict:
    """원달러 환율. 외국인 수급의 근원이라 지수와 같이 본다.

    KIS 에는 국내 환율 시세가 없어 FinanceDataReader 를 쓴다. 일 단위지만
    당일 값이 장중에도 갱신된다. 실패해도 지수는 그대로 나가야 하므로 조용히
    빈 값을 돌려준다.
    """
    try:
        import warnings
        warnings.filterwarnings("ignore")
        import FinanceDataReader as fdr
        from datetime import timedelta
        df = fdr.DataReader("USD/KRW",
                            (datetime.now() - timedelta(days=10)).strftime("%Y-%m-%d"))
        df = df[df["Close"].notna()]
        if len(df) < 2:
            return {}
        now_, prev = float(df["Close"].iloc[-1]), float(df["Close"].iloc[-2])
        return {"지표": "원달러", "현재": round(now_, 2),
                "전일대비": round(now_ - prev, 2),
                "등락률": round((now_ / prev - 1) * 100, 2),
                "기준일": df.index[-1].strftime("%Y%m%d")}
    except Exception:
        return {}


def _merge_previous(rows: list[dict], path, key: str) -> list[dict]:
    """이번에 못 받은 항목은 파일에 있던 직전 값을 그대로 살려 둔다.

    반쪽짜리 결과로 덮어쓰면 실패한 항목이 화면에서 사라지는데, 그건 '값이
    없다'가 아니라 '조회가 실패했다'라서 아예 안 보이는 편이 더 나쁘다.
    직전 값에는 그때의 조회시각이 남아 있어 오래된 값임이 화면에 드러난다.
    """
    if not path.exists():
        return rows
    have = {r.get(key) for r in rows}
    try:
        with path.open(encoding="utf-8-sig") as f:
            for old in csv.DictReader(f):
                if old.get(key) and old[key] not in have:
                    rows.append(old)
    except Exception:
        pass
    return rows


def save_indices(tok: str | None = None) -> list[dict]:
    rows = index_quotes(tok)
    path0 = config.DATA_DIR / "indices.csv"
    rows = _merge_previous(rows, path0, "지수")
    # 코스피·코스닥 순서를 고정한다(직전 값이 뒤에 붙으면서 순서가 뒤집힌다)
    order = {n: i for i, (n, _) in enumerate(INDICES)}
    rows.sort(key=lambda r: order.get(r.get("지수", ""), 99))
    if not rows:
        return []

    fx = fx_usdkrw()
    if fx:
        config.write_csv(config.DATA_DIR / "fx.csv", [fx])
    path = config.DATA_DIR / "indices.csv"
    config.write_csv(path, rows)
    return rows


def keep_failed(rows: list[dict], codes: list[str], path) -> list[dict]:
    """이번에 요청했는데 못 받은 종목은 파일의 직전 값을 살린다.

    save() 가 파일을 통째로 새로 써서, 한 종목이 그 순간 실패하면 직전 값까지
    사라졌다. 코렌텍이 9/23 저녁 한 번 실패한 뒤 추석 연휴 내내 빈칸이었다.
    _merge_previous 와 달리 요청한 종목만 살린다 — 목록에서 뺀 종목이 영원히
    남지 않게.
    """
    have = {r.get("종목코드") for r in rows}
    missing = {c for c in codes if c not in have}
    if not missing or not path.exists():
        return rows
    try:
        with path.open(encoding="utf-8-sig") as f:
            rows += [old for old in csv.DictReader(f) if old.get("종목코드") in missing]
    except Exception:
        pass
    return rows


def save(codes: list[str]) -> dict[str, dict]:
    data = fetch(codes)
    if not data:
        return {}
    path = config.DATA_DIR / "quotes.csv"
    rows = keep_failed(list(data.values()), codes, path)
    config.write_csv(path, rows)
    return data


def main() -> None:
    if "--watch" in sys.argv:
        import universe
        matched, _, _ = universe.resolve()
        codes = [c["stock_code"] for c in matched
                 if c["group"] in ("보유", "바이오 관심", "로봇", "관심")]
    else:
        codes = [a for a in sys.argv[1:] if a.isdigit()]
    if not codes:
        sys.exit(__doc__)

    save_indices()          # 지수도 같이 — 대시보드 헤더가 이걸 쓴다
    save_sectors(codes)     # 내 종목이 속한 업종 지수(카드 비교용)
    data = save(codes)
    if not data:
        print("시세를 받지 못했습니다. KIS 키를 확인하세요.")
        return

    print(f'{"코드":<8}{"현재가":>10}{"대비":>9}{"등락%":>8}{"거래대금":>12}{"시총억":>10}')
    print("─" * 60)
    for c, q in data.items():
        f = lambda v, d=0: f"{v:,.{d}f}" if v is not None else "-"
        sign = "+" if (q["전일대비"] or 0) > 0 else ""
        print(f'{c:<8}{f(q["현재가"]):>10}{sign + f(q["전일대비"]):>9}'
              f'{sign + f(q["등락률"], 2):>8}{f((q["거래대금"] or 0) / 1e8):>10}억{f(q["시총억"]):>10}')
    print(f'\n{len(data)}종목 · {datetime.now().strftime("%H:%M")} 기준')


if __name__ == "__main__":
    main()
