"""전 종목 1차 스크리닝 — 시장 전체를 훑어 볼 만한 종목만 남긴다.

universe.txt 39종목은 손으로 고른 목록이라 '이미 아는 것'만 본다.
발굴을 하려면 2,800여 상장사 전체를 봐야 하는데, 정밀 분석(생존·희석·공시
전수)을 전 종목에 돌리면 수 시간이 걸린다. 그래서 2단계로 나눈다.

  1차(여기)  전 종목 · 싼 데이터로 명백한 것만 거른다
  2차        1차 통과분만 deepdive/survival/dilution 으로 정밀 분석

대량 조회가 가능해서 1차는 몇 분이면 끝난다.
  금융위 시세      basDt 하나로 전 종목 1회 호출
  DART 다중회사   corp_code 100개씩 묶어 조회 (최대 100건 제한)

거르는 기준은 '좋은 것 찾기'가 아니라 '명백히 아닌 것 빼기'다.
좋은 종목을 놓치는 것보다 나쁜 종목을 들이는 쪽이 손실이 크기 때문이다.

실행:  python market_scan.py [연도]
"""

import csv
import sys
import time
from collections import defaultdict

import requests

import config

PRICE_API = "https://apis.data.go.kr/1160100/GetStockSecuritiesInfoService_V2/getStockPriceInfo_V2"  # 12-11 V2 로 이전(옛 주소 폐기)
MULTI_API = "https://opendart.fss.or.kr/api/fnlttMultiAcnt.json"
BATCH = 100          # DART 다중회사 최대 건수

# 1차 컷 기준
MIN_TURNOVER = 5e8       # 일 거래대금 5억 미만 → 사고팔기 어렵다
MIN_MARKET_CAP = 500e8   # 시가총액 500억 미만 → 관리종목 요건에 취약

ACCOUNTS = {
    "매출액": ["매출액", "수익(매출액)", "영업수익"],
    "영업이익": ["영업이익", "영업이익(손실)"],
    "당기순이익": ["당기순이익", "당기순이익(손실)", "당기순손익"],
    "자산총계": ["자산총계"],
    "부채총계": ["부채총계"],
    "자본총계": ["자본총계"],
}


def num(v, cast=float):
    try:
        return cast(str(v).replace(",", "")) if v not in (None, "", "-") else None
    except (TypeError, ValueError):
        return None


def all_prices(bas_dt: str | None = None) -> tuple[dict, str]:
    """전 종목 시세를 한 번에. bas_dt 없으면 최근 영업일을 찾는다."""
    from datetime import date, timedelta
    d = date.today()
    for _ in range(10):
        if bas_dt is None:
            d -= timedelta(days=1)
            if d.weekday() >= 5:
                continue
            day = d.strftime("%Y%m%d")
        else:
            day = bas_dt
        body = config.session().get(PRICE_API, timeout=90, params={
            "serviceKey": config.get("DATA_GO_KR_KEY"), "resultType": "json",
            "basDt": day, "numOfRows": 6000, "pageNo": 1,
        }).json()
        items = body.get("response", {}).get("body", {}).get("items", {})
        rows = items.get("item", []) if items else []
        if rows:
            return {r["srtnCd"]: r for r in rows}, day
        if bas_dt:
            break
    raise SystemExit("시세를 받지 못했습니다.")


def financials(corp_codes: list[str], year: str) -> dict[str, dict]:
    """DART 다중회사 주요계정. 100개씩 끊어 조회."""
    out = defaultdict(dict)
    for i in range(0, len(corp_codes), BATCH):
        chunk = corp_codes[i:i + BATCH]
        try:
            body = config.session().get(MULTI_API, timeout=90, params={
                "crtfc_key": config.get("DART_API_KEY"),
                "corp_code": ",".join(chunk),
                "bsns_year": year, "reprt_code": "11011",
            }).json()
        except Exception:
            continue
        if body.get("status") != "000":
            continue
        for it in body.get("list", []):
            cc = it.get("corp_code")
            nm = (it.get("account_nm") or "").strip()
            for std, aliases in ACCOUNTS.items():
                if nm in aliases and std not in out[cc]:
                    out[cc][std] = num(it.get("thstrm_amount"))
        print(f"  재무 {min(i + BATCH, len(corp_codes)):>5}/{len(corp_codes)}")
        time.sleep(0.1)
    return out


