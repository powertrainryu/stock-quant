"""대시보드 HTML 생성 — 폰·회사PC에서 볼 수 있게.

맥이 서버로 늘 켜져 있고 Tailscale 이 깔려 있으므로, 정적 HTML 을 만들어
Tailscale 주소로만 열어두면 내 기기에서만 접근된다. 인터넷 노출 없음.

정적 HTML 을 고른 이유 — 서버 프로세스가 죽을 일이 없다.
알림·모니터링 도구가 조용히 죽는 것이 가장 나쁘다.
데이터는 daily 작업이 돌 때 다시 만든다.

탭 구성 — 보유 종목이 가장 중요하므로 첫 화면에 둔다.
  보유    실제로 들고 있는 것. 종목당 모든 축을 펼쳐 보여준다
  관심    아직 안 산 것
  위험    최근 시장 전체 위험 신호
  전체    비교용 표

실행:  python dashboard.py          # data/web/index.html 생성
"""

import csv
import html
from collections import defaultdict
from datetime import datetime

import config
import explain
import market

WEB = config.DATA_DIR / "web"
WEB.mkdir(exist_ok=True)

HOLDING = "보유"
INTEREST = ("관심",)
# 벤치마크 그룹은 시장 비교용이라 카드로 보여주지 않고 전체 탭에만 넣는다.
BENCH = ("벤치마크",)


# 사람마다 화면을 따로 만드는데, 그때마다 같은 CSV 를 처음부터 다시 읽고
# 있었다. 6명이면 여섯 번이다 — 한 번 만드는 데 10만 줄을 파싱했고 그것이
# 화면 생성 시간의 절반이었다. 파일이 바뀐 시각을 열쇠로 기억해 둔다.
# 5분 사이클은 프로세스를 띄워 둔 채 화면만 다시 만들기 때문에, 시각을 안
# 보고 기억하면 새 자료가 들어와도 옛 화면을 계속 만든다.
_READ: dict = {}


def read(name: str) -> list[dict]:
    path = config.DATA_DIR / name
    if not path.exists():
        return []
    key = (name, path.stat().st_mtime_ns)
    hit = _READ.get(key)
    if hit is None:
        if len(_READ) > 200:
            _READ.clear()
        with path.open(encoding="utf-8-sig") as f:
            hit = list(csv.DictReader(f))
        _READ[key] = hit
    # 사본을 만들어 주다가 오히려 느려졌다(8.5초 → 11.9초). 읽은 쪽에서
    # 행을 고쳐 쓰는 곳이 없는 것을 확인하고 그대로 준다. 나중에 고쳐 쓸
    # 일이 생기면 그쪽에서 dict(r) 로 복사할 것.
    return hit


def num(v, d=None):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else d
    except (TypeError, ValueError):
        return d


def fmt(v, digits=0, suffix=""):
    return "–" if v is None else f"{v:,.{digits}f}{suffix}"


def when(q: dict) -> str:
    """이 값이 언제 것인지.

    받아 온 시각이 아니라 '어느 장의 값인지'를 적는다. 토요일에 시세를 새로
    받아도 그건 금요일 종가다. 조회 시각만 찍으면 방금 움직인 값처럼 보인다.

    장이 열려 있을 때만 시각을 쓰고, 닫혀 있으면 그 시세가 속한 거래일의
    종가라고 적는다 — 주식 앱들이 하는 방식이다.
    """
    d, hm = (q.get("조회일") or "").strip(), (q.get("조회시각") or "").strip()
    st = market.state()
    if market.live():
        if len(d) == 8 and d != datetime.now().strftime("%Y%m%d"):
            return f"{d[4:6]}/{d[6:]} {hm}"      # 갱신이 멈춘 것 — 숨기지 않는다
        # 정규장이 끝난 뒤(15:30~20:00)는 시간외 가격이다. 그냥 시각만 적으면
        # 정규장 가격으로 읽히므로 어느 장의 값인지 밝힌다.
        return f"시간외 {hm}" if st == market.AFTER else hm
    # 장이 닫혔다. 패널에서 공식 종가를 가져왔으면 그렇다고 적고,
    # 아직 못 받았으면(20:10 전) 마지막으로 받은 값임을 밝힌다.
    day = f"{market.last_trading_day():%m/%d}"
    return f"{day} 종가" if q.get("출처") == "종가" else f"{day} 시간외 마감"


def basis(r: dict) -> str:
    """시세 기준일을 'MM/DD' 로. 금융위 시세는 T+1 이라 오늘 값이 아니다."""
    d = (r.get("시세기준일") or "").strip()
    return f"{d[4:6]}/{d[6:]}" if len(d) == 8 else "확정치"


def level_of(score: int) -> str:
    return "crit" if score >= 60 else ("warn" if score >= 30 else "ok")


# 점수만 두면 '34가 높은 건가?'를 매번 다시 생각해야 한다. 이 점수는 상한이
# 없는 합산값(최대 270 근처)이라 100점 만점처럼 읽히면 오히려 오해가 된다.
# 그래서 숫자 옆에 등급 글자를 같이 둔다 — 숫자는 근거, 글자는 판단.
SPARK_DAYS = 60          # 약 3개월. 더 길면 최근 움직임이 뭉개진다


def sparkline(prices: list[float], w: int = 96, h: int = 26) -> str:
    """작은 추세선. 눈금도 축도 없다 — 모양만 본다.

    숫자만 늘어놓으면 '지금 얼마'는 알아도 '어디서 왔는지'를 모른다.
    카드 한 장에서 그 둘을 같이 보려고 둔다. 값이 모자라면 아무것도 안 그린다.

    색은 쓰지 않는다. 한 카드에서 색은 '오늘 얼마나 움직였나' 하나만 말해야
    한다. 선에도 색을 칠하면 같은 카드가 두 기간을 동시에 주장하게 된다 —
    프로티나는 3개월은 하락(파란 선)인데 오늘은 +2.3%(빨간 숫자)라, 나란히
    두면 서로 틀린 말처럼 보였다.

    방향은 색 없이도 읽힌다. 선이 내려가면 내려간 것이고, 정확한 값은 옆에
    '3개월 -12%' 로 적어 준다. 색보다 숫자가 정확하다.
    """
    pts = [p for p in prices if p][-SPARK_DAYS:]
    if len(pts) < 8:
        return ""
    lo, hi = min(pts), max(pts)
    span = (hi - lo) or 1
    step = w / (len(pts) - 1)
    xy = [(i * step, h - 2 - (v - lo) / span * (h - 5)) for i, v in enumerate(pts)]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in xy)
    area = f"0,{h} {line} {w},{h}"
    lx, ly = xy[-1]
    return (f'<svg class="spark" viewBox="0 0 {w} {h}" width="{w}" height="{h}" '
            f'aria-hidden="true" preserveAspectRatio="none">'
            f'<polygon points="{area}"/><polyline points="{line}"/>'
            f'<circle cx="{lx:.1f}" cy="{ly:.1f}" r="2"/></svg>')


def spark_label(prices: list[float]) -> str:
    """'3개월 -12%'. 선과 같은 구간으로 계산한다 — 다른 기간을 적으면
    그림과 숫자가 어긋나 처음의 문제로 되돌아간다."""
    pts = [p for p in prices if p][-SPARK_DAYS:]
    if len(pts) < 8 or not pts[0]:
        return "3개월"
    ch = (pts[-1] / pts[0] - 1) * 100
    return f"3개월 {ch:+.0f}%"


def _neg_date(d: str) -> str:
    """최신이 앞에 오도록 날짜를 뒤집는다(문자열 정렬용)."""
    return "".join(chr(ord("9") - int(c)) if c.isdigit() else c for c in (d or ""))


def age_note(fname: str, warn_days: int = 3) -> str:
    """'11일 전 자료' 처럼 언제 것인지 적는다.

    발굴 탭이 쓰는 screen/shortlist/deep_screen 은 매일 작업에 없고 손으로만
    돌린다. 11일 전 결과가 오늘 것처럼 놓여 있으면 읽는 사람이 지금 시장을
    보고 있다고 착각한다.
    """
    import time
    p = config.DATA_DIR / fname
    if not p.exists():
        return ""
    days = (time.time() - p.stat().st_mtime) / 86400
    if days < 1:
        return "오늘 자료"
    txt = f"{days:.0f}일 전 자료"
    return f'<b class="stale">{txt} — 갱신하려면 맥에서 다시 돌려야 합니다</b>' \
        if days >= warn_days else txt


def clinical_names() -> set:
    """임상을 볼 만한 회사 이름.

    trials 모듈을 부르면 requests 까지 딸려 오는데 그 import 하나가 28초다.
    화면을 만드는 길에 둘 것이 아니다 — 필요한 건 이름뿐이고 CSV 에 있다.
    """
    out = {r.get("종목명", "") for r in read("trials.csv") if r.get("종목명")}
    for r in read("trials_sponsors.csv"):
        if r.get("종목명") and (r.get("등록명") or "").strip():
            out.add(r["종목명"])
    return out


def grade_of(score: int) -> str:
    return "위험" if score >= 60 else ("주의" if score >= 30 else "정상")


def grade_row(r: dict) -> str:
    """등급은 report.py 의 '경보'(신호별 무게를 단 점수 기준, 11-11 174쌍 검증)를 쓴다. 옛 파일이면 점수로."""
    return r.get("경보") or grade_of(int(num(r.get("위험점수"), 0) or 0))


def level_row(r: dict) -> str:
    return {"위험": "crit", "주의": "warn"}.get(grade_row(r), "ok")


def badge_row(r: dict) -> str:
    """등급 + 겹친 신호 수. 정상이어도 '신호 1' 처럼 남겨 둔다 — 하나라도 있는 것과 없는 것은 다르다."""
    n = r.get("신호종류수")
    if n in (None, ""):
        return grade_badge(int(num(r.get("위험점수"), 0) or 0))
    return f"{grade_row(r)} · 신호 {n}"


def grade_badge(score: int) -> str:
    """등급 + 점수. 정상이어도 숫자를 같이 둔다 — 정상 0 과 정상 25 는
    같은 등급이지만 실제로는 다른 상태이고, 그 차이가 등급이 바뀌기 전에
    미리 보이는 유일한 신호다."""
    return f"{grade_of(score)} {score}"


def add_buttons(name: str) -> str:
    """관심 종목에 담는 버튼 하나만 둔다.

    보유 버튼도 있었지만 뺐다. 목록을 훑는 중에 '보유'를 잘못 누르면 실제로
    안 산 종목이 보유로 들어가고, 보유 등록은 설정 화면에서 하면 된다.
    여기서 필요한 동작은 '나중에 볼 것'을 담아 두는 것뿐이다.
    """
    n = html.escape(name)
    return ('<span class="addwrap"><form method="post" action="/watchlist" class="add watch">'
            f'<input type="hidden" name="name" value="{n}">'
            '<input type="hidden" name="group" value="관심">'
            '<button name="action" value="add" title="관심 종목에 담기"'
            ' aria-label="관심 종목에 담기">＋</button></form></span>')


def stat(label: str, value: str, tone: str = "") -> str:
    return (f'<div class="stat {tone}"><span class="sl">{html.escape(label)}</span>'
            f'<span class="sv">{value}</span></div>')


_VT: dict = {}

# 위험 목록 등급의 화면 이름(11-07 사용자: "EARLY 가 뭐야"). 자료·비교는 영어 코드 그대로 쓴다.
TIER_KO = {"CRITICAL": "상폐 사유 공시", "WARNING": "경고 공시", "EARLY": "자금조달 잦음"}


def tier_ko(g: str) -> str:
    return TIER_KO.get(g, g)


def _vt_data() -> dict:
    """검증 신호에 쓰는 자료를 한 번만 읽는다(카드·상세가 같은 값을 보게)."""
    if _VT:
        return _VT
    from datetime import date as _d, timedelta as _t
    cut = (_d.today() - _t(days=365)).strftime("%Y%m%d")
    kinds = defaultdict(set)
    for r in read("risk_signals_raw.csv"):
        if (r.get("일자") or "") >= cut:
            kinds[r.get("종목명", "")].add(r.get("키워드", ""))
    ovh = defaultdict(list)
    for r in read("overhang.csv"):
        if r.get("상태") != "끝남" and "물량" in (r.get("경보") or ""):
            ovh[r["종목명"]].append(r)
    risk = {}
    for r in read("risk_scan.csv"):
        risk.setdefault(r.get("종목명", ""), r)
    _VT.update(kinds=kinds, ovh=ovh, risk=risk)
    return _VT


def verified_tags(nm: str) -> list:
    """17번 검증에서 살아남은 셋 — [(cls, 라벨, 근거)]. cls: bad / good / ''"""
    d = _vt_data()
    tags = []
    k = len(d["kinds"].get(nm, ()))
    if k >= 2:
        tags.append(("bad", f"공시 경고 {k}종류(1년)",
                     "이런 종목은 3개월 평균 −3.8%p · 4년 모두 같은 방향"))
    elif k == 1:
        tags.append(("", "공시 경고 1종류", "1종류만으로는 차이 없음"))
    for o in d["ovh"].get(nm, [])[:1]:
        tags.append(("bad", f"물량 {o.get('종류', '')} {o.get('금액억', '')}억",
                     "주가 ≥ 전환가로 청구 가능할 때 63일 평균 −8.2%p · 7년 모두"))
    vu = ""
    f = config.DATA_DIR / f"deepdive_{nm}.csv"
    if f.exists():
        vu = min((x.get("일자", "") for x in read(f.name)
                  if "기업가치제고계획" in (x.get("제목") or "").replace(" ", "")
                  and "정정" not in (x.get("제목") or "")), default="")
    if vu:
        tags.append(("good", f"밸류업 공시 {vu[2:4]}.{vu[4:6]}",
                     "이런 회사는 1년 뒤 같은 업종 비슷한 회사보다 평균 +17%p · "
                     "단 2024~26 정책 국면 한 번뿐"))
    return tags


def unified_status(r: dict | None, nm: str) -> dict:
    """카드·상세 화면이 함께 쓰는 '한 개의 판정'(11-07 사용자: 배지와 신호가 따로 놀아 헷갈린다).

    배지 하나에 세 잣대를 모은다. 가장 나쁜 쪽을 따른다.
      위험  상폐 위험 등급 '위험'(겹친 신호 3종류+ 또는 상폐사유 공시) · 전시장 위험 목록 CRITICAL/WARNING
      주의  상폐 위험 등급 '주의'(2종류) · 검증된 주가 신호(공시 경고 2종류+ · 물량)
      정상  그 밖. 약한 것(위험 목록 EARLY · 신호 1종류)은 회색 '참고' 로만
    """
    r = r or {}
    rr = _vt_data()["risk"].get(nm)
    tags = verified_tags(nm)
    alarm = grade_row(r) if r else "정상"
    why, ref = [], []
    lv = 2
    if alarm in ("위험", "주의"):
        lv = min(lv, 0 if alarm == "위험" else 1)
        why.append(f'상폐 위험 신호 {r.get("신호종류수", "")}종류')   # 내용은 '자세히'·상세에
    elif r.get("위험근거"):
        ref.append(r["위험근거"])
    if rr:
        g = rr.get("등급", "")
        if g in ("CRITICAL", "WARNING"):
            lv = 0
            why.append(rr.get("근거") or tier_ko(g))   # "경고 공시" 보다 "불성실공시법인지정" 이 바로 읽힌다
        else:
            ref.append(tier_ko(g))
    for cls, lab, _w in tags:
        if cls == "bad":
            lv = min(lv, 1)
            why.append(lab)
        elif cls == "good":
            ref.append(lab)
    return {"lv": ("crit", "warn", "ok")[lv], "label": ("위험", "주의", "정상")[lv],
            "why": why, "ref": ref, "risk": rr, "tags": tags}


def status_line(st: dict) -> str:
    """배지 아래 한 줄 — 왜 그 판정인지. 정상이면 회색 참고만."""
    if st["why"]:
        return f'<p class="csum flag">{html.escape(" · ".join(st["why"][:3]))}</p>'
    if st["ref"]:
        return f'<p class="csum">참고 · {html.escape(" · ".join(st["ref"][:2]))}</p>'
    return ""


