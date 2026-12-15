"""후보 — 2026-11-12 규칙 교체(research/rule_search.py, 미리 정한 합격선 통과).

규칙   최근 사업연도 순이익 흑자 · PER 15 미만 · 매출 +10% 이상 (성장하는 싼 회사)
       시총 500억 이상 · 60일 평균 거래대금 5억 이상.
       − 최근 90일 전환사채·유상증자·전환청구권행사·최대주주변경 공시
       − 최근 분기 영업이익률이 작년 같은 분기보다 크게 떨어진 회사(그 시즌 하위 10%)
       − 부실 탐지기(distress.py) 주의·위험 · 상장유지 요건(listing_rules.py) 시총미달·동전주
       추천 8 = 남은 것 중 시총 큰 2곳 + 나머지를 시총순으로 세워 같은 간격으로 6곳.
       (2026-11-13 10 → 8: research/timing_fewer — 시작 시점 굴리기 두 판 모두 10칸보다 안 나쁜 건 큰2+골고루6 하나)
성적   결산 2015~2024 10국면(그때 상장된 전 종목, 그새 폐지되면 마지막 종가), 8/18 사서 6개월:
       조합 2,625개 중 2015~19 다섯 국면을 모두 이기고 평균 +3%p 인 30개 → 상위 20개를 안 본
       2020~24 로 확인 → 통과 11개 중 조건이 가장 적은 것. 확인 4/5 이김 · +3.2%p,
       9국면 8번 이김 · 평균 +4.3%p · 최악 -0.5%p (시장 중앙값 대비).
       같은 판에서 흑자전환만은 9국면 2번 이김 · -3.5%p 였다(그래서 바꿨다).
한계   10곳짜리 목록은 어떻게 골라도 흔들린다(9국면 6~7번 이김). 튼튼한 건 그룹 전체다.
       큰 3+골고루 7 은 가장 나쁜 해가 가장 덜 나빴다(-2.0%p, 큰 10 은 -6.7). 매출증가 상위 10 은 5/9 라 버렸다.
       부실·상장요건 제외는 수익이 아니라 상장폐지를 피하려는 것이다(수익 검증은 안 했다).
빼는 조건 자체가 검증된 경고다(2022~26 표본 외, 3개월 시장 대비, 해마다 마이너스):
       전환청구 -6.5 · 최대주주변경 -5.8 · 유상증자 -4.5 · 전환사채 -3.6%p · 이익률 급락 -4.0%p

공시나 실적을 못 받으면 목록을 만들지 않는다. 빠진 채로 만들면 경고가 '없는'
종목으로 보이는데, 그 방향의 실수가 제일 나쁘다.
"""
import re
import sys
import time
from datetime import date, datetime, timedelta

import config

URL = "https://opendart.fss.or.kr/api/list.json"
FIN = "https://opendart.fss.or.kr/api/fnlttMultiAcnt.json"
FILINGS = config.DATA_DIR / "filings_recent.csv"
OUT = config.DATA_DIR / "recommend.csv"
META = config.DATA_DIR / "recommend_meta.csv"
LOG = config.DATA_DIR / "picks_log.csv"
RECORD = config.DATA_DIR / "picks_record.csv"
RULE = "PER15-매출10-경고·부실제외-8"  # 11-13 큰3+7 → 큰2+6. 옛 규칙(10칸·흑자전환) 기록은 picks_log 에 남긴다
FLOWS = config.DATA_DIR / "naver_flows"       # 종목별 날짜별 수급(네이버, 수량)
SPIKE_MULT, SPIKE_DAYS, SPIKE_FLOOR = 5.0, 10, 1e8
# 2019~2026 후보군 1,079종목 9,594건: 5배 스파이크 다음날 매수는 3개월 뒤 같은 종목
# 무작위 날짜보다 -9~-12%p (전 셀 0/10, research/spike_test.py). 스파이크가 곧 그 움직임이다.
SPIKE_NOTE = "최근 수급 급증 — 과거 이런 뒤 3개월은 그 종목 평소보다 -9~-12%p. 지금 사면 늦을 수 있음"
N_PICK, N_BIG = 8, 2         # 추천 8 = 시총 큰 2 + 나머지에서 골고루 6 (research/timing_fewer)
MAX_PER, MIN_SALES_GROWTH, MIN_CAP = 15.0, 10.0, 500e8   # research/rule_search.py 확정값
NET = ("당기순이익", "당기순이익(손실)", "연결당기순이익")

DAYS, BAD_DAYS = 100, 90
MIN_VALUE = 5e8                         # 60일 평균 거래대금(원)
MARGIN_CUT = -14.0                      # 시즌 하위 10% 경계의 과거 중앙값(%p) — 시즌 표본이 적을 때
QUARTER_WITHIN = 120                    # 이만큼 지난 분기 실적은 '최근' 이 아니다

BAD = ("전환청구권행사", "최대주주변경", "유상증자", "전환사채")   # 구체적인 것부터
# 남의 회사 일이거나 실제로 일어나지 않은 건. 휴젤은 '최대주주변경을 수반하는
# 주식담보제공' 이 같은 날 해제까지 났는데도 걸렸었다.
NOT_BAD = ("종속회사", "자회사", "타법인", "관계회사", "담보제공",
           "해제", "취소", "철회", "기각")
