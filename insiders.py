"""내부자 매매 — 회사를 가장 잘 아는 사람이 자기 돈으로 무엇을 했는가.

임원·주요주주 특정증권등 소유상황보고서(D002)를 읽는다.

왜 본문까지 읽나
  요약 API(elestock)에는 '어떻게' 늘었는지가 없다. 그래서 주식매수선택권
  행사·무상증자·상속으로 늘어난 것까지 전부 '매수'로 잡힌다.
  실제로 알테오젠 부사장의 7,200주 증가는 스톡옵션 행사였다.
  본문 '다. 세부변동내역' 의 보고사유·비고에 취득 방법이 적혀 있어 그걸 읽는다.

신호로 볼 수 있는 것은 장내·장외 매수뿐이다.
  장내매수    자기 돈을 쓴 것. 몇 안 되는 검증된 신호로 알려져 있다
  스톡옵션    보상이다. 주가 전망과 무관
  무상증자    가만히 있어도 늘어난다
  상속·증여   지분 이동일 뿐

매도는 신호로 읽지 않는다. 세금·상속·자금 사정 등 이유가 너무 다양하다.
다만 대표이사·최대주주의 장내매도가 반복되면 그건 따로 표시한다.

실행:  python insiders.py                # universe 종목
       python insiders.py --market 60    # 최근 60일 전 시장 스캔
"""

import csv
import json
import re
import sys
import time
from collections import defaultdict
from datetime import date, timedelta

import requests

import config
import disclosure

LIST_API = "https://opendart.fss.or.kr/api/list.json"
DETAIL_TY = "D002"                       # 임원ㆍ주요주주특정증권등소유상황보고서
# 파싱 규칙을 고치면 예전 캐시가 그대로 살아나 옛 결과를 계속 돌려준다.
# 지우는 대신 경로에 판번호를 둔다.
CACHE = config.DATA_DIR / "insider_body_v7"
# 원문은 따로 남긴다. 파서를 고칠 때마다 수천 건을 다시 내려받지 않으려면
# 이게 있어야 한다(공시 원문은 한번 확정되면 바뀌지 않는다).
RAW = config.DATA_DIR / "disclosure_text"

# 취득·처분 방법. 앞에 있는 것부터 맞춰 본다(먼저 걸리는 쪽이 구체적).
METHODS = [
    ("장내매수", ("장내매수", "장내 매수", "시장매수")),
    ("장내매도", ("장내매도", "장내 매도", "시장매도")),
    ("장외매수", ("장외매수", "장외 매수", "시간외매수", "블록딜매수")),
    ("장외매도", ("장외매도", "장외 매도", "시간외매도", "블록딜매도")),
    ("스톡옵션", ("주식매수선택권", "스톡옵션", "신주인수권행사")),
    ("무상증자", ("무상증자", "주식배당", "액면분할", "무상")),
    ("유상증자", ("유상증자", "유상신주", "실권주")),
    ("상속증여", ("상속", "증여", "재산분할")),
    ("전환행사", ("전환청구", "전환권행사", "교환청구")),
    ("합병분할", ("합병", "분할", "포괄적교환")),
    ("신규보고", ("신규보고", "신규 보고", "신규상장", "임원선임", "신규선임", "공모")),
    ("보고제외", ("보고제외", "임원퇴임", "퇴임")),
]

REAL_BUY = ("장내매수", "장외매수")
REAL_SELL = ("장내매도", "장외매도")


def num(text) -> int | None:
    t = re.sub(r"[^\d\-]", "", str(text or ""))
    if not t or t in ("-",):
        return None
    try:
        return int(t)
    except ValueError:
        return None


def method_of(*texts: str) -> str:
    blob = " ".join(t or "" for t in texts)
    for label, words in METHODS:
        if any(w in blob for w in words):
            return label
    return "미상"


def split_numbers(n: list[int]) -> tuple[int | None, int | None]:
    """숫자 줄들에서 (증감, 단가) 를 골라낸다.

    표는 [변동전, 증감, 변동후, 단가] 인데 빈 칸이 '-' 로 와서 줄이 빠진다.
    그래서 개수만으로는 어느 칸이 빠졌는지 알 수 없다.
    변동전 + 증감 = 변동후 라는 관계로 확인해서 맞춰야 한다.
    """
    for i in range(len(n) - 2):
        if n[i] + n[i + 1] == n[i + 2]:
            price = n[i + 3] if len(n) > i + 3 else None
            return n[i + 1], price
    # 산술이 안 맞으면 어느 칸이 빠진 건지 확실하지 않다. 이때 단가를 추측하면
    # 주식수를 단가로 읽어 금액이 조 단위로 튄다(프로티나 1.2조가 그 사례).
    # 단가는 포기하고 증감만 살린다 — 금액을 지어내는 것보다 낫다.
    if len(n) == 3:                      # 변동전이 '-' 인 신규보고: [증감, 변동후, 단가]
        return (n[0], n[2]) if n[0] == n[1] else (n[1], None)
    if len(n) >= 1:
        return n[0], None
    return None, None