def build(user: str | None = None) -> str:
    """user 를 주면 그 사람의 보유·관심만 그린다.

    수집은 전원의 합집합으로 한 번만 돌고(report.csv 등은 공용), 화면만
    사람별로 나눈다. 그래서 여기서는 그 사람 목록에 있는 종목만 골라 낸다.
    시장 데이터(오늘·발굴·위험 신호·지수)는 누구에게나 같으므로 그대로 쓴다.
    """
    e = html.escape
    report = read("report.csv")
    survival = {r["종목명"]: r for r in read("survival.csv")}
    dilution = {r["종목명"]: r for r in read("dilution.csv")}
    bench = read("benchmark.csv")

    trials = defaultdict(list)
    for r in read("trials.csv"):
        trials[r["종목명"]].append(r)
    bio_names = clinical_names()      # 임상 탭·안내문을 낼 회사

    quotes = {r["종목코드"]: r for r in read("quotes.csv")}
    # 화면의 값이 오늘 것인가. 아니면 색과 등락률을 뺀다(자정 넘김·주말).
    fresh = market.today_is_the_data()

    # 장이 닫혀 있으면 KRX 공식 종가를 쓴다.
    #
    # KIS 시세는 마지막 체결가라, 정규장(15:30) 이후 시간외에서 거래가 붙으면
    # 그 값이 남는다. 화면에는 '종가' 라고 적혀 있는데 실제로는 시간외 가격인
    # 상태가 된다 — 라벨과 값이 어긋난다. 매일 작업이 받아 두는 전 종목 패널에
    # 그날의 공식 종가가 있으므로, 장이 닫힌 뒤에는 그쪽을 쓴다.
    # 패널이 아직 없으면(20:10 전) 그냥 KIS 값을 쓴다.
    if not market.live():
        d = market.last_trading_day()
        panel = config.DATA_DIR / "panel" / f"{d:%Y%m%d}.csv"
        if panel.exists():
            try:
                with panel.open(encoding="utf-8-sig") as f:
                    for r in csv.DictReader(f):
                        cd = (r.get("종목코드") or "").zfill(6)
                        q = quotes.get(cd)
                        if not q or not r.get("종가"):
                            continue
                        q["현재가"] = r["종가"]
                        if r.get("등락률"):
                            q["등락률"] = r["등락률"]
                        if r.get("거래대금"):
                            q["거래대금"] = r["거래대금"]
                        q["출처"] = "종가"
            except OSError:
                pass

    # 종목별 종가 이력 — 카드의 미니 차트에 쓴다
    # 상세 화면용으로 일봉(시가·고가·저가·종가·거래량)도 같이 담는다.
    hist = defaultdict(list)
    ohlc = defaultdict(list)
    for r in sorted(read("prices_daily.csv"), key=lambda x: x.get("일자", "")):
        v = num(r.get("종가"))
        if not v:
            continue
        nm = r.get("종목명", "")
        hist[nm].append(v)
        o, h_, l, vol = (num(r.get("시가")), num(r.get("고가")),
                         num(r.get("저가")), num(r.get("거래량")))
        if o and h_ and l:
            ohlc[nm].append({"d": r.get("일자", ""), "o": o, "h": h_,
                             "l": l, "c": v, "v": vol or 0})

    import json
    today_rows = []
    tj = config.DATA_DIR / "today.json"
    if tj.exists():
        try:
            today_rows = json.loads(tj.read_text(encoding="utf-8"))
        except Exception:
            today_rows = []
    _sl = config.latest_yearly("shortlist")
    shortlist = read(_sl.name) if _sl else []
    deep = read("deep_screen.csv")          # 심층 검증 결과가 있으면 그쪽을 우선
    news = defaultdict(list)
    for r in read("news.csv"):
        news[r["종목명"]].append(r)

    # 최신순으로만 30건 자르고 있었다. 그러면 내 종목의 CRITICAL 이 남의
    # 회사 EARLY 신호 스무 건 아래로 밀려 안 보인다. 실제로 229건 중
    # 내 종목은 2건뿐인데 그 둘이 묻혔다.
    #   1) 내 종목 먼저   2) 등급이 센 것 먼저   3) 그다음 최신순
    seen, all_sig = set(), []
    for r in sorted(read("watch_log.csv"), key=lambda x: x.get("공시일", ""), reverse=True):
        key = (r.get("종목명"), r.get("제목"))
        if key in seen:
            continue
        seen.add(key)
        all_sig.append(r)
    # watch_log 의 '관심' 칸은 스캔할 때 공용 목록으로 정한 것이라 사람마다
    # 다른 보유·관심과 안 맞는다. 이 화면 주인의 목록으로 다시 본다.
    import universe as _U
    mine_names = {c["corp_name"] for c in _U.resolve(user)[0]}
    rank = {"CRITICAL": 0, "WARNING": 1, "EARLY": 2}
    all_sig.sort(key=lambda r: (0 if r.get("종목명") in mine_names else 1,
                                rank.get(r.get("등급", ""), 3),
                                _neg_date(r.get("공시일", ""))))
    recent = all_sig[:30]
    mine_n = sum(1 for r in all_sig if r.get("종목명") in mine_names)
    sig_more = len(all_sig) - len(recent)

    # 헤더에는 오늘의 코스피·코스닥만 둔다. 시장 폭·중앙값(3개월)은 값어치가
    # 있지만 헤더에서 기간 없이 숫자만 보면 무슨 뜻인지 읽히지 않는다.
    # 그건 '전체' 탭 설명에 남기고, 여기서는 지금 장이 어떤지만 보여준다.
    idx_html = ""
    stale = not market.today_is_the_data()
    for r in read("indices.csv"):
        v = num(r.get("등락률"), 0) or 0
        cls = "" if stale else ("up" if v > 0 else ("down" if v < 0 else ""))
        up_n, dn_n = num(r.get("상승종목")), num(r.get("하락종목"))
        # 상승/하락 종목 수를 같이 둔다. 지수가 올라도 대부분이 빠졌으면
        # 그건 몇 종목만 오른 것이고, 내 종목 부진을 장 탓으로 돌릴 수 없다.
        # 값이 없다고 칸을 통째로 빼면 옆의 것들이 그 폭만큼 밀린다. 장 시작
        # 전에는 등락률·종목수가 없어서, 열어 볼 때마다 지수와 '설정' 이 자리를
        # 옮기는 것처럼 보였다. 없을 때도 자리는 남겨 둔다.
        breadth_txt = (f'<em>{up_n:,.0f}<span class="sl2">↑</span>'
                       f'{dn_n:,.0f}<span class="sl2">↓</span></em>'
                       if up_n is not None and dn_n is not None
                       else '<em class="blank"></em>')
        # 날짜가 넘어가면 지수도 색·등락률을 뺀다. 상승/하락 종목 수는
        # 그 장의 결과라 그대로 둔다 — 색이 붙지 않아 오늘 것으로 안 읽힌다.
        move = ('<b class="blank"></b>' if stale
                else f'<b>{"+" if v > 0 else ""}{v:.2f}%</b>')
        idx_html += (f'<span class="idx {cls}"><i>{e(r.get("지수",""))}</i>'
                     f'<span class="val">{num(r.get("현재지수"), 0):,.2f}</span>'
                     f'{move}{breadth_txt}</span>')
    if not idx_html:
        # 지수를 못 받았을 때도 줄 수를 그대로 둔다. 한 줄로 줄어들면 그
        # 아래 내용이 통째로 올라왔다 내려갔다 한다.
        idx_html = "".join(
            f'<span class="idx"><i>{nm}</i><span class="val">–</span>'
            f'<b class="blank"></b><em class="blank"></em></span>'
            for nm in ("코스피", "코스닥"))

    # 업종 지수 — 종목별로 붙인다. 헤더에 두면 종목이 늘 때마다 같이 늘어난다.
    sector_of = {}
    try:
        import sectors as _sec
        smap = _sec.load()
    except Exception:
        smap = {}
    sq = {r["KIS코드"]: r for r in read("sector_quotes.csv")}
    for code, s in smap.items():
        q = sq.get(s.get("KIS코드", ""))
        if q:
            sector_of[code] = q

    fx = read("fx.csv")
    if fx:
        v = num(fx[0].get("등락률"), 0) or 0
        cls = "" if stale else ("up" if v > 0 else ("down" if v < 0 else ""))
        move = ('<b class="blank"></b>' if stale
                else f'<b>{"+" if v > 0 else ""}{v:.2f}%</b>')
        idx_html += (f'<span class="idx {cls}"><i>환율</i>'
                     f'<span class="val">￦{num(fx[0].get("현재"), 0):,.0f}</span>'
                     f'{move}</span>')

    breadth = med_move = None
    if bench:
        for k, v in bench[-1].items():
            if "상승종목비율" in k:
                breadth = num(v)
            elif "중앙값등락" in k:
                med_move = num(v)

    # 그룹(보유/관심)은 사람마다 다르다. report.csv 의 그룹 칸은 합집합을 만들
    # 때 아무 사람 것이나 들어가므로 믿으면 안 된다 — 그 사람 목록을 기준으로 한다.
    import universe as U
    mine = dict(U.wanted(user))          # {종목명: 그룹}
    # 매수 단가·수량은 사람마다 다르고 선택 사항이다. 안 적었으면 없는 대로 둔다.
    import positions as P
    my_pos = P.load(user or "")
    by_name = {r["종목명"]: r for r in report}
    by_group = defaultdict(list)
    for nm, grp in mine.items():
        row = by_name.get(nm)
        if row:
            by_group[grp].append({**row, "그룹": grp})

    # ── 보유 ────────────────────────────────────────────
    # 카드에는 '지금 봐야 할 것'만 남긴다. 축이 늘어날 때마다 카드에 붙이면
    # 결국 다 못 읽게 되고, 정작 이상 신호가 정상 수치들 사이에 묻힌다.
    # 상세한 수치는 전부 종목 상세 페이지로 옮겼다.
    def alerts_of(r: dict, sv: dict, dl: dict) -> list[str]:
        """평소와 다른 것만 모은다. 정상이면 빈 목록."""
        out = []
        if r.get("위험근거"):
            out.append(r["위험근거"])
        if r.get("감사의견") in ("한정", "부적정", "의견거절"):
            out.append(f'감사의견 {r["감사의견"]}')
        if r.get("계속기업불확실성") == "해당":
            out.append("계속기업 존속불확실성")
        if r.get("손익방향") == "악화":
            out.append("분기 손익 악화")
        inet = num(r.get("내부자순매수"), 0) or 0
        if inet < 0:
            out.append(f"내부자 순매도 {abs(inet)/1e8:,.0f}억")
        # 금액보다 시점이 중요한 신호. 프로티나 정소이 이사는 3.2억(작은 금액)을
        # 상장 후 최고가 다음날 팔았고 주가는 이후 -81% 빠졌다. 금액 기준으로만
        # 보면 이런 건 절대 안 걸린다.
        if r.get("고점권매도"):
            out.append(f'고점권 내부자 매도 — {r["고점권매도"]}')
        bal = num(r.get("공매도잔고%"))
        if bal is not None and bal >= 5:
            out.append(f"공매도 잔고 {bal:.1f}%")
        t = num(r.get("거래대금억"))
        if t is not None and t < 10:
            out.append(f"전일 거래대금 {t:,.0f}억")
        unk = sum(1 for x in trials.get(r["종목명"], []) if x["상태"] == "UNKNOWN")
        if unk:
            out.append(f"임상 미갱신 {unk}건")
        return out

    def holding_card(r: dict) -> str:
        name = r["종목명"]
        code = r.get("종목코드", "")
        sv, dl = survival.get(name, {}), dilution.get(name, {})
        score = int(num(r.get("위험점수"), 0) or 0)
        lv = level_row(r)
        q = quotes.get(code) or {}

        chg = num(q.get("등락률"), 0) or 0
        spark = sparkline(hist.get(name, []))
        # 로봇·부품 회사 카드에 '임상'이라고 적혀 있으면, 없는 파이프라인을
        # 찾아 눌러 보게 된다. 상세 화면의 탭 구성과 글자를 맞춘다.
        detail_note = ("재무 · 공시 · 뉴스 · 임상 전부 보기 →"
                       if (trials.get(name) or name in bio_names)
                       else "재무 · 공시 · 뉴스 전부 보기 →")
        # 날짜가 넘어가면 색과 등락률을 뺀다. 그 숫자는 어제 장의 결과인데
        # 빨강·파랑을 그대로 두면 오늘 그렇게 움직이는 중으로 읽힌다.
        # 값이 사라지는 게 아니라 '언제 것인지'는 아래 시각 줄에 그대로 남는다.
        if not q.get("현재가"):
            price = '<div class="pnow"><span class="pv">–</span></div>'
        elif not fresh:
            price = (f'<div class="pnow stale"><span class="pv">'
                     f'{num(q["현재가"]):,.0f}</span></div>')
        else:
            price = (f'<div class="pnow {"up" if chg>0 else ("down" if chg<0 else "")}">'
                     f'<span class="pv">{num(q["현재가"]):,.0f}</span>'
                     f'<span class="pc">{"+" if chg>0 else ""}{chg:.2f}%</span></div>')

        # 업종 대비 — "코스닥 +5%인데 내 종목 +3%" 보다 "제약 +7%인데 +3%" 가
        # 정확하다. 같은 장에서도 업종별로 딴판으로 움직인다.
        sec = sector_of.get(code)
        sec_html = ""
        if sec and q.get("현재가"):
            # sv 는 위에서 survival 로 쓰는 이름이다. 겹치면 조용히 덮어쓴다.
            sec_chg = num(sec.get("등락률"), 0) or 0
            gap = chg - sec_chg
            sec_html = (f'<div class="secline">{e(sec.get("업종명",""))} '
                        f'<b>{"+" if sec_chg > 0 else ""}{sec_chg:.2f}%</b>'
                        f'<span class="{"good" if gap >= 0 else "bad"}">'
                        f'업종 대비 {"+" if gap >= 0 else ""}{gap:.1f}%p</span></div>')

        # 카드에 두는 수치는 넷. 생존 · 현금 · 유동성 · 공매도 압력.
        #
        # 런웨이는 영업CF 기준을 쓴다. 투자CF 까지 더한 '총런웨이'는 조달한 돈을
        # 예금·금융상품으로 옮긴 것까지 소진으로 세어, 영업 흑자인 회사도
        # 위험해 보이게 만든다(알테오젠 영업CF +1,241억인데 총런웨이 48개월,
        # 로보티즈는 영업 흑자인데 10.9개월). 위험점수도 영업CF 기준을 쓴다.
        rw, ocf = num(sv.get("런웨이개월")), num(sv.get("영업CF억"))
        if ocf is not None and ocf > 0:
            first = stat("현금흐름", "창출 중", "good")
        elif rw:
            first = stat("버틸 기간", f"{rw:,.0f}<i>개월</i>",
                         "bad" if rw < 12 else ("mid" if rw < 24 else ""))
        else:
            first = stat("버틸 기간", "–")
        bal = num(r.get("공매도잔고%"))
        # 거래대금은 두 종류다. 섞으면 하루가 지나도 안 변하는 것처럼 보인다.
        #   장중  KIS 실시간 누적. 5분마다 갱신되며 아침엔 당연히 작다
        #   전일  금융위 확정치(T+1). report.py 가 돌 때만 바뀐다
        # 유동성 판정(10억 미만)은 하루치가 다 쌓인 전일 값으로 해야 맞다.
        turnover = num(r.get("거래대금억"))
        live = num(q.get("거래대금"))
        live_stat = (stat(f'거래대금 {when(q)}', fmt(live / 1e8, 1, "<i>억</i>"))
                     if live is not None else
                     stat(f'거래대금 {basis(r)}', fmt(turnover, 0, "<i>억</i>"),
                          "bad" if (turnover is not None and turnover < 10) else ""))
        stats = [
            first,
            stat("보유 현금", fmt(num(sv.get("유동성억")), 0, "<i>억</i>")),
            live_stat,
            stat("공매도 잔고", f"{bal:.2f}<i>%</i>" if bal is not None else "–",
                 "mid" if (bal or 0) >= 5 else ""),
        ]

        # 내 수익률 — 매수 정보를 적어 둔 보유 종목에만 나온다.
        # 시장 얘기(주가·업종)와 내 얘기(손익)는 다른 층이라 줄을 나눈다.
        g = P.gain(my_pos.get(name), num(q.get("현재가")))
        gain_html = ""
        if g:
            rate = g["수익률"]
            cls = "up" if rate > 0 else ("down" if rate < 0 else "")
            bits = [f'<b>{"+" if rate > 0 else ""}{rate:.2f}%</b>']
            if g.get("평가손익") is not None:
                pl = g["평가손익"]
                bits.append(f'<span class="amt">{"+" if pl > 0 else "−"}'
                            f'{abs(pl) / 1e4:,.0f}만원</span>')
                bits.append(f'<span class="sub2">{g["수량"]:,.0f}주 · '
                            f'평가 {g["평가금액"] / 1e4:,.0f}만원</span>')
            else:
                bits.append(f'<span class="sub2">매수 {g["매수단가"]:,.0f}원</span>')
            gain_html = (f'<div class="gain {cls}"><span class="gl">내 수익률</span>'
                         f'{"".join(bits)}</div>')

        al = alerts_of(r, sv, dl)
        alert_html = (
            f'<ul class="alerts">{"".join(f"<li>{e(a)}</li>" for a in al[:4])}</ul>'
            if al else '<p class="why ok-why">확인할 것 없음</p>')

        return f'''
    <article class="hold <!--LV:{e(name)}-->">
      <a class="cardlink" href="/stock/{e(code)}.html">
        <header>
          <div>
            <h3>{e(name)}</h3>
            <span class="sub">{e(sv.get("시장",""))} · {e(code)}</span>
          </div>
          {price}
          <div class="score-box">
            <span class="score"><!--BADGE:{e(name)}--></span>
            <span class="score-label">위험도</span>
          </div>
        </header>
        <!--SUM:{e(name)}-->
        {gain_html}
      </a>
      <details class="cmore"><summary><span class="cm-l">자세히</span><!--CNT:{e(name)}--></summary>
        <!--SIG:{e(name)}-->
        {f'<div class="sparkwrap">{spark}<span class="sparklabel">{spark_label(hist.get(name, []))}</span></div>' if spark else ""}
        {sec_html}
        <div class="stats">{"".join(stats)}</div>
        {alert_html}
        <a class="detail" href="/stock/{e(code)}.html">{detail_note}</a>
      </details>
    </article>'''

    # 보유·관심 모두 '내 목록'을 기준으로 그린다. report.csv 기준으로 그리면
    # 방금 담은 종목이 통째로 사라진다 — 관심 탭은 그렇게 고쳤는데 보유 탭은
    # 빠뜨려서, 새 계정으로 보유에 담으면 '비어 있습니다'만 보였다.
    matched, _, _ = U.resolve(user)

    def pending_card(corp: dict) -> str:
        """아직 수집 전인 종목. 시세만이라도 바로 보여 준다."""
        nm, cd = corp["corp_name"], corp["stock_code"]
        qq = quotes.get(cd) or {}
        price = ""
        if qq.get("현재가"):
            cc = num(qq.get("등락률"), 0) or 0
            price = (f'{num(qq["현재가"]):,.0f}원'
                     + (f' ({"+" if cc > 0 else ""}{cc:.2f}%)' if fresh else ""))
        return f'''
      <article class="card pending">
        <div class="card-top"><span class="nm">{e(nm)}</span><span class="sc">{e(price) or "–"}</span></div>
        <div class="grp">{e(corp["group"])} · {e(cd)}</div>
        <div class="bits">재무·공시를 모으는 중입니다. 몇 분 뒤 새로고침해 주세요.</div>
      </article>'''

    def cards_for(groups) -> list[str]:
        """그 그룹에 담긴 종목의 카드. 수집 전이면 시세만 담은 카드를 낸다."""
        want = {groups} if isinstance(groups, str) else set(groups)
        out = []
        for corp in matched:
            g = mine.get(corp["corp_name"])
            if g not in want:
                continue
            row = by_name.get(corp["corp_name"])
            out.append(holding_card({**row, "그룹": g}) if row else pending_card(corp))
        return out

    hold_cards = cards_for(HOLDING)
    holdings = "".join(hold_cards)
    if not holdings:
        holdings = '<p class="empty">보유 종목이 없습니다. 설정에서 담아 보세요.</p>'

    # ── 관심 ────────────────────────────────────────────
    # 보유와 같은 카드를 쓴다. 아직 안 산 종목이라고 정보를 줄일 이유가 없다 —
    # 살지 말지 판단하려면 오히려 같은 것을 봐야 한다. 데이터도 보유와 똑같이
    # 모으고 있었는데(시세·업종·재무·내부자) 화면에서만 줄여 보여주고 있었다.
    #
    # universe 를 기준으로 만든다. 방금 웹에서 추가한 종목은 아직 report 에
    # 없는데, report 기준으로 그리면 목록에 안 나타나 "추가가 안 됐다"고 보인다.
    watch_cards = cards_for(INTEREST)

    # ── 위험 신호 ───────────────────────────────────────
    tier_class = {"CRITICAL": "crit", "WARNING": "warn", "EARLY": "early"}
    def sig_why(title: str, note: str = "") -> str:
        """공시 제목 아래 붙는 해설. 여기가 새 공시를 제일 먼저 마주치는 자리다."""
        x = explain.explain(title, note)
        if not x["뜻"]:
            return ""
        return (f'<div class="why {explain.css_class(x["톤"])}">'
                f'<b>{e(x["톤"])}</b>{e(x["뜻"])}'
                f'<span>{e(x["주의"])}</span></div>')

    signals = "".join(f'''
      <li class="sig {tier_class.get(r.get("등급",""), "early")}">
        <div class="sig-head"><span class="dot"></span>
          <a href="{e(r.get("링크","#"))}" target="_blank" rel="noopener">{e(r.get("종목명",""))}</a>
          {'<span class="star">★</span>' if r.get("종목명") in mine_names else ''}
          <time>{e(r.get("공시일",""))}</time>
        </div>
        <div class="sig-title">{e(r.get("제목",""))}</div>
        {sig_why(r.get("제목",""), r.get("사건",""))}
      </li>''' for r in recent) or '<li class="empty">최근 위험 신호 없음</li>'

    # 시장 전체 신호는 접어 둔다. 내 종목도 아니고 살 후보도 아닌 회사들이라
    # 늘 펼쳐 놓을 이유가 없다. 없애지는 않는다 — 조용히 사라지면 있었는지도
    # 모르게 된다.
    market_sig_html = ""
    if recent:
        market_sig_html = (
            '<details class="more"><summary>시장 전체 위험 신호 '
            + str(len(recent)) + '건 보기'
            + (f' (나머지 {sig_more}건은 감춤)' if sig_more > 0 else "")
            + '</summary>'
            '<p class="lead"><b>이 신호가 얼마나 맞나</b> — 2026-08 검증: '
            '🔴 상폐 사유 공시(CRITICAL)는 1년 내 실제 발생 38%(기저 3.1%의 12.5배)지만 '
            '대개 이미 거래정지라 팔 수 없습니다. '
            '🟡 자금조달 잦음(EARLY)은 4~6%(1.5~1.9배)로 참고 수준이며, '
            '터진 종목의 <b>91%는 미리 못 잡았습니다</b> — '
            '안 걸렸다고 안전하다는 뜻이 아닙니다.</p>'
            '<ul class="sigs">' + signals + '</ul></details>')

    # 내가 가진 종목이 위험 목록에 올라 있다는 사실은 접으면 안 된다. 실제로
    # HLB테라퓨틱스가 만기전사채취득 4회로 걸려 있는데(셀리버리에서 상폐
    # 7개월 전에 뜬 바로 그 신호다) 예전에는 화면 어디에도 없었다.
    # 처음엔 오늘 탭 맨 위에 뒀는데, 내 종목의 위험은 내 종목을 보는 탭에 있어야
    # 한다(사용자). 보유·관심 각각 그 탭 맨 위에, 해당될 때만 보인다.
    _frag_risk = {}     # 종목명 → 위험 목록 행 (11-06 보유 카드 안으로 합치기)
    def risk_block(names: set, label: str) -> str:
        mine_risk = [r for r in read("risk_scan.csv") if r.get("종목명") in names]
        mine_risk.sort(key=lambda r: -(num(r.get("점수")) or 0))
        for r in mine_risk:
            _frag_risk.setdefault(r.get("종목명", ""), r)
        if not mine_risk:
            return ""
        rows_h = ""
        for r in mine_risk:
            rows_h += (
                '<li class="sig ' + tier_class.get(r.get("등급", ""), "early") + '">'
                '<div class="sig-head"><span class="dot"></span>'
                '<b>' + e(r.get("종목명", "")) + '</b><span class="star">★</span>'
                '<time>' + e(r.get("최근신호일", "")) + '</time></div>'
                '<div class="sig-title">' + e(tier_ko(r.get("등급", ""))) + ' · '
                + e(r.get("근거", ""))
                + '<span class="n"> 신호 ' + e(r.get("신호수", "")) + '회 · 점수 '
                + e(r.get("점수", "")) + '</span></div></li>')
        return ('<p class="lead">' + label + ' 종목 중 <b>' + str(len(mine_risk))
                + '개</b>가 전시장 위험 목록에 올라 있습니다</p>'
                '<ul class="sigs">' + rows_h + '</ul>')

    risk_hold = risk_block({c["corp_name"] for c in matched if c.get("group") == "보유"}, "보유")
    risk_watch = risk_block({c["corp_name"] for c in matched if c.get("group") == "관심"}, "관심")

    # ── 검증된 신호 점검표 ──────────────────────────────
    # 17번 검증에서 살아남은 셋만 종목마다 한 줄로 모은다. 사라·팔라가 아니라
    # '과거에 이런 종목은 이랬다' 는 사실이다. 셋 다 검증과 같은 정의로 센다 —
    # 화면이 다른 규칙으로 세면 검증 숫자를 붙일 자격이 없다.
    #   공시 경고  risk_signals_raw 의 키워드, 직전 365일 종류 수(15차 avoid_value 와 같다)
    #   물량       overhang.csv 경보에 '물량' — 주가 ≥ 전환가(14차 overhang_test)
    #   밸류업     deepdive 공시에 기업가치제고계획(18차 valueup_firm). 파일 없는 종목은 모름
    # 계산은 모듈 위쪽 verified_tags() 한 곳에서 한다 — 카드·상세가 같은 값을 보게.

    _frag_chk = {}      # (그룹, 종목명) → [(cls, 라벨, 근거)]
    def check_block(group: str) -> str:
        rows_c, n_bad = "", 0
        for c in matched:
            if c.get("group") != group:
                continue
            nm = c["corp_name"]
            tags = verified_tags(nm)      # 카드·상세와 같은 함수(11-07)
            _frag_chk[(group, nm)] = tags
            if any(t[0] == "bad" for t in tags):
                n_bad += 1
            body = "".join(f'<div class="sig-title"><span class="chk-tag {cls}">{e(lab)}</span> '
                           f'{e(why)}</div>' for cls, lab, why in tags) \
                or '<div class="sig-title">검증된 신호 없음</div>'
            rows_c += (f'<li class="sig {"crit" if any(t[0] == "bad" for t in tags) else "early"}">'
                       f'<div class="sig-head"><span class="dot"></span><b>{e(nm)}</b></div>{body}</li>')
        if not rows_c:
            return ""
        return ('<details class="more"' + (" open" if n_bad else "") + '><summary>검증된 신호 점검표'
                + (f' · 걸린 종목 {n_bad}개' if n_bad else ' · 걸린 종목 없음') + '</summary>'
                '<p class="lead">17번 검증에서 살아남은 셋만 셉니다. <b>사라·팔라가 아니라</b> 과거에 '
                '이런 종목이 평균적으로 이랬다는 사실이고, 앞으로도 그런다는 보장은 없습니다. '
                '안 걸렸다고 안전하다는 뜻도 아닙니다.</p>'
                '<ul class="sigs">' + rows_c + '</ul></details>')

    risk_hold = check_block("보유") + risk_hold
    risk_watch = check_block("관심") + risk_watch

    # ── 보유 종목 요약 ────────────────────────────────
    # 매일 여는 이유가 있어야 한다. 없으면 종목마다 들어가 공시 탭을 열어야
    # 했고, 알테오젠 라이선스 계약도 펩트론 890억 설비투자도 거기 묻혀 있었다.
    #
    # 세 가지를 지킨다.
    #   보유만      관심·시장 종목은 뺀다. 이 자리는 내 돈이 들어간 것만이다
    #               (관심까지 넣었더니 보유 탭에 관심 종목 이름이 섞였다)
    #   5일         2주는 너무 길어 이미 본 것이 계속 남는다
    #   종목별로 묶음  날짜순으로 주르륵 늘어놓으면 어느 회사 얘기인지 안 붙는다
    #
    # 손익은 넣지 않는다 — 사용자가 매수가를 일부러 비워 둔다고 했다.
    import funding as _fd2
    from datetime import date as _dt2, timedelta as _td2

    BRIEF_DAYS = 5
    brief_cut = (_dt2.today() - _td2(days=BRIEF_DAYS)).strftime("%Y%m%d")
    import judge as _judge2
    _judged2 = _judge2.load()

    # 관심 종목도 자기 탭에서 같은 요약을 본다. 보유 탭에 관심이 섞이면 안 되는
    # 것과, 관심 탭에 관심 요약이 있는 것은 다른 이야기다.
    _frag_brief = {}    # (그룹, 종목명) → [(종류, 일자, 톤, 제목, 사실)]
    def brief_for(group: str, heading: str) -> str:
      by_stock = {}
      for c in matched:
        if c.get("group") != group:
            continue
        nm2 = c["corp_name"]
        got2 = []
        f2 = config.DATA_DIR / f"deepdive_{nm2}.csv"
        if f2.exists():
            for x2 in read(f2.name):
                if (x2.get("일자") or "") < brief_cut:
                    continue
                fact2 = (x2.get("사건") or "").strip()
                _x2 = explain.explain(x2.get("제목", ""), fact2, "", x2.get("톤", ""))
                tone2 = _x2.get("톤") or ""
                if tone2 in ("호재", "악재") or (fact2 and "억" in fact2):
                    got2.append(("공시", x2["일자"], tone2,
                                 x2.get("제목", "")[:34], fact2[:80]))
        # 맥클이 호재·악재로 읽은 뉴스. 낱말 규칙의 뉴스 톤은 여기 안 넣는다 —
        # 틀린 게 요약에 오르면 요약을 안 믿게 된다. 판정이 붙은 것만.
        # 같은 사건이 기사 다섯 개로 나온다(알테오젠 유럽 판매 제동이 다섯 줄).
        # 요약은 짧아야 한다 — 종목당 뉴스 두 줄까지, 확신 높고 최신인 것부터.
        _jn2 = sorted((jr for jr in _judged2.values()
                       if jr.get("종목명") == nm2 and jr.get("종류") == "뉴스"
                       and jr.get("톤") in ("호재", "악재") and jr.get("확신") in ("상", "중")
                       and (jr.get("일자") or "") >= brief_cut),
                      key=lambda jr: (jr.get("확신") == "상", jr.get("일자", "")), reverse=True)
        _seen2 = set()
        for jr in _jn2:
            _k2 = (jr.get("톤"), (jr.get("이유") or "")[:6])
            if _k2 in _seen2:
                continue
            _seen2.add(_k2)
            got2.append(("뉴스", jr["일자"], jr["톤"], jr.get("제목", "")[:34],
                         jr.get("이유", "")))
            if sum(1 for g in got2 if g[0] == "뉴스") >= 2:
                break
        tone3, line3 = _fd2.pressure(nm2)
        if tone3:
            # 이건 사건이 아니라 상태다. 날짜를 붙이면 '지금' 같은 이상한 값이
            # 나온다 — 실제로 그렇게 나갔다.
            got2.append(("상태", "", "악재" if tone3 == "경고" else "주의",
                         "자금조달 압박", line3[:80]))
        if got2:
            got2.sort(key=lambda x: x[1], reverse=True)
            by_stock[nm2] = got2
            _frag_brief[(group, nm2)] = got2

      brief_html = ""
      if by_stock:
        blocks2 = ""
        for nm2, items2 in by_stock.items():
            rows2 = ""
            for kind2, day2, tone2, title2, fact2 in items2:
                cls2 = {"호재": "pos", "악재": "neg", "주의": "warn"}.get(tone2, "")
                when2 = f'{day2[4:6]}/{day2[6:8]}' if day2 else "—"
                rows2 += (f'<li class="{cls2}"><time>{e(when2)}</time>'
                          f'<span class="bt">{e(title2)}</span>'
                          f'<span class="bf">{e(fact2)}</span></li>')
            blocks2 += (f'<div class="bstock"><h4>{e(nm2)}'
                        f'<span class="n">{len(items2)}건</span></h4>'
                        f'<ul>{rows2}</ul></div>')
        brief_html = (f'<h3 class="sub2" style="margin-bottom:6px">'
                      f'{heading} '
                      f'<span class="n">최근 {BRIEF_DAYS}일</span></h3>'
                      f'<div class="brief">{blocks2}</div>')
      return brief_html

    brief_html = brief_for("보유", "보유 종목에 있었던 일")
    brief_watch = brief_for("관심", "관심 종목에 있었던 일")

    # ── 보유 탭: 카드 하나로 합친다 (2026-11-06 사용자 결정) ────────────
    # 같은 종목이 점검표 → 위험 목록 → 있었던 일 → 카드로 네 번 나오고, 정작
    # 현재가·위험도가 있는 카드는 맨 아래였다. 신호·위험·최근 일을 그 종목 카드
    # 안 맨 위로 넣고, 걸린 종목 카드를 앞으로 올린다('내 종목의 위험은 보유 탭
    # 맨 위' 원칙은 그대로 — 위에 '주의 n' 요약 + 걸린 카드가 먼저).
    import re as _re6

    _rep_by = {r.get("종목명", ""): r for r in report}

    def _card_sig(group: str, nm: str):
        st = unified_status(_rep_by.get(nm), nm)
        parts = []
        rr = st["risk"]
        if rr:
            parts.append(
                f'<div class="csig risk {tier_class.get(rr.get("등급", ""), "early")}">'
                f'<b>{e(tier_ko(rr.get("등급", "")))}</b> {e(rr.get("근거", ""))}'
                f'<span class="n"> · 신호 {e(rr.get("신호수", ""))}회 · 점수 {e(rr.get("점수", ""))}</span></div>')
        for cls, lab, why in st["tags"]:
            parts.append(f'<div class="csig"><span class="chk-tag {cls}">{e(lab)}</span> {e(why)}</div>')
        ev = _frag_brief.get((group, nm), [])
        if ev:
            lis = ""
            for _k, day, tone, title, fact in ev[:3]:
                cls = {"호재": "pos", "악재": "neg", "주의": "warn"}.get(tone, "")
                when = f'{day[4:6]}/{day[6:8]}' if day else "—"
                lis += (f'<li class="{cls}"><time>{e(when)}</time><span class="bt">{e(title)}</span>'
                        f'<span class="bf">{e(fact)}</span></li>')
            more = f' · 나머지 {len(ev) - 3}건은 상세에서' if len(ev) > 3 else ""
            parts.append(f'<div class="cbrief bstock"><div class="cbh">최근 {BRIEF_DAYS}일 '
                         f'{len(ev)}건{more}</div><ul>{lis}</ul></div>')
        rank = {"crit": 0, "warn": 1, "ok": 2}[st["lv"]]
        cnt = f'<span class="cm-n">공시·뉴스 {len(ev)}건</span>' if ev else ""
        return (('<div class="csigs">' + "".join(parts) + '</div>') if parts else "",
                st["lv"] != "ok", len(ev), rank, status_line(st), cnt, st)

    def _inject(cards: list, group: str):
        out, n_flag, n_ev = [], 0, 0
        for i, h in enumerate(cards):
            m = _re6.search(r'<!--SIG:(.*?)-->', h)
            if not m:
                out.append((4, i, h))
                continue
            nm6 = m.group(1)
            frag, flag, nev, rank, summ, cnt, st = _card_sig(group, html.unescape(nm6))
            n_flag += flag
            n_ev += nev
            h = (h.replace(m.group(0), frag)
                  .replace(f'<!--SUM:{nm6}-->', summ).replace(f'<!--CNT:{nm6}-->', cnt)
                  .replace(f'<!--LV:{nm6}-->', st["lv"]).replace(f'<!--BADGE:{nm6}-->', st["label"]))
            out.append((rank, i, h))
        # 순서는 사용자가 정한 차례(설정의 ▲▼) 그대로 둔다. 11-06 엔 위험한 종목을 앞으로 올렸는데,
        # 11-07 배지를 하나로 합치자 '위험' 종목 아래 있는 '정상' 종목은 ▲ 를 눌러도 안 올라갔다
        # (smoke '▲ 로 위로 이동' 실패). 걸린 종목은 위의 '주의·위험 n' 칩과 호박색 줄로 찾는다.
        out.sort(key=lambda x: x[1])
        return "".join(h for _, _, h in out), n_flag, n_ev

    def _tab_top(cards: list, group: str):
        """보유·관심 탭 맨 위 요약 칩 + 카드(신호를 카드 안으로 합친 것)."""
        body, n_flag, n_ev = _inject(cards, group)
        body = f'<div class="hgrid">{body}</div>'   # 넓은 화면에선 두 줄로
        names = {c["corp_name"] for c in matched if c.get("group") == group}
        n_risk = sum(1 for n in _frag_risk if n in names)
        top = (
            '<div class="hsum">'
            f'<span><b>{len(cards)}</b> 종목</span>'
            f'<span class="{"bad" if n_flag else "ok"}">주의·위험 <b>{n_flag}</b></span>'
            f'<span>최근 {BRIEF_DAYS}일 공시·뉴스 <b>{n_ev}</b>건</span></div>'
            + (f'<p class="lead hrisk note">{group} 종목 중 <b>{n_risk}개</b>가 전시장 위험 목록에 올라 있습니다 — 카드 맨 위에 표시</p>'
               if n_risk else '')
            + '<p class="hnote note">카드 안 신호는 17번 검증에서 살아남은 셋뿐입니다. '
            '<b>사라·팔라가 아니라</b> 과거 평균이고, 안 걸렸다고 안전하다는 뜻도 아닙니다.</p>')
        return body, top

    if hold_cards:
        holdings, risk_hold = _tab_top(hold_cards, "보유")
        brief_html = ""
    # 관심 탭도 같은 모양으로(11-07 사용자 "관심도") — 점검표·위험 목록·있었던 일을 카드 안으로
    if watch_cards:
        _watch_html, risk_watch = _tab_top(watch_cards, "관심")
        brief_watch = ""
    else:
        _watch_html = ""

    # ── 오늘 ────────────────────────────────────────────
    def mover_row(r: dict) -> str:
        chg = num(r.get("등락률"), 0) or 0
        warn = r.get("경고") or ""
        discs = r.get("공시") or []
        risky = r.get("위험공시") or []
        if risky:
            body = f'<span class="dg">{e(risky[0][:44])}</span>'
        elif discs:
            d0 = discs[0]
            body = (f'<a href="https://dart.fss.or.kr/dsaf001/main.do?rcpNo={e(d0.get("접수번호",""))}"'
                    f' target="_blank" rel="noopener">{e(d0.get("제목","")[:44])}</a>'
                    + (f' <span class="more2">외 {len(discs)-1}건</span>' if len(discs) > 1 else ""))
        else:
            body = ""

        # 왜 움직였나 — 공시 본문·뉴스에서 찾은 근거
        reasons = sorted(r.get("이유") or [],
                         key=lambda x: (x.get("일자") or ""), reverse=True)
        rhtml = ""
        if reasons:
            items = "".join(
                f'<li class="rz {"disc" if x.get("종류")=="공시" else "news"}">'
                f'<span class="tag">{e(x.get("종류",""))}</span>'
                + (f'<a href="{e(x["링크"])}" target="_blank" rel="noopener">{e(x.get("제목",""))}</a>'
                   if x.get("링크") else f'<span>{e(x.get("제목",""))}</span>')
                + (f'<div class="rd">{e(x["설명"])}</div>' if x.get("설명") else "")
                + "</li>"
                for x in reasons[:4])
            rhtml = f'<ul class="reasons">{items}</ul>'
        elif r.get("출처"):
            rhtml = f'<div class="md"><span class="none">{e(r["출처"])}</span></div>'
        elif not body:
            rhtml = '<div class="md"><span class="none">공시 없음 — 테마·수급으로 추정</span></div>'

        return f'''
      <li class="mv {"risky" if warn else ""}">
        <div class="mh">
          <span class="mn">{e(r.get("종목명",""))}</span>
          <span class="mc {"up" if chg>0 else "down"}">{"+" if chg>0 else ""}{chg:.2f}%</span>
          <span class="mp">{num(r.get("현재가"), 0):,.0f}</span>
          {add_buttons(r.get("종목명",""))}
        </div>
        {f'<div class="mw">⚠ {e(warn)}</div>' if warn else ""}
        {f'<div class="md">{body}</div>' if body else ""}
        {rhtml}
      </li>'''

    ups = [r for r in today_rows if r.get("방향") == "up"]
    downs = [r for r in today_rows if r.get("방향") == "down"]
    # '재무 자료 없음 — 확인 안 됨' 은 경고가 아니라 '모른다' 다. 같이 세면
    # "25종목 중 18건에 경고" 처럼 부풀려지고(실제 13건), 읽는 사람은 실제보다
    # 위험한 장으로 받아들인다. 모르는 것은 따로 센다.
    def _warned(r):
        w = (r.get("경고") or "").strip()
        return bool(w) and "확인 안 됨" not in w

    n_risky = sum(1 for r in ups if _warned(r))
    n_unknown = sum(1 for r in ups
                    if "확인 안 됨" in (r.get("경고") or ""))
    shown = ups[:20]
    lead = (f'급등 {len(ups)}종목 중 <b>{n_risky}건</b>에 경고가 있습니다.')
    if n_unknown:
        lead += f' {n_unknown}건은 재무를 확인하지 못했습니다.'
    if len(ups) > len(shown):
        lead += f' 아래는 상위 {len(shown)}건.'
    # 위험 신호 탭을 따로 두지 않는다.
    #   · 내가 가진 종목이 걸렸나 → 여기 맨 위에 올린다 (이게 볼 값어치가 있다)
    #   · 살 종목이 걸렸나       → 발굴이 후보에서 이미 빼고 시작한다(교집합 0)
    # 남는 것은 '남의 회사 484개 목록' 이라 탭 하나를 차지할 이유가 없었다.
    # 없애지는 않고 접어 둔다 — 조용히 사라지면 있었는지도 모르게 된다.
    today_html = (
        f'<p class="lead">{lead} '
        f'상한가는 부실주에 몰리는 경향이 있어 확인이 필요합니다.</p>'
        f'<ul class="movers">{"".join(mover_row(r) for r in shown)}</ul>'
        f'<h3 class="sub2">급락 {len(downs)}종목'
        + (f' <span>아래는 상위 10건</span>' if len(downs) > 10 else '')
        + '</h3>'
        f'<ul class="movers">{"".join(mover_row(r) for r in downs[:10])}</ul>'
        + market_sig_html
    ) if today_rows else ('<p class="empty">아직 수집 전입니다. 장중에 자동으로 채워집니다.</p>'
                          + market_sig_html)

    # ── 발굴 ────────────────────────────────────────────
    prof_label = {"value": "저평가 · 흑자 · PBR 0.7 미만",
                  "quality": "고마진 · 부채 적음",
                  "turnaround": "적자 → 흑자 전환"}

    def find_item(r: dict, scored: bool) -> str:
        nm = e(r["종목명"])
        add = add_buttons(r["종목명"])
        if not scored:
            return f'''
        <li>
          <div class="fh"><span class="fn">{nm}</span>{add}</div>
          <div class="fm">{e(r.get("시장",""))} · 시총 {num(r.get("시총"),0):,.0f}억 ·
            PBR {e(r.get("PBR",""))} · PER {e(r.get("PER",""))}</div>
        </li>'''
        sc = int(num(r.get("점수"), 0) or 0)
        cls = "good" if sc >= 15 else ("mid" if sc > 0 else "bad")
        plus, minus = r.get("장점", ""), r.get("단점", "")
        return f'''
        <li class="{cls}">
          <div class="fh">
            <span class="fscore">{sc:+d}</span>
            <span class="fn">{nm}</span>{add}
          </div>
          <div class="fm">{e(r.get("시장",""))} · 시총 {num(r.get("시총억"),0):,.0f}억 ·
            PBR {e(r.get("PBR",""))} · 거래대금 {num(r.get("거래대금억"),0):,.0f}억
            {f'· 희석 {r["희석%"]}%' if num(r.get("희석%"),0) else ""}</div>
          {f'<div class="fp">＋ {e(plus)}</div>' if plus else ""}
          {f'<div class="fmi">− {e(minus)}</div>' if minus else ""}
          {f'<div class="fnews">{e(r["뉴스"][:90])}</div>' if r.get("뉴스") else ""}
        </li>'''

    # ── 후보 (2026-11-13 정리) ─────────────────────────────
    # 우리 규칙 하나만 보인다: 고르는 법(recommend.py) + 굴리는 법(paper.py) + 모의 계좌.
    # 옛 규칙 성적표·가상 성적표·달별 기록 표는 뺐다(자료는 남아 있다 — picks_record.csv·backtest_*.csv).
    rec = read("recommend.csv")
    rec_meta = (read("recommend_meta.csv") or [{}])[0]
    by_code = {r["종목코드"]: r for r in rec}
    pm = (read("paper_meta.csv") or [None])[0]
    ph, pt = read("paper_holdings.csv"), read("paper_trades.csv")
    held = {h["종목코드"] for h in ph}
    picks10 = [r for r in rec if r.get("구분") == "추천"]
    outs = [r for r in rec if r.get("구분") == "제외"]
    rank = {"추천": 0, "미리보기": 1, "후보": 2}
    queue = sorted((r for r in rec if r.get("구분") in rank and r["종목코드"] not in held),
                   key=lambda r: (rank[r["구분"]], 0 if r["구분"] != "후보" else -num(r.get("시총억"), 0)))
    n_cand = len(ph) or len(picks10)

    def _pct(v):
        v = num(v, 0)
        return f'<span class="pr {"up" if v > 0 else "dn" if v < 0 else ""}">{v:+.1f}%</span>'

    def _story(r):
        if not r:
            return ""
        chk = r.get("확인할점", "")
        return ((f'<div class="rstory">{e(r.get("요약", ""))}</div>' if r.get("요약") else "")
                + (f'<div class="fm">PER {e(r.get("PER") or "-")} · 매출 +{e(r.get("매출증가율") or "-")}% · '
                   f'시총 {num(r.get("시총억"), 0):,.0f}억 · 하루 거래대금 {e(r.get("거래대금억", ""))}억</div>')
                + (f'<div class="fnews">최근 90일 공시 · {e(r["공시요약"])}</div>' if r.get("공시요약") else "")
                + (f'<div class="fw">확인할 점 · {e(chk)}</div>' if chk else ""))

    def _hold_item(i, h):
        r = by_code.get(h["종목코드"])
        near = num(h["손절까지"], -99) > -5
        return (f'<li class="good"><div class="fh"><span class="fscore">{i}</span>'
                f'<span class="fn">{e(h["종목명"])}</span>{_pct(h["수익률"])}'
                f'<span class="tag">{e((r or {}).get("업종") or (r or {}).get("시장", ""))}</span>{add_buttons(h["종목명"])}</div>'
                f'<div class="fm">{e(h["산날"][4:6])}/{e(h["산날"][6:])} {num(h["산값"], 0):,.0f}원 × {e(h.get("수량", ""))}주 → 지금 {num(h["지금값"], 0):,.0f}원'
                f' · 손절선 {num(h["손절선"], 0):,.0f}원 (까지 {num(h["손절까지"], 0):+.1f}%)</div>'
                + ('<div class="fw">손절선 5% 안쪽 — 15일 점검 때 팔릴 수 있습니다</div>' if near else "")
                + _story(r) + '</li>')

    def _pick_item(i, r):
        return (f'<li class="good"><div class="fh"><span class="fscore">{i}</span>'
                f'<span class="fn">{e(r["종목명"])}</span>'
                f'<span class="tag">{e(r.get("업종") or r.get("시장", ""))}</span>{add_buttons(r["종목명"])}</div>'
                + _story(r) + '</li>')

    def _cand_item(r):
        return (f'<li><div class="fh"><span class="fn">{e(r["종목명"])}</span>'
                f'<span class="tag">{e(r.get("업종") or r.get("시장", ""))}</span>{add_buttons(r["종목명"])}</div>'
                f'<div class="fm">PER {e(r.get("PER") or "-")} · 매출 +{e(r.get("매출증가율") or "-")}% · '
                f'시총 {num(r.get("시총억"), 0):,.0f}억 · 하루 거래대금 {e(r["거래대금억"])}억</div></li>')

    def _out_item(r):
        return (f'<li class="bad"><div class="fh"><span class="fn">{e(r["종목명"])}</span></div>'
                f'<div class="fw">{e(r.get("사유", ""))}</div></li>')

    rule_box = (
        '<div class="fdesc"><b>고르는 법</b> — 작년 순이익 흑자 · <b>PER 15 미만 · 매출 +10% 이상</b> · 시총 500억·하루 거래대금 5억 이상. '
        '위험 공시·이익률 급락·부실·상장요건 미달은 뺍니다. 남은 것 중 <b>시총 큰 2곳 + 크기별로 골고루 6곳</b> = 8종목.</div>'
        '<div class="fdesc"><b>굴리는 법</b> — ① 같은 금액씩 8종목을 산다 ② <b>매달 15일 하루만</b> 본다: 산 값보다 <b>20% 넘게 빠진 종목은 판다</b>, '
        '빈 자리는 아래 「다음에 채울 종목」 맨 위부터 채운다(그날 판 종목은 다시 안 산다) ③ <b>해마다 8월 15일</b> 규칙에서 빠진 종목을 바꾼다 '
        '④ 그 외 날은 아무것도 안 한다.</div>'
        '<div class="fdesc"><b>검증</b> — 2015~2024 결산(상장폐지된 회사 포함)에서 조건 2,625개를 미리 정한 합격선으로 걸러 고른 규칙입니다. '
        '9년 반 계좌 시험(비용 포함): 이렇게 굴리면 연 +5~10% · 가장 크게 빠진 폭 -38~42%, 같은 기간 전 종목은 연 -2.5%. '
        '매달 통째로 갈아타면 +2%, 매주·매일 보고 손절하면 오히려 나빴습니다.</div>'
        # 설명 글(.fdesc)은 화면에 안 뜬다(11-07 사용자) — 규칙은 짧은 목록으로 보인다
        '<ol class="rules">'
        '<li><b>고르기</b> 흑자 · PER 15 미만 · 매출 +10% 이상 · 시총 500억 이상 → 큰 2 + 골고루 6 = 8종목</li>'
        '<li><b>매달 15일</b> 산 값보다 20% 빠지면 판다 → 다음 종목으로 채운다</li>'
        '<li><b>해마다 8월 15일</b> 규칙에서 빠진 종목만 바꾼다</li>'
        '<li><b>그 외 날</b> 아무것도 안 한다</li></ol>'
        '<div class="fw">9년 반 시험 연 +5~10% (10종목 기준, 전 종목 -2.5%) · 8종목도 3년씩 굴려 보면 10종목보다 안 나빴다 · 운이 커서 모의로 2~3년 검증한 뒤 실제 돈</div>')

    if pm:
        st = pm["시작"]
        cash0 = num(pm.get("시작금액"), 0) or 100_000_000
        tot = (num(pm.get("평가액"), 0) / cash0 - 1) * 100
        top = (f'<h3 class="sub2">모의 계좌 <span>실제 돈 아님 · 시작 {cash0 / 1e4:,.0f}만 원 · {e(st[:4])}-{e(st[4:6])}-{e(st[6:])} 시작 · '
               f'{e(pm["평가일"][4:6])}/{e(pm["평가일"][6:])} 종가</span></h3>'
               f'<div class="pbig">{num(pm["평가액"], 0):,.0f}원 {_pct(tot)}</div>'
               f'<div class="fm">예수금 {num(pm["현금"], 0):,.0f}원 · 다음 점검 <b>{e(pm["다음점검"])}</b> · 다음 교체 {e(pm["다음교체"])}</div>'
               f'<ul class="finds rec picks">{"".join(_hold_item(i, h) for i, h in enumerate(ph, 1))}</ul>')
    elif picks10:
        top = ('<h3 class="sub2">모의 계좌 <span>오늘 저녁 매일 작업(20:10) 때 아래 8종목을 그날 종가로 같은 금액씩(가장 비싼 종목 2주 기준) 삽니다</span></h3>'
               f'<ul class="finds rec picks">{"".join(_pick_item(i, r) for i, r in enumerate(picks10, 1))}</ul>')
    else:
        top = ""

    if rec or pm:
        rec_html = (
            top
            + '<h3 class="sub2">규칙</h3>' + rule_box
            + (f'<h3 class="sub2">다음에 채울 종목 <span>손절·교체로 빈 자리가 생기면 위에서부터 · {age_note("recommend.csv")}</span></h3>'
               f'<ul class="finds rec">{"".join(_cand_item(r) for r in queue[:5])}</ul>'
               + (f'<details><summary>나머지 {len(queue) - 5}종목</summary>'
                  f'<ul class="finds rec">{"".join(_cand_item(r) for r in queue[5:])}</ul></details>' if len(queue) > 5 else "")
               if queue else "")
            + (f'<h3 class="sub2">걸러낸 종목 <span>{len(outs)}종목 · 규칙은 통과했지만 위험 신호로 뺌</span></h3>'
               f'<details><summary>{len(outs)}종목 보기</summary>'
               f'<ul class="finds">{"".join(_out_item(r) for r in outs)}</ul></details>' if outs else "")
            + (f'<h3 class="sub2">거래 기록 <span>{len(pt)}건</span></h3><details><summary>보기</summary>'
               # 폰 폭(390px)에서 6칸 표가 540px 로 넘쳐 화면이 옆으로 밀렸다(11-13) — 4칸으로 줄이고 이유는 종목 아래로
               '<div class="tscroll"><table class="rrec"><tr><th>날</th><th>종목</th><th>값</th><th>수익률</th></tr>'
               + "".join(f'<tr><td>{e(t["day"][4:6])}/{e(t["day"][6:])}<br><span class="rk">{e(t["kind"])}</span></td>'
                         f'<td class="rn">{e(t["name"])}<br><span class="rk">{e(t["why"])}</span></td>'
                         f'<td>{num(t["px"], 0):,.0f}</td>'
                         f'<td>{(str(t["ret"]) + "%") if t.get("ret") not in ("", None) else ""}</td></tr>'
                         for t in pt[:60])
               + '</table></div></details>' if pt else "")
            # 메모의 '이번 달 목록…' 꼬리는 달마다 갈아타던 때 말이라 뗀다
            + (f'<div class="fdesc">{e(rec_meta["메모"].split(" · 이번 달 목록")[0])}</div>' if rec_meta.get("메모") else ""))
    else:
        rec_html = ('<p class="empty">'
                    + e(rec_meta.get("메모") or "후보를 아직 만들지 않았습니다. 맥에서 python recommend.py 실행")
                    + '</p>')

    # ── 내부자 매수 — 발굴 탭 맨 위에 둔다 ────────────────
    # 재무 스크리닝은 '싼 종목'을 주지만, 이건 '회사를 아는 사람이 자기 돈을 쓴
    # 종목'이라 성격이 다르다. 임원 매수만 따로 세는 것이 핵심 — 연기금·자산운용은
    # 같은 서식으로 보고하지만 내부자가 아니라서 이미 걸러져 있다.
    insider_mkt = read("insider_score_market.csv")
    insider_html = ""
    if insider_mkt:
        # 예전 조건은 '임원 매수 1건 이상 + 순매수 양수' 뿐이라 512종목 중
        # 337개가 통과했다. 사실상 거의 다 후보였고, 상위 20을 정렬로만
        # 뽑았다 — 20등이 기준을 넘어서 올라온 것인지 그냥 20등이라 올라온
        # 것인지 알 수 없었다. 문턱을 세운다.
        #
        #   장내 3억     장외(블록딜·증여)는 경영권 이동이지 확신이 아니다
        #   3명 이상     한 명이 산 것은 개인 사정일 수 있다. 서로 다른
        #                임원 셋이 각자 샀다면 그건 다른 신호다
        #
        # 337 → 148(장내 1억) → 81(2명) → 34(장내 3억) → 17종목.
        def _people(r) -> int:
            who = (r.get("매수한사람") or "").replace("·", ",")
            return len([x for x in who.split(",") if x.strip()])

        MIN_IN, MIN_WHO = 3e8, 3
        loose = [r for r in insider_mkt
                 if int(num(r.get("임원매수건"), 0) or 0) > 0
                 and (num(r.get("순매수금액"), 0) or 0) > 0]
        cand = [r for r in loose
                if (num(r.get("장내매수금액"), 0) or 0) >= MIN_IN
                and _people(r) >= MIN_WHO]
        # 장내 매수가 큰 것부터 본다. 순매수로 줄을 세우면 장외 블록딜이
        # 맨 위를 차지한다 — 한미사이언스 907억(장내 0원)이 1등이었다.
        # 그건 경영권 지분 이동이지 '임원이 확신을 갖고 산 것' 이 아니다.
        cand.sort(key=lambda r: -(num(r.get("장내매수금액"), 0) or 0))

        def _ins_item(r):
            ins = (num(r.get("장내매수금액"), 0) or 0) / 1e8
            off = (num(r.get("장외매수금액"), 0) or 0) / 1e8
            net = (num(r.get("순매수금액"), 0) or 0) / 1e8
            bits = [f'순매수 <b>{net:,.0f}억</b>']
            if ins:
                bits.append(f'장내 {ins:,.0f}억')
            if off:
                bits.append(f'장외 {off:,.0f}억')
            note = ""
            if off > ins:
                note = ('<div class="fw">대부분 장외 거래입니다 — 지분이 옮겨 간 것이지 '
                        '임원이 시장에서 사 모은 것이 아닙니다.</div>')
            return f'''
        <li class="{"good" if ins else "mid"}">
          <div class="fh"><span class="fn">{e(r["종목명"])}</span>{add_buttons(r["종목명"])}</div>
          <div class="fm">임원 매수 {e(r.get("임원매수건",""))}건 ·
            {" · ".join(bits)} · {e(r.get("최근",""))}</div>
          {note}
          {f'<div class="fp">＋ {e(r["매수한사람"])}</div>' if r.get("매수한사람") else ""}
        </li>'''

        items = "".join(_ins_item(r) for r in cand[:20])
        insider_html = (
            '<h3 class="sub2">참고 · 내부자 매수 '
            f'<span>최근 45일 · 전 시장 · {len(cand)}종목</span></h3>'
            f'<div class="fdesc">장내 3억 이상을 임원 3명 이상이 산 종목만. '
            f'조건을 풀면 {len(loose)}종목입니다 — 문턱을 넘은 것만 올립니다.</div>'
            '<div class="fdesc">임원이 실제로 사들인 종목만. 스톡옵션 행사·무상증자는 '
            '뺐고, 연기금·자산운용은 내부자가 아니라 제외했습니다. '
            '<b>장내</b>는 자기 돈으로 시장에서 산 것이고, <b>장외</b>는 대개 '
            '지분을 넘겨받은 것이라 뜻이 다릅니다.</div>'
            '<div class="fw">아직 효과를 재지 못했습니다(자료가 45일치뿐). 후보의 근거로 쓰지 않습니다.</div>'
            f'<ul class="finds">{items or "<li class=\'empty\'>해당 없음</li>"}</ul>')

    # ── 요청사항 ────────────────────────────────────────
    # 여섯 명이 쓰는 화면이라 바라는 것이 각자 머리에만 있다. 목록만 쌓으면
    # 취합이 안 되므로 '몇 명이 같은 걸 원하는가'(공감)를 같이 보여 준다.
    import requests_box as RB
    _rq = RB.summary()
    _owner = RB.owner_name()
    n_req = _rq["열림"]
    is_owner = bool(user) and user == _owner

    def _req_item(r):
        v = RB.voters(r)
        mine = bool(user) and user in v
        state = r.get("상태", "접수")
        cls = {"완료": "done", "검토중": "doing", "보류": "hold"}.get(state, "")
        btn = (f'<form method="post" action="/request" class="rv">'
               f'<input type="hidden" name="action" value="vote">'
               f'<input type="hidden" name="num" value="{e(r["번호"])}">'
               f'<button type="submit" class="{"on" if mine else ""}">'
               f'나도 {len(v)}</button></form>')
        own = ""
        if is_owner or r.get("작성자") == user:
            own = (f'<form method="post" action="/request" class="rx">'
                   f'<input type="hidden" name="action" value="remove">'
                   f'<input type="hidden" name="num" value="{e(r["번호"])}">'
                   f'<button type="submit" title="지우기">×</button></form>')
        st = ""
        if is_owner:
            opts = "".join(
                f'<button name="state" value="{x}" class="{"on" if x == state else ""}">{x}</button>'
                for x in ("접수", "검토중", "완료", "보류"))
            st = (f'<form method="post" action="/request" class="rs">'
                  f'<input type="hidden" name="action" value="state">'
                  f'<input type="hidden" name="num" value="{e(r["번호"])}">{opts}</form>')
        memo = f' · {e(r["처리메모"])}' if r.get("처리메모") else ""
        # 누가 적었는지를 앞에 둔다. 아래 작은 글씨에 묻어 두면 같은 요청을
        # 또 적게 된다 — 누가 이미 말했는지 보여야 겹치지 않는다.
        who = e(r.get("작성자", ""))
        return (f'<li class="{cls}">'
                f'<div class="rh">{btn}'
                f'<span class="rt"><b class="rwho">{who}</b> {e(r.get("내용",""))}</span>'
                f'{own}</div>'
                f'<div class="rm">{e(r.get("일시",""))}'
                f' · <span class="rst">{e(state)}</span>{memo}</div>{st}</li>')

    req_form = ('<form method="post" action="/request" class="rform">'
                '<input type="hidden" name="action" value="add">'
                f'<span class="rme">{e(user or "")}</span>'
                f'<textarea name="text" rows="2" maxlength="{RB.MAX_LEN}" '
                'placeholder="바라는 것을 한 줄로 적어 주세요"></textarea>'
                '<button type="submit">보내기</button></form>')
    open_list = "".join(_req_item(r) for r in _rq["목록"])
    done_list = "".join(_req_item(r) for r in _rq["완료"][-8:])
    req_html = (
        '<p class="lead note">여기 적은 것은 쓰는 사람 모두에게 보입니다. '
        '누가 적었는지도 같이 보이니, 같은 생각이면 새로 적지 말고 '
        '<b>나도</b>를 눌러 주세요 — 많이 눌린 것부터 손봅니다.</p>' + req_form
        + (f'<h3 class="sub2">기다리는 것 <span>{_rq["열림"]}건</span></h3>'
           f'<ul class="reqs">{open_list}</ul>' if open_list else
           '<p class="empty">아직 요청이 없습니다. 처음 적어 보세요.</p>')
        + (f'<h3 class="sub2">끝난 것 <span>{len(_rq["완료"])}건</span></h3>'
           f'<ul class="reqs">{done_list}</ul>' if done_list else ""))

    # 재무 스크리닝 value·quality·turnaround 목록은 뺐다. 2026-09 재검증에서
    # value·quality 는 무작위와 같았고, turnaround 는 정의를 조금만 바꿔도 효과가
    # 사라졌다(research/screen_test·turn_test). 후보 규칙만 남긴다.
    # 내부자 매수 목록은 뺐다 — 자료가 45일치라 검증을 못 했고, 검증된 것 사이에
    # 검증 안 된 것이 있으면 안 된다(사용자). 자료·코드는 남겨 둔다.
    find_html = rec_html

    # ── 전체 표 ─────────────────────────────────────────
    rows = "".join(f'''
        <tr class="{level_row(r) if level_row(r) != "ok" else ""}">
          <td class="nm">{e(r["종목명"])}</td>
          <td class="mono">{badge_row(r)}</td>
          <td class="mono">{fmt(num(r.get("PBR")),2)}</td>
          <td class="mono">{fmt(num(r.get("거래대금억")),0,"억")}</td>
          <td class="mono">{fmt(num(r.get("기관20억")),0)}</td>
          <td class="mono">{fmt(num(r.get("외인20억")),0)}</td>
          <td class="why">{e(r.get("위험근거",""))}</td>
        </tr>''' for r in sorted(report, key=lambda x: (-(num(x.get("신호종류수"), 0) or 0), -(num(x.get("위험점수"), 0) or 0))))

    # 장 상태. 시각만 찍으면 토요일 밤에도 방금 받은 값처럼 보인다.
    st = market.state()
    mstat = st if market.live() else f"{st} · {market.last_trading_day():%m/%d} 종가"

    return TEMPLATE.format(
        now=datetime.now().strftime("%m/%d %H:%M"),
        mstat=e(mstat),
        mstat_cls=("on" if st == market.REGULAR else
                   "soon" if st in (market.AFTER, market.PRE) else ""),
        breadth=f"{breadth:.0f}%" if breadth is not None else "–",
        medmove=f"{med_move:+.0f}%" if med_move is not None else "–",
        indices=idx_html,
        brief=brief_html, brief_watch=brief_watch, risk_hold=risk_hold, risk_watch=risk_watch,
        n_hold=len(hold_cards),
        n_watch=len(watch_cards),
        n_all=len(report),
        holdings=holdings,
        watch=_watch_html or '<p class="empty">관심 종목 없음</p>',
        rows=rows,
        today=today_html,
        find=find_html, req=req_html, n_req=n_req,
        n_today=len(today_rows),
        n_find=n_cand,
    )


