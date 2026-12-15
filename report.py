"""종목별 통합 리포트 — 흩어진 지표를 한 줄로 모은다.

지금까지 만든 것들이 CSV 로 흩어져 있어 종목 하나 판단하려면 파일을
전부 열어야 했다. 여기서 합친다.

두 단계로 나눠서 본다 (선정과 타이밍은 다른 질문이다)
  1단계 선정   생존 · 밸류 · 실적 · 공시위험     "살 만한 종목인가"
  2단계 타이밍  수급 · 시장국면                 "지금 들어갈 때인가"

위험 점수 — 여러 축을 합산한다. verify_detector.py 로 검증한 결과
(상폐 사유 발생 6개월 전 시점, 위험군 40/대조군 39):

    공시 단독      민감도 52.5%  오탐 20.5%  변별력 32.0%p
    공시 + 재무    민감도 80.0%  오탐 30.8%  변별력 49.2%p

합산이 실제로 효과가 있다. 넥스트칩이 그 예로, 공시 신호만 보면 약했지만
희석·버틸기간·적자·감사의견을 합치면 명확해진다.
다만 20%는 여전히 놓친다 — 단독 판단 근거로 쓰지 말 것.

실행:  python report.py [종목명]      # 인자 없으면 전체 요약
"""

import csv
import sys
from collections import defaultdict

import config
import universe

# 매출이 미미한 회사는 영업이익률이 -2,884% 같은 값이 나와 의미가 없다.
# 그룹이 아니라 실제 숫자로 판정한다 — 같은 바이오라도 알테오젠처럼
# 매출과 이익이 나오는 회사는 일반 지표가 그대로 유효하기 때문이다.
MARGIN_FLOOR = -100.0   # 영업이익률이 이보다 낮으면 비율이 의미를 잃는다

# 유동성 하한. 하루 거래대금이 이보다 적으면 사고팔 때 슬리피지가 크고
# 급할 때 못 판다. 좋은 종목을 찾아도 실제로 거래가 안 되면 소용이 없다.
# 프로티나가 시총 2,044억인데 하루 거래대금 9억이었다.
LIQUIDITY_FLOOR = 10e8   # 10억원/일


def is_cashburn(margin_pct: float | None, sales_won: float | None) -> bool:
    if not sales_won:
        return True                       # 매출 자체가 없음
    if margin_pct is None:
        return False
    return margin_pct < MARGIN_FLOOR


FILES = {
    "survival": "survival.csv",
    "dilution": "dilution.csv",
    "valuation": "valuation.csv",
    "risk": "risk_scan.csv",
    "flows": "flows.csv",
    "fin": "financials_2025.csv",
    "trials": "trials.csv",
    "audit": "audit.csv",
    "turnaround": "turnaround.csv",
    "trend": "trend.csv",
    "insider": "insider_score.csv",
}

_SNAP = None


def snapshot():
    """거래대금·시장구분은 시세 API 에서만 나온다. 한 번만 받아 재사용."""
    global _SNAP
    if _SNAP is None:
        import prices
        matched, _, _ = universe.resolve()
        try:
            _SNAP = prices.snapshot([c["stock_code"] for c in matched])
        except Exception:
            _SNAP = {}
    return _SNAP


def load(name: str) -> dict[str, dict]:
    path = config.DATA_DIR / FILES[name]
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig") as f:
        return {r["종목명"]: r for r in csv.DictReader(f)}


SHORTS_MAX_AGE = 14       # 일. 이보다 묵은 공매도는 '지금 값' 처럼 보이지 않게 비운다
SHORTS_STALE = ""         # 비웠을 때 마지막 기준일 — 상세 화면에 '멈춤' 으로 알린다