def raw_text(rcept_no: str) -> str:
    RAW.mkdir(parents=True, exist_ok=True)
    p = RAW / f"{rcept_no}.txt"
    if p.exists():
        return p.read_text(encoding="utf-8")
    text = disclosure.fetch_text(rcept_no)
    p.write_text(text, encoding="utf-8")
    return text


# 보고자 구분 — 여기가 핵심이다.
# 국민연금 같은 연기금은 '주요주주'라 이 서식으로 보고하지만, 그건 내부자가
# 자기 돈으로 산 것이 아니라 기관 수급이다. 한 보고서에 매수·매도가 수십 건씩
# 오가는 것이 그 표시다(롯데쇼핑 53매수/49매도가 전부 국민연금이었다).
INSTITUTION_WORDS = ("연기금", "전문투자자", "자산운용", "투자신탁", "은행",
                     "보험", "증권", "공단", "기금", "캐피탈", "펀드")


# 값이 '-' 로 비어 있으면 바로 다음 항목의 라벨이 이어진다. 그걸 값으로
# 읽으면 직위가 '선임일' 같은 이상한 값이 된다.
HEADER_LABELS = {"보고구분", "보고자 구분", "성명(명칭)", "생년월일 또는 사업자등록번호 등",
                 "주소(본점소재지)[읍ㆍ면ㆍ동까지만 기재]", "발행회사와의 관계",
                 "임원(등기여부)", "직위명", "선임일", "퇴임일", "주요주주",
                 "업무상 연락처및 담당자", "소속회사", "부 서", "직 위",
                 "전화번호", "성 명", "팩스번호", "이메일 주소", "한 글", "한자(영문)"}


def label_after(lines: list[str], label: str, within: int = 2) -> str:
    for i, l in enumerate(lines):
        if l == label or l.startswith(label):
            for j in range(i + 1, min(i + 1 + within, len(lines))):
                v = lines[j].strip()
                if v in HEADER_LABELS:
                    return ""
                if v and v != "-":
                    return v
            return ""
    return ""


def parse_header(text: str) -> dict:
    """보고자가 임원인지 기관인지 가른다."""
    # 보고자 정보는 '세부변동내역' 앞에 전부 들어 있다. 더 앞쪽에서 자르려고
    # 제목 문구로 찾으면 표지의 같은 문구에 먼저 걸려 헤더가 통째로 잘린다.
    cut = text.find("세부변동내역")
    head = text[:cut] if cut > 0 else text[:6000]
    lines = [l.strip() for l in head.splitlines() if l.strip()]

    reporter = label_after(lines, "보고자 :") or label_after(lines, "성명(명칭)", 3)
    kind = label_after(lines, "보고자 구분")
    officer = label_after(lines, "임원(등기여부)")
    title = label_after(lines, "직위명")

    if officer in ("등기임원", "비등기임원"):
        who = "임원"
    elif any(w in (kind + reporter) for w in INSTITUTION_WORDS):
        who = "기관"
    else:
        who = "주요주주"
    return {"보고자": reporter, "보고자구분": kind, "등기여부": officer,
            "직위": title, "유형": who}


# 변동일 표기가 회사마다 다르다. '2026년 06월 01일' 도 있고 '2026.06.01' 도 있다.
# 한쪽만 받으면 그 형식을 쓰는 회사는 변동이 0건으로 나와 조용히 사라진다
# (지투지바이오 34건이 전부 이 이유로 빠져 있었다).
DATE_RE = re.compile(r"\d{4}\s*[년.\-/]\s*\d{1,2}\s*[월.\-/]\s*\d{1,2}\s*일?\.?")


