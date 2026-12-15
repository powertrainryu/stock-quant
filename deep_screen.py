"""발굴 후보 심층 검증 — 나열이 아니라 선별한다.

shortlist 는 재무 숫자만으로 197종목을 뽑는다. 그대로 늘어놓으면
'싼 종목 목록'일 뿐이고, 그중 상당수는 이유가 있어서 싸다.
여기서 후보마다 실제로 확인해 점수를 매기고 순위를 만든다.

확인하는 것 — 앞서 검증에서 여러 축을 합칠 때 민감도가 52.5%→80% 로
올라갔다. 같은 원리로 한 축만 보지 않는다.

  감점 (피해야 할 이유)
    공시 위험 신호        risk_scan 등급
    자금조달 희석·용도    유상증자·CB·EB 의 희석률과 연명성 자금 비중
    부채·적자
    유동성 부족          거래대금이 적으면 좋아도 못 산다
  가점 (볼 만한 이유)
    최근 실적 개선
    뉴스에 사업 실체      계약·수주·승인 같은 단어가 실제로 나오는가
    배당

한 종목당 API 를 여러 번 부르므로 프로파일별 상위 N 개만 본다.

실행:  python deep_screen.py [프로파일] [--top 15]
       python deep_screen.py            # 전 프로파일
"""

import csv
import sys
import time
from collections import defaultdict

import requests

import config
import news

BASE = "https://opendart.fss.or.kr/api"
TOP_DEFAULT = 15

# 조달 목적. 시설·타법인은 확장, 운영·채무상환은 연명.
SURVIVAL_FIELDS = ("fdpp_op", "fdpp_dtrp")
GROWTH_FIELDS = ("fdpp_fclt", "fdpp_ocsa", "fdpp_bsninh")

# 뉴스 가산을 한 덩어리로 주고 있었다. 그런데 '최대'·'돌파' 는 주가 기사에
# 흔한 말이고 '출시'·'선정' 은 홍보 기사에도 붙는다. NAVER 가 '학교 찾아가는
# 독서체험' 같은 기사로 +10 을 받았는데, 39점 중 10점이면 4분의 1이다.
# 회사가 공시로도 낼 만한 사건과, 기사에만 나오는 말을 갈라 무게를 다르게 준다.
HARD = ["계약", "수주", "공급", "승인", "허가", "특허", "기술이전",
        "증설", "공장", "인수"]          # 공시로도 나올 사건
SOFT = ["출시", "선정", "최대", "돌파", "흑자"]   # 기사에만 있는 말도 많다
SUBSTANCE = HARD + SOFT


def num(v, d=0.0):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else d
    except (TypeError, ValueError):
        return d


def corp_map() -> dict[str, tuple[str, str]]:
    path = config.DATA_DIR / "corp_codes.csv"
    with path.open(encoding="utf-8-sig") as f:
        return {r["stock_code"]: (r["corp_code"], r["corp_name"])
                for r in csv.DictReader(f)}


def dart(endpoint: str, corp_code: str, bgn: str, end: str) -> list[dict]:
    try:
        body = config.session().get(f"{BASE}/{endpoint}.json", timeout=20, params={
            "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
            "bgn_de": bgn, "end_de": end}).json()
    except Exception:
        return []
    return body.get("list", []) if body.get("status") == "000" else []