TEMPLATE = """<!doctype html>
<html lang="ko">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<meta name="color-scheme" content="light dark">
<title>주식 모니터</title>
<style>
/* ────────────────────────────────────────────────────────────────
   색은 한국 증시 관례를 따른다 — 빨강이 상승, 파랑이 하락.
   미국식(초록=상승)을 쓰면 매번 머릿속에서 뒤집어 읽어야 한다.

   그래서 위험 표시에는 빨강을 쓰지 않는다. 빨강이 이미 '올랐다'는
   뜻을 갖고 있어서, 같은 색으로 경고까지 하면 뒤섞인다.
   위험은 색이 아니라 형태로 — 칠해진 배지로 —— 구분한다.
   ──────────────────────────────────────────────────────────────── */
  :root {{
  /* 종이는 순회색이 아니라 아주 옅은 보랏빛을 섞는다. 완전한 무채색은
     차갑고 기계적으로 읽히고, 이 화면은 하루에도 몇 번씩 들여다보는 곳이다. */
  --paper:#F3F1F6; --card:#FFFFFF; --sunk:#FAF8FC;
  --ink:#1B1722; --body:#585167; --faint:#9891A6; --rule:#E7E2EC;
  --rise:#E04A3C; --fall:#2F6BD8;          /* 상승 / 하락 — 한국 증시 관례 */
  --alarm:#B0741C; --alarm-bg:#FBF0DA;
  --accent:#6C5A8C;                         /* 자두빛 — 빨강·파랑 어느 쪽과도 안 다툰다 */
  --r:14px; --r-sm:9px;                     /* 모서리 — 부드럽게, 그러나 일정하게 */
  --lift:0 1px 2px rgba(27,23,34,.05), 0 10px 24px -16px rgba(27,23,34,.28);
  --mono:ui-monospace,SFMono-Regular,"SF Mono",Menlo,monospace;
  --sans:Pretendard,'Apple SD Gothic Neo',system-ui,sans-serif;
}}
@media (prefers-color-scheme:dark) {{
  :root {{
    --paper:#141119; --card:#1E1926; --sunk:#251F2E;
    --ink:#F0ECF5; --body:#B2AABF; --faint:#7E7590; --rule:#302939;
    --rise:#FF8478; --fall:#7FB0FF;
    --alarm:#E5B463; --alarm-bg:#3B2F16;
    --accent:#BDA9DE;
    --lift:0 1px 2px rgba(0,0,0,.4), 0 10px 26px -16px rgba(0,0,0,.7);
  }}
}}
:root[data-theme="light"] {{
  --paper:#F3F1F6; --card:#FFFFFF; --sunk:#FAF8FC;
  --ink:#1B1722; --body:#585167; --faint:#9891A6; --rule:#E7E2EC;
  --rise:#E04A3C; --fall:#2F6BD8; --alarm:#B0741C; --alarm-bg:#FBF0DA;
  --accent:#6C5A8C;
  --lift:0 1px 2px rgba(27,23,34,.05), 0 10px 24px -16px rgba(27,23,34,.28);
}}
:root[data-theme="dark"] {{
  --paper:#141119; --card:#1E1926; --sunk:#251F2E;
  --ink:#F0ECF5; --body:#B2AABF; --faint:#7E7590; --rule:#302939;
  --rise:#FF8478; --fall:#7FB0FF; --alarm:#E5B463; --alarm-bg:#3B2F16;
  --accent:#BDA9DE;
  --lift:0 1px 2px rgba(0,0,0,.4), 0 10px 26px -16px rgba(0,0,0,.7);
}}

/* 옛 이름들을 새 이름에 이어 둔다(마크업을 건드리지 않기 위해) */
:root {{ --bg:var(--paper); --panel:var(--card); --panel2:var(--sunk);
  --up:var(--rise); --down:var(--fall);
  --crit:var(--rise); --warn:var(--alarm); --ok:var(--fall); }}

* {{ box-sizing:border-box; }}
html, body {{ overscroll-behavior-y:none; }}  /* 위아래로 튕기는 고무줄 효과를 막는다 */
body {{ margin:0; background:var(--paper); color:var(--ink); font-family:var(--sans);
  font-size:14.5px; line-height:1.6; -webkit-font-smoothing:antialiased;
  font-variant-numeric:tabular-nums;
  padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom); }}
.wrap {{ max-width:1000px; margin:0 auto; padding:14px 14px 60px; }}

/* 머리말 ─ 종이 위에 인쇄한 표제처럼, 굵은 괘선 하나로 본문과 나눈다 */
/* 자리를 고정한다. flex-wrap 은 내용 길이에 따라 줄바꿈이 생겼다 없어져서,
   장 시작 전(등락률 없음)과 장중에 '설정'·지수가 다른 자리에 놓였다.
   칸을 미리 정해 두면 값이 바뀌어도 자리는 그대로다. */
header.top {{ display:grid; grid-template-columns:1fr auto; align-items:start;
  gap:10px; padding-bottom:12px; }}
h1 {{ font-size:15.5px; margin:0; letter-spacing:-.02em; font-weight:700; }}
.meta {{ font-family:var(--mono); font-size:11px; color:var(--faint);
  display:grid; grid-template-columns:max-content max-content max-content;
  gap:6px 12px; align-items:start;
  /* 숫자마다 폭이 달라지면 그것만으로도 옆이 밀린다. 자릿수 고정 글꼴 */
  font-variant-numeric:tabular-nums; }}
.mkt {{ display:flex; flex-direction:column; gap:3px; align-items:flex-start;
  min-width:15.5em; }}
.meta .when {{ display:flex; gap:7px; align-items:center; min-width:10.5em; }}
/* 장 상태 ─ 열려 있을 때만 점이 숨을 쉰다. 닫혀 있으면 조용한 회색 */
/* '장중'·'장전'·'휴장' 은 글자 수가 달라 폭이 바뀐다. 넓은 쪽에 맞춘다 */
.mstat {{ display:inline-flex; gap:5px; align-items:center; font-weight:700;
  color:var(--faint); letter-spacing:-.01em; min-width:4.2em; }}
.mstat::before {{ content:""; width:6px; height:6px; border-radius:50%;
  background:currentColor; flex:none; }}
.mstat.on {{ color:var(--rise); }}
.mstat.on::before {{ animation:pulse 2.4s ease-in-out infinite; }}
.mstat.soon {{ color:var(--accent); }}
@keyframes pulse {{ 0%,100% {{ opacity:1; transform:scale(1); }}
  50% {{ opacity:.35; transform:scale(.8); }} }}
.meta .idx {{ white-space:nowrap; display:flex; gap:6px; align-items:baseline; }}
.meta .idx > i {{ font-style:normal; display:inline-block; min-width:2.6em; color:var(--faint); }}
.meta .idx .val {{ display:inline-block; min-width:5.4em; text-align:right; color:var(--ink); }}
.meta .idx b {{ display:inline-block; min-width:4.4em; text-align:right; font-weight:700; }}
.meta .idx em {{ font-style:normal; color:var(--faint); margin-left:2px;
  display:inline-block; min-width:6.4em; }}
/* 값이 없을 때 쓰는 빈 칸. 보이지는 않지만 자리는 그대로 차지한다 */
.meta .idx .blank {{ visibility:hidden; }}
.meta .idx .blank::before {{ content:"0"; }}
.meta .idx .sl2 {{ opacity:.5; margin:0 2px 0 1px; }}
.meta .idx.up b {{ color:var(--rise); }}
.meta .idx.down b {{ color:var(--fall); }}
.meta a.gear {{ color:var(--accent); text-decoration:none;
  border-bottom:1px solid currentColor; justify-self:end; white-space:nowrap; }}

/* 좁은 화면 — 줄바꿈을 하되 '내용에 따라' 가 아니라 '화면 폭에 따라' 한다.
   그래야 같은 기기에서는 늘 같은 모양이다. */
@media (max-width:640px) {{
  header.top {{ grid-template-columns:1fr; }}
  .meta {{ grid-template-columns:1fr max-content; }}
  .meta .when {{ grid-column:1; }}
  .meta .acts {{ grid-column:2; grid-row:1; }}
  .mkt {{ grid-column:1 / -1; }}
}}

/* 탭 ─ 밑줄만. 알약 버튼은 어느 화면에나 있는 모양이라 쓰지 않는다 */
/* 탭이 여섯 개가 되면서 가로로 넘겨 봐야 한다. 그런데 아래로 조금만
   내려가면 탭이 화면 밖으로 사라져서, 다른 탭으로 가려면 매번 맨 위까지
   올라와야 했다. 위에 붙여 둔다.
   배경을 칠하지 않으면 아래 카드가 탭을 통과해 비친다. */
/* 탭은 옆으로만 밀린다. 위아래로는 못 움직인다.
   앞서 미는 방향만 제한했는데도 흔들렸다. 진짜 원인은 한 상자가 두 가지를
   동시에 하고 있었다는 것 — 화면 위에 붙어 있으면서(sticky) 그 자신이
   옆으로 밀리는 스크롤 상자였다. iOS 는 이 조합에서 붙을 위치를 매 프레임
   다시 계산하다 한 박자씩 어긋나고, 그게 위아래 떨림으로 보인다.
   그래서 둘을 나눈다. 바깥(nav)은 붙어만 있고 절대 안 움직인다.
   안쪽(.tstrip)만 옆으로 밀린다. */
.acts {{ display:flex; gap:10px; align-items:center; justify-self:end;
  white-space:nowrap; }}
#rf, #bell {{ cursor:pointer; font:inherit; font-size:11px; color:var(--accent);
  background:none; border:0; border-bottom:1px solid currentColor; padding:0; }}
#bell {{ cursor:pointer; font:inherit; font-size:11px; color:var(--accent);
  background:none; border:0; border-bottom:1px solid currentColor;
  padding:0; }}
#bell[data-on="1"] {{ color:var(--faint); }}
nav.tabs {{ border-bottom:1px solid var(--rule); margin-bottom:20px;
  position:sticky; top:0; z-index:20; background:var(--paper);
  overflow:hidden;              /* 바깥은 스크롤 상자가 아니다 */
  touch-action:pan-x;
  /* wrap 의 좌우 여백(14px) 밖까지 배경을 늘린다. 안 그러면 양옆 틈으로
     아래 카드가 지나가는 게 보인다. */
  margin-left:-14px; margin-right:-14px;
  padding-left:14px; padding-right:14px; }}
nav.tabs .tstrip {{ display:flex; gap:0;
  overflow-x:auto; overflow-y:hidden;
  touch-action:pan-x; overscroll-behavior-x:contain;
  scrollbar-width:none; }}
nav.tabs .tstrip::-webkit-scrollbar {{ display:none; }}
nav.tabs a {{ -webkit-user-drag:none; -webkit-touch-callout:none;
  -webkit-user-select:none; user-select:none; }}
nav.tabs button {{ appearance:none; background:none; border:0; flex:none;
  border-bottom:2px solid transparent;
  padding:9px 13px 8px; font-family:var(--sans); font-size:12.5px; font-weight:600;
  color:var(--faint); cursor:pointer; white-space:nowrap; letter-spacing:-.01em; }}
nav.tabs button[aria-selected="true"] {{ color:var(--ink); border-bottom-color:var(--ink); }}
nav.tabs button:focus-visible {{ outline:2px solid var(--accent); outline-offset:-2px; }}
nav.tabs .n {{ font-family:var(--mono); font-size:10.5px; opacity:.6; margin-left:5px; font-weight:400; }}
section[hidden] {{ display:none; }}

/* ── 보유 ─────────────────────────────────────────────────────
   카드 왼쪽에 색 막대를 대는 방식은 쓰지 않는다. 어느 대시보드에나
   있는 모양이고, 막대 색으로 위험을 알리면 정작 급할 때 눈에 안 띈다.
   대신 이상이 있을 때만 종목명 옆에 칠해진 배지가 붙는다.  */
.hold {{ background:var(--card); border:1px solid var(--rule); border-radius:var(--r);
  padding:17px 18px 15px; margin-bottom:13px; box-shadow:var(--lift);
  transition:transform .18s ease, box-shadow .18s ease; }}
.hold:hover {{ transform:translateY(-2px);
  box-shadow:0 2px 4px rgba(27,23,34,.06), 0 16px 30px -18px rgba(27,23,34,.4); }}
.hold header {{ display:flex; justify-content:space-between; align-items:flex-start; gap:12px; }}
.hold h3 {{ margin:0; font-size:16.5px; letter-spacing:-.02em; font-weight:700;
  display:flex; align-items:center; gap:7px; }}
.sub {{ font-family:var(--mono); font-size:10.5px; color:var(--faint); letter-spacing:.02em; }}
a.cardlink {{ display:block; color:inherit; text-decoration:none; }}

/* 위험점수 — 숫자를 크게 두지 않는다. 정상일 때 큰 0 이 자리를 차지하고,
   정작 위험할 때와 생김새가 같아진다. 이상이 있을 때만 배지로 띄운다. */
.score-box {{ text-align:right; flex:none; }}
.score {{ display:inline-block; font-family:var(--sans); font-size:11.5px; font-weight:700;
  line-height:1; padding:6px 11px; border-radius:999px; background:var(--sunk);
  border:1px solid var(--rule); color:var(--faint);
  letter-spacing:-.01em; white-space:nowrap; }}
.hold.warn .score {{ background:var(--alarm-bg); border-color:var(--alarm); color:var(--alarm); }}
.hold.crit .score {{ background:var(--rise); border-color:var(--rise); color:var(--card); }}
.score-label {{ display:block; font-family:var(--mono); font-size:9px; color:var(--faint);
  letter-spacing:.08em; margin-top:4px; }}

/* 현재가 — 카드에서 가장 먼저 보이는 것 */
.pnow {{ flex:1; text-align:right; font-family:var(--mono); line-height:1.1; }}
.pnow .pv {{ display:block; font-size:20px; font-weight:700; letter-spacing:-.02em; }}
.pnow .pc {{ font-size:11.5px; color:var(--faint); }}
.pnow.up .pv, .pnow.up .pc {{ color:var(--rise); }}
.pnow.down .pv, .pnow.down .pc {{ color:var(--fall); }}
/* 날짜가 넘어간 값 ─ 색을 빼서 오늘 것이 아님을 드러낸다 */
.pnow.stale .pv {{ color:var(--ink); }}

/* 업종 대비 */
/* 내 수익률 ─ 카드에서 유일하게 '나'에 대한 줄이다. 시장 수치와 섞이지 않게
   바탕을 한 단 낮추고 오른쪽으로 몰아 둔다. 색은 한국 관례(빨강 상승) */
.gain {{ display:flex; align-items:baseline; justify-content:flex-end; gap:8px;
  margin:8px 0 0; padding:7px 10px; background:var(--sunk);
  border-radius:var(--r-sm); font-family:var(--mono); }}
.gain .gl {{ margin-right:auto; font-family:var(--sans); font-size:11px;
  color:var(--faint); letter-spacing:-.01em; }}
.gain b {{ font-size:14px; font-weight:700; letter-spacing:-.02em; }}
.gain .amt {{ font-size:12.5px; font-weight:600; }}
.gain .sub2 {{ font-size:10.5px; color:var(--faint); }}
.gain.up b, .gain.up .amt {{ color:var(--rise); }}
.gain.down b, .gain.down .amt {{ color:var(--fall); }}
.secline {{ font-family:var(--mono); font-size:11px; color:var(--faint);
  margin:8px 0 0; padding-top:8px; border-top:1px solid var(--rule);
  display:flex; gap:9px; align-items:baseline; flex-wrap:wrap; }}
.secline b {{ font-weight:700; color:var(--ink); }}
.secline .good {{ color:var(--rise); }}
.secline .bad {{ color:var(--fall); }}

/* 확인할 것 — 정상이면 아무것도 안 나온다. 없음이 곧 좋은 소식이다 */
li.hit {{ outline:2px solid var(--alarm); outline-offset:2px; border-radius:6px; }}
ul.alerts {{ list-style:none; margin:11px 0 0; padding:0;
  display:flex; flex-wrap:wrap; gap:5px; }}
ul.alerts li {{ font-size:11.5px; color:var(--alarm); background:var(--alarm-bg);
  padding:4px 10px; border-radius:999px; }}
.why {{ font-size:12.5px; color:var(--body); margin:9px 0 0; }}
.why.ok-why {{ color:var(--faint); font-size:11.5px; }}

/* 숫자 묶음 — 괘선으로만 나눈 표. 칸마다 배경을 깔지 않는다 */
.stats {{ display:grid; grid-template-columns:repeat(auto-fit,minmax(84px,1fr));
  border-top:1px solid var(--rule); margin-top:12px; }}
.stat {{ padding:9px 10px 8px 0; display:flex; flex-direction:column; gap:2px; }}
.sl {{ font-family:var(--mono); font-size:9px; color:var(--faint); letter-spacing:.07em; }}
.sv {{ font-family:var(--mono); font-size:14px; font-weight:700; letter-spacing:-.01em; }}
.sv i {{ font-style:normal; font-size:10px; font-weight:400; color:var(--faint); margin-left:2px; }}
.stat.bad .sv {{ color:var(--rise); }} .stat.mid .sv {{ color:var(--alarm); }}
.stat.good .sv {{ color:var(--fall); }}

.block {{ margin-top:10px; padding:9px 0 0; border-top:1px solid var(--rule); font-size:12.5px; }}
.block.bad .bt {{ color:var(--rise); }} .block.mid .bt {{ color:var(--alarm); }}
.bt {{ display:block; font-family:var(--mono); font-size:9.5px; color:var(--faint);
  letter-spacing:.07em; margin-bottom:4px; }}
.bv {{ color:var(--body); }}
ul.tl {{ list-style:none; margin:5px 0 0; padding:0; display:flex; flex-direction:column; gap:3px; }}
ul.tl li {{ font-size:12px; color:var(--body); }}
ul.tl li b {{ font-family:var(--mono); font-size:11px; color:var(--ink); }}
ul.tl li span {{ font-family:var(--mono); font-size:10px; color:var(--faint); }}
ul.tl li.run span {{ color:var(--fall); }} ul.tl li.unk span {{ color:var(--alarm); }}
ul.tl li.stop span {{ color:var(--rise); }}
.detail {{ display:block; margin-top:13px; padding-top:10px; border-top:1px solid var(--rule);
  font-size:12px; color:var(--accent); text-decoration:none; font-weight:700;
  letter-spacing:-.01em; }}
.detail:hover, .detail:focus-visible {{ text-decoration:underline; }}

/* 관심 */
.cards {{ display:grid; grid-template-columns:repeat(auto-fill,minmax(210px,1fr)); gap:8px; }}
.card {{ background:var(--card); border:1px solid var(--rule); border-radius:var(--r-sm);
  padding:13px 14px; display:flex; flex-direction:column; gap:4px; box-shadow:var(--lift); }}
.card.pending .sc {{ font-size:12.5px; font-weight:700; color:var(--body); }}
.card.pending .bits {{ color:var(--faint); }}
.card-top {{ display:flex; justify-content:space-between; align-items:baseline; gap:8px; }}
.nm {{ font-weight:700; letter-spacing:-.01em; }}
.sc {{ font-family:var(--sans); font-size:11px; font-weight:700; padding:4px 10px;
  border-radius:999px; background:var(--sunk); border:1px solid var(--rule);
  color:var(--faint); white-space:nowrap; letter-spacing:-.01em; }}
.card.warn .sc {{ background:var(--alarm-bg); border-color:var(--alarm); color:var(--alarm); }}
.card.crit .sc {{ background:var(--rise); border-color:var(--rise); color:var(--card); }}
.grp {{ font-family:var(--mono); font-size:10px; color:var(--faint); }}
.bits {{ font-size:12px; color:var(--body); }}
.card .why {{ font-size:11px; color:var(--faint); margin:0; }}

/* 신호 */
ul.sigs {{ list-style:none; margin:0; padding:0; display:flex; flex-direction:column;
  border:1px solid var(--rule); background:var(--card); border-radius:var(--r);
  overflow:hidden; box-shadow:var(--lift); }}
.sig {{ padding:10px 12px; border-bottom:1px solid var(--rule); }}
.sig:last-child {{ border-bottom:0; }}
.sig-head {{ display:flex; align-items:center; gap:7px; flex-wrap:wrap; }}
.dot {{ width:6px; height:6px; flex:none; background:var(--faint); }}
.sig.crit .dot {{ background:var(--rise); }} .sig.warn .dot {{ background:var(--alarm); }}
.sig.early .dot {{ background:var(--faint); }}
.sig a {{ color:var(--ink); font-weight:800; text-decoration:none; font-size:14px;
  letter-spacing:-.02em; }}
.sig a:hover, .sig a:focus-visible {{ color:var(--accent); text-decoration:underline; }}
.star {{ color:var(--accent); font-size:11px; }}
.sig time {{ font-family:var(--mono); font-size:10.5px; color:var(--faint); margin-left:auto; }}
.sig-title {{ font-size:12px; color:var(--body); padding-left:13px; margin-top:2px; }}
.chk-tag {{ font-size:11px; font-weight:700; padding:1px 7px; border-radius:99px;
  background:var(--sunk); color:var(--body); white-space:nowrap; }}
.chk-tag.bad {{ color:var(--rise); }} .chk-tag.good {{ color:var(--accent); }}
/* 해설 ─ '주요사항보고서(전환사채권발행결정)' 이 무슨 말인지를 바로 밑에 */
.why {{ margin:6px 0 0 13px; padding:7px 10px; background:var(--sunk); border-radius:8px;
  font-size:12px; color:var(--body); line-height:1.6; }}
.why b {{ display:inline-block; font-family:var(--mono); font-size:9.5px; font-weight:700;
  letter-spacing:.06em; padding:1px 7px; margin-right:7px; border-radius:999px;
  border:1px solid currentColor; color:var(--faint); vertical-align:1.5px; }}
.why span {{ display:block; margin-top:4px; font-size:11px; color:var(--faint); }}
.why.pos b {{ color:var(--rise); }}
.why.neg b {{ color:var(--fall); }}
.why.warn b {{ color:var(--warn); }}
.empty {{ background:var(--card); border:1px solid var(--rule); border-radius:var(--r);
  padding:18px; color:var(--faint); font-size:13px; }}

/* 표 */
.tbl {{ overflow-x:auto; border:1px solid var(--rule); background:var(--card);
  border-radius:var(--r); box-shadow:var(--lift); }}
table {{ border-collapse:collapse; width:100%; min-width:540px; font-size:12.5px; }}
th {{ font-family:var(--mono); font-size:9px; text-transform:uppercase; letter-spacing:.08em;
  color:var(--faint); text-align:left; padding:9px; border-bottom:1px solid var(--rule);
  white-space:nowrap; font-weight:400; }}
td {{ padding:8px 9px; border-bottom:1px solid var(--rule); color:var(--body); }}
tr:last-child td {{ border-bottom:0; }}
td.nm {{ color:var(--ink); font-weight:700; white-space:nowrap; }}
td.mono {{ font-family:var(--mono); text-align:right; white-space:nowrap; }}
td.why {{ font-size:10.5px; color:var(--faint); }}
tr.crit td.nm {{ color:var(--rise); }} tr.warn td.nm {{ color:var(--alarm); }}

.lead {{ font-size:13px; color:var(--body); margin:0 0 14px; }}
.lead b {{ color:var(--ink); }}
.sub2 {{ font-size:11px; margin:24px 0 5px; font-family:var(--mono);
  color:var(--faint); text-transform:uppercase; letter-spacing:.08em; }}
.sub2 span {{ opacity:.6; }}
.fdesc {{ font-size:11.5px; color:var(--faint); margin-bottom:9px; }}
.stale {{ color:var(--alarm); font-weight:700; }}

/* 요청사항 ─ 목록이 아니라 '몇 명이 원하나' 가 먼저 보이게 */
.rform {{ display:flex; gap:8px; align-items:flex-start; margin:10px 0 16px; }}
.rform textarea {{ flex:1; font-family:var(--sans); font-size:14px; padding:9px 10px;
  border:1px solid var(--rule); border-radius:var(--r-sm); background:var(--panel);
  color:var(--ink); resize:vertical; }}
.rform textarea:focus {{ outline:2px solid var(--accent); outline-offset:-1px; }}
.rform button {{ flex:none; font-family:var(--sans); font-size:13px; font-weight:600;
  padding:10px 16px; border:0; border-radius:var(--r-sm);
  background:var(--accent); color:var(--paper); cursor:pointer; }}
ul.reqs {{ list-style:none; margin:0 0 18px; padding:0;
  display:flex; flex-direction:column; gap:1px; background:var(--rule);
  border:1px solid var(--rule); border-radius:var(--r-sm); overflow:hidden; }}
ul.reqs li {{ background:var(--panel); padding:10px 12px; }}
ul.reqs li.done {{ opacity:.55; }}
.rh {{ display:flex; gap:9px; align-items:flex-start; }}
.rt {{ flex:1; font-size:13.5px; color:var(--ink); }}
.rwho {{ color:var(--accent); font-weight:700; margin-right:5px; }}
.rme {{ flex:none; font-family:var(--mono); font-size:11px; color:var(--accent);
  font-weight:700; padding:10px 0 0; white-space:nowrap; }}
.rv button {{ flex:none; font-family:var(--sans); font-size:11px; font-weight:700;
  padding:4px 9px; border:1px solid var(--rule); border-radius:999px;
  background:none; color:var(--faint); cursor:pointer; white-space:nowrap; }}
.rv button.on {{ background:var(--accent); color:var(--paper); border-color:var(--accent); }}
.rx button {{ background:none; border:0; color:var(--rule); font-size:15px;
  cursor:pointer; padding:0 2px; line-height:1; }}
.rx button:hover {{ color:var(--fall); }}
.rm {{ font-family:var(--mono); font-size:10.5px; color:var(--faint); margin-top:5px; }}
.rst {{ font-weight:700; }}
.rs {{ display:flex; gap:2px; margin-top:6px; }}
.rs button {{ font-family:var(--sans); font-size:10.5px; padding:3px 8px;
  border:1px solid var(--rule); background:none; color:var(--faint); cursor:pointer; }}
.rs button.on {{ background:var(--ink); color:var(--paper); border-color:var(--ink); }}
.rform, ul.reqs, .rs {{ max-width:100%; }}

/* 보유 종목에 있었던 일 — 보유 탭 맨 위. 종목별로 묶는다.
   종목마다 상자를 따로 두었더니 테두리·여백이 겹쳐 화면을 너무 차지했다.
   상자는 하나로 두고 종목 이름은 얇은 줄로만 구분한다.
   한 번은 반대로 너무 줄여서 읽기 힘들었다 — 다른 카드(.mv/.md)와 같은
   크기로 맞춘다. 이 화면에서 글자만 혼자 작으면 그것도 어색하다. */
.brief{{margin:0 0 20px;border:1px solid var(--rule);border-radius:var(--r);
background:var(--card);overflow:hidden}}
.bstock + .bstock h4{{border-top:1px solid var(--rule)}}
.bstock h4{{margin:0;padding:6px 12px;font-size:12px;font-weight:800;
letter-spacing:-.02em;color:var(--faint);background:var(--paper);
display:flex;gap:7px;align-items:baseline}}
.bstock ul{{list-style:none;margin:0;padding:0}}
.bstock li{{display:flex;gap:9px;align-items:baseline;padding:8px 12px;
font-size:12.5px;line-height:1.45}}
.bstock time{{font-family:var(--mono);font-size:11px;color:var(--faint);
min-width:3.1em}}
.bstock .bt{{color:var(--body);min-width:9em;max-width:56%;font-weight:700}}
.bstock .bf{{color:var(--faint);flex:1 1 8em;min-width:8em;font-size:12px}}
.bstock li.pos .bt{{color:var(--rise)}}
.bstock li.neg .bt{{color:var(--fall)}}
.bstock li.warn .bt{{color:var(--alarm)}}

ul.movers, ul.finds {{ list-style:none; margin:0; padding:0; display:flex;
  flex-direction:column; border:1px solid var(--rule); background:var(--card);
  border-radius:var(--r); overflow:hidden; box-shadow:var(--lift); }}
.mv {{ padding:10px 12px; border-bottom:1px solid var(--rule); }}
ul.movers .mv:last-child {{ border-bottom:0; }}
.mh {{ display:flex; align-items:baseline; gap:9px; }}
.mn {{ font-weight:800; font-size:14px; letter-spacing:-.02em; }}
.mc {{ font-family:var(--mono); font-size:13.5px; font-weight:700; }}
.mc.up {{ color:var(--rise); }} .mc.down {{ color:var(--fall); }}
.mp {{ font-family:var(--mono); font-size:11.5px; color:var(--faint); margin-left:auto; }}
.mw {{ font-size:11.5px; color:var(--alarm); margin-top:4px; }}
.mv.risky .mw::before {{ content:"⚠ "; }}
.md {{ font-size:12px; color:var(--body); margin-top:3px; }}
.md a {{ color:var(--accent); text-decoration:none; }}
.md a:hover {{ text-decoration:underline; }}
.md .none {{ color:var(--faint); }}
.md .dg {{ color:var(--alarm); }}
.more2 {{ color:var(--faint); font-size:11px; }}
ul.reasons {{ list-style:none; margin:7px 0 0; padding:0; display:flex;
  flex-direction:column; gap:6px; }}
.rz {{ font-size:12px; line-height:1.45; padding-left:9px; border-left:1px solid var(--rule); }}
.rz.disc {{ border-left-color:var(--accent); }}
.rz .tag {{ font-family:var(--mono); font-size:9px; color:var(--faint);
  border:1px solid var(--rule); padding:1px 4px; margin-right:5px;
  letter-spacing:.06em; text-transform:uppercase; }}
.rz.disc .tag {{ color:var(--accent); border-color:var(--accent); }}
.rz a {{ color:var(--ink); text-decoration:none; }}
.rz a:hover {{ color:var(--accent); text-decoration:underline; }}
.rd {{ font-family:var(--mono); font-size:10.5px; color:var(--faint); margin-top:3px; }}

.finds li {{ padding:10px 12px; border-bottom:1px solid var(--rule); }}
ul.finds li:last-child {{ border-bottom:0; }}
.fh {{ display:flex; align-items:center; gap:8px; }}
.fn {{ font-weight:800; font-size:14px; letter-spacing:-.02em; }}
.addwrap {{ margin-left:auto; display:flex; gap:4px; flex:none; }}
form.add {{ margin:0; }}
form.add button {{ background:var(--sunk); border:1px solid var(--rule); color:var(--accent);
  font-size:15px; width:28px; height:28px; padding:0; cursor:pointer; border-radius:999px;
  line-height:1; font-family:var(--sans); font-weight:700;
  transition:background .15s ease, color .15s ease, transform .15s ease; }}
form.add button:hover {{ background:var(--accent); color:var(--card);
  border-color:var(--accent); transform:scale(1.08); }}
.mh .addwrap {{ margin-left:8px; }}
.fm {{ font-family:var(--mono); font-size:11px; color:var(--faint); margin-top:4px; }}
.fscore {{ font-family:var(--mono); font-size:13px; font-weight:700; min-width:34px; }}
.finds li.good .fscore {{ color:var(--fall); }}
.finds li.bad {{ opacity:.62; }}
.finds li.bad .fscore {{ color:var(--rise); }}
.fp {{ font-size:11.5px; color:var(--fall); margin-top:4px; }}
/* 장외 위주라 '확신 매수' 로 읽으면 안 되는 건 따로 표시한다 */
.fw {{ font-size:11.5px; color:var(--alarm); background:var(--alarm-bg);
  padding:5px 8px; border-radius:var(--r-sm); margin-top:5px; }}
.fmi {{ font-size:11.5px; color:var(--rise); margin-top:3px; }}
.fnews {{ font-size:11px; color:var(--faint); margin-top:4px; }}

/* 추천 — 근거는 배지로, 측정한 기대치는 한 줄로 */
.rstory {{ font-size:13px; line-height:1.5; margin-top:5px; }}
.picks .fscore {{ color:var(--accent); min-width:22px; }}
.pr {{ font-family:var(--mono); font-size:12.5px; font-weight:700; flex:none; }}
.pr.up {{ color:var(--rise); }} .pr.dn {{ color:var(--fall); }}
ol.rules {{ margin:0 0 6px; padding-left:20px; font-size:12.5px; line-height:1.7; color:var(--body); }}
ol.rules b {{ color:var(--ink); margin-right:4px; }}
.pbig {{ font-family:var(--mono); font-size:20px; font-weight:700; margin-top:4px; }}
/* 가상 성적표 그래프 — 색은 테마 변수로 */
.btwrap {{ overflow-x:auto; margin-top:6px; }}
.btsvg {{ width:100%; min-width:320px; height:auto; display:block; }}
.btsvg polyline {{ fill:none; stroke-width:1.6; stroke-linejoin:round; }}
.btsvg .bt-a {{ stroke:var(--accent); stroke-width:2.6; }}
.btsvg .bt-c {{ stroke:var(--ink); opacity:.55; }}
.btsvg .bt-k {{ stroke:var(--rise); stroke-dasharray:5 3; }}
.btsvg .bt-q {{ stroke:var(--fall); stroke-dasharray:2 3; }}
.btsvg .bt-zero {{ stroke:var(--rule); }}
.btsvg .bt-cut {{ stroke:var(--faint); stroke-dasharray:3 3; }}
.btsvg text {{ font-family:var(--mono); font-size:10px; fill:var(--faint); }}
.btsvg .bt-at {{ fill:var(--accent); font-weight:700; }}
.btlegend {{ display:flex; flex-wrap:wrap; gap:4px 12px; font-family:var(--mono); font-size:11px; margin:4px 0 6px; }}
.btl.bt-at {{ color:var(--accent); font-weight:700; }} .btl.bt-ct {{ color:var(--ink); opacity:.7; }}
.btl.bt-kt {{ color:var(--rise); }} .btl.bt-qt {{ color:var(--fall); }}
.rec .tag {{ font-family:var(--mono); font-size:9.5px; border:1px solid var(--rule);
  border-radius:999px; padding:1px 7px; color:var(--faint); flex:none; }}
.rec li.buy .tag {{ color:var(--accent); border-color:var(--accent); }}
.rexp {{ font-family:var(--mono); font-size:10.5px; color:var(--faint); margin-top:4px; }}
.rrec {{ width:100%; min-width:0; border-collapse:collapse; font-family:var(--mono);
  font-size:11px; margin-top:8px; }}
.rrec th, .rrec td {{ text-align:right; padding:5px 6px;
  border-bottom:1px solid var(--rule); }}
.rrec th:first-child, .rrec td:first-child {{ text-align:left; }}
.rrec td.rn, .rrec th:nth-child(2) {{ text-align:left; font-family:inherit; }}
.rrec .rk {{ color:var(--faint); font-size:10.5px; }}
.tscroll {{ overflow-x:auto; max-width:100%; }}
/* 어느 칸이 넘쳐도 화면 전체가 옆으로 밀리지 않게 — clip 은 sticky 머리를 안 깬다 */
html, body {{ overflow-x:clip; }}
.rrec th {{ color:var(--faint); font-weight:600; }}

footer {{ margin-top:30px; padding-top:12px; border-top:1px solid var(--rule);
  font-size:10.5px; color:var(--faint); font-family:var(--mono); line-height:1.9; }}
/* 미니 차트 — 눈금 없이 모양만. 끝점에만 작은 점을 찍어 '지금'을 표시한다 */
.sparkwrap {{ display:flex; align-items:center; gap:8px; margin-top:10px; }}
.spark {{ display:block; overflow:visible; }}
.spark polyline {{ fill:none; stroke-width:1.6; vector-effect:non-scaling-stroke;
  stroke-linejoin:round; stroke-linecap:round; }}
.spark polygon {{ stroke:none; opacity:.13; }}
/* 색을 안 쓴다. 카드에서 빨강·파랑은 '오늘' 하나만 말한다 */
.spark polyline, .spark circle {{ stroke:var(--faint); fill:var(--faint); }}
.spark polygon {{ fill:var(--faint); }}
.spark circle {{ stroke:none; }}
.sparklabel {{ font-family:var(--mono); font-size:9px; color:var(--faint); letter-spacing:.08em; }}

/* 보유 탭 요약 한 줄 + 카드 안 신호 (11-06) */
.hsum {{ display:flex; flex-wrap:wrap; gap:8px; margin:0 0 6px; }}
.hsum span {{ font-size:12.5px; color:var(--body); background:var(--card); border:1px solid var(--rule);
  border-radius:999px; padding:5px 12px; }}
.hsum b {{ font-family:var(--mono); color:var(--ink); }}
.hsum .bad {{ background:var(--alarm-bg); border-color:var(--alarm); color:var(--alarm); }}
.hsum .bad b {{ color:var(--alarm); }}
.hrisk {{ margin:4px 0 2px; font-size:12.5px; color:var(--alarm); }}
.hnote {{ font-size:11.5px; color:var(--faint); margin:0 0 16px; line-height:1.5; }}
.csigs {{ display:flex; flex-direction:column; gap:6px; margin:12px 0 4px; }}
.csig {{ font-size:12px; line-height:1.5; color:var(--body); }}
.csig.risk {{ padding:7px 10px; border-radius:var(--r-sm); background:var(--alarm-bg);
  color:var(--alarm); }}
.csig.risk.crit {{ background:var(--rise); color:var(--card); }}
.csig.risk .n {{ opacity:.8; font-family:var(--mono); font-size:11px; }}
.cbrief {{ border:1px solid var(--rule); border-radius:var(--r-sm); overflow:hidden; background:var(--sunk); }}
.cbh {{ font-size:11px; font-weight:700; color:var(--faint); padding:6px 10px 2px; }}

/* ── 11-06 다듬기 ───────────────────────────────────────────────
   고정폭 글꼴은 '숫자'에만 쓴다. 한글 제목·라벨까지 고정폭이면 글자가 듬성듬성
   벌어져 읽는 속도가 떨어졌다(공시 제목·'보유 종목에 있었던 일'·지표 이름). */
.sub2 {{ font-family:var(--sans); font-size:12.5px; font-weight:700; letter-spacing:-.01em;
  color:var(--body); text-transform:none; }}
.bstock .bt {{ font-family:var(--sans); letter-spacing:-.01em; }}
.sl {{ font-family:var(--sans); font-size:10.5px; letter-spacing:-.01em;
  white-space:nowrap; overflow:hidden; text-overflow:ellipsis; }}
/* 위험 목록 안내 문장이 위 카드에 붙어 있었다 */
p.lead {{ margin-top:14px; }}
/* 머리말 버튼 — 밑줄 글자만으로는 손가락으로 누르기 작았다(높이 ~16px) */
#rf, #bell, .meta a.gear {{ padding:7px 0 1px; margin:-7px 0 -1px; }}
/* 폰: 공시 한 줄이 '날짜 | 제목 | 요약' 세 칸으로 쪼개져 칸마다 두세 줄씩 접혔다.
   날짜+제목을 한 줄, 요약은 그 아래 전체 폭으로 내린다. */
@media (max-width:640px) {{
  .bstock li {{ flex-wrap:wrap; row-gap:3px; }}
  .bstock .bt {{ flex:1 1 0; min-width:0; max-width:none; }}
  .bstock .bf {{ flex:1 0 100%; min-width:0; padding-left:calc(3.1em + 9px); }}
  /* 지표 4칸이 3+1 로 어긋났다(공매도 잔고 혼자 둘째 줄). 2×2 로 맞춘다 */
  .stats {{ grid-template-columns:repeat(2,minmax(0,1fr)); }}
}}

/* ── 11-06 정리 2 — 색 두 가지·카드는 접어서·선 대신 여백 ───────────
   색은 두 뜻에만: 빨강/파랑 = 가격 오르내림, 호박색 = 위험.
   카드는 처음에 '이름·가격·왜 봐야 하나·내 수익률'만. 나머지는 '자세히'.
   간격은 4·8·12·16, 글자는 20·15·13·11 네 단계. */
.hold {{ padding:16px; margin-bottom:12px; }}
.hold h3 {{ font-size:15px; }}
.score-label {{ display:none; }}
.hold.crit .score, .card.crit .sc {{ background:var(--alarm); border-color:var(--alarm); color:var(--card); }}
.csum {{ margin:8px 0 0; font-size:13px; line-height:1.45; color:var(--body); }}
.csum.flag {{ color:var(--alarm); font-weight:600; }}
.csum.flag::before {{ content:""; display:inline-block; width:6px; height:6px; border-radius:50%;
  background:var(--alarm); margin-right:8px; vertical-align:2px; }}
.gain {{ background:none; padding:0; margin:8px 0 0; justify-content:flex-start; gap:8px; }}
.gain .gl {{ margin-right:0; }}
.gain b {{ font-size:13px; }}
.gain .sub2 {{ margin:0; font-size:11px; font-weight:400; color:var(--faint); }}
details.cmore {{ margin-top:12px; }}
details.cmore > summary {{ list-style:none; cursor:pointer; display:flex; align-items:center;
  gap:8px; font-size:11px; color:var(--faint); padding:4px 0; -webkit-tap-highlight-color:transparent; }}
details.cmore > summary::-webkit-details-marker {{ display:none; }}
details.cmore > summary .cm-l {{ color:var(--accent); font-weight:700; font-size:12px; }}
details.cmore > summary .cm-l::after {{ content:"▾"; display:inline-block; margin-left:4px;
  transition:transform .15s ease; }}
details.cmore[open] > summary .cm-l::after {{ transform:rotate(180deg); }}
details.cmore[open] > summary .cm-l {{ font-size:0; }}
details.cmore[open] > summary .cm-l::before {{ content:"접기"; font-size:12px; }}
details.cmore[open] > summary .cm-l::after {{ font-size:12px; }}
details.cmore > summary .cm-n::before {{ content:"·"; margin-right:8px; }}
/* 펼친 안쪽: 괘선을 걷고 여백으로만 나눈다 */
.csigs {{ margin:8px 0 0; gap:8px; }}
.csig.risk.crit {{ background:var(--alarm); color:var(--card); }}
.chk-tag {{ background:none; border:1px solid var(--rule); color:var(--body); font-weight:600; }}
.chk-tag.bad {{ border-color:var(--alarm); color:var(--alarm); }}
.chk-tag.good {{ color:var(--body); }}
.cbrief {{ border:0; background:var(--sunk); }}
.bstock .cbh {{ padding:8px 12px 0; }}
.cbrief.bstock li {{ border:0; padding:6px 12px; }}
.bstock li.pos .bt, .bstock li.neg .bt, .bstock li.warn .bt {{ color:var(--ink); }}
.bstock li .bt::before {{ content:""; display:inline-block; width:6px; height:6px; border-radius:50%;
  background:var(--rule); margin-right:8px; vertical-align:2px; }}
.bstock li.pos .bt::before {{ background:var(--rise); }}
.bstock li.neg .bt::before {{ background:var(--fall); }}
.bstock li.warn .bt::before {{ background:var(--alarm); }}
.secline {{ border-top:0; padding-top:0; margin-top:12px; }}
.stats {{ border-top:0; margin-top:12px; background:var(--sunk); border-radius:var(--r-sm);
  padding:4px 12px; }}
.stat.bad .sv {{ color:var(--alarm); }}
.stat.good .sv {{ color:var(--ink); }}
ul.alerts {{ margin-top:12px; gap:4px; }}
ul.alerts li {{ background:none; border:1px solid var(--rule); color:var(--body); padding:3px 10px; font-size:11px; }}
.why.ok-why {{ margin:12px 0 0; padding:0; background:none; }}
.detail {{ border-top:0; padding-top:0; margin-top:12px; }}

/* ── 11-07 정리 3 — 글씨체 하나·글자 크기 네 단계·호박색은 위험에만 ─────────
   고정폭(SF Mono)을 다 걷는다. 한글 본문(Pretendard) 옆에 고정폭 숫자·날짜가 섞이면
   기계 출력처럼 읽혔다. 자릿수 맞춤은 Pretendard 의 고정폭 숫자(tnum)로 한다.
   크기: 20 가격 · 15 종목명·제목 · 13 본문 · 11 보조. 굵기: 700 / 600 / 400. */
:root {{ --mono:var(--sans); }}
body {{ font-feature-settings:"tnum" 1, "ss06" 1; }}
.sub, .grp, .sl, .sparklabel, .score-label, .meta, footer, nav.tabs .n,
.bstock time, .sig time, .rz .tag, .cyl {{ letter-spacing:0; }}
.sub {{ font-size:11px; }}
.pnow .pv {{ font-size:20px; letter-spacing:-.03em; }}
.pnow .pc {{ font-size:11px; font-weight:600; }}
.sv {{ font-size:15px; letter-spacing:-.02em; }}
/* 머리말 — 제목은 조금 크게, 버튼은 밑줄 글자 대신 작은 알약 */
h1 {{ font-size:18px; letter-spacing:-.03em; }}
.meta {{ font-size:11.5px; }}
.meta .idx .val {{ font-weight:600; }}
#rf, #bell, .meta a.gear {{ border:1px solid var(--rule); border-radius:999px; padding:5px 11px;
  margin:0; font-size:11.5px; font-weight:600; color:var(--body); background:var(--card);
  line-height:1.2; text-decoration:none; }}
#rf:hover, #bell:hover, .meta a.gear:hover {{ color:var(--accent); border-color:var(--accent); }}
.acts {{ gap:6px; }}
.meta .when {{ white-space:nowrap; }}
/* 폰: 알약 세 개가 시각 줄을 두 줄로 밀었다 → 버튼은 제목 줄 오른쪽으로 올린다 */
@media (max-width:640px) {{
  header.top {{ position:relative; }}
  .meta {{ grid-template-columns:1fr; }}
  .meta .acts {{ position:absolute; top:-2px; right:0; grid-column:auto; grid-row:auto; }}
}}
/* 탭 — 고른 탭은 자두빛 밑줄, 숫자는 작은 회색 */
nav.tabs button {{ font-size:13px; padding:10px 12px 9px; }}
nav.tabs button[aria-selected="true"] {{ border-bottom-color:var(--accent); font-weight:700; }}
nav.tabs .n {{ font-size:11px; font-weight:600; opacity:.55; margin-left:4px; }}
/* 소제목 — 회색 대문자 고정폭 대신 굵은 본문 글씨 */
.sub2 {{ font-size:13px; font-weight:700; color:var(--ink); margin:24px 0 8px; }}
.sub2 span, .sub2 .n {{ font-weight:400; color:var(--faint); opacity:1; font-size:11px; }}
.fdesc {{ font-size:12px; line-height:1.55; }}
.lead {{ font-size:13px; line-height:1.55; }}
/* 위험 문장은 숫자만 호박색, 문장은 본문색 */
.hrisk {{ color:var(--body); }}
.hrisk b {{ color:var(--alarm); }}
/* '확인할 점'·추천 주의문은 위험이 아니라 읽을거리 — 호박색 상자 대신 옅은 바탕 */
.fw {{ background:var(--sunk); color:var(--body); border:0; }}
/* 오늘 탭 — 공시/뉴스 표시는 작은 알약, 왼쪽 괘선은 걷는다 */
.rz {{ border-left:0; padding-left:0; }}
.rz .tag {{ font-size:10px; font-weight:700; border-radius:999px; padding:1px 7px; margin-right:6px; }}
.mv {{ padding:12px 16px; }}
.mh .mn {{ font-size:15px; }}
/* 넓은 화면: 카드를 두 줄로. 한 줄로 늘이면 이름과 가격 사이가 텅 빈다 */
.hgrid {{ display:grid; grid-template-columns:1fr; gap:12px; align-items:start; }}
.hgrid .hold {{ margin-bottom:0; }}
@media (min-width:860px) {{ .hgrid {{ grid-template-columns:1fr 1fr; }} }}
/* 설명 글은 화면에 안 띄운다(11-07 사용자: 주석이 많다 · 설명 단추도 필요 없다).
   글은 HTML 에 남겨 둔다 — 점검(smoke)이 문구로 화면 내용을 확인한다. */
.fdesc, .note {{ display:none; }}
.hsum {{ margin-bottom:16px; }}
#rf, #bell, .meta a.gear {{ border:1px solid var(--rule); border-radius:999px; padding:5px 11px;
  margin:0; font-size:11.5px; font-weight:600; color:var(--body); background:var(--card); line-height:1.2; }}
/* 맨 아래 설명 */
footer {{ font-size:11px; line-height:1.75; max-width:62ch; }}

@media (prefers-reduced-motion:reduce) {{
  * {{ transition:none !important; animation:none !important; }}
  .hold:hover {{ transform:none; }}
}}
</style>
</head>
<body>
<div class="wrap">

  <header class="top">
    <h1>주식 모니터</h1>
    <div class="meta">
      <span class="when">{now}<span class="mstat {mstat_cls}">{mstat}</span></span>
      <div class="mkt">{indices}</div>
      <div class="acts"><button id="rf" title="새로고침">새로고침</button>
        <button id="bell" hidden>알림 받기</button>
        <a href="/settings" class="gear" title="설정">설정</a></div></div>
  </header>

  <nav class="tabs">
   <div class="tstrip" role="tablist">
    <button role="tab" aria-selected="true"  data-tab="hold">보유<span class="n">{n_hold}</span></button>
    <button role="tab" aria-selected="false" data-tab="watch">관심<span class="n">{n_watch}</span></button>
    <button role="tab" aria-selected="false" data-tab="today">오늘<span class="n">{n_today}</span></button>
    <button role="tab" aria-selected="false" data-tab="find">후보<span class="n">{n_find}</span></button>
    <button role="tab" aria-selected="false" data-tab="req">요청사항<span class="n">{n_req}</span></button>
   </div>
  </nav>

  <section id="hold">{risk_hold}{brief}{holdings}</section>

  <section id="watch" hidden>{risk_watch}{brief_watch}{watch}</section>

  <section id="today" hidden>{today}</section>

  <section id="find" hidden>{find}</section>

  <section id="req" hidden>{req}</section>

  <footer class="note">
    카드 배지 하나 = 세 잣대 중 가장 나쁜 쪽. <b>위험</b> 상폐 위험 신호 3종류+ 또는 상폐 사유·경고 공시(불성실공시·관리종목·횡령 등) ·
    <b>주의</b> 상폐 위험 신호 2종류 또는 검증된 주가 신호(공시 경고 2종류+·물량) · 그 밖은 정상(자금조달 잦음 같은 약한 것은 회색 '참고').<br>
    검증: 상폐 6개월 전 시점에서 민감도 80% · 정상 종목 오탐 30.8%.<br>
    상폐는 드문 일이라(연 1% 안팎) <b>경보가 떠도 실제 상폐는 3% 안팎</b>이다.
    거르는 체로 쓰고, 20%는 아예 놓친다는 것도 같이 기억할 것.
  </footer>

</div>
<script>
(function () {{
  // 바탕화면 앱에는 브라우저 주소창이 없어 새로고침할 방법이 없다. 그래서
  // 앱을 껐다 켜는 수밖에 없었다. 단추를 둔다.
  //
  // 처음에는 캐시를 통째로 지우고 다시 열었다. 그랬더니 한 번씩 화면이
  // 멈췄다 — 지운 직후 폰이 잠깐 끊기면 되돌아갈 캐시가 없어 아무것도 못
  // 그린다. 앱을 껐다 켜야 돌아왔다.
  //
  // 이제 화면은 서비스워커가 새것을 먼저 받아 오므로(2초 기다림) 그냥 다시
  // 열면 된다. 캐시를 지울 이유가 없다.
  var rf = document.getElementById('rf');
  if (rf) rf.addEventListener('click', function () {{
    rf.textContent = '…';
    // 주소에 ?r=시각 을 붙일까 했는데, 그러면 새로고침할 때마다 캐시에
    // 새 항목이 하나씩 쌓인다. 화면은 어차피 새것을 먼저 받아 오므로
    // 그냥 다시 열면 된다.
    location.reload();
  }});
}})();

(function () {{
  // 폰 알림. 아이폰은 '홈 화면에 추가' 한 상태에서만 구독이 만들어진다
  // (iOS 16.4+). 안 되는 환경에서는 단추 자체를 안 보여 준다 —
  // 눌러도 아무 일이 없으면 고장 난 줄 안다.
  var bell = document.getElementById('bell');
  var can = bell && 'serviceWorker' in navigator && 'PushManager' in window
            && 'Notification' in window;
  if (!can) return;              // 못 하는 환경에서는 단추를 아예 숨겨 둔다
  {{
    bell.hidden = false;
    navigator.serviceWorker.ready.then(function (reg) {{
      return reg.pushManager.getSubscription();
    }}).then(function (sub) {{
      if (sub) {{ bell.textContent = '알림 켜짐'; bell.dataset.on = '1'; }}
    }}).catch(function () {{}});

    bell.addEventListener('click', function () {{
      if (bell.dataset.on === '1') {{
        navigator.serviceWorker.ready.then(function (reg) {{
          return reg.pushManager.getSubscription();
        }}).then(function (sub) {{
          if (!sub) return;
          var ep = sub.endpoint;
          return sub.unsubscribe().then(function () {{
            return fetch('/push', {{method: 'POST', body: JSON.stringify(
              {{unsubscribe: true, endpoint: ep}})}});
          }});
        }}).then(function () {{
          bell.textContent = '알림 받기'; bell.dataset.on = '';
        }});
        return;
      }}
      bell.textContent = '…';
      Notification.requestPermission().then(function (perm) {{
        if (perm !== 'granted') {{
          bell.textContent = '알림 거부됨';
          return;
        }}
        return fetch('/push/key').then(function (r) {{ return r.json(); }})
          .then(function (j) {{
            if (!j.key) throw new Error('키 없음');
            return navigator.serviceWorker.ready.then(function (reg) {{
              return reg.pushManager.subscribe({{
                userVisibleOnly: true,
                applicationServerKey: b64(j.key)
              }});
            }});
          }})
          .then(function (sub) {{
            return fetch('/push', {{method: 'POST', body: JSON.stringify(sub)}});
          }})
          .then(function () {{
            bell.textContent = '알림 켜짐'; bell.dataset.on = '1';
          }});
      }}).catch(function () {{ bell.textContent = '알림 실패'; }});
    }});

    function b64(s) {{
      var pad = '='.repeat((4 - s.length % 4) % 4);
      var raw = atob((s + pad).replace(/-/g, '+').replace(/_/g, '/'));
      var out = new Uint8Array(raw.length);
      for (var i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i);
      return out;
    }}
  }}
}})();

(function () {{
  var tabs = document.querySelectorAll('nav.tabs button');
  var panes = {{}};
  tabs.forEach(function (b) {{ panes[b.dataset.tab] = document.getElementById(b.dataset.tab); }});
  function show(key) {{
    tabs.forEach(function (b) {{
      var on = b.dataset.tab === key;
      b.setAttribute('aria-selected', on ? 'true' : 'false');
      panes[b.dataset.tab].hidden = !on;
    }});
    try {{ localStorage.setItem('tab', key); }} catch (e) {{}}
  }}
  tabs.forEach(function (b) {{ b.addEventListener('click', function () {{ show(b.dataset.tab); }}); }});
  try {{
    var saved = localStorage.getItem('tab');
    if (saved && panes[saved]) show(saved);
  }} catch (e) {{}}
}})();
</script>
</body>
</html>
"""