def load_shorts() -> dict[str, dict]:
    """공매도는 종목코드 기준이다 — 이름으로 맞추면 상당수가 빠진다.

    공매도는 KRX 에서만 받는데, 10-31 KRX 가 자동 접속으로 계정을 제한해 ~/.side/KRX_OFF 로
    꺼 두었다. 그 뒤로 shorts.csv 가 10-28 값에 멈춰 있었는데 화면엔 기준일만 작게 붙어
    한 달 묵은 잔고가 지금 값처럼 읽혔다(11-26). 묵은 값은 비우고 멈춘 날짜만 남긴다."""
    global SHORTS_STALE
    from datetime import date, datetime
    path = config.DATA_DIR / "shorts.csv"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig") as f:
        rows = {r["종목코드"]: r for r in csv.DictReader(f)}
    days = [r.get("잔고기준일") or r.get("기준일") or "" for r in rows.values()]
    last = max((d for d in days if len(d) == 8 and d.isdigit()), default="")
    if not last:
        return rows
    age = (date.today() - datetime.strptime(last, "%Y%m%d").date()).days
    if age > SHORTS_MAX_AGE:
        SHORTS_STALE = last
        return {}
    return rows


def load_trials() -> dict[str, list[dict]]:
    """임상은 종목당 여러 건이므로 목록으로 모은다."""
    path = config.DATA_DIR / FILES["trials"]
    if not path.exists():
        return {}
    out = defaultdict(list)
    with path.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            out[r["종목명"]].append(r)
    return out


def trial_summary(rows: list[dict]) -> tuple[str, str]:
    """(요약, 경보). 파이프라인이 실제로 돌고 있는지를 본다."""
    if not rows:
        return "-", ""
    import trials as tr
    active = [r for r in rows if r["상태"] in tr.ACTIVE]
    stopped = [r for r in rows if r["상태"] in tr.STOPPED]
    unknown = [r for r in rows if r["상태"] == "UNKNOWN"]
    summary = f"진행{len(active)}/완료{sum(1 for r in rows if r['상태'] == 'COMPLETED')}"
    flags = []
    if stopped:
        flags.append(f"중단{len(stopped)}")
    if unknown:
        flags.append(f"미갱신{len(unknown)}")
    late = [r for r in rows if r.get("지연")]   # trials.py 의 지연 점검(예정일 지남·밀림·결과 미등록·상태 악화)
    if late:
        flags.append(f"지연{len(late)}")
    return summary, " · ".join(flags)


def num(v, default=None):
    try:
        return float(str(v).replace(",", "")) if v not in (None, "", "-") else default
    except (TypeError, ValueError):
        return default


def risk_score(name: str, data: dict) -> tuple[int, list[str]]:
    """여러 축을 합친 위험 점수. 높을수록 위험."""
    score, reasons = 0, []

    sv = data["survival"].get(name, {})
    streak = num(sv.get("적자연속"), 0) or 0
    runway = num(sv.get("런웨이개월"))
    if streak >= 4:
        score += 30; reasons.append(f"적자{streak:.0f}년(관리종목 요건)")
    elif streak >= 3:
        score += 15; reasons.append(f"적자{streak:.0f}년")
    if runway is not None:
        if runway < 12:
            score += 30; reasons.append(f"{runway:.0f}개월치 현금")
        elif runway < 24:
            score += 15; reasons.append(f"{runway:.0f}개월치 현금")

    dl = data["dilution"].get(name, {})
    dil = num(dl.get("누적희석%"), 0) or 0
    surv_ratio = num(dl.get("연명성비중%"), 0) or 0
    if dil >= 30:
        score += 25; reasons.append(f"희석{dil:.0f}%")
    elif dil >= 15:
        score += 12; reasons.append(f"희석{dil:.0f}%")
    # 운영자금 조달을 '연명' 으로 읽는 건 돈을 못 버는 회사일 때만 맞다.
    # 11-26 알테오젠: 영업CF +1,241억·흑자인데 운영자금 유증으로 +20점(위험점수 28 중 20)이 붙었다.
    ocf = num(sv.get("영업CF억"))
    earning = streak == 0 and ocf is not None and ocf > 0
    if surv_ratio >= 70 and dil > 0 and not earning:
        score += 20; reasons.append(f"연명성자금{surv_ratio:.0f}%")

    # 감사보고서 — 셀리버리는 감사의견 비적정이 자본잠식보다 5개월 앞섰다.
    # 다른 축이 재무제표 '숫자'를 보는 데 비해 이건 회계법인의 '판단'이라
    # 숫자가 무너지기 전에 뜬다. 그래서 가중치가 가장 크다.
    au = data["audit"].get(name, {})
    asc = num(au.get("감사위험점수"), 0) or 0
    if asc:
        score += int(asc)
        reasons.append(au.get("근거", "감사 이상"))

    rk = data["risk"].get(name, {})
    if rk:
        tier = rk.get("등급", "")
        if tier == "CRITICAL":
            score += 40; reasons.append("공시:" + rk.get("근거", "")[:24])
        elif tier == "WARNING":
            score += 20; reasons.append("공시:" + rk.get("근거", "")[:24])
        else:
            score += 8

    return score, reasons