def funding(corp_code: str) -> dict:
    """최근 2년 유상증자·CB·EB·BW. 희석률과 자금 성격을 본다."""
    from datetime import date, timedelta
    end = date.today()
    bgn = end - timedelta(days=730)
    b, e = bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    dilution, raised, surv, growth, events, refix = 0.0, 0.0, 0.0, 0.0, 0, 0
    for it in dart("piicDecsn", corp_code, b, e):
        before = num(it.get("bfic_tisstk_ostk"))
        if before:
            dilution += (num(it.get("nstk_ostk_cnt")) + num(it.get("nstk_estk_cnt"))) / before * 100
        for f in SURVIVAL_FIELDS:
            surv += num(it.get(f))
        for f in GROWTH_FIELDS:
            growth += num(it.get(f))
        events += 1
    for ep, field in (("cvbdIsDecsn", "cvisstk_tisstk_vs"),
                      ("exbdIsDecsn", "extg_tisstk_vs"),
                      ("bdwtIsDecsn", "expc_tisstk_vs")):
        for it in dart(ep, corp_code, b, e):
            dilution += num(it.get(field))
            raised += num(it.get("bd_fta"))
            for f in SURVIVAL_FIELDS:
                surv += num(it.get(f))
            for f in GROWTH_FIELDS:
                growth += num(it.get(f))
            events += 1
            if num(it.get("act_mktprcfl_cvprc_lwtrsprc")):
                refix += 1

    total = surv + growth
    return {"희석%": round(dilution, 1), "조달건수": events,
            "연명성%": round(surv / total * 100) if total else 0,
            "리픽싱": refix, "조달액억": round((raised + total) / 1e8)}


def score(row: dict, fund: dict, risk: dict, arts: list[dict]) -> tuple[int, list[str], list[str]]:
    """양수면 볼 만하고 음수면 피할 이유가 있다."""
    plus, minus, s = [], [], 0

    tier = risk.get("등급", "")
    if tier == "CRITICAL":
        s -= 50; minus.append("공시 CRITICAL")
    elif tier == "WARNING":
        s -= 25; minus.append("공시 WARNING")
    elif tier == "EARLY":
        s -= 8; minus.append("공시 EARLY")

    dil = fund["희석%"]
    if dil >= 30:
        s -= 25; minus.append(f"희석 {dil:.0f}%")
    elif dil >= 15:
        s -= 12; minus.append(f"희석 {dil:.0f}%")
    if fund["연명성%"] >= 70 and fund["조달건수"]:
        s -= 20; minus.append(f'연명성자금 {fund["연명성%"]}%')
    elif fund["조달건수"] and fund["연명성%"] <= 30:
        s += 8; plus.append("조달금이 설비·투자용")
    if fund["리픽싱"] >= 2:
        s -= 10; minus.append(f'리픽싱 x{fund["리픽싱"]}')

    debt = num(row.get("부채비율"), 0)
    if debt > 200:
        s -= 15; minus.append(f"부채 {debt:.0f}%")
    elif 0 < debt < 80:
        s += 6; plus.append("부채 낮음")

    turn = num(row.get("거래대금"), 0)
    if turn < 10:
        s -= 12; minus.append(f"거래대금 {turn:.0f}억")
    elif turn >= 50:
        s += 5; plus.append("유동성 충분")

    margin = num(row.get("이익률"), 0)
    if margin >= 15:
        s += 10; plus.append(f"이익률 {margin:.0f}%")

    hard = [a for a in arts if any(w in a["제목"] for w in HARD)]
    soft = [a for a in arts if any(w in a["제목"] for w in SOFT)
            and a not in hard]
    neg = [a for a in arts if a.get("톤") == "부정"]
    if hard:
        s += 10; plus.append(f'계약·승인 뉴스 {len(hard)}건')
    elif soft:
        s += 3; plus.append(f'홍보성 뉴스 {len(soft)}건')
    if len(neg) >= 3:
        s -= 10; minus.append(f"부정 기사 {len(neg)}건")

    return s, plus, minus