CANDLE_DAYS = 60          # 약 3개월. 더 넣으면 봉이 실처럼 얇아져 못 읽는다


def candles(bars: list[dict], w: int = 620, h: int = 230, hv: int = 52) -> str:
    """일봉 차트. 외부 라이브러리 없이 SVG 로 직접 그린다.

    카드의 스파크라인은 '모양' 만 보는 것이라 종가만 쓴다. 여기서는 하루 안에서
    어디까지 올랐다 내렸는지(고가·저가)와 시가 대비 방향을 봐야 하므로 봉으로
    그린다. 색은 한국 증시 관례대로 오르면 빨강, 내리면 파랑이다.

    눈금은 최고·최저·현재 세 개만 둔다. 촘촘한 격자는 읽는 데 도움이 안 되고
    작은 화면에서 봉을 덮는다.
    """
    bars = [b for b in bars if b.get("h") and b.get("l")][-CANDLE_DAYS:]
    if len(bars) < 5:
        return ""
    hi = max(b["h"] for b in bars)
    lo = min(b["l"] for b in bars)
    if hi <= lo:
        return ""
    vmax = max((b.get("v") or 0) for b in bars) or 1
    pad_l, pad_r, pad_t, pad_b = 4, 52, 8, 16
    iw = w - pad_l - pad_r
    step = iw / len(bars)
    bw = max(2.2, min(9.0, step * 0.66))

    def y(px):                       # 가격 → 화면 세로 위치
        return pad_t + (hi - px) / (hi - lo) * (h - pad_t - pad_b)

    body, vol = [], []
    for i, b in enumerate(bars):
        x = pad_l + step * (i + 0.5)
        up = b["c"] >= b["o"]
        cls = "cu" if up else "cd"
        body.append(f'<line class="{cls}w" x1="{x:.1f}" y1="{y(b["h"]):.1f}" '
                    f'x2="{x:.1f}" y2="{y(b["l"]):.1f}"/>')
        top, bot = y(max(b["o"], b["c"])), y(min(b["o"], b["c"]))
        body.append(f'<rect class="{cls}" x="{x - bw/2:.1f}" y="{top:.1f}" '
                    f'width="{bw:.1f}" height="{max(1.0, bot - top):.1f}"/>')
        vh = (b.get("v") or 0) / vmax * hv
        vol.append(f'<rect class="{cls}v" x="{x - bw/2:.1f}" '
                   f'y="{h + hv - vh:.1f}" width="{bw:.1f}" height="{vh:.1f}"/>')

    last = bars[-1]["c"]
    def lab(px, txt, cls=""):
        return (f'<text class="cyl {cls}" x="{w - pad_r + 6}" y="{y(px) + 3.5:.1f}">'
                f'{txt}</text>')
    grid = "".join(f'<line class="cgrid" x1="{pad_l}" y1="{y(v):.1f}" '
                   f'x2="{w - pad_r}" y2="{y(v):.1f}"/>' for v in (hi, lo))
    axis = (lab(hi, f"{hi:,.0f}") + lab(lo, f"{lo:,.0f}")
            + lab(last, f"{last:,.0f}", "cnow"))
    days = f'{bars[0]["d"][2:]} ~ {bars[-1]["d"][2:]}'
    return f'''
      <svg viewBox="0 0 {w} {h + hv + 6}" width="100%" preserveAspectRatio="none"
           role="img" aria-label="최근 {len(bars)}일 일봉">
        {grid}{"".join(body)}{"".join(vol)}{axis}
      </svg>
      <figcaption>일봉 {len(bars)}일 · {days} · 아래는 거래량</figcaption>'''