def signal_kinds(name: str, data: dict, reasons: list[str]) -> tuple[list[str], bool]:
    """겹친 신호의 '종류' 와 상폐 사유 공시 여부.

    10-29 확대 검증(research/verify_wide.py, 부실폐지 90쌍 vs 같은 크기 생존사):
      신호 하나라도   민감도 92~97% · 오탐 30~40%  ← 작은 회사는 CB·유증·불성실공시가 흔하다
      종류 2개 이상   민감도 87.8%  · 오탐 17.8%   ← 가르는 힘이 가장 크다
      종류 3개 이상   민감도 72.2%  · 오탐 7.8%
    그래서 등급은 점수 합이 아니라 '몇 가지가 겹쳤나' 로 정한다(11-11부터 신호별 무게를 단다 — alarm_points). 공시 축은 키워드마다 한 종류로 센다.
    """
    # 희석·연명성자금은 유상증자·CB 공시에서 나온 같은 사건이다. 따로 세면 증자 한 번이 두세 종류가 된다
    # (10-29 알테오젠: 유상증자 1건이 '유상증자결정'+'연명성자금' 2종류로 잡혀 주의로 올라갔다).
    # → 자금조달 공시 키워드가 있으면 그걸로 세고, 없을 때만 '자금조달' 한 종류로 센다.
    fund_kw = ("유상증자", "전환사채권발행", "신주인수권부사채", "교환사채권발행")
    rk = data["risk"].get(name, {})
    disc = []
    for part in (rk.get("근거") or "").split("·"):
        kw = part.strip().split("x")[0].split("(")[0].strip()
        if kw and kw not in disc:
            disc.append(kw)
    kinds = [r for r in reasons if not r.startswith("공시:") and not r.startswith(("희석", "연명성자금"))]
    if any(r.startswith(("희석", "연명성자금")) for r in reasons) and not any(k.startswith(fund_kw) for k in disc):
        kinds.append("자금조달")
    kinds += [k for k in disc if k not in kinds]
    return kinds, rk.get("등급") == "CRITICAL"