def parse_body(rcept_no: str) -> list[dict]:
    """'다. 세부변동내역' 표를 뜯는다.

    본문은 표가 줄 단위로 펼쳐져 온다. 한 변동 건은
      보고사유 / 변동일 / 종류 / 변동전 / 증감 / 변동후 / 단가 / 비고
    순서인데 값이 비면 줄이 통째로 빠지므로 위치로 세지 않는다.
    대신 '날짜가 나온 줄'을 한 건의 시작으로 보고 그 뒤 숫자들을 모은다.
    """
    CACHE.mkdir(parents=True, exist_ok=True)
    cached = CACHE / f"{rcept_no}.json"
    if cached.exists():
        try:
            return json.loads(cached.read_text(encoding="utf-8"))
        except Exception:
            pass

    try:
        text = raw_text(rcept_no)
    except Exception:
        return []
    if not text:
        return []

    meta = parse_header(text)
    start = text.find("세부변동내역")
    body = text[start:] if start >= 0 else text
    lines = [l.strip() for l in body.splitlines() if l.strip()]

    rows, cur = [], None
    for i, l in enumerate(lines):
        if DATE_RE.fullmatch(l):
            reason = lines[i - 1] if i else ""
            if cur:
                # 바로 앞 줄은 '다음' 행의 보고사유다. 그대로 두면 이전 행의
                # 비고로 섞여 취득 방법이 뒤바뀐다(신규상장이 장내매도로 잡혔다).
                if cur["비고"] and cur["비고"][-1] == reason:
                    cur["비고"].pop()
                rows.append(cur)
            cur = {"사유": reason, "변동일": l, "숫자": [], "비고": []}
            continue
        if cur is None:
            continue
        if l.startswith("합 계") or l.startswith("합계") or l.startswith("*"):
            break
        # 단가는 '6,137 ( 원 )' 처럼 단위가 붙어 온다. 그대로 두면 숫자가 아닌 줄로
        # 밀려나 단가가 통째로 사라진다(→ 금액을 못 구한다).
        m = re.fullmatch(r"(-?[\d,]+(?:\.\d+)?)\s*(?:\(\s*원\s*\))?", l)
        v = num(m.group(1)) if m else None
        if v is not None:
            cur["숫자"].append(v)
        else:
            cur["비고"].append(l)
    if cur:
        rows.append(cur)

    out = []
    for r in rows:
        change, price = split_numbers(r["숫자"])
        out.append({
            "사유": r["사유"], "변동일": r["변동일"],
            "증감": change, "단가": price,
            "방법": method_of(r["사유"], *r["비고"]),
            **meta,
        })

    cached.write_text(json.dumps(out, ensure_ascii=False), encoding="utf-8")
    return out


def reports(days: int, corp_code: str | None = None) -> list[dict]:
    """기간 내 D002 공시 목록. corp_code 를 주면 그 회사만."""
    end = date.today()
    bgn = end - timedelta(days=days)
    out, page = [], 1
    while True:
        params = {"crtfc_key": config.get("DART_API_KEY"),
                  "bgn_de": bgn.strftime("%Y%m%d"), "end_de": end.strftime("%Y%m%d"),
                  "page_no": page, "page_count": 100}
        if corp_code:
            params["corp_code"] = corp_code
        else:
            params["pblntf_detail_ty"] = DETAIL_TY
        try:
            body = config.session().get(LIST_API, timeout=30, params=params).json()
        except Exception:
            break
        if body.get("status") != "000":
            break
        for it in body.get("list", []):
            nm = it.get("report_nm") or ""
            if "특정증권등소유상황보고" not in nm:
                continue
            if nm.strip().startswith("["):        # 정정본은 원본과 중복된다
                continue
            out.append(it)
        if page >= body.get("total_page", 1):
            break
        page += 1
        time.sleep(0.05)
    return out


def collect(items: list[dict], label: str = "") -> list[dict]:
    hist = price_history()
    rows = []
    for i, it in enumerate(items, 1):
        for ch in parse_body(it["rcept_no"]):
            if not ch.get("증감"):
                continue
            rows.append({
                "보고일": it.get("rcept_dt", ""),
                "변동일": ch["변동일"],
                "종목명": it.get("corp_name", ""),
                "종목코드": (it.get("stock_code") or "").strip(),
                "유형": ch.get("유형", ""),
                "보고자": ch.get("보고자", ""),
                "직위": ch.get("직위", ""),
                "등기여부": ch.get("등기여부", ""),
                "방법": ch["방법"],
                "방향": "매수" if ch["증감"] > 0 else "매도",
                "증감주식수": ch["증감"],
                "단가": ch.get("단가") or "",
                "금액": (abs(ch["증감"]) * ch["단가"]) if ch.get("단가") else "",
                "사유": ch["사유"][:30],
                "링크": f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={it["rcept_no"]}',
            })
            # 매매가가 '그때' 주가 범위에서 어디쯤이었나.
            #
            # 기준일은 보고일이 아니라 변동일(실제로 사고판 날)이다. 보고는
            # 며칠~몇 달 뒤에 하는데(중앙 7일·평균 23일·최대 3년), 보고일까지의
            # 주가로 재면 판 뒤에 오른 값까지 섞여 판단이 뒤집힌다.
            # 삼성전자 2026.02.25 매도는 그날 기준 98%(최고가권)인데 7월에
            # 보고돼 64%로 찍혔고, 반대로 엘앤씨바이오는 74%인데 94%가 됐다.
            # 매도 144건 중 38%가 5%p 이상 달라졌고 고점권 판정 28건이 뒤집혔다.
            r = rows[-1]
            when = _day8(r.get("변동일")) or _day8(r.get("보고일"))
            pct = price_percentile(hist.get(r["종목명"], []), when,
                                   ch.get("단가") or 0)
            r["주가위치%"] = pct if pct is not None else ""
            r["고점권매도"] = "Y" if (pct is not None and pct >= HIGH_PCT
                                  and ch["방법"] in REAL_SELL) else ""
            r["저점권매수"] = "Y" if (pct is not None and pct <= LOW_PCT
                                  and ch["방법"] in REAL_BUY) else ""
        if i % 50 == 0:
            print(f"  {label}{i}/{len(items)}건 파싱")
        time.sleep(0.05)
    return rows