def chart_block(bars: list[dict]) -> str:
    """일봉 + 기간·봉단위 버튼.

    서버가 기본 그림(3개월 일봉)을 먼저 완성해 보낸다. 자바스크립트가 늦거나
    막혀도 차트는 보인다 — 버튼만 안 먹는다. 1년치 값을 같이 실어 두고,
    버튼을 누르면 브라우저가 다시 그린다(서버를 한 번 더 부르지 않는다).

    값은 [날짜, 시, 고, 저, 종, 거래량] 배열로 싣는다. 이름표를 붙인
    객체로 실으면 같은 내용이 세 배로 커진다.
    """
    bars = [b for b in bars if b.get("h") and b.get("l")]
    if len(bars) < 5:
        return ""
    # 그릴 게 없으면 버튼도 내지 않는다. 값이 전부 같거나(거래정지) 고가·저가가
    # 뒤집힌 자료면 candles() 가 빈손으로 돌아오는데, 그때 버튼만 남으면
    # 눌러도 아무 일이 없는 단추가 화면에 붙는다.
    first = candles(bars)
    if not first:
        return ""
    import json as _json
    raw = _json.dumps(
        [[b["d"].replace("-", "")[2:], b["o"], b["h"], b["l"], b["c"],
          int(b.get("v") or 0)] for b in bars],
        separators=(",", ":"), ensure_ascii=False)
    return f'''
    <figure class="chart" data-chart>
      <div class="cbtns">
        <span class="cgrp" data-kind="range">
          <button data-v="20">1개월</button><button data-v="60" class="on">3개월</button>
          <button data-v="120">6개월</button><button data-v="0">1년</button>
        </span>
        <span class="cgrp" data-kind="unit">
          <button data-v="d" class="on">일봉</button><button data-v="w">주봉</button>
        </span>
      </div>
      <div data-canvas>{first}</div>
      <script type="application/json" data-bars>{raw}</script>
    </figure>'''