# ⚠️ 11-11 밤부터 경보는 distress.py(확정 탐지기, 시험 AUC 0.887)가 정한다. 아래 점수는 distress.csv 가 없을 때만 쓴다.
# 11-11 확대 검증(research/verify_deep.py, 2015~ 부실폐지 174쌍, 사유일 180일 전, 폐지%/생존%):
#   강한 신호(4배+)  전환사채 38/7 · 유상증자 33/7 · 만기전사채취득 27/5 · 적자3년+ 25/5 · 자본잠식50%+ 5/1
#   약한 신호(2배-)  거래정지 26/16 · 적자2년 14/8 · 경영권분쟁 12/6 · 관리종목 2/2 · 횡령 2/6
# 약한 신호는 살아남는 작은 회사에도 비슷하게 떠서 '몇 종류 겹쳤나' 에 섞으면 헛경보만 늘린다.
# → 강한 신호 2점 · 그 밖 1점 · 약한 신호 0점(근거엔 남기고 점수에서만 뺀다). 3점=주의, 4점=위험.
#   같은 174쌍 180일 전 (폐지 잡은 % / 생존사 헛경보 %):
#     종류수 방식(2종류 주의·3종류 위험)  주의+ 61/20  위험 41/7
#     점수 3/4                           주의+ 54/9   위험 42/7   ← 채택: 헛경보 절반, 위험은 그대로
#     점수 2/4                           주의+ 67/15  위험 42/7   ← 강한 신호 하나만으로 주의. 버림:
#       관심종목 17개 중 8개(알테오젠·에이비엘 등 증자 한 번 한 큰 바이오)가 정상→주의로 뛰었다.
#       검증 표본은 폐지사와 시총을 맞춘 작은 회사라 큰 회사의 평범한 자금조달을 못 거른다.
#   앞뒤 반으로 나눠도(2015~19 / 2020~) 약한 신호 목록은 같았다(횡령은 두 시기 모두 생존사에 더 많다).
STRONG_KINDS = ("전환사채", "유상증자", "자금조달", "만기전사채취득", "신주인수권부사채", "교환사채",
                "자본잠식", "배임")
WEAK_KINDS = ("거래정지", "경영권분쟁", "관리종목", "횡령", "주식수+")


def listing_reasons(r: dict | None, reasons: list[str], bonus: bool = False) -> list[str]:
    """listing_rules.py(거래소 일별 시세) — 상장유지 요건 연속 미달·상장주식수로 본 희석.
    bonus — distress.py 가 6개월 안 무상증자를 찾았다(그 근거 문구로 넘어온다)."""
    if not r:
        return []
    out = [f for f in (r.get("경보") or "").split(" · ") if f.startswith(("시총미달", "동전주"))]
    g = num(r.get("주식수1년%"))
    if g is not None and g >= 30:
        # 무상증자·CB 전환·유증을 가리지 못한다(무상증자는 희석이 아니다) → 아직 0점, 근거로만 보인다.
        # 2015~ 장부(krx_backfill)가 차면 174쌍으로 검증해서 점수를 정한다.
        out.append(f"주식수+{g:.0f}%(1년{', 무상증자' if bonus else ''})")
    return out


def kind_point(k: str) -> int:
    if k.startswith(WEAK_KINDS):
        return 0
    if k.startswith(("시총미달", "동전주")):       # 상장유지 요건 그 자체. 30거래일 연속이면 관리종목 요건 → 2점
        return 2 if "관리 요건" in k else 1
    if k.startswith(STRONG_KINDS) or (k.startswith("적자") and "년" in k):   # report 의 적자는 3년 이상만 뜬다
        return 2
    return 1


def alarm_points(kinds: list[str]) -> int:
    return sum(kind_point(k) for k in kinds)


def distress_alarm(dsr: dict, critical: bool, reasons: list[str]) -> str:
    """11-11 확정 탐지기(distress.py) 등급. 상폐 사유 공시(CRITICAL)는 그대로 위험,
    상장유지 요건 30거래일 연속 미달(관리종목 요건)은 최소 주의."""
    import re
    g = dsr.get("부실등급", "정상")
    if critical:
        return "위험"
    if g == "정상" and any("관리 요건" in r for r in reasons):
        return "주의"
    # 현금이 1년치도 안 남은 회사 — 탐지기 검증 자료엔 현금이 없어 점수에 못 넣었다(미검증 보완 규칙).
    # 관심종목 바이오(루닛 3개월치)가 '정상' 으로 떨어지는 걸 막는다.
    run = [int(m.group(1)) for r in reasons for m in [re.match(r"(\d+)개월치 현금", r)] if m]
    if g == "정상" and run and min(run) < 12:
        return "주의"
    return g


def alarm_of(points: int, critical: bool) -> str:
    return "위험" if critical or points >= 4 else ("주의" if points >= 3 else "정상")