# 2022-01~2026-09 표본 외, 같은 종목 30일 중복 제거, 네이버 수정주가(research/warn_oos.py)
BASE_RATE = {"전환청구권행사": -6.5, "최대주주변경": -5.8, "유상증자": -4.5, "전환사채": -3.6}
# 이익률이 ±100% 안인 회사와 매출이 미미한 회사로 나눠 재도 둘 다 해마다
# 마이너스였다(research/margin_split.py). 매출이 거의 없는 바이오 등은 이익률
# 숫자가 -349%→-550% 처럼 읽기 어려워 말을 바꾼다.
MARGIN_NOTE = "과거 이런 회사는 3개월 뒤 시장보다 평균 -3.9%p (2018~26 9년 모두 마이너스)"
MARGIN_NOTE_TINY = "과거 이런 회사는 3개월 뒤 시장보다 평균 -4.2%p (2018~26 9년 모두 마이너스)"


def margin_line(mc):
    """알림에 붙일 한 줄. mc = (올해%, 작년%, 변화%p)."""
    now, was, ch = mc
    if abs(now) > 100 or abs(was) > 100:
        return f"매출에 비해 영업손실이 더 커졌습니다 — {MARGIN_NOTE_TINY}"
    return f"영업이익률 {was:.0f}% → {now:.0f}% ({ch:+.0f}%p) — {MARGIN_NOTE}"
SALES = ("매출액", "수익(매출액)", "영업수익", "매출")
OP = ("영업이익", "영업이익(손실)")


def _num(v, d=None):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return d


def _flat(t):
    return (t or "").replace(" ", "")


def rule_of(title):
    """경고 공시면 그 종류, 아니면 None."""
    t = _flat(title)
    if any(k in t for k in NOT_BAD):
        return None
    return next((k for k in BAD if k in t), None)


def is_bad(title):
    return rule_of(title) is not None


def base_rate(title):
    """알림에 붙일 과거 성적 한 줄. 경고 공시가 아니면 빈 문자열."""
    k = rule_of(title)
    if not k:
        return ""
    return f"과거 이 공시 뒤 3개월 시장보다 평균 {BASE_RATE[k]:+.1f}%p (2022~26 5년 모두 마이너스)"


# ── DART 공시 목록 ─────────────────────────────────────────
def _page(bgn, end, cls, ty, page):
    return config.fetch_json(URL, {
        "crtfc_key": config.get("DART_API_KEY"),
        "bgn_de": bgn, "end_de": end, "corp_cls": cls,
        "pblntf_ty": ty, "page_no": page, "page_count": 100})


def _fetch(bgn, end, cls, ty):
    out, page = [], 1
    while True:
        body = _page(bgn, end, cls, ty, page)
        status = body.get("status")
        if status == "013":
            return out
        if status != "000":
            raise config.FetchFailed(f"{status} {body.get('message', '')}")
        out += body.get("list", [])
        if page >= body.get("total_page", 1):
            return out
        page += 1
        time.sleep(0.05)


def refresh(days=DAYS):
    """최근 주요사항(B)·거래소공시(I) 제목. 이미 받은 날짜 뒤만 새로 받는다.

    한 번이라도 실패하면 옛 파일을 그대로 둔다 — 반쪽으로 덮으면 '공시가 없다' 가 된다.
    """
    want = (date.today() - timedelta(days=days)).strftime("%Y%m%d")
    old = [r for r in config.read_csv(FILINGS) if r["일자"] >= want] if FILINGS.exists() else []
    have = max((r["일자"] for r in old), default="")
    seen = {r["접수번호"] for r in old}
    start = want
    if have:                                  # 늦게 올라오는 건이 있어 이틀 겹쳐 받는다
        start = (datetime.strptime(have, "%Y%m%d").date() - timedelta(days=2)).strftime("%Y%m%d")
    rows, d, today = list(old), datetime.strptime(start, "%Y%m%d").date(), date.today()
    while d <= today:
        e = min(d + timedelta(days=29), today)
        for cls, mk in (("Y", "유가"), ("K", "코스닥")):
            for ty in ("B", "I"):
                for it in _fetch(d.strftime("%Y%m%d"), e.strftime("%Y%m%d"), cls, ty):
                    rc = it.get("rcept_no", "")
                    if rc in seen:
                        continue
                    seen.add(rc)
                    rows.append({"접수번호": rc, "일자": it.get("rcept_dt", ""),
                                 "종목명": (it.get("corp_name") or "").strip(),
                                 "종목코드": it.get("stock_code", ""), "시장": mk,
                                 "제목": " ".join((it.get("report_nm") or "").split())})
        d = e + timedelta(days=1)
    rows = [r for r in rows if r["일자"] >= want and r["종목코드"]]
    rows.sort(key=lambda r: r["일자"])
    config.write_csv(FILINGS, rows)
    return rows