def _detail_status(r: dict, name: str) -> str:
    """상세 화면 맨 위 판정 — 카드와 같은 배지·같은 한 줄·같은 신호(11-07)."""
    st = unified_status(r, name)
    e = html.escape
    rows = ""
    rr = st["risk"]
    if rr:
        rows += (f'<li><span class="chk-tag {"bad" if st["lv"] == "crit" else ""}">{e(tier_ko(rr.get("등급", "")))}</span> '
                 f'{e(rr.get("근거", ""))} · 신호 {e(rr.get("신호수", ""))}회</li>')
    for cls, lab, why in st["tags"]:
        rows += f'<li><span class="chk-tag {cls}">{e(lab)}</span> {e(why)}</li>'
    if r.get("위험근거"):
        rows += (f'<li><span class="chk-tag">상폐 위험 신호 {e(str(r.get("신호종류수", "")))}종류</span> '
                 f'{e(r["위험근거"])}</li>')
    return (f'<div class="status {st["lv"]}"><div class="st-h"><span class="score">{st["label"]}</span>'
            f'{status_line(st) or "<p class=csum>확인할 것 없음</p>"}</div>'
            + (f'<ul class="st-l">{rows}</ul>' if rows else "") + '</div>')


def detail_page(r: dict, data: dict) -> str:
    """종목 하나의 상세 — 뉴스·공시·임상을 펼친다."""
    e = html.escape
    name, code = r["종목명"], r.get("종목코드", "")
    sv = data["survival"].get(name, {})
    q = data["quotes"].get(code, {})

    # 뉴스
    # 공시·뉴스는 최신이 위로. 파일에 담긴 순서는 수집 순서라 뒤죽박죽이다.
    news_rows = sorted(data["news"].get(name, []),
                       key=lambda x: (x.get("일자") or ""), reverse=True)
    judged = data.get("judged") or {}
    import judge as _judge
    def news_item(x: dict) -> str:
        # 기사 제목에도 공시 용어가 그대로 실린다("...전환사채 발행"). 그 말이
        # 무슨 뜻인지는 기사에 안 나오므로 여기서 붙인다.
        # 색은 용어가 잡히면 용어를 따른다 — 감성 분석보다 근거가 분명하다.
        # 규칙에 안 걸린 기사도 제목만 두지 않는다 — 뉴스가 무엇인지,
        # 공시와 어떻게 다른지는 어떤 기사에나 해 줄 수 있는 말이다.
        x2 = explain.explain_news(x.get("제목", ""))
        cls = explain.css_class(x2["톤"]) or (
            "neg" if x.get("톤") == "부정" else ("pos" if x.get("톤") == "긍정" else ""))
        why = (f'<div class="why {explain.css_class(x2["톤"])}">'
               f'<b>{e(x2["톤"])}</b>{e(x2["뜻"])}'
               f'<span>{e(x2["주의"])}</span></div>' if x2["뜻"] else "")
        # 맥클 판단 — 사람처럼 읽은 톤과 이유. 있으면 색도 이쪽을 따른다.
        # 규칙 해설은 '이 용어가 무엇인지' 라 그대로 두고, 그 위에 한 줄 얹는다.
        jd = judged.get(_judge.item_id("뉴스", name, (x.get("일자") or "").replace("-", ""),
                                       x.get("제목", "")))
        if jd:
            # 기사엔 맥클 한 상자만 둔다. 낱말 규칙 상자를 같이 두면 "유럽 판매 제동…
            # 마일스톤 변수" 아래 '마일스톤 → 돈이 들어왔습니다(호재)' 가 붙어 바로
            # 위 '맥클 · 악재' 와 싸운다. 규칙 상자는 공시에서만 통계와 함께 남긴다.
            jcls = {"호재": "pos", "악재": "neg", "주의": "warn"}.get(jd.get("톤", ""), "")
            cls = jcls or cls
            why = (f'<div class="why mk {jcls}"><b>{e(jd.get("톤", ""))}</b>'
                   f'{e(jd.get("이유", ""))}'
                   f'<span>확신 {e(jd.get("확신", ""))} · 원문은 제목을 누르세요</span></div>')
        return f'''
      <li class="{cls}" id="n{e(_judge.item_id("뉴스", name, (x.get("일자") or "").replace("-", ""), x.get("제목", "")))}">
        <div class="nh"><a href="{e(x.get("링크","#"))}" target="_blank" rel="noopener">{e(x.get("제목",""))}</a></div>
        <div class="nm2">{e(x.get("언론사",""))} · {e(x.get("일자",""))}{" · " + e(x["단서"]) if x.get("단서") else ""}
        {" · 사업" if x.get("실체") else ""}</div>
        {why}
      </li>'''

    news_html = "".join(news_item(x) for x in news_rows[:20]) or '<li class="empty">뉴스 없음</li>'

    # 공시 (deepdive 결과)
    dd = sorted(read(f"deepdive_{name}.csv"),
                key=lambda x: (x.get("일자") or ""), reverse=True)

    def disc_item(x: dict) -> str:
        # 제목만 봐서는 좋은 건지 나쁜 건지 알 수 없는 게 이 화면의 가장 큰
        # 불편이었다. 용어를 사람 말로 풀고, 내 주식에 어떻게 작용하는지를
        # 한 줄 더 붙인다. 방향을 모르는 공시는 '주의'로 두고 찍지 않는다.
        # 사건 칸에는 deepdive 가 본문에서 읽어 낸 요약이 들어 있다.
        # 실적 변동처럼 제목만으로 방향을 모르는 공시는 이걸 넘겨야 판정이 된다.
        # 알림과 같은 판정을 쓴다. 화면과 알림이 같은 공시를 다르게 말하면
        # 어느 쪽을 믿어야 할지 알 수 없다.
        import verdict as _vd
        _fix, _why = _vd.refine(name, x.get("제목", ""), code)
        # 금액만 적으면 큰돈인지 푼돈인지 읽는 사람이 매번 나눠야 한다.
        # 우리는 이 회사 매출을 알고 있으니 대신 환산해 준다.
        _scale = _vd.scale_note(name, x.get("사건", "") or x.get("요약", ""))
        x2 = explain.explain(x.get("제목", ""), x.get("사건", ""),
                             x.get("수치", ""), _fix or x.get("톤", ""))
        if _why:
            x2 = {**x2, "주의": f"{_why} — {x2.get('주의', '')}"}
        why = ""
        if x2["뜻"] or x2.get("수치"):
            # 수치는 이번 건의 규모다. '무엇인지'와 줄을 나눠야 읽힌다 —
            # 유상증자라는 사실은 늘 같고, 1,383억인지는 이 건에만 해당한다.
            fig = f'<i>{e(x2["수치"])}</i>' if x2.get("수치") else ""
            why = (f'<div class="why {explain.css_class(x2["톤"])}">'
                   f'<b>{e(x2["톤"])}</b>{e(x2["뜻"])}{fig}'
                   f'<span>{e(x2["주의"])}</span></div>')
        if x2["정정"]:
            why += f'<div class="fixnote">{e(x2["정정"])}</div>'
        # 맥클 판단. 규칙 톤(검증된 통계가 그 위에 있다)은 그대로 두고 한 줄 보탠다.
        # 색은 규칙이 방향을 정했으면 규칙을, 못 정했으면(참고·빈칸) 맥클을 따른다.
        _jid = _judge.item_id("공시", name, x.get("일자", ""), x.get("제목", ""))
        jd = judged.get(_jid)
        li_cls = explain.css_class(x2["톤"])
        if jd and (jd.get("톤") != x2["톤"] or not li_cls):
            # 같은 톤이면 '주의 — 500억 유상증자' 상자가 둘 나란히 섰다. 뜻이 같은
            # 상자는 하나면 된다. 규칙과 다르게 읽었거나 규칙이 방향을 못 정했을 때만.
            jcls = {"호재": "pos", "악재": "neg", "주의": "warn"}.get(jd.get("톤", ""), "")
            li_cls = li_cls or jcls
            why = (f'<div class="why mk {jcls}"><b>{e(jd.get("톤", ""))}</b>'
                   f'{e(jd.get("이유", ""))}'
                   f'<span>확신 {e(jd.get("확신", ""))} · 원문(DART)은 제목을 누르세요</span></div>') + why
        return f'''
      <li class="{li_cls}" id="d{e(_jid)}">
        <div class="nh"><a href="{e(x.get("링크","#"))}" target="_blank" rel="noopener">{e(x.get("제목",""))}</a></div>
        <div class="nm2">{e(x.get("일자",""))}{" · " + e(x["사건"]) if x.get("사건") else ""}
        {f'<b class="scale">{e(_scale)}</b>' if _scale else ""}
        {" · " + e(x["요약"]) if x.get("요약") else ""}</div>
        {why}
        {f'<div class="warn2">반환의무 {e(x["반환의무"])}</div>' if x.get("반환의무") and x.get("반환의무") != "없음" else ""}
      </li>'''

    disc_html = "".join(disc_item(x) for x in dd[:25]) or (
        '<li class="empty">공시 전수조사 결과가 없습니다. 맥에서 python deepdive.py '
        + e(name) + ' 실행</li>')

    # 임상
    tr = data["trials"].get(name, [])
    tri_html = "".join(f'''
      <li class="{"stop" if x["상태"] in ("TERMINATED","WITHDRAWN","SUSPENDED") else ("run" if x["상태"] in ("RECRUITING","ACTIVE_NOT_RECRUITING") else ("unk" if x["상태"]=="UNKNOWN" else ""))}">
        <div class="nh"><b>{e(x["단계"])}상</b> {e(x["적응증"] or "-")}</div>
        <div class="nm2">{e(x["상태"])}{" · " + x["대상자"] + "명" if x.get("대상자") else ""}
        {" · 갱신 " + e(x["갱신"]) if x.get("갱신") else ""}</div>
      </li>''' for x in tr)

    # 임상 탭은 바이오에만 낸다. 로보티즈·우리산업 같은 종목에 빈 '임상'
    # 탭이 붙어 있으면 '이 회사도 파이프라인이 있나' 하고 헛걸음하게 된다.
    # 기준은 임상 자료가 있거나, 등록부에서 확인된 회사(SPONSORS)인지다.
    is_bio = bool(tr) or name in clinical_names()
    if is_bio:
        tri_tab = ('<button data-tab="d-tri" aria-selected="false">'
                   f'임상<span>{len(tr)}</span></button>')
        tri_body = ('<section id="d-tri" hidden><ul class="list">'
                    + (tri_html or '<li class="empty">등록부에 올라온 임상이 없습니다</li>')
                    + '</ul></section>')
    else:
        tri_tab = tri_body = ''

    chg = num(q.get("등락률"), 0) or 0
    fresh = market.today_is_the_data()
    if not q.get("현재가"):
        price = ""
    elif not fresh:
        price = (f'<div class="price stale"><span class="p">{num(q["현재가"]):,.0f}</span>'
                 f'<span class="t">{e(when(q))} 기준</span></div>')
    else:
        price = (f'<div class="price {"up" if chg>0 else ("down" if chg<0 else "")}">'
                 f'<span class="p">{num(q["현재가"]):,.0f}</span>'
                 f'<span class="c">{"+" if chg>0 else ""}{chg:.2f}%</span>'
                 f'<span class="t">{e(when(q))} 기준</span></div>')

    def cell(label, value, tone=""):
        return (f'<div class="cell {tone}"><span class="cl">{e(label)}</span>'
                f'<span class="cv">{value}</span></div>')

    dl = data.get("dilution", {}).get(name, {})

    # 런웨이·조달 공시·희석이 화면 세 군데에 흩어져 있어서, 읽는 사람이
    # 머릿속으로 이어 붙여야 '돈 떨어져서 증자했구나' 가 됐다. 대신 이어 준다.
    import funding as _fd
    _ftone, _fline = _fd.pressure(name)
    _fhist = _fd.history(name)
    fund_html = ""
    if _fline:
        rows_f = ""
        for h in _fhist:
            amt = f'{h["금액억"]:,.0f}억' if h.get("금액억") else "—"
            rows_f += (f'<li><time>{e(h["일자"])}</time>'
                       f'<span class="fk">{e(h["종류"])}</span>'
                       f'<b>{amt}</b>'
                       + (f'<em>{e(h["용도"])}</em>' if h.get("용도") else "")
                       + '</li>')
        cls = {"경고": "neg", "주의": "warn"}.get(_ftone, "")
        fund_html = (
            f'<h3 class="sub2">자금조달 압박'
            + (f' <span class="badge {cls}">{e(_ftone)}</span>' if _ftone else "")
            + '</h3>'
            f'<div class="fdesc">{e(_fline)}</div>'
            + (f'<ul class="funds">{rows_f}</ul>' if rows_f else ""))

    # 물량 달력 — 사채가 주식으로 바뀔 수 있는 날과 지금 주가. 전환청구 공시는 이미 물량이 나온 뒤라서,
    # 그 전에 볼 수 있는 '언제부터·얼마나·주가가 전환가 위인가' 를 보여 준다(overhang.py).
    ovh = [o for o in data.get("overhang", {}).get(name, []) if o.get("상태") != "끝남"]
    if ovh:
        rows_o = ""
        for o in sorted(ovh, key=lambda o: o.get("청구시작", "")):
            gap = num(o.get("주가대비%"))
            st = o.get("상태", "")
            rows_o += (f'<li><span class="fk">{e(o.get("종류", ""))}</span>'
                       f'<b>{e(str(o.get("금액억") or "—"))}억</b>'
                       f'<em>전환가 {num(o.get("전환가")) or 0:,.0f}'
                       + (f' · 주가 {gap:+.0f}%' if gap is not None else "")
                       + f' · 주식의 {e(str(o.get("주식수비율%") or "?"))}%'
                       + f' · {e(st)}'
                       + (f' ({e(o["청구시작"][:4])}.{e(o["청구시작"][4:6])}.{e(o["청구시작"][6:])}~)' if o.get("청구시작") else "")
                       + '</em>'
                       + (f' <span class="badge {"neg" if "물량" in o["경보"] else "warn"}">{e(o["경보"])}</span>' if o.get("경보") else "")
                       + '</li>')
        ex = next((o.get("행사공시") for o in ovh if str(o.get("행사공시") or "").strip()), "")
        fund_html += (f'<h3 class="sub2">물량 달력 <span class="badge">사채 → 주식</span></h3>'
                      f'<div class="fdesc">주가가 전환가보다 높을 때 청구가 열린 종목은 그 뒤 3개월 시장보다 평균 8%p 덜 올랐다(2020~2026, 1,278건, 해마다). '
                      f'이미 전환·상환된 몫은 몰라서 빼지 않았다'
                      + (f' — 청구가 열린 뒤 행사 공시 {e(str(ex))}건' if ex != "" else "") + '.</div>'
                      f'<ul class="funds">{rows_o}</ul>')

    bal, shr = num(r.get("공매도잔고%")), num(r.get("공매도비중%"))
    rw = num(sv.get("런웨이개월"))
    rw_all = num(sv.get("총런웨이개월"))
    ocf = num(sv.get("영업CF억"))
    streak = num(sv.get("적자연속"), 0) or 0
    inst, frgn = num(r.get("기관20억")), num(r.get("외인20억"))
    turnover = num(r.get("거래대금억"))

    # ── 요약 — 판단에 바로 쓰는 수치만 한 판에 ────────────
    cells = [
        cell("버틸 기간 (영업 기준)", f"{rw:,.0f}<i>개월</i>" if rw else
             ("현금 창출" if (ocf or 0) > 0 else "–"),
             "bad" if (rw and rw < 12) else ("good" if (ocf or 0) > 0 else "")),
        cell("버틸 기간 (투자 포함)", f"{rw_all:,.0f}<i>개월</i>" if rw_all else "–"),
        cell("보유 현금", fmt(num(sv.get("유동성억")), 0, "<i>억</i>")),
        cell("영업CF", fmt(ocf, 0, "<i>억</i>"), "bad" if (ocf or 0) < 0 else "good"),
        cell("적자 연속", f"{streak:,.0f}<i>년</i>" if streak else "없음",
             "bad" if streak >= 3 else ("mid" if streak >= 2 else "good")),
        cell("PBR", fmt(num(r.get("PBR")), 2)),
        cell("PER", fmt(num(r.get("PER")), 1)),
        # 전일 확정치와 장중 누적을 나란히 둔다. 하나만 두면 '어제 값이 안 바뀐다'
        # 또는 '아침이라 거래가 없다' 중 하나를 오해하게 된다.
        cell(f"거래대금 {basis(r)}", fmt(turnover, 0, "<i>억</i>"),
             "bad" if (turnover is not None and turnover < 10) else ""),
        cell(f'거래대금 {when(q)}',
             fmt(num(q.get("거래대금")) / 1e8, 1, "<i>억</i>")
             if num(q.get("거래대금")) is not None else "–"),
        cell("기관 20일", fmt(inst, 0, "<i>억</i>"), "good" if (inst or 0) > 0 else "bad"),
        cell("외인 20일", fmt(frgn, 0, "<i>억</i>"), "good" if (frgn or 0) > 0 else "bad"),
        cell("공매도 잔고", f"{bal:.2f}<i>%</i>" if bal is not None else "–",
             "mid" if (bal or 0) >= 5 else ""),
    ]

    notes = []
    op, gc = r.get("감사의견", ""), r.get("계속기업불확실성", "")
    if op or gc:
        bad = op in ("한정", "부적정", "의견거절") or gc == "해당"
        notes.append(f'<li class="{"neg" if bad else "pos"}">'
                     f'<div class="nh">감사보고서 {e(r.get("감사공시일",""))}</div>'
                     f'<div class="nm2">감사의견 <b>{e(op or "-")}</b> · '
                     f'계속기업 존속불확실성 <b>{e(gc or "-")}</b>'
                     + ('<br>회계법인이 존속 가능성에 의문을 표시했다 — 숫자가 무너지기 전에 뜨는 신호다'
                        if gc == "해당" else '') + '</div></li>')
    # '버틸 기간이 왜 두 개인가' 설명 항목은 뺐다(11-07 사용자: 주석이 많다). 칸 이름(영업 기준/투자 포함)으로 충분.
    inet = num(r.get("내부자순매수"), 0) or 0
    if inet or num(r.get("내부자매수건"), 0):
        notes.append(f'<li class="{"pos" if inet > 0 else ("neg" if inet < 0 else "")}">'
                     f'<div class="nh">내부자 순매수 {inet/1e8:+,.1f}억</div>'
                     f'<div class="nm2">{e(r.get("내부자매수인","")) or "최근 1년"}'
                     + (f'<br><span class="tstamp buy">↗ 저점권 매수 · {e(r["저점권매수"])}</span>'
                        if r.get("저점권매수") else "")
                     + (f'<br><span class="tstamp sell">↘ 고점권 매도 · {e(r["고점권매도"])}</span>'
                        if r.get("고점권매도") else "")
                     + '</div></li>')
    # 공매도 잔고는 위 지표 칸에 있다. 많을 때(5%+)만 따로 한 줄로 띄운다.
    if (bal or 0) >= 5:
        notes.append(f'<li class="neg"><div class="nh">공매도 잔고 {bal}%</div>'
                     f'<div class="nm2">아직 갚지 않은 물량이 많습니다 · 당일 거래량 중 '
                     f'{shr if shr is not None else "-"}%</div></li>')

    summary_html = (f'<div class="grid">{"".join(cells)}</div>'
                    + (f'<ul class="list">{"".join(notes)}</ul>' if notes else ""))

    # ── 재무 — 분기 방향과 자금 조달 ──────────────────────
    fin_bits = []
    if r.get("매출추이"):
        fin_bits.append(f'<li><div class="nh">분기 실적 (억원 · 최근 5개 분기)</div>'
                        f'<div class="nm2">매출 {e(r["매출추이"])} → <b>{e(r.get("매출방향",""))}</b><br>'
                        f'영익 {e(r.get("영익추이",""))} → <b>{e(r.get("손익방향",""))}</b><br>'
                        f'누적이 아니라 각 분기 3개월치로 되돌린 값이다</div></li>')
    if dl:
        surv = num(dl.get("연명성비중%"), 0) or 0
        fin_bits.append(f'<li class="{"neg" if surv >= 70 else ""}">'
                        f'<div class="nh">자금조달 {e(dl.get("건수",""))}건 · '
                        f'{e(dl.get("조달액억",""))}억</div>'
                        f'<div class="nm2">누적 희석 {e(dl.get("누적희석%",""))}% · '
                        f'주용도 <b>{e(dl.get("주용도",""))}</b>'
                        + (f' · 연명성 자금 {surv:.0f}%' if surv else '')
                        + '<br>운영자금·채무상환 비중이 높을수록 사업이 아니라 버티는 데 쓴 돈이다</div></li>')
    fin_html = (f'<ul class="list">{"".join(fin_bits)}</ul>' if fin_bits
                else '<p class="empty">재무 자료가 아직 없습니다.</p>')

    return DETAIL_TEMPLATE.format(
        name=e(name), code=e(code), market=e(sv.get("시장", "")),
        price=price, news=news_html, disc=disc_html,
        tri_tab=tri_tab, tri_body=tri_body,
        chart=chart_block(data["ohlc"].get(name, [])),
        summary=summary_html, fin=fin_html, fund=fund_html,
        score=int(num(r.get("위험점수"), 0) or 0),
        status=_detail_status(r, name),
        n_news=len(news_rows), n_disc=len(dd),
    )