def collect() -> tuple[list[dict], dict]:
    data = {k: load(k) for k in FILES if k != "trials"}
    data["trials"] = load_trials()
    data["shorts"] = load_shorts()
    lr = {r["종목코드"]: r for r in config.read_csv(config.DATA_DIR / "listing_rules.csv")}
    ds = {r["종목코드"]: r for r in config.read_csv(config.DATA_DIR / "distress.csv")}     # 11-11 확정 탐지기
    matched, _, _ = universe.resolve()
    rows = []

    for corp in matched:
        name = corp["corp_name"]
        sc, reasons = risk_score(name, data)
        dsr = ds.get(corp["stock_code"])
        reasons += listing_reasons(lr.get(corp["stock_code"]), reasons,
                                   bonus="무상증자" in (dsr or {}).get("근거", ""))
        kinds, crit = signal_kinds(name, data, reasons)
        va = data["valuation"].get(name, {})
        ta = data["turnaround"].get(name, {})
        fl = data["flows"].get(name, {})
        fin = data["fin"].get(name, {})

        snap = snapshot().get(corp["stock_code"], {})
        turnover = snap.get("거래대금")
        tsum, tflag = trial_summary(data["trials"].get(name, []))
        au = data["audit"].get(name, {})
        sh = data["shorts"].get(corp["stock_code"], {})
        td = data["trend"].get(name, {})
        ins = data["insider"].get(name, {})

        rows.append({
            "종목명": name, "종목코드": corp["stock_code"], "그룹": corp["group"],
            "위험점수": sc,
            "신호종류수": len(kinds),
            "경보점수": int(dsr["부실점수"]) if dsr else alarm_points(kinds),
            "경보": distress_alarm(dsr, crit, reasons) if dsr else alarm_of(alarm_points(kinds), crit),
            "부실근거": (dsr or {}).get("근거", ""),
            "거래대금억": round(turnover / 1e8) if turnover else None,
            # 금융위 시세는 T+1 이라 오늘 값이 아니다. 기준일을 같이 남기지 않으면
            # 화면에서 "하루가 지났는데 안 바뀐다"로 보인다.
            "시세기준일": snap.get("기준일", ""),
            "임상": tsum,
            "임상경보": tflag,
            "감사의견": au.get("감사의견", ""),
            "계속기업불확실성": au.get("계속기업불확실성", ""),
            "감사공시일": au.get("공시일", ""),
            # 공매도는 점수에 넣지 않는다. 상위권이 지수 편입 대형주(차익·헤지)라
            # 점수화하면 멀쩡한 종목을 위험으로 몰게 된다. 보조 지표로만 둔다.
            "공매도비중%": num(sh.get("공매도비중%")),
            # 잔고가 본체다. 거래량 비중은 하루짜리라 노이즈가 크다.
            "공매도잔고%": num(sh.get("잔고비중%")),
            # 실적 방향·내부자 매수는 아직 점수에 넣지 않는다. 먹히는지 재보지
            # 않은 축을 점수에 넣으면 검증된 축까지 같이 흐려진다(edge.py 에서 측정 중).
            "매출방향": td.get("매출방향", ""),
            "손익방향": td.get("손익방향", ""),
            "매출추이": td.get("매출추이", ""),
            "영익추이": td.get("영익추이", ""),
            "내부자매수건": num(ins.get("장내매수건"), 0) or 0,
            "내부자순매수": num(ins.get("순매수금액"), 0) or 0,
            "내부자임원매수": num(ins.get("임원매수건"), 0) or 0,
            "내부자매수인": ins.get("매수한사람", ""),
            # 얼마를 샀나보다 '언제' 샀나가 중요할 때가 있다.
            "고점권매도": ins.get("고점권매도", ""),
            "저점권매수": ins.get("저점권매수", ""),
            "유동성": "얕음" if (turnover is not None and turnover < LIQUIDITY_FLOOR) else "",
            "위험근거": " · ".join(([dsr["근거"]] if dsr and dsr.get("근거") else []) + reasons[:3]),
            "PBR": num(va.get("PBR")),
            "PBR백분위": num(va.get("PBR백분위")),
            "PBR백분위주의": va.get("희석주의", ""),
            "PER": num(va.get("PER")),
            "영업이익률%": num(fin.get("영업이익률%")),
            "매출액": num(fin.get("매출액")),
            "런웨이": num(data["survival"].get(name, {}).get("런웨이개월")),
            "유동성억": num(data["survival"].get(name, {}).get("유동성억")),
            "영업CF억": num(data["survival"].get(name, {}).get("영업CF억")),
            "턴어라운드": ta.get("턴어라운드") == "True",
            "기관20억": num(fl.get("기관20일억")),
            "외인20억": num(fl.get("외인20일억")),
            "수급방향": fl.get("방향", "-"),
        })
    return rows, data