def main() -> None:
    year = sys.argv[1] if len(sys.argv) > 1 else config.last_fiscal_year()

    corp_map = {}
    with (config.DATA_DIR / "corp_codes.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            corp_map[r["stock_code"]] = (r["corp_code"], r["corp_name"])

    print("전 종목 시세 수집…")
    px, bas_dt = all_prices()
    print(f"  {len(px):,}종목 · 기준일 {bas_dt}\n")

    # 시세가 있고 DART 매핑이 되는 종목만
    targets = [(c, *corp_map[c]) for c in px if c in corp_map]
    print(f"DART 매핑 {len(targets):,}종목 · {year} 재무 수집…")
    fin = financials([t[1] for t in targets], year)
    print()

    rows, dropped = [], defaultdict(int)
    for code, cc, name in targets:
        p, f = px[code], fin.get(cc, {})
        cap = num(p.get("mrktTotAmt"))
        turnover = num(p.get("trPrc"))

        # ── 1차 컷 ─────────────────────────────
        if not cap or cap < MIN_MARKET_CAP:
            dropped["시총 500억 미만"] += 1
            continue
        if turnover is None or turnover < MIN_TURNOVER:
            dropped["거래대금 5억 미만"] += 1
            continue
        if not f:
            dropped["재무 미제출"] += 1
            continue

        # 자본잠식은 '거를 대상' 이지 '버릴 대상' 이 아니다. 여기서 지워 버리면
        # 그 종목은 재무가 통째로 없는 상태가 되고, 하필 today.py 가 이 파일로
        # '오늘 급등한 종목 중 재무가 무너진 것' 을 가려낸다 — 제일 위험한
        # 종목이 그 화면에서 빈칸으로 나갔다(급등 41종목 중 28건이 빈칸).
        # 표시만 달고 남긴다. 걸러내는 것은 고르는 단계(shortlist)에서 한다.
        equity = f.get("자본총계")
        wiped = equity is not None and equity <= 0
        if wiped:
            dropped["자본잠식"] += 1

        sales, op, net = f.get("매출액"), f.get("영업이익"), f.get("당기순이익")
        debt = f.get("부채총계")

        rows.append({
            "종목코드": code, "종목명": name, "시장": p.get("mrktCtg", ""),
            "종가": num(p.get("clpr"), int),
            "시총억": round(cap / 1e8),
            "거래대금억": round(turnover / 1e8),
            "매출억": round(sales / 1e8) if sales else None,
            "영업이익억": round(op / 1e8) if op else None,
            "영업이익률%": round(op / sales * 100, 1) if (sales and op) else None,
            "PER": round(cap / net, 1) if (net and net > 0) else None,
            # 자본이 0 이하면 PBR·부채비율은 뜻이 없다(음수가 나온다)
            "PBR": round(cap / equity, 2) if (equity and equity > 0) else None,
            "부채비율%": (round(debt / equity * 100, 1)
                       if (debt and equity and equity > 0) else None),
            "적자": bool(op is not None and op < 0),
            "자본잠식": wiped,
        })

    out = config.DATA_DIR / f"market_scan_{year}.csv"
    config.write_csv(out, rows)

    print(f"{'='*58}")
    print(f"  전 종목 {len(px):,}  →  1차 통과 {len(rows):,}")
    for k, v in sorted(dropped.items(), key=lambda x: -x[1]):
        print(f"    제외 · {k:<18} {v:>5,}")
    print(f"{'='*58}")
    print(f"\n저장 → {out}")
    print("\n2차 정밀 분석은 여기서 좁힌 뒤에 돌린다:")
    print("  python deepdive.py <종목명>     공시 전수")
    print("  survival / dilution 은 universe.txt 에 넣은 뒤 실행")


if __name__ == "__main__":
    main()