def run(profile: str | None, top: int) -> list[dict]:
    # 연도는 이름에 박지 않는다 — 해가 바뀌면 옛 자료만 보게 된다.
    # 연도는 이름에 박지 않는다 — 해가 바뀌면 옛 자료만 보게 된다.
    path = config.latest_yearly("shortlist")
    if not path or not path.exists():
        raise SystemExit("먼저 shortlist.py 를 실행하세요.")
    with path.open(encoding="utf-8-sig") as f:
        cands = list(csv.DictReader(f))

    risk = {}
    rp = config.DATA_DIR / "risk_scan.csv"
    if rp.exists():
        with rp.open(encoding="utf-8-sig") as f:
            risk = {r["종목명"]: r for r in csv.DictReader(f)}

    cmap = corp_map()
    by_prof = defaultdict(list)
    for r in cands:
        by_prof[r.get("프로파일", "")].append(r)

    out = []
    for prof, rows in by_prof.items():
        if profile and prof != profile:
            continue
        rows.sort(key=lambda r: -num(r.get("시총")))
        print(f"\n[{prof}] 상위 {min(top, len(rows))}종목 검증")
        for i, r in enumerate(rows[:top], 1):
            code = r["종목코드"]
            cc = cmap.get(code, ("", r["종목명"]))[0]
            fund = funding(cc) if cc else {"희석%": 0, "조달건수": 0, "연명성%": 0,
                                           "리픽싱": 0, "조달액억": 0}
            try:
                arts = news.search(r["종목명"], days=60)[:8]
            except Exception:
                arts = []
            sc, plus, minus = score(r, fund, risk.get(r["종목명"], {}), arts)
            out.append({
                "프로파일": prof, "종목명": r["종목명"], "종목코드": code,
                "시장": r.get("시장", ""), "점수": sc,
                "시총억": round(num(r.get("시총"))), "PBR": r.get("PBR", ""),
                "PER": r.get("PER", ""), "이익률": r.get("이익률", ""),
                "희석%": fund["희석%"], "연명성%": fund["연명성%"],
                "거래대금억": round(num(r.get("거래대금"))),
                "장점": " · ".join(plus), "단점": " · ".join(minus),
                "뉴스": " | ".join(a["제목"][:44] for a in arts[:2]),
            })
            print(f'  [{i:2}/{min(top,len(rows))}] {r["종목명"]:<14} {sc:>+4}점  '
                  f'{(" · ".join(minus) or "감점 없음")[:44]}')
            time.sleep(0.3)
    return out


def main() -> None:
    argv = sys.argv[1:]
    top = TOP_DEFAULT
    if "--top" in argv:                       # 값까지 같이 걷어낸다.
        i = argv.index("--top")               # 안 그러면 '12'가 프로파일 이름이 된다
        top = int(argv[i + 1])
        del argv[i:i + 2]
    args = [a for a in argv if not a.startswith("--")]
    profile = args[0] if args else None

    rows = run(profile, top)
    if not rows:
        print("검증할 후보가 없습니다.")
        return

    out = config.DATA_DIR / "deep_screen.csv"
    config.write_csv(out, rows)

    rows.sort(key=lambda r: -r["점수"])
    print(f"\n{'='*92}\n  종합 순위 (양수면 볼 만하고, 음수면 피할 이유가 있다)\n{'='*92}")
    print(f'{"종목명":<15}{"프로파일":<12}{"점수":>6}{"시총억":>9}{"희석%":>7}{"거래대금":>8}  판단 근거')
    print("─" * 92)
    for r in rows[:25]:
        why = r["장점"] or r["단점"] or "-"
        print(f'{r["종목명"][:13]:<15}{r["프로파일"]:<12}{r["점수"]:>+6}{r["시총억"]:>9,}'
              f'{r["희석%"]:>7}{r["거래대금억"]:>7}억  {why[:40]}')

    good = [r for r in rows if r["점수"] > 0]
    print(f"\n{len(rows)}종목 중 양수 {len(good)}건 · 저장 → {out}")
    print("\n점수는 '피할 이유가 있는가'를 재는 것이지 수익률 예측이 아니다.")
    print("양수라도 매수 근거는 아니며, 음수는 대체로 이유가 있어 싼 종목이다.")


if __name__ == "__main__":
    main()