def detail(name: str, rows: list[dict], data: dict) -> None:
    row = next((r for r in rows if r["종목명"] == name), None)
    if not row:
        print(f"{name} 을(를) universe.txt 에서 찾지 못했습니다.")
        return

    print(f'\n{"="*58}\n  {name}   [{row["그룹"]}]\n{"="*58}')

    print(f'\n■ 1단계 · 선정')
    sv = data["survival"].get(name, {})
    print(f'  위험점수    {row["위험점수"]:>6}   {row["위험근거"] or "특이사항 없음"}')
    print(f'  적자연속    {sv.get("적자연속","-"):>6}년')
    print(f'  보유 현금   {sv.get("유동성억","-"):>6}억   영업CF {sv.get("영업CF억","-")}억')
    f_ = lambda v, d=2: f"{v:,.{d}f}" if v is not None else "-"
    print(f'  PBR       {f_(row["PBR"]):>6}   자기 이력 백분위 {f_(row["PBR백분위"],0)}%')
    if row.get("PBR백분위주의"):
        print(f'            ※ {row["PBR백분위주의"]}')
    if is_cashburn(row["영업이익률%"], row["매출액"]):
        if row["런웨이"] is not None:
            rw = f'{row["런웨이"]:,.0f}개월'
        elif row["영업CF억"] is not None and row["영업CF억"] > 0:
            rw = f'해당 없음 (영업CF +{row["영업CF억"]:,.0f}억)'
        else:
            rw = "산출 불가 (영업활동현금흐름 미공시)"
        print(f'  PER       {f_(row["PER"],1):>6}   버틸 기간 {rw}')
        print(f'            (매출 대비 손실이 커 영업이익률은 의미가 없어 생략)')
    else:
        print(f'  PER       {f_(row["PER"],1):>6}   영업이익률 {f_(row["영업이익률%"],1)}%')
    print(f'  턴어라운드  {"예" if row["턴어라운드"] else "아니오":>6}')

    dl = data["dilution"].get(name)
    if dl:
        print(f'\n  자금조달   {dl["건수"]}건 · {dl["조달액억"]}억 · 희석 {dl["누적희석%"]}% · 주용도 {dl["주용도"]}')

    print(f'\n■ 2단계 · 타이밍')
    print(f'  기관 20일   {f_(row["기관20억"],0):>6}억')
    print(f'  외인 20일   {f_(row["외인20억"],0):>6}억   {row["수급방향"]}')

    tr_rows = data["trials"].get(name, [])
    if tr_rows:
        print(f'\n■ 임상 파이프라인 ({len(tr_rows)}건)')
        import trials as tr
        for r in tr_rows[:6]:
            mark = "■" if r["상태"] in tr.STOPPED else (
                   "▶" if r["상태"] in tr.ACTIVE else (
                   "?" if r["상태"] == "UNKNOWN" else " "))
            print(f'  {mark} {r["단계"]:>4}상  {r["상태"]:<22} {r["적응증"][:28]}')
        if row["임상경보"]:
            print(f'  ⚠ {row["임상경보"]} — 조용히 멈춘 임상일 수 있다. 공시·뉴스로 확인할 것')

    rk = data["risk"].get(name)
    if rk:
        print(f'\n■ 공시 위험 신호\n  [{rk["등급"]}] {rk["근거"]}')

    td = data["trend"].get(name)
    if td and td.get("매출추이"):
        print(f'\n■ 분기 실적 (억원 · {td.get("분기","")})')
        print(f'  매출  {td["매출추이"]}   → {td.get("매출방향","")}')
        print(f'  영익  {td.get("영익추이","")}   → {td.get("손익방향","")}')
        if td.get("전환"):
            print(f'  ⚑ {td["전환"]}')
        if td.get("매출미미"):
            print(f'  ※ 매출이 작아 매출 방향은 의미가 적다. 손실 추이로 볼 것')

    ins = data["insider"].get(name)
    if ins:
        net = num(ins.get("순매수금액"), 0) or 0
        print(f'\n■ 내부자 (최근 1년, 장내·장외만)')
        print(f'  매수 {ins.get("장내매수건","0")}건 {num(ins.get("매수금액"),0)/1e8:,.1f}억 · '
              f'매도 {ins.get("장내매도건","0")}건 {num(ins.get("매도금액"),0)/1e8:,.1f}억 · '
              f'순 {net/1e8:+,.1f}억')
        if ins.get("매수한사람"):
            print(f'  매수: {ins["매수한사람"]}')
        if ins.get("저점권매수"):
            print(f'  ↗ 저점권 매수 — {ins["저점권매수"]}')
        if ins.get("고점권매도"):
            print(f'  ↘ 고점권 매도 — {ins["고점권매도"]}')
        if num(ins.get("보상성증가건"), 0):
            print(f'  (스톡옵션·무상증자 {ins["보상성증가건"]}건은 매수가 아니라 제외했다)')

    au = data["audit"].get(name)
    if au:
        print(f'\n■ 감사보고서 ({au.get("공시일","")})')
        print(f'  감사의견 {au.get("감사의견","-")} · '
              f'계속기업 불확실성 {au.get("계속기업불확실성","-")} · '
              f'내부회계 비적정 {au.get("내부회계비적정","-")}')
        if au.get("근거"):
            print(f'  ⚠ {au["근거"]}')

    sh = data.get("shorts", {}).get(row["종목코드"])
    if sh:
        ratio = num(sh.get("공매도비중%"), 0) or 0
        bal = num(sh.get("잔고비중%"))
        note = "  ⚠ 잔고가 높다" if (bal is not None and bal >= 5) else ""
        print(f'\n■ 공매도')
        print(f'  잔고 비중 {bal if bal is not None else "-"}% · '
              f'{int(num(sh.get("잔고수량"),0) or 0):,}주 ({sh.get("잔고기준일","")}){note}')
        print(f'  당일 거래량 비중 {ratio:.2f}% ({sh.get("기준일","")}) — 하루짜리라 참고용')
        print(f'  방향 예측이 아니라 압력이다. 헤지·차익 물량이 섞여 있어 단독으로 읽지 말 것.')
    elif SHORTS_STALE:
        print(f'\n■ 공매도')
        print(f'  {SHORTS_STALE[4:6]}-{SHORTS_STALE[6:]} 이후 갱신 멈춤 — KRX 자동 접속을 꺼 둬서(KRX_OFF) 받지 않는다.'
              f' 묵은 값이라 보이지 않는다.')

    print(f'\n■ 더 볼 것')
    print(f'  python deepdive.py {name}    공시 전수조사')
    print(f'  python news.py {name}        뉴스 맥락')
    print()