DETAIL_TEMPLATE = """<!doctype html><html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">
<meta name="color-scheme" content="light dark"><title>{name}</title><style>
/* 대시보드와 같은 색 체계 — 빨강이 상승, 파랑이 하락(한국 증시 관례) */
:root{{--bg:#EAECEF;--panel:#FFFFFF;--panel2:#F4F5F7;--ink:#0E1116;--body:#454C59;--faint:#858C9A;
--rule:#D9DDE4;--accent:#33405E;--up:#D23B30;--down:#1B5FCC;--warn:#8A5A00;--warn-bg:#F5E7C8;
--mono:ui-monospace,SFMono-Regular,"SF Mono",Menlo,monospace;
--sans:Pretendard,'Apple SD Gothic Neo',system-ui,sans-serif}}
@media(prefers-color-scheme:dark){{:root{{--bg:#0A0C10;--panel:#14171E;--panel2:#191D26;--ink:#E9ECF2;
--body:#A7AEBC;--faint:#727A8A;--rule:#262B35;--accent:#9FADD6;--up:#FF7367;--down:#78ADFF;
--warn:#E0AE52;--warn-bg:#3A2E14}}}}
:root[data-theme="light"]{{--bg:#EAECEF;--panel:#FFFFFF;--panel2:#F4F5F7;--ink:#0E1116;
--body:#454C59;--faint:#858C9A;--rule:#D9DDE4;--accent:#33405E;--up:#D23B30;--down:#1B5FCC;
--warn:#8A5A00;--warn-bg:#F5E7C8}}
:root[data-theme="dark"]{{--bg:#0A0C10;--panel:#14171E;--panel2:#191D26;--ink:#E9ECF2;
--body:#A7AEBC;--faint:#727A8A;--rule:#262B35;--accent:#9FADD6;--up:#FF7367;--down:#78ADFF;
--warn:#E0AE52;--warn-bg:#3A2E14}}
/* 일봉 ─ 오르면 빨강, 내리면 파랑(한국 증시 관례).
   이 화면의 색 변수는 --up / --down 이다. 대시보드 쪽 --rise/--fall 과
   이름이 달라서, 그걸 그대로 쓰면 규칙이 안 걸려 캔들이 검게 나온다. */
figure.chart{{margin:14px 0 4px}}
figure.chart svg{{display:block;height:auto}}
.cu{{fill:var(--up)}}
.cd{{fill:var(--down)}}
/* 꼬리는 축소돼도 굵기를 유지한다. 안 그러면 폰(폭 350px)에서 0.5px 가 돼
   사실상 사라지고, 고가·저가 없이 몸통만 뜬다 — 캔들이 아니라 막대가 된다.
   스파크라인은 처음부터 이 값을 쓰고 있었다. */
.cuw{{stroke:var(--up);stroke-width:1.2;vector-effect:non-scaling-stroke}}
.cdw{{stroke:var(--down);stroke-width:1.2;vector-effect:non-scaling-stroke}}
.cuv{{fill:var(--up);opacity:.34}}
.cdv{{fill:var(--down);opacity:.34}}
.cgrid{{stroke:var(--rule);stroke-width:1;stroke-dasharray:2 3;
vector-effect:non-scaling-stroke}}
.cyl{{font-family:var(--mono);font-size:9.5px;fill:var(--faint)}}
.cyl.cnow{{fill:var(--ink);font-weight:700}}
figure.chart figcaption{{font-family:var(--mono);font-size:10px;color:var(--faint);margin-top:3px}}
.cbtns{{display:flex;gap:14px;flex-wrap:wrap;margin:10px 0 6px}}
.cgrp{{display:flex;gap:0}}
.cgrp button{{font-family:var(--sans);font-size:11.5px;font-weight:600;padding:4px 10px;
border:1px solid var(--rule);background:none;color:var(--faint);cursor:pointer;letter-spacing:-.01em}}
.cgrp button+button{{border-left:0}}
.cgrp button.on{{color:var(--bg);background:var(--ink);border-color:var(--ink)}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);font-family:var(--sans);font-size:15px;
line-height:1.55;-webkit-font-smoothing:antialiased;padding:env(safe-area-inset-top) 0 env(safe-area-inset-bottom)}}
.wrap{{max-width:820px;margin:0 auto;padding:16px 14px 56px}}
a.back{{color:var(--accent);text-decoration:none;font-size:13px}}
header.h{{margin:10px 0 16px;padding-bottom:14px;border-bottom:2px solid var(--rule)}}
h1{{margin:0;font-size:24px;letter-spacing:-.025em}}
.sub{{font-family:var(--mono);font-size:11.5px;color:var(--faint);margin-top:3px}}
.price{{display:flex;align-items:baseline;gap:9px;margin-top:10px;flex-wrap:wrap}}
.price .p{{font-family:var(--mono);font-size:27px;font-weight:600;letter-spacing:-.02em}}
.price .c{{font-family:var(--mono);font-size:15px;font-weight:600}}
.price.up .p,.price.up .c{{color:var(--up)}}
.price.down .p,.price.down .c{{color:var(--down)}}
.price.stale .p{{color:var(--ink)}}
.price .t{{font-family:var(--mono);font-size:10.5px;color:var(--faint);margin-left:auto}}
.risk{{margin-top:12px;padding:10px 12px;background:var(--panel);border-left:3px solid var(--accent);font-size:13px}}
.risk b{{font-family:var(--mono);font-size:16px}}
h2{{font-size:13px;margin:26px 0 9px;color:var(--faint);text-transform:uppercase;
letter-spacing:.06em;font-family:var(--mono);font-weight:600}}
h2 span{{opacity:.6}}
ul.list{{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:1px;
background:var(--rule);border:1px solid var(--rule)}}
ul.list li{{background:var(--panel);padding:11px 13px;border-left:3px solid transparent}}
/* 호재는 빨강, 악재는 파랑 — 주가가 어느 쪽으로 읽히는지를 따른다.
   (전에는 긍정이 파랑이라 한국 증시 관례와 거꾸로였다) */
ul.list li.pos{{border-left-color:var(--up)}}
ul.list li.neg{{border-left-color:var(--down)}}
ul.list li.warn{{border-left-color:var(--warn)}}
ul.list li.run{{border-left-color:var(--down)}}
ul.list li.unk{{border-left-color:var(--warn)}}
ul.list li.stop{{border-left-color:var(--up)}}
.nh{{font-size:14px;font-weight:600;line-height:1.45}}
.nh a{{color:var(--ink);text-decoration:none}}
.nh a:hover,.nh a:focus-visible{{color:var(--accent);text-decoration:underline}}
.nh b{{font-family:var(--mono);font-size:12px;color:var(--accent);margin-right:5px}}
.tstamp{{display:inline-block;margin-top:4px;font-size:11.5px;font-weight:700}}
.tstamp.buy{{color:var(--down)}}
.tstamp.sell{{color:var(--up)}}
.nm2{{font-family:var(--mono);font-size:10.5px;color:var(--faint);margin-top:3px}}
.warn2{{font-size:11px;color:var(--warn);margin-top:3px}}
/* 해설 ─ 공시 용어를 사람 말로. 제목·출처와 섞이지 않게 바탕을 한 단 낮춘다 */
.why{{margin-top:8px;padding:8px 11px;background:var(--panel2);border-radius:7px;
font-size:12.5px;color:var(--body);line-height:1.6}}
.why b{{display:inline-block;font-family:var(--mono);font-size:10px;font-weight:700;
letter-spacing:.06em;padding:1px 7px;margin-right:7px;border-radius:999px;
border:1px solid currentColor;color:var(--faint);vertical-align:1.5px}}
.why i{{display:block;margin-top:6px;font-style:normal;font-family:var(--mono);
font-size:11.5px;color:var(--ink);letter-spacing:-.01em;line-height:1.55}}
.why span{{display:block;margin-top:5px;font-size:11.5px;color:var(--faint)}}
.why.pos b{{color:var(--up)}}
.why.neg b{{color:var(--down)}}
.why.warn b{{color:var(--warn)}}
.fixnote{{margin-top:5px;font-size:11px;color:var(--warn)}}
.empty{{color:var(--faint);font-size:13px}}
footer{{margin-top:30px;font-family:var(--mono);font-size:10.5px;color:var(--faint);line-height:1.8}}
/* 자금조달 이력 — 낱개 공시로는 안 보이던 흐름을 시간순으로 */
ul.funds{{list-style:none;margin:8px 0 0;padding:0;font-size:12px}}
ul.funds li{{display:flex;gap:8px;align-items:baseline;padding:5px 0;
border-bottom:1px solid var(--rule)}}
ul.funds li:last-child{{border-bottom:0}}
ul.funds time{{font-family:var(--mono);font-size:11px;color:var(--faint);
min-width:5.4em}}
ul.funds .fk{{flex:1;color:var(--body)}}
ul.funds b{{font-family:var(--mono);min-width:5em;text-align:right}}
ul.funds em{{font-style:normal;font-size:11px;color:var(--faint);min-width:4em}}
.badge{{font-size:11px;padding:1px 6px;border-radius:4px;border:1px solid var(--rule)}}
.badge.warn{{color:var(--alarm)}} .badge.neg{{color:var(--fall)}}

/* 금액을 매출과 견준 값. 원 숫자보다 이쪽이 뜻을 말해 준다 */
.scale{{display:inline-block;margin-left:6px;padding:0 5px;border-radius:4px;
background:var(--card);border:1px solid var(--rule);font-size:11px;
font-family:var(--mono);color:var(--accent);font-weight:700}}
nav.dtabs{{margin:16px 0 14px;border-bottom:1px solid var(--rule);
position:sticky;top:0;z-index:20;background:var(--bg);
overflow:hidden;touch-action:pan-x;
margin-left:-14px;margin-right:-14px;padding-left:14px;padding-right:14px}}
nav.dtabs .tstrip{{display:flex;gap:2px;
overflow-x:auto;overflow-y:hidden;touch-action:pan-x;
overscroll-behavior-x:contain;scrollbar-width:none}}
nav.dtabs .tstrip::-webkit-scrollbar{{display:none}}
nav.dtabs a{{-webkit-user-drag:none;-webkit-touch-callout:none;
-webkit-user-select:none;user-select:none}}
nav.dtabs button{{flex:none;background:none;border:0;border-bottom:2px solid transparent;
padding:9px 13px;font:inherit;font-size:13px;color:var(--faint);cursor:pointer;white-space:nowrap}}
nav.dtabs button[aria-selected="true"]{{color:var(--ink);border-bottom-color:var(--accent);
font-weight:600}}
nav.dtabs button span{{font-family:var(--mono);font-size:10px;color:var(--faint);margin-left:4px}}
section[hidden]{{display:none}}
.grid{{display:grid;grid-template-columns:repeat(auto-fit,minmax(104px,1fr));gap:1px;
background:var(--rule);border:1px solid var(--rule);margin-bottom:16px}}
.cell{{background:var(--panel);padding:9px 11px;display:flex;flex-direction:column;gap:2px}}
.cl{{font-family:var(--mono);font-size:9.5px;color:var(--faint);letter-spacing:.04em}}
.cv{{font-family:var(--mono);font-size:15px;font-weight:600;font-variant-numeric:tabular-nums}}
.cv i{{font-style:normal;font-size:10px;font-weight:400;color:var(--faint);margin-left:1px}}
.cell.bad .cv{{color:var(--up)}} .cell.mid .cv{{color:var(--warn)}}
.cell.good .cv{{color:var(--down)}}

/* ── 11-07 대시보드와 같은 모양으로 ─────────────────────────────
   상세 화면만 다른 색(청회색)·각진 표·왼쪽 색 막대를 쓰고 있었다(사용자: "디자인이 또 달라").
   대시보드와 같은 종이·카드·자두빛 강조, 둥근 카드, 괘선 대신 여백. 위험=호박색 하나. */
:root{{--bg:#F3F1F6;--panel:#FFFFFF;--panel2:#FAF8FC;--ink:#1B1722;--body:#585167;--faint:#9891A6;
--rule:#E7E2EC;--accent:#6C5A8C;--up:#E04A3C;--down:#2F6BD8;--warn:#B0741C;--warn-bg:#FBF0DA;
--alarm:var(--warn);--fall:var(--down);--card:var(--panel);
--r:14px;--r-sm:9px;--lift:0 1px 2px rgba(27,23,34,.05),0 10px 24px -16px rgba(27,23,34,.28)}}
:root[data-theme="light"]{{--bg:#F3F1F6;--panel:#FFFFFF;--panel2:#FAF8FC;--ink:#1B1722;--body:#585167;--faint:#9891A6;
--rule:#E7E2EC;--accent:#6C5A8C;--up:#E04A3C;--down:#2F6BD8;--warn:#B0741C;--warn-bg:#FBF0DA}}
@media(prefers-color-scheme:dark){{:root:not([data-theme="light"]){{--bg:#141119;--panel:#1E1926;--panel2:#251F2E;
--ink:#F0ECF5;--body:#B2AABF;--faint:#7E7590;--rule:#302939;--accent:#BDA9DE;--up:#FF8478;--down:#7FB0FF;
--warn:#E5B463;--warn-bg:#3B2F16;--lift:0 1px 2px rgba(0,0,0,.4),0 10px 26px -16px rgba(0,0,0,.7)}}}}
:root[data-theme="dark"]{{--bg:#141119;--panel:#1E1926;--panel2:#251F2E;
--ink:#F0ECF5;--body:#B2AABF;--faint:#7E7590;--rule:#302939;--accent:#BDA9DE;--up:#FF8478;--down:#7FB0FF;
--warn:#E5B463;--warn-bg:#3B2F16;--lift:0 1px 2px rgba(0,0,0,.4),0 10px 26px -16px rgba(0,0,0,.7)}}
header.h{{border-bottom:0;padding-bottom:0}}
h1{{font-size:22px}}
.price .p{{font-size:24px;font-weight:700}}
.status{{margin-top:16px;padding:12px 16px;background:var(--panel);border-radius:var(--r);box-shadow:var(--lift)}}
.st-h{{display:flex;align-items:center;gap:12px;flex-wrap:wrap}}
.st-h .csum{{margin:0;flex:1;min-width:0}}
.score{{display:inline-block;font-size:12px;font-weight:700;line-height:1;padding:6px 12px;border-radius:999px;
background:var(--panel2);border:1px solid var(--rule);color:var(--faint);white-space:nowrap}}
.status.warn .score{{background:var(--warn-bg);border-color:var(--warn);color:var(--warn)}}
.status.crit .score{{background:var(--warn);border-color:var(--warn);color:var(--panel)}}
.csum{{font-size:13px;line-height:1.45;color:var(--body)}}
.csum.flag{{color:var(--warn);font-weight:600}}
.csum.flag::before{{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;
background:var(--warn);margin-right:8px;vertical-align:2px}}
ul.st-l{{list-style:none;margin:12px 0 0;padding:0;display:flex;flex-direction:column;gap:8px;
font-size:12px;color:var(--body);line-height:1.5}}
.chk-tag{{font-size:11px;font-weight:600;padding:1px 8px;border-radius:99px;border:1px solid var(--rule);
color:var(--body);white-space:nowrap}}
.chk-tag.bad{{border-color:var(--warn);color:var(--warn)}}
figure.chart{{margin:16px 0 4px;padding:12px;background:var(--panel);border-radius:var(--r);box-shadow:var(--lift)}}
.cgrp button{{border-radius:0}}
.cgrp button:first-child{{border-radius:8px 0 0 8px}} .cgrp button:last-child{{border-radius:0 8px 8px 0}}
.cgrp button.on{{color:var(--panel);background:var(--accent);border-color:var(--accent)}}
nav.dtabs button[aria-selected="true"]{{border-bottom-color:var(--accent)}}
h2{{font-family:var(--sans);text-transform:none;letter-spacing:-.01em;font-size:13px;font-weight:700;color:var(--body)}}
/* 지표 칸 — 각진 표 대신 카드 하나 안에 여백으로 */
.grid{{gap:0;background:var(--panel);border:0;border-radius:var(--r);box-shadow:var(--lift);padding:8px 8px;
grid-template-columns:repeat(auto-fit,minmax(104px,1fr))}}
.cell{{background:none;padding:8px}}
.cl{{font-family:var(--sans);font-size:11px;letter-spacing:-.01em;color:var(--faint)}}
.cell.bad .cv{{color:var(--warn)}} .cell.good .cv{{color:var(--ink)}}
/* 목록 — 왼쪽 색 막대 대신 둥근 카드 + 제목 앞 작은 점 */
ul.list{{gap:8px;background:none;border:0}}
ul.list li{{border-left:0;border-radius:var(--r-sm);padding:12px 16px;box-shadow:var(--lift)}}
ul.list li .nh::before{{content:"";display:inline-block;width:6px;height:6px;border-radius:50%;
background:var(--rule);margin-right:8px;vertical-align:2px}}
ul.list li.pos .nh::before{{background:var(--up)}}
ul.list li.neg .nh::before{{background:var(--down)}}
ul.list li.warn .nh::before,ul.list li.unk .nh::before{{background:var(--warn)}}
.nm2{{font-family:var(--sans);font-size:11.5px}}
footer{{font-family:var(--sans);font-size:11px}}
:root{{--mono:var(--sans)}}
body{{font-feature-settings:"tnum" 1}}
.sub,.cl,.nm2,.cyl,figure.chart figcaption,nav.dtabs button span{{letter-spacing:0}}
h1{{font-size:22px;letter-spacing:-.03em}}
.price .p{{letter-spacing:-.03em}}
.cv{{font-size:15px;font-weight:700;letter-spacing:-.02em}}
</style></head><body><div class="wrap">
<a class="back" href="/">← 대시보드</a>
<header class="h">
  <h1>{name}</h1>
  <div class="sub">{market} · {code}</div>
  {price}
  {status}
</header>
{chart}

<nav class="dtabs">
 <div class="tstrip" role="tablist">
  <button data-tab="d-sum" aria-selected="true">요약</button>
  <button data-tab="d-fin" aria-selected="false">재무</button>
  <button data-tab="d-disc" aria-selected="false">공시<span>{n_disc}</span></button>
  <button data-tab="d-news" aria-selected="false">뉴스<span>{n_news}</span></button>
  {tri_tab}
 </div>
</nav>

<section id="d-sum">{summary}</section>
<section id="d-fin" hidden>{fund}{fin}</section>
<section id="d-disc" hidden><ul class="list">{disc}</ul></section>
<section id="d-news" hidden><ul class="list">{news}</ul></section>
{tri_body}

<script>
/* 일봉·주봉 다시 그리기. 파이썬 candles() 와 같은 규칙으로 그린다 —
   한쪽만 고치면 처음 화면과 버튼 누른 화면이 달라 보이므로 같이 고칠 것. */
(function () {{
  var fig = document.querySelector('[data-chart]');
  if (!fig) return;
  var raw = fig.querySelector('[data-bars]');
  var canvas = fig.querySelector('[data-canvas]');
  var bars;
  try {{ bars = JSON.parse(raw.textContent); }} catch (e) {{ return; }}
  var W = 620, H = 230, HV = 52, PL = 4, PR = 52, PT = 8, PB = 16;
  var state = {{ range: 60, unit: 'd' }};
  try {{
    var m = JSON.parse(localStorage.getItem('chart') || 'null');
    if (m && m.range !== undefined) state = m;
  }} catch (e) {{}}

  /* 주봉 ─ 그 주의 첫 시가·마지막 종가, 고가는 최대·저가는 최소, 거래량은 합.
     주 구분은 날짜(YYMMDD)를 요일 계산 없이 7일씩 묶어 근사한다. */
  function weekly(rows) {{
    var out = [], cur = null, key = null;
    rows.forEach(function (r) {{
      var y = 2000 + +r[0].slice(0, 2), mo = +r[0].slice(2, 4), d = +r[0].slice(4, 6);
      var wk = Math.floor(Date.UTC(y, mo - 1, d) / 604800000);
      if (wk !== key) {{ if (cur) out.push(cur); cur = r.slice(); key = wk; }}
      else {{
        cur[2] = Math.max(cur[2], r[2]); cur[3] = Math.min(cur[3], r[3]);
        cur[4] = r[4]; cur[5] += r[5]; cur[0] = r[0];
      }}
    }});
    if (cur) out.push(cur);
    return out;
  }}

  function draw() {{
    var rows = state.unit === 'w' ? weekly(bars) : bars;
    var n = state.range;
    if (state.unit === 'w' && n) n = Math.max(5, Math.round(n / 5));
    if (n) rows = rows.slice(-n);
    if (rows.length < 3) return;
    var hi = -Infinity, lo = Infinity, vmax = 1;
    rows.forEach(function (r) {{
      if (r[2] > hi) hi = r[2];
      if (r[3] < lo) lo = r[3];
      if (r[5] > vmax) vmax = r[5];
    }});
    if (hi <= lo) return;
    var iw = W - PL - PR, step = iw / rows.length;
    var bw = Math.max(2.2, Math.min(9, step * 0.66));
    var y = function (px) {{ return PT + (hi - px) / (hi - lo) * (H - PT - PB); }};
    var s = '';
    [hi, lo].forEach(function (v) {{
      s += '<line class="cgrid" x1="' + PL + '" y1="' + y(v).toFixed(1) +
           '" x2="' + (W - PR) + '" y2="' + y(v).toFixed(1) + '"/>';
    }});
    rows.forEach(function (r, i) {{
      var x = PL + step * (i + 0.5), up = r[4] >= r[1], c = up ? 'cu' : 'cd';
      s += '<line class="' + c + 'w" x1="' + x.toFixed(1) + '" y1="' + y(r[2]).toFixed(1) +
           '" x2="' + x.toFixed(1) + '" y2="' + y(r[3]).toFixed(1) + '"/>';
      var t = y(Math.max(r[1], r[4])), b = y(Math.min(r[1], r[4]));
      s += '<rect class="' + c + '" x="' + (x - bw / 2).toFixed(1) + '" y="' + t.toFixed(1) +
           '" width="' + bw.toFixed(1) + '" height="' + Math.max(1, b - t).toFixed(1) + '"/>';
      var vh = r[5] / vmax * HV;
      s += '<rect class="' + c + 'v" x="' + (x - bw / 2).toFixed(1) + '" y="' +
           (H + HV - vh).toFixed(1) + '" width="' + bw.toFixed(1) +
           '" height="' + vh.toFixed(1) + '"/>';
    }});
    var f = function (v) {{ return Math.round(v).toLocaleString('ko-KR'); }};
    var lab = function (v, extra) {{
      return '<text class="cyl' + (extra || '') + '" x="' + (W - PR + 6) +
             '" y="' + (y(v) + 3.5).toFixed(1) + '">' + f(v) + '</text>';
    }};
    s += lab(hi) + lab(lo) + lab(rows[rows.length - 1][4], ' cnow');
    var dd = function (t) {{ return t.slice(0, 2) + '-' + t.slice(2, 4) + '-' + t.slice(4, 6); }};
    canvas.innerHTML =
      '<svg viewBox="0 0 ' + W + ' ' + (H + HV + 6) + '" width="100%" ' +
      'preserveAspectRatio="none" role="img">' + s + '</svg>' +
      '<figcaption>' + (state.unit === 'w' ? '주봉 ' : '일봉 ') + rows.length + '개 · ' +
      dd(rows[0][0]) + ' ~ ' + dd(rows[rows.length - 1][0]) + ' · 아래는 거래량</figcaption>';
  }}

  fig.querySelectorAll('.cgrp').forEach(function (grp) {{
    var kind = grp.dataset.kind;
    grp.querySelectorAll('button').forEach(function (b) {{
      b.addEventListener('click', function () {{
        grp.querySelectorAll('button').forEach(function (x) {{ x.classList.remove('on'); }});
        b.classList.add('on');
        state[kind] = kind === 'range' ? +b.dataset.v : b.dataset.v;
        try {{ localStorage.setItem('chart', JSON.stringify(state)); }} catch (e) {{}}
        draw();
      }});
    }});
    grp.querySelectorAll('button').forEach(function (b) {{
      var v = kind === 'range' ? +b.dataset.v : b.dataset.v;
      b.classList.toggle('on', v === state[kind]);
    }});
  }});
  draw();
}})();
</script>

<script>
(function () {{
  var tabs = document.querySelectorAll('nav.dtabs button');
  var panes = {{}};
  tabs.forEach(function (b) {{ panes[b.dataset.tab] = document.getElementById(b.dataset.tab); }});
  function show(key) {{
    tabs.forEach(function (x) {{
      var on = x.dataset.tab === key;
      x.setAttribute('aria-selected', on ? 'true' : 'false');
      panes[x.dataset.tab].hidden = !on;
    }});
  }}
  tabs.forEach(function (b) {{ b.addEventListener('click', function () {{ show(b.dataset.tab); }}); }});
  // 알림을 누르면 /stock/코드.html#d-news 처럼 온다. 그 탭을 열고, #n…/#d… 항목이면 거기로 간다.
  function fromHash() {{
    var h = (location.hash || '').slice(1);
    if (!h) return;
    if (panes[h]) {{ show(h); return; }}
    var el = document.getElementById(h);
    if (!el) return;
    var sec = el.closest('section');
    if (sec && panes[sec.id]) show(sec.id);
    el.scrollIntoView({{block: 'center'}});
    el.classList.add('hit');
  }}
  fromHash();
  window.addEventListener('hashchange', fromHash);
}})();
</script>

<footer>뉴스와 공시가 어긋나면 공시가 기준입니다.</footer>
</div></body></html>"""


