"""물량 달력(오버행) — 보유·관심 종목에 '주식으로 바뀔 수 있는 사채' 가 언제 얼마나 풀리나.

왜 필요한가
  전환사채(CB)·신주인수권부사채(BW)·교환사채(EB)는 정해진 날부터 주식으로 바꿀 수 있다.
  바꾼 사람은 대개 바로 판다. 검증(research/warn_oos.py, 2022~2026 수정주가)에서
  전환청구 공시 뒤 63거래일 시장 대비 -6.5%p, 5년 모두 마이너스였다 — 이 도구에서 가장 확실한 경고다.
  그런데 '전환청구' 공시는 이미 물량이 나온 뒤다. 그 전에 볼 수 있는 건
    · 언제부터 바꿀 수 있나(청구 시작일)
    · 지금 주가가 전환가보다 높은가(높으면 바꿔서 팔면 이익 → 물량이 나올 가능성이 크다)
    · 전체 주식의 몇 %인가
  이 세 가지다. 이걸 한 줄로 모은다.

검증(research/overhang_test.py, 2026-10-31 · CB/BW 1,278건 2020~2026, 청구 시작 전날 종가 기준 63거래일 시장 대비)
  주가 ≥ 전환가로 열림   -8.2%p (중앙 -11.6) · 7년 모두 마이너스 · 같은 종목 무작위 날짜보다 나쁨 10/10   ← 경보
  주가 < 전환가로 열림   -2.6%p · 위약보다 나쁨 0/10                                              ← 특별하지 않음
  주식수 5% 이상이어도 -7.6%p 로 크기는 별 차이 없다 — '돈이 되는 전환인가' 가 갈랐다.
  언제부터: 열리기 63일 전에 이미 주가 ≥ 전환가인 사채(655건) — 열리기 전 -63~-21일 -3.4 · -21~0일 -1.6 ·
  연 뒤 0~21일 -3.5(7/7년) · 21~63일 -4.5(7/7) · 63~126일 -4.6%p(6/7). 미리 보이고, 반년 간다.
  주가 < 전환가(581건)는 같은 구간이 +0.5~-1.5%p 로 특별하지 않다.

한계(화면에도 적는다)
  이미 전환·상환된 몫은 DART 정형 자료에 없다. '전환청구권행사' 공시 건수를 같이 보여 줄 뿐
  남은 잔량은 모른다 — 모르는 것을 '남아 있음' 으로도 '없음' 으로도 적지 않는다.

실행:  python overhang.py            → data/overhang.csv
       python overhang.py 펩트론     → 한 종목만 출력(파일은 안 씀)
"""
import re
import sys
import time
from datetime import date, datetime, timedelta

import config
import dilution
import universe

YEARS = 3          # 이 기간에 결정된 사채만 본다(만기가 보통 3~5년)
SOON = 90          # 청구 시작이 이 안이면 '곧 열림'
KINDS = (("cvbdIsDecsn", "CB"), ("bdwtIsDecsn", "BW"), ("exbdIsDecsn", "EB"))
OUT = config.DATA_DIR / "overhang.csv"


def pick(it: dict, *pats: str) -> str:
    for p in pats:
        for k, v in it.items():
            if re.search(p, k) and str(v or "").strip() not in ("", "-"):
                return str(v).strip()
    return ""


def ymd(s: str) -> str:
    d = re.findall(r"\d+", s or "")
    if len(d) >= 3 and len(d[0]) == 4:
        return f"{d[0]}{int(d[1]):02d}{int(d[2]):02d}"
    return ""


def prices() -> dict:
    return {r["종목코드"]: dilution.num(r.get("현재가")) for r in config.read_csv(config.DATA_DIR / "quotes.csv")}


def exercised(cc: str, bgn: str) -> int:
    """청구 시작 뒤 나온 전환·행사·교환 청구 공시 수(정정본 제외). 잔량은 모르니 '이미 나오고 있다' 는 표시로만 쓴다."""
    n, page = 0, 1
    while True:
        b = config.fetch_json("https://opendart.fss.or.kr/api/list.json", {
            "crtfc_key": config.get("DART_API_KEY"), "corp_code": cc, "bgn_de": bgn,
            "end_de": date.today().strftime("%Y%m%d"), "page_no": page, "page_count": 100}, timeout=20)
        if b.get("status") != "000":
            return n
        n += sum(1 for x in b.get("list", []) if re.search(r"(전환|교환)청구권\s*행사|신주인수권\s*행사", x.get("report_nm", ""))
                 and "정정" not in x.get("report_nm", ""))
        if page >= b.get("total_page", 1):
            return n
        page += 1
        time.sleep(0.05)