# 내부자가 '언제' 팔았는지가 '얼마나' 팔았는지보다 중요할 때가 있다.
# 프로티나 정소이 이사는 상장 후 최고가 다음날(105,105원)에 팔았고 주가는
# 그 뒤 -81% 빠졌다. 금액은 3.2억으로 작아서 금액만 보면 눈에 안 띈다.
HIGH_PCT = 80        # 이 백분위 이상에서 판 매도를 '고점권'으로 본다
LOW_PCT = 25         # 반대로 이 아래에서 산 매수는 '저점권' — 더 강한 신호다
WINDOW = 252         # 비교 구간(영업일). 약 1년


def band(pct: int) -> str:
    """백분위를 사람 말로. 상위 0% 는 '상위 0퍼센트'가 아니라 최고가 수준이다."""
    top = 100 - pct
    if top <= 1:
        return "1년 최고가 수준"
    if pct <= 1:
        return "1년 최저가 수준"
    return f"1년 중 상위 {top}% 구간" if pct >= 50 else f"1년 중 하위 {pct}% 구간"


def price_history() -> dict[str, list[tuple[str, float]]]:
    """{종목명: [(일자, 종가)]} — 오름차순."""
    path = config.DATA_DIR / "prices_daily.csv"
    if not path.exists():
        return {}
    out = defaultdict(list)
    with path.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            try:
                out[r["종목명"]].append((r["일자"], float(r["종가"])))
            except (KeyError, TypeError, ValueError):
                continue
    for v in out.values():
        v.sort()
    return out


def _day8(v) -> str:
    """'2026.04.20' · '2026년 04월 20일' · '20260420' → '20260420'. 못 읽으면 빈 문자열."""
    import re as _re
    d = _re.sub(r"[^0-9]", "", str(v or ""))
    return d[:8] if len(d) >= 8 else ""


def price_percentile(hist: list[tuple[str, float]], day: str, price: float) -> int | None:
    """그날까지의 주가 범위에서 이 값이 몇 백분위인가.

    거래일 기준으로 자른다. 매도 이후의 주가까지 넣고 계산하면 '나중에 보니
    고점이었다'가 되어 버려서, 그 시점에 알 수 있었는지를 못 잰다.
    """
    if not hist or not price:
        return None
    d = f"{day[:4]}-{day[4:6]}-{day[6:]}" if len(day) == 8 else day
    past = [c for (t, c) in hist if t <= d][-WINDOW:]
    if len(past) < 30:
        return None
    return round(sum(1 for c in past if c < price) / len(past) * 100)