def write_atomic(path, text: str) -> None:
    """임시 파일에 쓰고 바꿔치기한다.

    18:30 일일 작업과 5분 시세 작업이 같은 파일을 쓸 수 있다. 그대로 겹치면
    누군가 반쯤 쓰인 페이지를 열게 되므로 교체는 한 번에 일어나야 한다.
    """
    # 임시 이름에 프로세스 번호를 넣는다. 안 넣으면 웹 서버(종목 담을 때)와
    # 5분 사이클이 같은 '.tmp' 에 동시에 쓰다가, 한쪽이 rename 해 간 뒤
    # 다른 쪽이 이어 쓰는 일이 생긴다. 실제로 반쪽짜리 HTML 이 만들어져
    # 서버가 그걸 읽다 UnicodeDecodeError 로 연결을 끊었다.
    # 프로세스 번호만으로는 부족하다 — 웹 서버는 요청마다 스레드를 쓴다.
    # 같은 프로세스에서 동시에 두 번 쓰면 이름이 겹쳐 한쪽이 죽는다.
    import os, tempfile
    fd, name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.",
                                suffix=".tmp")
    from pathlib import Path as _P
    tmp = _P(name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def build_user(user: str) -> None:
    """한 사람 화면만 만든다.

    새 계정을 만든 직후처럼 한 명만 바뀐 게 확실할 때 쓴다. 전원을 다시
    만드는 동안 브라우저를 기다리게 할 이유가 없다.
    """
    d = WEB / "u" / user
    d.mkdir(parents=True, exist_ok=True)
    write_atomic(d / "index.html", build(user))


def main() -> None:
    import universe as U
    users = U.user_names()

    if users:
        # 사람마다 자기 화면. 종목 상세 페이지는 종목 단위라 공용으로 둔다.
        for u in users:
            build_user(u)
        print(f"대시보드 {len(users)}명 생성 → {WEB / 'u'} ({', '.join(users)})")

        # 계정을 지워도 화면 폴더는 그대로 남아 있었다. 지금은 서버가 막고
        # 있어 보이지는 않지만, 같은 아이디를 다시 만들면 새로 만들기 전까지
        # 남의 옛 화면이 잠깐 서빙될 수 있다. 그때그때 지운다.
        import shutil
        live = set(users)
        for d in (WEB / "u").iterdir():
            if d.is_dir() and d.name not in live:
                shutil.rmtree(d, ignore_errors=True)
                print(f"  없어진 계정 화면 정리 — {d.name}")
        # 사용자를 안 쓰던 때의 화면이 남아 있으면 로그인 없이 보일 수 있다.
        old = WEB / "index.html"
        if old.exists():
            old.unlink()
    else:
        out = WEB / "index.html"
        write_atomic(out, build())
        print(f"대시보드 생성 → {out}")

    # 보유 종목 상세 페이지
    import judge as _judge
    data = {
        "survival": {r["종목명"]: r for r in read("survival.csv")},
        "quotes": {r["종목코드"]: r for r in read("quotes.csv")},
        "judged": _judge.load(),            # 맥클 판단 — 공시·뉴스마다 톤·이유
        "news": defaultdict(list),
        "trials": defaultdict(list),
        "dilution": {r["종목명"]: r for r in read("dilution.csv")},
        "ohlc": defaultdict(list),
        "overhang": defaultdict(list),
    }
    for r in read("overhang.csv"):
        data["overhang"][r["종목명"]].append(r)
    # 상세 화면 일봉용. 카드 스파크라인과 달리 시가·고가·저가까지 쓴다.
    for r in sorted(read("prices_daily.csv"), key=lambda x: x.get("일자", "")):
        o, h_, l, c_ = (num(r.get("시가")), num(r.get("고가")),
                        num(r.get("저가")), num(r.get("종가")))
        if o and h_ and l and c_:
            data["ohlc"][r.get("종목명", "")].append(
                {"d": r.get("일자", ""), "o": o, "h": h_, "l": l, "c": c_,
                 "v": num(r.get("거래량")) or 0})
    for r in read("news.csv"):
        data["news"][r["종목명"]].append(r)
    for r in read("trials.csv"):
        data["trials"][r["종목명"]].append(r)

    sub = WEB / "stock"
    sub.mkdir(exist_ok=True)
    made = 0
    for r in read("report.csv"):
        if r.get("그룹") not in (HOLDING,) + INTEREST:
            continue
        code = r.get("종목코드")
        if not code:
            continue
        write_atomic(sub / f"{code}.html", detail_page(r, data))
        made += 1
    print(f"종목 상세 {made}개 생성 → {sub}")


if __name__ == "__main__":
    main()