def scan(corp: dict, px: dict) -> list[dict]:
    cc, name = corp["corp_code"], corp["corp_name"]
    today = date.today().strftime("%Y%m%d")
    bgn = (date.today() - timedelta(days=365 * YEARS)).strftime("%Y%m%d")
    now = px.get(corp.get("stock_code", ""), 0)
    rows = []
    for ep, kind in KINDS:
        for it in dilution.call(ep, cc, bgn, today):
            start = ymd(pick(it, r"(rqpd|expd)_bgd$"))
            end = ymd(pick(it, r"(rqpd|expd)_edd$"))
            prc = dilution.num(pick(it, r"^cv_prc$", r"^ex_prc$"))
            vs = dilution.num(pick(it, r"tisstk_vs$"))
            floor = dilution.num(it.get("act_mktprcfl_cvprc_lwtrsprc"))
            amt = dilution.num(it.get("bd_fta"))
            if end and end < today:
                state = "끝남"
            elif start and start <= today:
                state = "청구 가능"
            elif start:
                state = f"D-{(datetime.strptime(start, '%Y%m%d').date() - date.today()).days}"
            else:
                state = "기간 모름"
            gap = round((now / prc - 1) * 100, 1) if now and prc else ""
            flag = ""
            if state == "청구 가능" and gap != "" and gap >= 0:
                flag = "물량 나올 수 있음(주가 ≥ 전환가)"   # 14차 검증: 이 경우 3개월 시장 대비 평균 -8.2%p·7년 모두·위약보다 나쁨 10/10
            elif state.startswith("D-") and int(state[2:]) <= SOON and gap != "" and gap >= 0:
                # 14차 보충(10-31): 열리기 63일 전에 이미 주가≥전환가면 열리기 전 63일 -5.0%p, 연 뒤 6개월 -12.6%p
                flag = f"물량 예고 — {state}에 열림, 주가 ≥ 전환가"
            elif state.startswith("D-") and int(state[2:]) <= SOON:
                flag = f"곧 열림({state}) — 주가 < 전환가라 아직 약함"
            elif state == "청구 가능" and floor and gap != "" and gap < 0:
                flag = "주가 아래 — 리픽싱이면 전환가가 내려갈 수 있음"
            rows.append({"종목명": name, "그룹": corp.get("group", ""), "종류": kind,
                         "결정일": it.get("rcept_no", "")[:8], "금액억": round(amt / 1e8) if amt else "",
                         "전환가": int(prc) if prc else "", "현재가": int(now) if now else "",
                         "주가대비%": gap, "주식수비율%": vs or "", "리픽싱하한": int(floor) if floor else "",
                         "청구시작": start, "청구끝": end, "상태": state, "경보": flag})
            time.sleep(0.05)
    open_from = min((r["청구시작"] for r in rows if r["상태"] == "청구 가능" and r["청구시작"]), default="")
    if open_from:
        n = exercised(cc, open_from)
        for r in rows:
            r["행사공시"] = n
    return rows


def main() -> None:
    matched, _, _ = universe.resolve()
    only = sys.argv[1] if len(sys.argv) > 1 else ""
    if only:
        matched = [c for c in matched if c["corp_name"] == only]
    px = prices()
    rows, failed = [], []
    for c in matched:
        try:
            rows += scan(c, px)
        except config.FetchFailed as e:
            print(f"  {c['corp_name']} 조회 실패 — 지난 자료 유지 ({e})")
            failed.append(c["corp_name"])
    live = [r for r in rows if r["상태"] != "끝남"]
    for r in sorted(live, key=lambda r: (r["경보"] == "", r["종목명"])):
        print(f"  {r['종목명']:<10} {r['종류']} {r['결정일']} {r['금액억']}억 전환가 {r['전환가']} "
              f"현재 {r['현재가']} ({r['주가대비%']}%) 주식 {r['주식수비율%']}% · {r['상태']} {r['경보']}")
    if not only:
        for r in rows:
            r.setdefault("행사공시", "")
        config.write_csv_keeping(OUT, rows, "종목명", failed)
        print(f"\n{len(rows)}건(살아 있는 것 {len(live)}) 저장 → {OUT}")


if __name__ == "__main__":
    main()