def summarize(rows: list[dict]) -> list[dict]:
    """종목별 — 진짜 매수만 따로 센다."""
    by = defaultdict(list)
    for r in rows:
        by[(r["종목명"], r["종목코드"])].append(r)

    out = []
    for (name, code), rs in by.items():
        # 연기금·자산운용은 '주요주주'로 이 서식에 잡히지만 내부자가 아니다.
        # 그쪽은 기관 수급이라 다른 축(flows)에서 이미 보고 있다.
        rs = [r for r in rs if r.get("유형") != "기관"]
        buys = [r for r in rs if r["방법"] in REAL_BUY]
        sells = [r for r in rs if r["방법"] in REAL_SELL]
        buy_amt = sum(r["금액"] for r in buys if r["금액"])
        sell_amt = sum(r["금액"] for r in sells if r["금액"])
        if not buys and not sells:
            continue
        def timed(items, flag):
            got = [r for r in items if r.get(flag) == "Y"]
            got.sort(key=lambda r: r["보고일"], reverse=True)
            if not got:
                return 0, ""
            s = got[0]
            who = s.get("보고자") or s.get("유형", "")
            pos = s.get("직위")
            return len(got), (f'{who}{"(" + pos + ")" if pos else ""} '
                              f'{abs(int(s["증감주식수"])):,}주 {int(s["단가"]):,}원 '
                              f'— {band(int(s["주가위치%"]))} ({s["보고일"]})')

        n_top, note = timed(sells, "고점권매도")
        n_low, note_buy = timed(buys, "저점권매수")
        out.append({
            "종목명": name, "종목코드": code,
            "장내매수건": len(buys), "장내매도건": len(sells),
            "고점권매도건": n_top, "고점권매도": note,
            "저점권매수건": n_low, "저점권매수": note_buy,
            "임원매수건": sum(1 for r in buys if r.get("유형") == "임원"),
            "매수한사람": " · ".join(sorted({f'{r.get("보고자","")}({r.get("직위") or r.get("유형","")})'
                                          for r in buys if r.get("보고자")})[:4]),
            "매수금액": round(buy_amt), "매도금액": round(sell_amt),
            "순매수금액": round(buy_amt - sell_amt),
            # 장내와 장외는 뜻이 다르다. 장내는 자기 돈으로 시장에서 산 것이라
            # 확신 신호로 읽히지만, 장외(블록딜)는 대개 지분 이동이다 —
            # 한미사이언스 907억이 그랬다(신동국 1,727억 매수 / 임종훈 821억
            # 매도, 경영권 분쟁). 그걸 '내부자가 907억어치 샀다' 로 내보내면
            # 정반대로 읽힌다. 나눠서 적고, 읽는 쪽이 고르게 한다.
            "장내매수금액": round(sum(float(r.get("금액") or 0) for r in buys
                                 if r["방법"] == "장내매수")),
            "장외매수금액": round(sum(float(r.get("금액") or 0) for r in buys
                                 if r["방법"] == "장외매수")),
            "보상성증가건": sum(1 for r in rs if r["방법"] in ("스톡옵션", "무상증자")),
            "최근": max(r["보고일"] for r in rs),
        })
    out.sort(key=lambda r: -r["순매수금액"])
    return out


def main() -> None:
    argv = sys.argv[1:]
    market = "--market" in argv
    days = 60
    if market:
        i = argv.index("--market")
        if i + 1 < len(argv) and argv[i + 1].isdigit():
            days = int(argv[i + 1])

    if market:
        items = reports(days)
        print(f"최근 {days}일 전 시장 임원 보고 {len(items):,}건 — 본문 파싱")
    else:
        import universe
        matched, _, _ = universe.resolve()
        items = []
        for c in matched:
            got = reports(365, c["corp_code"])
            for g in got:
                g.setdefault("corp_name", c["corp_name"])
                g["stock_code"] = c["stock_code"]
            items += got
            print(f'  {c["corp_name"]:<16} {len(got):>3}건')
        print(f"\nuniverse {len(matched)}종목 · 보고 {len(items)}건 — 본문 파싱")

    rows = collect(items)
    if not rows:
        print("변동 내역을 찾지 못했습니다.")
        return

    out = config.DATA_DIR / ("insiders_market.csv" if market else "insiders.csv")
    config.write_csv(out, rows)

    kinds = defaultdict(int)
    for r in rows:
        kinds[r["방법"]] += 1
    print(f"\n변동 {len(rows)}건의 내역")
    for k, v in sorted(kinds.items(), key=lambda x: -x[1]):
        mark = "  ← 진짜 매수" if k in REAL_BUY else ""
        print(f'  {k:<10}{v:>6}건{mark}')

    summ = summarize(rows)
    sp = config.DATA_DIR / ("insider_score_market.csv" if market else "insider_score.csv")
    if summ:
        config.write_csv(sp, summ)

        print(f"\n장내·장외 매수가 있었던 종목 상위 20")
        print(f'{"종목명":<18}{"매수건":>6}{"매수금액":>14}{"매도건":>6}{"순매수":>14}  최근')
        print("─" * 76)
        for r in summ[:20]:
            print(f'{r["종목명"][:16]:<18}{r["장내매수건"]:>6}{r["매수금액"]:>14,}'
                  f'{r["장내매도건"]:>6}{r["순매수금액"]:>14,}  {r["최근"]}')

    print(f"\n저장 → {out} · {sp}")
    print("\n스톡옵션·무상증자로 늘어난 것은 매수가 아니다. 위 표는 그것을 뺀 수치다.")


if __name__ == "__main__":
    main()