# ── DART 실적(여러 회사) ───────────────────────────────────
def _corps():
    cur = {r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
    return {str(r["stock_code"]).strip(): r["corp_code"]
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv")
            if str(r.get("stock_code", "")).strip() in cur}


def _fin_batch(codes, year, rc) -> list[dict]:
    """한 묶음의 실적 레코드. 묶음이 깨지면 반으로 쪼개 다시 받는다.

    2026-10-06 부터 18번째 묶음(100곳)만 DART 가 JSON 대신 '요청하신 URL 을 찾을 수
    없습니다' HTML 을 200 으로 돌려줬다. 어느 한 곳 탓이 아니다 — 아무 한 곳을 빼고
    99곳을 보내도, 50곳씩 보내도 멀쩡히 온다. 그 100곳 조합만 막힌다. 원인은 모르지만
    쪼개면 받아지니 쪼갠다. 한 곳까지 쪼개도 안 오면 그건 진짜 장애라 그대로 올린다.
    """
    try:
        body = config.fetch_json(FIN, {"crtfc_key": config.get("DART_API_KEY"),
                                       "corp_code": ",".join(codes),
                                       "bsns_year": str(year), "reprt_code": rc}, timeout=25)
    except config.FetchFailed:
        if len(codes) == 1:
            raise
        h = len(codes) // 2
        print(f"  실적 묶음 {len(codes)}곳이 깨져 {h}+{len(codes) - h} 으로 쪼갭니다")
        return _fin_batch(codes[:h], year, rc) + _fin_batch(codes[h:], year, rc)
    st = body.get("status")
    if st == "013":
        return []
    if st != "000":
        raise config.FetchFailed(f"{st} {body.get('message', '')}")
    return body.get("list", [])


def _fin(corps, year, rc):
    """{종목코드: {s1,s0,o1,o0,n1,n0,d1,e1,filed}} — 이번 기간·작년 같은 기간. 연결 우선."""
    got = {}
    for i in range(0, len(corps), 100):
        for r in _fin_batch(corps[i:i + 100], year, rc):
            sc = (r.get("stock_code") or "").strip()
            nm = _flat(r.get("account_nm"))
            kind = ("s" if nm in SALES else "o" if nm in OP else "n" if nm in NET else
                    "d" if nm == "부채총계" else "e" if nm == "자본총계" else None)
            if not sc or not kind:
                continue
            g = got.setdefault(sc, {})
            if g.get(f"{kind}fs") == "CFS" and r.get("fs_div") != "CFS":
                continue
            g[f"{kind}fs"] = r.get("fs_div")
            g[f"{kind}1"], g[f"{kind}0"] = _num(r.get("thstrm_amount")), _num(r.get("frmtrm_amount"))
            g["filed"] = (r.get("rcept_no") or "")[:8]
        time.sleep(0.1)
    return got


RC_NAME = {"11013": "1분기", "11012": "반기", "11014": "3분기", "11011": "사업보고서"}
STALE: list[str] = []          # 이번 실행에서 옛 자료로 대신한 것들(화면 메모용)


def _cached(name, max_age_days, make, label=""):
    f = config.DATA_DIR / name
    def load():
        return {r["종목코드"]: {k: _num(v) if k != "filed" else v for k, v in r.items() if k != "종목코드"}
                for r in config.read_csv(f)}
    age = (time.time() - f.stat().st_mtime) / 86400 if f.exists() else None
    if age is not None and age < max_age_days:
        return load()
    try:
        got = make()
    except Exception as e:
        # 새로 못 받았다고 어제 멀쩡하던 자료까지 버리면 안 된다. 2026-10-06 DART 가 한 번
        # 응답을 못 줬을 때 후보 탭이 통째로 비었다. 옛 자료를 쓰고 며칠 지났는지 적는다.
        if age is None:
            raise
        STALE.append(f"{label or name} 실적은 {age:.0f}일 전 자료({type(e).__name__})")
        return load()
    config.write_csv(f, [{"종목코드": c, **g} for c, g in got.items()], allow_empty=True)
    return got


def _fy(today):
    """사업보고서 마감(3월 말) 전이면 재작년이 '최근 사업연도' 다."""
    return today.year - 1 if today.month >= 4 else today.year - 2


def _recent_quarters(today):
    """최근 120일 안에 제출이 몰렸을 분기들 — (연도, 보고서코드, 제출 마감 무렵)."""
    y = today.year
    cands = [(y - 1, "11014", date(y - 1, 11, 14)), (y - 1, "11011", date(y, 3, 31)),
             (y, "11013", date(y, 5, 15)), (y, "11012", date(y, 8, 14)),
             (y, "11014", date(y, 11, 14))]
    return [(yy, rc) for yy, rc, due in cands
            if due <= today + timedelta(days=15) and (today - due).days <= QUARTER_WITHIN + 30]


def _margin(g):
    s1, s0, o1, o0 = g.get("s1"), g.get("s0"), g.get("o1"), g.get("o0")
    if not (s1 and s0 and s1 > 0 and s0 > 0) or o1 is None or o0 is None:
        return None
    return o1 / s1 * 100, o0 / s0 * 100


def margin_change(code, title, filed):
    """보유 종목 분기·반기·사업보고서의 영업이익률 변화 — (올해%, 작년%, 변화%p) 또는 None.

    제목의 (연.월) 로 기간을 정하고, DART 가 돌려준 접수일이 이 공시와 같을 때만
    믿는다(결산월이 12월이 아닌 회사는 기간이 어긋날 수 있다).
    """
    key = (code, title, filed)
    if key in _MC:
        return _MC[key]
    _MC[key] = _margin_change(code, title, filed)
    return _MC[key]


_MC: dict = {}


def _margin_change(code, title, filed):
    m = re.search(r"\((\d{4})[.\-/](\d{1,2})\)", title or "")
    if not m or "첨부정정" in title:
        return None
    y, mm = int(m.group(1)), int(m.group(2))
    rc = ("11011" if "사업보고서" in title else "11012" if "반기" in title
          else {3: "11013", 9: "11014"}.get(mm))
    corp = _corps().get(code)
    if not rc or not corp:
        return None
    try:
        g = _fin([corp], y, rc).get(code)
    except config.FetchFailed:
        return None
    if not g or g.get("filed") != filed:
        return None
    mg = _margin(g)
    return (mg[0], mg[1], mg[0] - mg[1]) if mg else None


def _liquidity():
    """최근 60 거래일 평균 거래대금 · 종목명 · 시장 (패널)."""
    files = sorted((config.DATA_DIR / "panel").glob("*.csv"))[-60:]
    tot, cnt, info = {}, {}, {}
    for f in files:
        for r in config.read_csv(f):
            c = r["종목코드"]
            tot[c] = tot.get(c, 0) + (_num(r.get("거래대금"), 0) or 0)
            cnt[c] = cnt.get(c, 0) + 1
            info[c] = (r.get("종목명", ""), r.get("시장", ""))
    return {c: tot[c] / cnt[c] for c in tot if cnt[c] >= 20}, info


def _caps():
    """최근 영업일 전 종목 시총(거래소 Open API). ({종목코드: 시총원}, 기준일)."""
    import krx_open
    try:
        day, rows = krx_open.nearest(date.today().strftime("%Y%m%d"))
    except Exception:
        return {}, ""
    return {c: v["cap"] for c, v in rows.items() if v.get("cap")}, day


def build(filings=None):
    """(행들, 메모). 행 = 후보 + 걸러낸 것(사유 포함). 자료가 모자라면 비운다."""
    today = date.today()
    filings = filings if filings is not None else config.read_csv(FILINGS)
    if not filings:
        return [], "공시를 아직 받지 못했습니다."
    newest = max(r["일자"] for r in filings)
    if (today - datetime.strptime(newest, "%Y%m%d").date()).days > 5:
        return [], f"공시 수집이 {newest} 에 멈춰 있습니다 — 목록을 만들지 않습니다."

    corps = _corps()
    cl = sorted(corps.values())
    fy = _fy(today)
    STALE.clear()
    try:
        ann = _cached(f"cand_annual3_{fy}.csv", 7, lambda: _fin(cl, fy, "11011"), f"{fy}년 사업보고서")
        qs = {}
        for yy, rc in _recent_quarters(today):
            qs[(yy, rc)] = _cached(f"cand_q2_{yy}_{rc}.csv", 1, lambda yy=yy, rc=rc: _fin(cl, yy, rc),
                                   f"{yy}년 {RC_NAME[rc]}")
    except config.FetchFailed as e:
        return [], f"실적을 받지 못했습니다({e}) — 목록을 만들지 않습니다."
    if len(ann) < 1000:
        return [], f"{fy}년 사업보고서 실적이 {len(ann)}곳뿐입니다 — 목록을 만들지 않습니다."

    # 이익률 급락 — 그 시즌 하위 10%. 표본이 적으면 과거 경계(-14%p)
    drop, cut_note = {}, []
    q_cut = (today - timedelta(days=QUARTER_WITHIN)).strftime("%Y%m%d")
    for key, got in qs.items():
        ch = {c: mg[0] - mg[1] for c, g in got.items() if (mg := _margin(g)) and g.get("filed", "") >= q_cut}
        if not ch:
            continue
        vals = sorted(ch.values())
        cut = vals[len(vals) // 10] if len(vals) >= 300 else MARGIN_CUT
        cut_note.append(f"{key[0]} {({'11013': '1분기', '11012': '반기', '11014': '3분기', '11011': '사업'})[key[1]]} "
                        f"{len(vals)}곳·경계 {cut:.1f}%p")
        for c, v in ch.items():
            if v <= cut and (c not in drop or got[c]["filed"] > drop[c][1]):
                drop[c] = (v, got[c]["filed"])

    bad_cut = (today - timedelta(days=BAD_DAYS)).strftime("%Y%m%d")
    warned = {}
    for r in filings:
        if r["일자"] >= bad_cut and is_bad(r["제목"]):
            warned.setdefault(r["종목코드"], []).append(r)

    liq, info = _liquidity()
    sector = {r["종목코드"]: r.get("업종명", "") for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
    lastq = {}
    for got in qs.values():
        for c, g in got.items():
            if g.get("filed", "") >= q_cut and (c not in lastq or g["filed"] > lastq[c]["filed"]):
                lastq[c] = g
    recent = {}
    for r in filings:
        if r["일자"] >= bad_cut and not r["제목"].startswith("["):
            recent.setdefault(r["종목코드"], []).append(r["제목"])

    caps, cap_day = _caps()
    if len(caps) < 1500:
        return [], f"시총 자료가 {len(caps)}종목뿐입니다 — 목록을 만들지 않습니다."
    distress = {r["종목코드"]: r for r in config.read_csv(config.DATA_DIR / "distress.csv")} \
        if (config.DATA_DIR / "distress.csv").exists() else None
    listing = {r["종목코드"]: r.get("경보", "") for r in config.read_csv(config.DATA_DIR / "listing_rules.csv")} \
        if (config.DATA_DIR / "listing_rules.csv").exists() else None
    if distress is None or listing is None:
        return [], "부실 탐지·상장유지 요건 자료가 없습니다 — 목록을 만들지 않습니다(빠진 채로 만들면 위험한 회사가 '깨끗해' 보인다)."

    rows = []
    for c, g in ann.items():
        o1, o0, n1 = g.get("o1"), g.get("o0"), g.get("n1")
        s1, s0 = g.get("s1"), g.get("s0")
        cap = caps.get(c)
        if n1 is None or n1 <= 0 or not cap or cap < MIN_CAP or o1 is None or o0 is None:
            continue
        per = cap / n1
        sg = (s1 / s0 - 1) * 100 if s1 and s0 and s0 > 0 else None
        if per >= MAX_PER or sg is None or sg < MIN_SALES_GROWTH:
            continue
        if liq.get(c, 0) < MIN_VALUE:
            continue
        name, mk = info.get(c, ("", ""))
        why = []
        if c in warned:
            w = warned[c][-1]
            why.append(f'{w["일자"][4:6]}/{w["일자"][6:]} {rule_of(w["제목"])}')
        if c in drop:
            why.append(f"영업이익률 {drop[c][0]:+.1f}%p")
        d = distress.get(c)
        if d and d.get("부실등급") in ("주의", "위험"):
            why.append(f'부실 {d["부실등급"]}({d["부실점수"]}점: {d.get("근거", "")})')
        lw = listing.get(c, "")
        if "시총미달" in lw or "동전주" in lw:
            why.append(f"상장요건 {lw}")
        q = lastq.get(c) or {}
        src = q if q.get("d1") is not None and q.get("e1") else g
        dr = src["d1"] / src["e1"] * 100 if src.get("d1") is not None and (src.get("e1") or 0) > 0 else None
        rows.append({"구분": "", "종목명": name or c, "종목코드": c, "시장": mk, "업종": sector.get(c, ""),
                     "PER": f"{per:.1f}", "시총억": f"{cap / 1e8:.0f}", "순이익억": f"{n1 / 1e8:.0f}",
                     "영업이익억": f"{o1 / 1e8:.0f}", "전년영업이익억": f"{o0 / 1e8:.0f}",
                     "매출억": f"{s1 / 1e8:.0f}" if s1 else "", "전년매출억": f"{s0 / 1e8:.0f}" if s0 else "",
                     "매출증가율": f"{sg:.0f}" if sg is not None else "",
                     "부채비율": f"{dr:.0f}" if dr is not None else "",
                     "거래대금억": f"{liq[c] / 1e8:.0f}",
                     "요약": _story(o1, o0, sg, q, dr, per), "확인할점": _checks(q, dr, sg, liq[c]),
                     "공시요약": _disc_summary(recent.get(c, [])), "사유": " · ".join(why)})

    # 추천 — 걸러지지 않은 후보를 시총순으로 세워 큰 N_BIG 곳 + 나머지에서 같은 간격으로 N_PICK-N_BIG 곳.
    # 규칙의 힘은 중소형에서 강하고(research/rule_robust C) 큰 10곳은 대형주 장세에 기댄다(G).
    # 9국면: 큰 10 = 7/9·평균 +12.2·최악 -6.7 / 큰 3+골고루 7 = 6/9·+6.0·최악 -2.0 (2026-11-12, 사용자 선택)
    ok = sorted((r for r in rows if not r["사유"]), key=lambda r: -float(r["시총억"]))
    rest = ok[N_BIG:]
    step = len(rest) / (N_PICK - N_BIG) if rest else 1
    spread = [rest[int(step * i + step / 2)] for i in range(N_PICK - N_BIG)] if len(rest) >= N_PICK - N_BIG else rest
    today_top = [r["종목코드"] for r in ok[:N_BIG] + spread]
    # 화면의 '이번 달 추천' 은 그 달에 기록한 목록으로 고정한다. 매일 다시 뽑으면
    # 어제는 와이지엔터, 오늘은 브이엠 — 성적표에 적힌 목록과 화면이 달라진다.
    # 오늘 기준으로 새로 들어올 종목은 '미리보기' 로 따로 보인다.
    month = date.today().strftime("%Y%m")
    logged = [r["종목코드"] for r in (config.read_csv(LOG) if LOG.exists() else [])
              if r.get("규칙") == RULE and r.get("구분") == "추천" and r.get("월") == month]
    fixed = logged or today_top
    # 11-18: 기록한 종목이 그 뒤 기본 조건(PER·매출)에서 빠지면 rows 에 아예 없어서 화면 추천이
    # 조용히 7곳이 됐다(대원강업). 성적표와 맞추려면 남겨야 한다 — 빈 행을 만들어 크게 알린다.
    have = {r["종목코드"] for r in rows}
    if rows:
        logrows = {r["종목코드"]: r for r in config.read_csv(LOG)
                   if r.get("규칙") == RULE and r.get("월") == month} if logged else {}
        for c in logged:
            if c in have:
                continue
            lr = logrows.get(c, {})
            blank = {k: "" for k in rows[0]}
            blank.update({"종목코드": c, "종목명": lr.get("종목명", c), "시장": lr.get("시장", ""),
                          "시총억": "0", "사유": "기록 뒤 기본 조건(PER 15 미만·매출 +10%)에서 빠짐",
                          "요약": "이번 달 기록 종목이지만 지금은 PER·매출 조건 밖 — 숫자를 다시 볼 것"})
            rows.append(blank)
    order = {c: i for i, c in enumerate(fixed)}
    preview = [c for c in today_top if c not in order]
    for r in rows:
        c = r["종목코드"]
        r["구분"] = ("추천" if c in order else "미리보기" if c in preview
                   else "제외" if r["사유"] else "후보")
        sp = spike_recent(c) if r["구분"] in ("추천", "미리보기") else None
        r["추격주의"] = f"{sp[0][4:6]}/{sp[0][6:]} 수급 {sp[1]:.0f}배" if sp else ""
        if sp and r["구분"] in ("추천", "미리보기"):
            r["확인할점"] = " · ".join(x for x in (r["확인할점"], SPIKE_NOTE) if x)
        if r["구분"] == "추천" and r["사유"]:
            # 기록한 뒤에 경고가 생긴 종목. 목록에선 안 빼지만(성적표와 맞춰야 한다) 크게 알린다.
            r["확인할점"] = " · ".join(x for x in (f"기록 뒤 경고 발생: {r['사유']}", r["확인할점"]) if x)
    rank = {"추천": 0, "미리보기": 1, "후보": 2, "제외": 3}
    rows.sort(key=lambda r: (rank[r["구분"]], order.get(r["종목코드"], 0) if r["구분"] == "추천"
                             else -float(r["시총억"])))
    n_ok = sum(1 for r in rows if r["구분"] != "제외")
    n_prev = sum(1 for r in rows if r["구분"] == "미리보기")
    note = (f"{fy}년 실적 · 시총 {cap_day} 기준 'PER 15 미만·매출 +10%' {len(rows)}종목 중 "
            f"{len(rows) - n_ok}종목을 걸렀습니다 "
            f"(경고 공시 {sum(1 for r in rows if r['종목코드'] in warned)} · 이익률 급락 "
            f"{sum(1 for r in rows if r['종목코드'] in drop)} · 부실/상장요건 "
            f"{sum(1 for r in rows if '부실 ' in r['사유'] or '상장요건' in r['사유'])}). 공시 {newest} 까지"
            + (f" · 이번 달 목록은 {month[:4]}-{month[4:]} 기록 기준, 오늘 다시 뽑으면 {n_prev}종목이 새로 들어옴" if logged else "")
            + (f" · 분기 실적 {', '.join(cut_note)}" if cut_note else "")
            + (" · ⚠ " + " · ".join(STALE) if STALE else ""))
    return rows, note


def _eok(v):
    # 1억이 안 되면 반올림해 '-0억' 이 된다(GS피앤엘 작년 영업손실). 소수 한 자리로.
    return f"{v / 1e8:,.1f}억" if abs(v) < 1e8 else f"{v / 1e8:,.0f}억"


def _story(o1, o0, sg, q, dr, per):
    """확인된 숫자로만 쓰는 한두 문장. 지어내는 말은 넣지 않는다."""
    s = f"매출이 {sg:.0f}% 늘었고 PER {per:.1f}배입니다. "
    if o1 > 0 and o0 < 0:
        s += f"영업이익은 {_eok(o0)} 적자에서 {_eok(o1)} 흑자로 돌아섰습니다."
    elif o1 > 0:
        s += f"영업이익 {_eok(o0)} → {_eok(o1)}."
    else:
        s += f"다만 영업이익은 {_eok(o1)} 적자입니다(순이익만 흑자)."
    qo1, qo0 = q.get("o1"), q.get("o0")
    if qo1 is not None and qo0 is not None:
        if qo1 > 0 and qo1 > qo0:
            s += f" 최근 분기에도 이익이 늘었습니다({_eok(qo0)} → {_eok(qo1)})."
        elif qo1 > 0:
            s += f" 최근 분기에도 흑자를 이어갔습니다({_eok(qo1)})."
        else:
            s += f" 다만 최근 분기는 다시 적자입니다({_eok(qo1)})."
    if dr is not None and dr >= 200:
        s += f" 부채비율이 {dr:.0f}%로 높은 편입니다."
    return s


def _checks(q, dr, sg, liq):
    """사기 전에 직접 봐야 할 것. 규칙이 대신 못 하는 판단의 출발점."""
    out = []
    if q.get("o1") is not None and q["o1"] <= 0:
        out.append("최근 분기 영업적자 — 작년 이익이 일회성인지")
    if dr is not None and dr >= 200:
        out.append(f"부채비율 {dr:.0f}%")
    if sg is not None and sg >= 500:
        # GS피앤엘(+1,157%)은 2024년 말 분할 신설이라 작년 매출이 몇 달치뿐이었다.
        out.append("작년 매출이 올해의 1/6 이하 — 분할·합병·신규 사업으로 비교가 안 될 수 있음")
    elif sg is not None and sg >= 200:
        out.append("매출이 몇 배로 뛴 해 — 일회성 매출인지")
    if liq < 20e8:
        out.append("거래가 적음 — 사고팔 때 값이 튈 수 있음")
    return " · ".join(out)


# 최근 90일 공시를 종류별로 센다. 좋은 신호로 쓰지 않는다 — 계약·수주 같은
# '호재' 공시는 주가와 무관했다(research/tone_test). 이 회사에 요즘 무슨 일이
# 있는지 보여 주는 맥락일 뿐이다.
_DISC = (("공급계약", "공급계약"), ("단일판매", "공급계약"), ("수주", "수주"),
         ("시설투자", "시설투자"), ("타법인주식", "타법인 지분"), ("채무보증", "채무보증"),
         ("금전대여", "금전대여"), ("소송", "소송"), ("자기주식취득", "자사주 매입"),
         ("자기주식처분", "자사주 처분"), ("배당", "배당"), ("임상", "임상"), ("기술이전", "기술이전"))


def _disc_summary(titles):
    cnt = {}
    for t in titles:
        k = next((lab for key, lab in _DISC if key in _flat(t)), None)
        if k:
            cnt[k] = cnt.get(k, 0) + 1
    return " · ".join(f"{k} {v}" for k, v in sorted(cnt.items(), key=lambda kv: -kv[1])[:3])


# ── 기록과 성적 ────────────────────────────────────────────
def log_month(rows):
    """달마다 한 번 남긴다 — '추천'(상위 N_PICK)과 '후보'(걸러지지 않은 전체)를 따로.

    다른 규칙으로 남긴 옛 기록은 그대로 둔다(규칙을 바꿔도 옛 성적은 남아야 한다).
    구분 칸이 없는 옛 행은 후보 기록이다.
    """
    allr = config.read_csv(LOG) if LOG.exists() else []
    other = [r for r in allr if r.get("규칙") != RULE]
    old = [r for r in allr if r.get("규칙") == RULE]
    for r in old:
        r["구분"] = r.get("구분") or "후보"
    month = date.today().strftime("%Y%m")
    have = {(r["월"], r["구분"]) for r in old}
    px, day = _panel_last()
    added = 0
    for kind, picks in (("추천", [r for r in rows if r["구분"] == "추천"]),
                        ("후보", [r for r in rows if r["구분"] in ("추천", "미리보기", "후보")])):
        if (month, kind) in have or not picks:
            continue
        for p in picks:
            old.append({"규칙": RULE, "구분": kind, "월": month, "뽑은날": date.today().strftime("%Y%m%d"),
                        "종목명": p["종목명"], "종목코드": p["종목코드"], "시장": p["시장"],
                        "기준일": day, "기준가": (px.get(p["종목코드"]) or {}).get("종가", "")})
            added += 1
    config.write_csv(LOG, other + old, allow_empty=True)
    return added


def refresh_flows(codes):
    """후보 종목의 최근 60일 수급을 네이버에서 받아 종목별 파일에 합친다(종목당 1회).

    `page` 는 무시되고 `bizdate` 로 거슬러 가는 API 다. 최근분만 받으면 되니 한 번이면 된다.
    실패한 종목은 옛 파일을 그대로 둔다.
    """
    import requests
    FLOWS.mkdir(exist_ok=True)
    s = requests.Session()
    s.headers["User-Agent"] = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"
    n = 0
    for c in codes:
        try:
            r = s.get(f"https://m.stock.naver.com/api/stock/{c}/trend", params={"pageSize": 60}, timeout=10)
            items = r.json() if r.status_code == 200 else []
            items = items if isinstance(items, list) else items.get("list", [])
        except Exception:
            items = []
        if not items:
            continue
        f = FLOWS / f"{c}.csv"
        old = {x["일자"]: x for x in config.read_csv(f)} if f.exists() else {}
        for it in items:
            old[it["bizdate"]] = {"일자": it["bizdate"],
                                  "외인수량": _num(str(it.get("foreignerPureBuyQuant", "")).replace("+", ""), 0),
                                  "기관수량": _num(str(it.get("organPureBuyQuant", "")).replace("+", ""), 0),
                                  "개인수량": _num(str(it.get("individualPureBuyQuant", "")).replace("+", ""), 0),
                                  "종가": _num(it.get("closePrice"), 0), "거래량": _num(it.get("accumulatedTradingVolume"), 0)}
        config.write_csv(f, [old[k] for k in sorted(old)])
        n += 1
        time.sleep(0.3)
    return n


def spike_recent(code, days=SPIKE_DAYS):
    """최근 days 거래일 안에 기관+외인 순매수(원)가 60일 평균 절대값의 SPIKE_MULT 배를
    넘은 날이 있으면 (일자, 배수). 없으면 None."""
    f = FLOWS / f"{code}.csv"
    if not f.exists():
        return None
    rows = config.read_csv(f)
    amt = [(_num(r["기관수량"], 0) + _num(r["외인수량"], 0)) * _num(r["종가"], 0) for r in rows]
    best = None
    for i in range(max(60, len(rows) - days), len(rows)):
        prev = amt[i - 60:i]
        usual = sum(abs(v) for v in prev) / len(prev) if prev else 0
        if usual > 0 and amt[i] > 0 and amt[i] >= SPIKE_FLOOR and amt[i] / usual >= SPIKE_MULT:
            if best is None or amt[i] / usual > best[1]:
                best = (rows[i]["일자"], amt[i] / usual)
    return best


def _panel_last():
    files = sorted((config.DATA_DIR / "panel").glob("*.csv"))
    if not files:
        return {}, ""
    return {r["종목코드"]: r for r in config.read_csv(files[-1])}, files[-1].stem


def _panel_day(day):
    f = config.DATA_DIR / "panel" / f"{day}.csv"
    return {r["종목코드"]: r for r in config.read_csv(f)} if f.exists() else {}


def record():
    """뽑은 달·구분마다 그 뒤 성적 — 전 종목 중앙값 대비. 거래정지(거래량 0)는 뺀다.
    옛 규칙으로 뽑은 달도 계속 잰다(구분 앞에 '옛 규칙')."""
    log = config.read_csv(LOG) if LOG.exists() else []
    _, last_day = _panel_last()
    now = _panel_day(last_day)

    def ret(code, base_px, day_px):
        a, b = _num(base_px, 0), _num((day_px.get(code) or {}).get("종가"), 0)
        vol = _num((day_px.get(code) or {}).get("거래량"), 0)
        return (b / a - 1) * 100 if a > 0 and b > 0 and vol > 0 else None

    groups, rows = {}, []
    for r in log:
        kind = r.get("구분") or "후보"
        groups.setdefault((r["월"], kind if r.get("규칙") == RULE else f"옛 규칙 {kind}"), []).append(r)
    for (month, kind), picks in sorted(groups.items(), key=lambda kv: (kv[0][0], "옛" in kv[0][1], kv[0][1] != "추천")):
        base = _panel_day(picks[0].get("기준일", ""))
        mine = sorted(v for p in picks if (v := ret(p["종목코드"], p.get("기준가"), now)) is not None)
        mkt = sorted(v for c, br in base.items() if (v := ret(c, br.get("종가"), now)) is not None)
        if not mine or len(mkt) < 50:
            continue
        med, mm = mine[len(mine) // 2], mkt[len(mkt) // 2]
        rows.append({"월": month, "구분": kind, "기준일": picks[0].get("기준일", ""), "현재일": last_day,
                     "종목수": len(mine), "수익률": f"{med:.1f}", "시장중앙값": f"{mm:.1f}",
                     "초과": f"{med - mm:.1f}", "이긴종목": sum(1 for v in mine if v > mm)})
    config.write_csv(RECORD, rows, allow_empty=True)
    return rows


def main():
    days = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else DAYS
    try:
        filings = refresh(days)
        print(f"  최근 공시 {len(filings):,}건 ({min(r['일자'] for r in filings)}~{max(r['일자'] for r in filings)})")
    except config.FetchFailed as e:
        print(f"  공시 수집 실패 — 지난 자료를 그대로 씁니다 ({e})")
        filings = None
    rows, note = build(filings)
    n_f = refresh_flows([r["종목코드"] for r in rows if r["구분"] != "제외"])
    if n_f:
        rows, note = build(filings)              # 새 수급으로 추격 주의를 다시 판정
        print(f"  수급 갱신 {n_f}종목")
    if rows:
        config.write_csv(OUT, rows)
    elif OUT.exists() and config.read_csv(OUT):
        # 오늘 못 만들었다고 어제 목록을 지우면 화면이 빈다. 목록은 두고 메모만 바꾼다.
        note = "오늘 목록을 못 만들어 지난 목록을 그대로 둡니다 — " + note
        print("  (지난 목록 유지)")
    else:
        config.write_csv(OUT, rows, allow_empty=True)
    config.write_csv(META, [{"메모": note, "만든날": date.today().strftime("%Y%m%d"), "규칙": RULE}])
    print(f"  {note}")
    for r in [x for x in rows if x["구분"] in ("추천", "미리보기")]:
        print(f"    {r['구분']:<4} {r['종목명']:<14} 매출 {r['매출증가율']:>5}% · {r['추격주의'] or r['요약'][:50]}")
        if r["확인할점"]:
            print(f"         확인할 점: {r['확인할점']}")
    n = log_month(rows)
    if n:
        print(f"  이번 달 기록 {n}건을 {LOG.name} 에 더했습니다")
    for r in record():
        print(f"  [{r['월']} {r['구분']}] {r['종목수']}종목 {r['수익률']}% · 시장 {r['시장중앙값']}% · 초과 {r['초과']}%p")
    # 10-29: 공시 수집이 10-23 부터 매일 실패했는데 단계는 '완료'로 찍혀 6일간 아무도 몰랐다.
    # 지난 자료로 화면은 그대로 만들되, 사흘 넘게 묵었으면 실패로 끝내 매일 작업이 재시도·폰 알림을 하게 한다.
    if filings is None:
        newest = max((r["일자"] for r in config.read_csv(FILINGS)), default="") if FILINGS.exists() else ""
        if not newest or newest < (date.today() - timedelta(days=3)).strftime("%Y%m%d"):
            print(f"  ✗ 최근 공시가 {newest or '없음'} 에 멈춰 있습니다 — 실패로 끝냅니다")
            sys.exit(1)


if __name__ == "__main__":
    main()