def main() -> None:
    rows, data = collect()

    # '--' 로 시작하는 것은 종목 이름이 아니다. 이걸 안 걸러서 상주 프로세스가
    # cycle.py --loop 로 떠 있을 때 report 가 '--loop' 을 종목명으로 읽고
    # 상세 보기 모드로 빠져나갔다 — report.csv 가 며칠씩 안 갱신됐고,
    # 새로 담은 종목이 카드에 영영 안 나타났다.
    args = [a for a in sys.argv[1:] if not a.startswith("-")]
    if args:
        detail(" ".join(args), rows, data)
        return

    rows.sort(key=lambda r: -r["위험점수"])
    out = config.DATA_DIR / "report.csv"
    config.write_csv(out, rows)

    print("종목별 통합 · 위험점수 순 (높을수록 위험)\n")
    print(f'{"종목명":<16}{"위험":>5}{"PBR":>6}{"%ile":>6}{"이익률/버팀":>13}{"턴":>4}{"거래대금":>8}{"임상":>10}{"기관20":>8}{"외인20":>8}  위험근거')
    print("─" * 124)
    for r in rows:
        f_ = lambda v, d=1: f"{v:,.{d}f}" if v is not None else "-"
        mark = "★" if r["위험점수"] >= 60 else ("·" if r["위험점수"] >= 30 else " ")
        # 매출 전 단계 회사는 이익률이 무의미하므로 런웨이로 바꿔 보여준다
        if is_cashburn(r["영업이익률%"], r["매출액"]):
            if r["런웨이"] is not None:
                metric = f'{r["런웨이"]:,.0f}M'
            elif r["영업CF억"] is not None and r["영업CF억"] > 0:
                metric = "현금창출"          # 영업CF 플러스 — 소진하지 않는다
            else:
                metric = "CF미상"           # 영업활동현금흐름 미공시. 판단 보류
        else:
            metric = f_(r["영업이익률%"]) + "%"
        liq = f'{r["거래대금억"]:,}억' if r["거래대금억"] is not None else "-"
        if r["유동성"] == "얕음":
            liq += "!"          # 유동성 부족 표시
        print(f'{r["종목명"][:14]:<16}{mark}{r["위험점수"]:>4}{f_(r["PBR"],2):>6}{f_(r["PBR백분위"],0):>6}'
              f'{metric:>13}{"O" if r["턴어라운드"] else "":>4}{liq:>8}'
              f'{(r["임상"] if r["임상"] != "-" else ""):>10}'
              f'{f_(r["기관20억"],0):>8}{f_(r["외인20억"],0):>8}  {r["위험근거"][:38]}')

    print(f"\n{len(rows)}건 저장 → {out}")
    thin = [r["종목명"] for r in rows if r["유동성"] == "얕음"]
    if thin:
        print(f'\n유동성 얕음(일 거래대금 {LIQUIDITY_FLOOR/1e8:.0f}억 미만) {len(thin)}종목: {", ".join(thin)}')
        print("좋은 종목이어도 실제로 사고팔기 어렵다. 비중을 작게 잡거나 분할로 접근할 것.")
    print("\n종목 상세:  python report.py 알테오젠")
    print("위험점수 = 생존(적자·버틸 기간) + 희석·자금용도 + 공시 신호를 합산.")
    # 민감도만 적으면 절반만 말하는 것이다. 같은 규칙이 정상 종목의 30.8%
    # 에도 걸린다. 상폐는 원래 드문 일(연 1% 안팎)이라, 걸린 종목 100개 중
    # 실제로 상폐되는 것은 몇 개 안 된다 — 그걸 모르면 경보를 과신하게 된다.
    print("검증(상폐 6개월 전 시점): 민감도 80.0% · 정상 종목 오탐 30.8%.")
    print("  → 걸렸다고 상폐하는 게 아니다. 상폐가 워낙 드물어(연 1% 안팎),")
    print("     경보가 뜬 종목 중 실제 상폐는 3% 안팎이다. '거르는 체'로 쓸 것.")
    print("그래도 20%는 놓친다. 판단 전 deepdive.py 로 공시 전수조사할 것.")


if __name__ == "__main__":
    main()
