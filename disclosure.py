"""공시 원문을 받아 핵심 사실을 뽑아낸다.

제목만 봐서는 틀린 결론에 이른다. 실제 사례:

  넥스트칩 2025-08-14
    제목  "반기 검토(감사)의견 부적정등 사실확인(자본잠식률 100분의 50이상...)"
    본문   검토의견 = 적정
          자본총계 = -16.8억  → 완전자본잠식

  제목은 '부적정 또는 자본잠식' 둘 중 하나면 쓰는 통합 양식이라
  감사의견이 부적정인 것처럼 읽힌다. 실제로는 감사의견은 적정이고
  완전자본잠식이 문제였다 — 코스닥에서 사업연도말 완전자본잠식은
  즉시 상장폐지 사유이므로 오히려 더 심각하다.

공시는 모두 공개돼 있다. 격차는 정보가 아니라 해석에서 생긴다.

실행:  python disclosure.py <접수번호>        # 원문 텍스트
       python disclosure.py <접수번호> --facts # 핵심 수치만
"""

import html
import io
import re
import sys
import time
import zipfile

import requests

import config

URL = "https://opendart.fss.or.kr/api/document.xml"


CACHE = config.DATA_DIR / "disclosure_text"


def fetch_text(rcept_no: str) -> str:
    """공시 원문을 받아 태그를 걷어낸 텍스트로 돌려준다.

    한 번 받은 원문은 파일로 남긴다. 공시 원문은 접수번호가 같으면 내용도
    같아서 다시 받을 이유가 없는데, 캐시가 없어 매번 DART 를 두드리고 있었다
    (한 건에 수십 초씩 걸렸다). 파서를 고쳐 다시 읽을 때도 캐시가 있으면
    네트워크 없이 끝난다.
    """
    rcept_no = str(rcept_no).strip()
    CACHE.mkdir(parents=True, exist_ok=True)
    # 예전에는 압축 속 첫 파일을 본문으로 잘못 알고 저장했다. 그 캐시를 그대로
    # 읽으면 고친 보람이 없으므로 저장 이름을 바꿔 한 번 새로 받게 한다.
    hit = CACHE / f"{rcept_no}.v2.txt"
    if hit.exists():
        try:
            return hit.read_text(encoding="utf-8")
        except OSError:
            pass

    # 한 번 실패하면 그 공시는 그날 내내 '조회실패' 로 남는다. 실제로 알테오젠
    # 26년 2분기 잠정실적이 그렇게 빠졌다 — 접수 직후라 원문이 아직 안 올라온
    # 상태였다. 잠깐 쉬었다 두 번 더 두드린다.
    last = None
    for wait in (0, 3, 8):
        if wait:
            time.sleep(wait)
        try:
            res = config.session().get(URL, timeout=30, params={
                "crtfc_key": config.get("DART_API_KEY"), "rcept_no": rcept_no,
            })
            res.raise_for_status()
            if res.content[:2] != b"PK":
                raise RuntimeError(f"원문을 받지 못했습니다: {res.text[:120]}")
            break
        except Exception as e:
            last = e
    else:
        raise last

    with zipfile.ZipFile(io.BytesIO(res.content)) as z:
        # 압축 안에 파일이 여러 개면 첫 번째가 본문이 아니다. 사업보고서는
        # 첨부(감사보고서 등)가 앞에 오고 본문은 맨 뒤에 있다 — 그래서
        # 알테오젠 사업보고서를 읽으면 재무제표 주석만 나오고 요약재무정보도
        # 사업 내용도 통째로 없었다. 접수번호와 이름이 같은 파일이 본문이고,
        # 없으면 가장 큰 파일을 쓴다.
        names = z.namelist()
        pick = next((n for n in names if n == f"{rcept_no}.xml"), None)
        if pick is None:
            pick = max(names, key=lambda n: z.getinfo(n).file_size)
        raw = z.read(pick)

    for enc in ("utf-8", "euc-kr", "cp949"):
        try:
            doc = raw.decode(enc)
            break
        except UnicodeDecodeError:
            continue
    else:
        doc = raw.decode("utf-8", errors="replace")

    doc = re.sub(r"<(script|style)[^>]*>.*?</\1>", "", doc, flags=re.S | re.I)
    doc = re.sub(r"</(tr|p|div|table|br)\s*>", "\n", doc, flags=re.I)
    doc = re.sub(r"</t[dh]\s*>", "\t", doc, flags=re.I)
    doc = re.sub(r"<[^>]+>", "", doc)
    doc = html.unescape(doc)

    lines = [" ".join(l.split()) for l in doc.splitlines()]
    text = "\n".join(l for l in lines if l)
    try:
        hit.write_text(text, encoding="utf-8")
    except OSError:
        pass          # 캐시는 편의일 뿐이라 실패해도 그냥 넘어간다
    return text


def won(text: str) -> float | None:
    m = re.search(r"(-?[\d,]{4,})", text)
    if not m:
        return None
    try:
        return float(m.group(1).replace(",", ""))
    except ValueError:
        return None


# 어떤 파서를 돌릴지는 '제목'으로 정한다.
# 본문에 단어가 있는지로 판별하면, 유상증자 공시에 우연히 들어 있는
# '감사의견' 때문에 자본잠식 파서가 돌아 엉뚱한 숫자를 만든다(실제로 겪음).
FORMS = {
    "delisting": ["상장폐지승인을위한의안상정"],
    "audit": ["검토(감사)의견", "감사의견", "자본잠식"],
    "supply": ["공급계약", "판매ㆍ공급", "판매·공급"],
    "bio": ["투자판단", "기술이전", "라이선스", "라이센스", "마일스톤", "임상", "품목허가"],
}

# 바이오 공시에서 자주 오해되는 지점.
# 언론은 '총 1조 규모 기술수출'로 쓰지만 실제 확정된 돈은 계약금뿐이고
# 나머지는 임상 단계마다 성공해야 받는 조건부 금액이다.
# '마일스톤'이라는 단어만으로는 갈리지 않는다. 이미 달성해서 받는 돈인지,
# 앞으로 달성해야 받는 돈인지를 봐야 한다.
#   "마일스톤 달성에 따른 기술료 수령 예정"   → 확정
#   "단계별 마일스톤 달성 시 최대 1조"        → 조건부
ACHIEVED = ["달성에 따른", "달성으로", "달성하여", "달성함에", "수령 예정",
            "수령하였", "수취하였", "지급받았", "Invoice"]
CONFIRMED_WORDS = ["계약금", "선급금", "upfront", "확정"]
CONTINGENT_WORDS = ["달성 시", "달성시", "성공 시", "성공시", "총 규모", "총규모",
                    "최대", "로열티", "경상기술료", "향후", "예정된 마일스톤"]

# 금액보다 먼저 봐야 할 것은 '무슨 일이 일어났는가'다.
# 펩트론 2025-09-22 은 기술이전 '종료' 공시인데 금액만 뽑으면
# 돈을 받은 것처럼 읽힌다 — 실제로는 4년 된 계약이 깨진 악재였다.
EVENT_BAD = ["종료", "해지", "해제", "취하", "철회", "중단", "반려", "취소",
             "실패", "반환", "회수", "미승인", "거절", "지연"]
EVENT_GOOD = ["체결", "승인", "허가", "달성", "수령", "수취", "성공", "선정",
              "등록", "개시", "획득", "확대"]

MONEY = re.compile(
    r"(?:USD|US\$|\$)\s?[\d,]+(?:\.\d+)?"          # USD 15,000,000
    r"|[\d,]+(?:\.\d+)?\s?(?:억원|억|조원|조|백만불|만불|만달러)"  # 219.4억원
)


def form_of(report_nm: str) -> str | None:
    for form, keys in FORMS.items():
        if any(k in report_nm for k in keys):
            return form
    return None


ITEMS = ("매출액", "영업이익", "당기순이익")


# 표에 적힌 단위. '백만원' 안에 '원' 이 들어 있으므로 긴 것부터 본다.
# 삼성전자 잠정실적은 '조원' 이라 값이 79.10 처럼 소수로 온다.
UNITS = (("백만원", 1_000_000), ("조원", 1_000_000_000_000),
         ("억원", 100_000_000), ("천원", 1_000), ("원", 1))


def _scale(lines: list[str], i: int) -> int:
    """i 번째 줄이 속한 표의 단위 배수.

    공시마다 표 단위가 다르다 — 손익구조 변동 공시는 '원', 잠정실적 공정공시는
    '백만원', 더러 '천원' 도 있다. 이걸 안 가리고 전부 원으로 읽으면 백만원짜리
    688억이 '0억' 으로 찍힌다(실제로 그렇게 나갔다). 항목 줄에서 위로 거슬러
    올라가 가장 가까운 단위 표기를 쓴다.
    """
    for j in range(i, -1, -1):
        if "단위" not in lines[j]:
            continue
        # '백만 원' 처럼 띄어 쓰기도 한다. 붙여서 비교한다.
        flat = "".join(lines[j].split())
        for tok, mul in UNITS:
            if tok in flat:
                return mul
    return 1


def _num(t: str):
    """숫자 한 칸. 소수점이 있으면 float(= 비율), 없으면 int(= 금액).

    회계 표는 음수를 빼기표가 아니라 괄호로 적는다 — (3,111,949,030) 은
    마이너스 31억이다. 이걸 숫자로 못 읽으면 그 칸을 그냥 건너뛰고 아래
    엉뚱한 줄의 숫자를 대신 집는다. 프로티나 반기보고서에서 순손실 31억이
    849조로 찍힌 것이 그래서였다. 적자 기업은 거의 전부 이 표기를 쓴다.
    """
    t = t.strip().replace(",", "")
    neg = False
    # 음수 표기가 세 가지다: -1234, (1,234), △1,234. 삼성전자 반기보고서의
    # 부문간 내부거래 제거액이 △271,085 로 적혀 있다.
    if t[:1] in ("△", "▲", "−", "–"):
        t, neg = t[1:], True
    if re.fullmatch(r"\([\d.]+\)", t):        # (1,234) = -1234
        t, neg = t[1:-1], True
    if re.fullmatch(r"-?\d+", t):
        return -int(t) if neg else int(t)
    if re.fullmatch(r"-?\d+\.\d+", t):
        return -float(t) if neg else float(t)
    return None


def _quarterly(lines: list[str], i: int, mul: int) -> dict | None:
    """잠정실적 공정공시의 표. 칸이 이렇게 늘어선다.

        매출액 · 당해실적 · 68,894 · 71,599 · -3.8 · - · 18,643 · 269.5 · -
                          (당기)   (전기)  (전기대비%) (전년동기) (전년동기대비%)

    '흑자적자전환여부' 칸은 숫자가 아니라 건너뛴다. 아래 '누계실적' 줄부터는
    다른 기간이므로 거기서 멈춘다.
    """
    n = []
    for j in range(i + 1, min(i + 14, len(lines))):
        if "누계실적" in lines[j]:
            break
        v = _num(lines[j])
        if v is not None:
            n.append(v)
    if len(n) < 3:
        return None
    now, prev = n[0] * mul, n[1] * mul
    rec = {"당해": now, "직전": prev, "증감": now - prev, "증감률": None}
    # 전기대비 증감율이 '-' 로 비어 있으면(적자라 계산이 안 되는 경우) 뒤 칸이
    # 통째로 한 칸씩 당겨진다. 그때 4번째를 전년동기로 읽으면 엉뚱한 값이
    # 들어온다. 그래서 3번째 칸이 정말 (당기-전기)/전기 인지 직접 계산해
    # 맞춰 보고, 맞을 때만 그 뒤를 전년동기로 믿는다.
    if _agrees(n[2], n[0], n[1]):
        rec["증감률"] = n[2]
        if len(n) >= 4:
            rec["전년동기"] = n[3] * mul
    return rec


def _agrees(pct, now, prev) -> bool:
    """pct 가 (now-prev)/prev 와 같은 값인지. 칸이 밀렸는지 가려내는 자물쇠."""
    if prev == 0:
        return False
    want = (now - prev) / abs(prev) * 100
    return abs(pct - want) <= max(0.5, abs(pct) * 0.02)


def _yearly(lines: list[str], i: int, mul: int) -> dict | None:
    """손익구조 변동 공시의 표. [당해, 직전, 증감금액, 증감비율] 이 한 줄씩."""
    nums = []
    for j in range(i + 1, min(i + 7, len(lines))):
        v = _num(lines[j])
        if v is None:
            if nums:
                break
            continue
        nums.append(v)
    if len(nums) < 3:
        return None
    return {"당해": nums[0] * mul, "직전": nums[1] * mul, "증감": nums[2] * mul,
            "증감률": nums[3] if len(nums) > 3 else None}


def earnings_change(lines: list[str]) -> dict:
    """실적 표를 읽어 항목별 {당해, 직전, 증감, 증감률, 전년동기} 를 돌려준다.

    표 모양이 두 가지다. 항목 바로 다음 줄이 '당해실적' 이면 분기 잠정실적,
    아니면 연간 손익구조 변동이다. 못 읽은 항목은 뺀다.
    """
    out = {}
    for i, l in enumerate(lines):
        name = l.strip().lstrip("- ").strip()
        if name not in ITEMS or name in out:
            continue
        nxt = lines[i + 1].strip() if i + 1 < len(lines) else ""
        mul = _scale(lines, i)
        rec = (_quarterly(lines, i, mul)
               if nxt.startswith(("당해실적", "당기실적"))
               else _yearly(lines, i, mul))
        if rec:
            out[name] = rec
    return out


def _eok(v: float) -> str:
    return f"{v / 1e8:,.0f}억"


def _yoy(v: dict) -> str:
    """전년 같은 기간과 견준 한 마디.

    분기 잠정실적을 직전 분기와만 견주면 계절성 때문에 방향이 뒤집혀 보인다.
    알테오젠 26년 2분기가 그랬다 — 전분기 대비로는 영업이익이 줄었지만
    전년 같은 분기는 적자였으니 실제로는 흑자 전환이다.
    """
    was = v.get("전년동기")
    if was is None:
        return ""
    now = v["당해"]
    if was < 0 <= now:
        return "전년동기 흑자 전환"
    if now < 0 <= was:
        return "전년동기 적자 전환"
    if was == 0:
        return ""
    return f"전년동기 {(now - was) / abs(was) * 100:+.0f}%"


def earnings_summary(ec: dict) -> str:
    """'매출 +79% 56억 · 영업적자 47억 확대 · 순적자 82억 축소' 같은 한 줄.

    이익 항목은 흑자·적자를 구분해 적는다. '영업이익 -28.6%' 라고만 쓰면
    적자가 줄어든 것인지 이익이 준 것인지 알 수 없다. 전년동기 값이 있으면
    그것도 덧붙인다 — 분기 실적은 그쪽이 방향을 더 정확히 말한다.
    """
    parts = []
    s = ec.get("매출액")
    if s:
        r = f' {s["증감률"]:+.0f}%' if s["증감률"] is not None else ""
        y = _yoy(s)
        parts.append(f'매출{r} {_eok(s["당해"])}' + (f" ({y})" if y else ""))

    for key, label in (("영업이익", "영업"), ("당기순이익", "순")):
        v = ec.get(key)
        if not v:
            continue
        now, was, d = v["당해"], v["직전"], v["증감"]
        # 괄호 안은 늘 규모(절댓값)를 적는다. '적자 전환 (-1,291억)' 처럼
        # 부호를 남기면 이중 부정이 되어 읽는 사람이 한 번 더 생각해야 한다.
        if was < 0 <= now:
            core = f"{label}흑자 전환 ({_eok(now)})"
        elif now < 0 <= was:
            core = f"{label}적자 전환 ({_eok(abs(now))})"
        elif now < 0:
            core = f'{label}적자 {_eok(abs(d))} {"축소" if d > 0 else "확대"} ({_eok(abs(now))})'
        else:
            core = f'{label}이익 {"증가" if d > 0 else "감소"} ({_eok(now)})'
        y = _yoy(v)
        parts.append(f"{core} · {y}" if y else core)
    return " · ".join(parts)


def earnings_tone(ec: dict) -> str:
    """호재 / 악재 / 혼조. 영업이익 흐름을 기준으로 본다.

    전년동기가 있으면 그쪽으로 방향을 잡는다. 분기 실적을 직전 분기와만
    견주면 계절성 때문에 좋은 실적이 악재로 뒤집힌다.
    """
    op = ec.get("영업이익") or ec.get("당기순이익")
    sales = ec.get("매출액")
    if not op:
        return ""

    def up(v: dict) -> bool:
        was = v.get("전년동기")
        return v["당해"] > was if was is not None else v["증감"] > 0

    op_up = up(op)
    if sales is None:
        return "호재" if op_up else "악재"
    sales_up = up(sales)
    if op_up and sales_up:
        return "호재"
    if not op_up and not sales_up:
        return "악재"
    return "혼조"


def period_of(report_nm: str) -> str:
    """'반기보고서 (2026.06)' → '26년 상반기'."""
    m = re.search(r"\((\d{4})[.\-/](\d{1,2})\)", report_nm or "")
    if not m:
        return ""
    yy, mm = m.group(1)[2:], int(m.group(2))
    if "사업보고서" in report_nm:
        return f"{yy}년 연간"
    if "반기" in report_nm:
        return f"{yy}년 상반기"
    # 분기보고서의 첫 칸은 그 분기 석 달치가 아니라 연초부터의 누적이다.
    # 3분기 보고서라면 아홉 달치다. '3분기' 라고만 적으면 석 달 실적으로
    # 읽혀 규모가 세 배로 부풀어 보인다.
    q = mm // 3 + (1 if mm % 3 else 0)
    return f"{yy}년 {q}분기" + (" 누적" if q > 1 else "")


def periodic_report(text: str, report_nm: str = "") -> dict:
    """정기보고서(사업·반기·분기)의 요약재무정보를 읽는다.

    이 셋은 오랫동안 '내용 없는 형식 공시'로 빼고 있었다. 정반대다 —
    한 해에 네 번밖에 안 나오는, 회사가 스스로 숫자를 다 적어 내는 유일한
    문서다. 실적 잠정공시는 매출·영업이익 몇 줄이지만 여기에는 재무상태,
    연구개발비, 최대주주 지분까지 들어 있다.

    다만 여기 표는 '기간이 다른 칸'을 나란히 둔다. 반기보고서라면
    첫 칸이 6개월 누적이고 그 옆은 작년 열두 달이다. 이걸 그대로 견주면
    "매출이 35% 줄었다"는 엉터리가 나온다. 그래서 표에서는 당기 값만
    가져오고, 전년 같은 기간과의 비교는 우리가 따로 모아 둔 분기 재무
    (financials_<연도>_<기간>.csv, 이미 YoY 가 계산돼 있다)에서 붙인다.
    """
    # 첨부만 다시 낸 정정에는 본문이 아예 없다. DART 가 내주는 문서가
    # 감사보고서 첨부 한 장뿐이라, 이걸 정기보고서로 읽으면 엉뚱한 표에서
    # 숫자를 집는다 — 우리산업 24년 매출 5,106억이 113억으로 찍혔다.
    # 본문은 원본 보고서 그대로이므로 여기서는 아무것도 뽑지 않는다.
    if "첨부정정" in (report_nm or ""):
        return {}
    out = {}
    lines = text.splitlines()
    # 기재정정이면 앞머리에 '정정 전/후' 표가 붙는다. 본문부터 읽는다.
    lines = lines[_body_start(lines):]
    # '요약재무정보' 라는 말은 한 보고서에 여러 번 나온다. 셋을 가려야 한다.
    #   · 앞쪽 목차 — SK하이닉스 사업보고서는 목차가 64행, 본문이 2,172행
    #   · 주석 속 "관계및공동기업의 요약재무정보" — 이름만 같고 남의 회사 표다
    #     (엘앤씨바이오에서 이걸 읽고 매출을 자회사 것으로 집었다)
    #   · 진짜 본문
    # 본문은 제목만 딱 있는 줄이고, 곧바로 단위 표기가 따라온다. 그걸로 가른다.
    title = re.compile(r"^(?:[\dIVX]+[.．]\s*|[가-힣][.．]\s*)?요약\s*(?:연결)?\s*재무정보$")
    i = -1
    for k, l in enumerate(lines):
        if not title.match(l.strip()):
            continue
        if any("단위" in x for x in lines[k:k + 12]):
            i = k
            break
    if i < 0:      # 형식이 다른 옛 보고서 — 숫자가 따라오는 자리라도 찾아본다
        for k, l in enumerate(lines):
            if title.match(l.strip()) and any(_num(x) is not None for x in lines[k:k + 40]):
                i = k
                break
    if i < 0:
        return out
    # 요약표 구간만 본다. 요약표에 손익 항목이 없는 회사도 있어서(HLB테라퓨틱스는
    # 자산·부채만 적는다) 범위를 넓혀 손익계산서까지 읽어 봤는데, 그쪽은 첫 칸이
    # 그 분기 석 달치라 누적 256억 자리에 126억이 들어왔다. 요약표는 누적으로
    # 적히고 손익계산서는 아니다 — 섞으면 안 된다. 없으면 없는 대로 둔다.
    win = lines[i:i + 400]

    def unit_at(k: int) -> int:
        """k 번째 줄이 속한 표의 단위.

        한 보고서 안에도 표마다 단위가 다르다 — 요약표는 백만원인데 바로 뒤
        재무제표는 원이다. 그래서 값이 있는 줄에서 '위로' 가장 가까운 단위
        표기를 쓴다. 문서 전체에 하나뿐인 것처럼 다루면, 소규모기업이라
        요약표가 아예 없는 보고서(프로티나)에서 앞 표의 백만원을 그대로
        가져다 원 단위 금액을 백만 배로 부풀린다.
        """
        # 위로 몇 줄까지만 볼지 정해 두면 안 된다. 삼성전자 요약연결재무정보는
        # 표가 길어서 매출액 줄이 단위 표기보다 100줄 넘게 아래에 있다 —
        # 90줄로 끊었더니 단위를 못 찾아 백만원을 원으로 읽었고 매출 305조가
        # 3억으로 찍혔다. 이 표(요약재무정보 구간) 안이면 끝까지 거슬러 본다.
        for j in range(k, -1, -1):
            if "단위" in win[j]:
                flat = "".join(win[j].split())
                got = next((m for tok, m in UNITS if tok in flat), None)
                if got:
                    return got
        return _scale(lines, i)

    def first(*labels):
        """라벨 줄 바로 뒤 첫 숫자 = 당기 값. 그 뒤 칸은 기간이 달라 안 쓴다."""
        for label in labels:
            for k, l in enumerate(win):
                if l.strip().replace(" ", "").startswith(label):
                    for j in range(k + 1, min(k + 4, len(win))):
                        v = _num(win[j])
                        if v is not None:
                            return v * unit_at(k)
        return None

    got = {
        "매출액": first("매출액", "영업수익"),
        "영업이익": first("영업이익(손실)", "영업이익", "영업손실"),
        "당기순이익": first("연결당기순이익", "당기순이익(손실)", "당기순이익", "반기순이익"),
        "자산총계": first("자산총계"),
        "부채총계": first("부채총계"),
        "자본총계": first("자본총계"),
    }
    out.update({k: v for k, v in got.items() if v is not None})

    # 부채비율 — 자본이 0 이하면 계산이 뜻을 잃는다(완전자본잠식).
    자본, 부채 = out.get("자본총계"), out.get("부채총계")
    if 자본 is not None and 부채 is not None:
        out["부채비율%"] = round(부채 / 자본 * 100, 1) if 자본 > 0 else None
        if 자본 <= 0:
            out["사건"] = "완전자본잠식 — 자본총계가 0 이하입니다"

    # 연구개발비. 바이오·반도체에서는 매출보다 이쪽이 회사의 방향을 말한다.
    j = next((k for k, l in enumerate(lines) if "연구개발비용" in l or "연구개발비" in l), -1)
    if j >= 0:
        for k in range(j, min(j + 30, len(lines))):
            if "매출액" in lines[k] and "비율" in lines[k].replace(" ", ""):
                for m in range(k + 1, min(k + 6, len(lines))):
                    v = _num(lines[m])
                    if v is not None and 0 < v < 1000:
                        out["연구개발비율%"] = v
                        break
                break
    return out


def sales_mix(text: str, total: float | None = None) -> list[tuple[str, float]]:
    """정기보고서의 '품목별 매출 현황' 표에서 무엇을 팔아 번 돈인지 뽑는다.

    매출 1,405억이라는 한 줄보다, 그 가운데 93%가 기술용역이라는 게 회사를
    말한다. 표 모양은 품목마다 '수출 / 내수 / 부분합계' 가 붙고 맨 끝에
    전체합계가 온다. 품목 이름은 부분합계 위쪽에서 숫자도 구분도 아닌
    첫 줄이다.

    스스로 검증된다 — 부분합계를 다 더하면 전체합계가 되고, 그 값은 요약
    재무정보의 매출액과 같아야 한다. 어긋나면 잘못 읽은 것이므로 버린다.
    """
    lines = [l.strip() for l in text.splitlines()]
    lines = lines[_body_start(lines):]
    # 표 이름이 회사마다 다르다 — '품목별 매출 현황'(알테오젠), '매출 실적'
    # (해성디에스), '매출현황'(파마리서치), '주요 제품별 매출실적'(삼성전자).
    # 다만 그 표들은 모두 '4. 매출 및 수주상황' 아래에 있다. 거기서 시작한다.
    # 제목 줄만 잡는다. 본문에 "'4. 매출 및 수주상황' 항목을 참고하시기
    # 바랍니다" 같은 안내가 있어서, 그냥 포함 여부로 찾으면 엉뚱한 자리(삼성전자는
    # 원재료 매입액 표)에 내려앉는다.
    # 이 제목도 목차에 한 번, 본문에 한 번 나온다. 첫 번째를 집으면 목차에
    # 내려앉아 표가 없다(SK하이닉스는 목차 52행, 본문 1,772행이었다).
    # 진짜 표에는 곧바로 단위 표기가 따라붙는다. 그걸로 가른다.
    def _real(k: int) -> bool:
        return any("단위" in x for x in lines[k:k + 14])

    i = next((k for k, l in enumerate(lines)
              if len(l) < 30 and l.lstrip("0123456789. 　").startswith("매출 및 수주상황")
              and _real(k)), -1)
    if i < 0:
        i = next((k for k, l in enumerate(lines)
                  if len(l) < 34 and "매출" in l
                  and any(w in l for w in ("품목별", "매출실적", "매출 실적", "매출현황"))
                  and _real(k)), -1)
    if i < 0:
        return []
    mul = 1
    for j in range(i, min(i + 8, len(lines))):
        if "단위" in lines[j]:
            flat = "".join(lines[j].split())
            mul = next((m for tok, m in UNITS if tok in flat), 1)
            break

    # 표 안 낱말은 '내 수', '수 출', '비 고' 처럼 띄어 쓴다. 공백을 지우고 본다.
    def flat(x: str) -> str:
        return x.replace(" ", "")

    skip = {"수출", "내수", "부분합계", "소계", "계", "전체합계", "합계",
            "구분", "품목", "제품", "상품", "매출유형", "대분류", "사업부문",
            "금액", "비율", "비고", "당반기", "판매구분", "-", ""}
    SUB = ("부분합계", "소계", "계")
    import re as _r
    newtab = _r.compile(r"^[나다라마바사]\s*[.．]\s*\S")
    out = []
    for k in range(i, min(i + 300, len(lines))):
        # 다음 표가 시작되면 멈춘다. 안 그러면 '다. 주요 매출처' 의 소계까지
        # 끌어와 합계가 매출액의 두 배가 된다(알테오젠이 그랬다).
        if out and (newtab.match(lines[k]) or "단위" in lines[k]):
            break
        if flat(lines[k]) not in SUB:
            continue
        v = next((_num(lines[j]) for j in range(k + 1, min(k + 3, len(lines)))
                  if _num(lines[j]) is not None), None)
        if v is None:
            continue
        # 품목 이름은 '수출 / 내수' 와 그 값들 위에 있다. 기간 칸이 셋이고
        # 금액·비율이 따로 서면 스무 줄 넘게 떨어진다(파마리서치는 17줄).
        name = next((lines[j] for j in range(k - 1, max(k - 26, -1), -1)
                     if flat(lines[j]) not in skip
                     and _num(lines[j]) is None
                     and not lines[j].startswith("$")), "")
        if name:
            out.append((name, v * mul))
    # 소계 방식이 못 읽거나 검증에 걸리면 부문별 방식으로 다시 본다.
    # 삼성전자는 소계가 없는데도 뒤쪽 표의 '계' 몇 개가 잡혀 out 이 비지
    # 않았고, 그래서 부문별 방식으로 넘어가 보지도 못한 채 버려졌다.
    def _fallback():
        return _sales_by_segment(lines, i, mul, total, skip)

    if not out:
        return _fallback()

    # 표 안의 '합계' 행은 믿지 않는다. 수출·내수로 한 번 더 갈라져 있어서
    # 해성디에스에서는 수출합계(3,903억)를 전체합계로 잘못 집었다. 대신
    # 소계를 다 더한 값이 요약재무정보의 매출액과 맞는지로 검증한다 —
    # 서로 다른 표에서 나온 두 숫자가 맞아떨어지면 잘못 읽었을 리 없다.
    if not total:
        return []
    # 맨 아래 총계 행도 '계' 라서 품목처럼 딸려 온다. 매출액과 같은 값이면
    # 그건 품목이 아니라 총계다 — 빼야 나머지 합이 매출액과 맞는다.
    # 매출액과 같은 값은 맨 아래 총계 행이므로 뺀다. 여기(소계 방식)에서는
    # 예외를 두지 않는다 — 삼성전자는 뒤쪽 표의 '계' 한 줄이 총계와 같은
    # 값으로 잡히는데, 그걸 살려 두면 진짜 부문별 표로 넘어가 보지도 못하고
    # '매출 전부가 용역 및 기타매출' 이라는 엉뚱한 답이 나간다.
    out = [(n, v) for n, v in out if abs(v - total) > abs(total) * 0.02]
    if not out:
        return _fallback()
    # 품목별 표는 별도 기준이고 요약재무정보 매출액은 연결이라 조금 어긋난다
    # (우리산업 3.6%). 화면에는 금액이 아니라 비중만 적으므로 이 정도는
    # 견딜 수 있다. 다만 10% 넘게 벌어지면 다른 표를 읽었다고 보고 버린다.
    if abs(sum(v for _, v in out) - total) > abs(total) * 0.10:
        return _fallback()
    return sorted(out, key=lambda x: -x[1])


# 표 머리글로 쓰이는 줄. 부문 이름을 찾다가 여기까지 올라가면 멈춘다.
_HEADER = re.compile(
    r"^(?:제\s*\d+\s*기|20\d\d년|\(?단위|[IVX0-9]+\s*[.．]|[가-힣]\s*[.．]\s)"
    r"|^(?:부\s*문|매출유형|품\s*목|구\s*분|대분류|사업부문|구체적\s*용도)$")


def _sales_by_segment(lines, i, mul, total, skip):
    """소계 없이 부문별로 한 줄씩 적는 표를 읽는다.

    삼성전자·SK하이닉스·LG전자가 이 모양이다. '소계' 나 '계' 가 없어서
    앞의 방식으로는 한 줄도 못 읽었다.

        DX 부문                     ← 부문 이름
        제ㆍ상품,용역 및기타매출        ← 매출유형
        TV, 모니터, 냉장고 …          ← 품목 설명
        1,006,771                  ← 당기
        1,879,673                  ← 전기
        1,748,877                  ← 전전기

    숫자가 여러 줄 이어지는 덩어리를 한 행으로 보고, 그 위에 붙은 글줄
    가운데 '맨 위' 를 이름으로 삼는다. 바로 위(품목 설명)를 집으면
    'TV, 모니터, 냉장고…' 가 부문 이름이 되어 버린다.
    """
    out, k = [], i
    while k < min(i + 300, len(lines)):
        if _num(lines[k]) is None:
            k += 1
            continue
        run = k
        while run < len(lines) and _num(lines[run]) is not None:
            run += 1
        if run - k < 2:                 # 숫자 한 줄짜리는 표가 아니다
            k = run + 1
            continue
        # 합계 행을 만나면 그 표는 끝이다. 여기서 안 끊으면 뒤에 이어지는
        # 지역별·제품별 표까지 같은 표로 알고 먹어, 합계가 매출액의 몇 배가
        # 되어 통째로 버려진다(삼성전자가 그랬다).
        if lines[k - 1].strip().replace(" ", "") in ("합계", "총합계", "계"):
            break

        # 위로 거슬러 글줄을 모으되 표 머리글에서 멈춘다. 안 멈추면 표 제목까지
        # 올라가 '4. 매출 및 수주상황' 이 부문 이름이 된다.
        names = []
        for j in range(k - 1, max(k - 8, -1), -1):
            l = lines[j].strip()
            if not l or _num(l) is not None:
                break
            # '수 출'·'내 수' 는 한 줄을 둘로 가르는 칸일 뿐 이름의 경계가
            # 아니다. 여기서 멈추면 그 바로 아래 붙은 '주요 회사' 칸을 이름으로
            # 집는다 — 에이비엘바이오가 '에이비엘바이오(주),ABL Bio USA…' 로
            # 나온 이유다. 진짜 이름(기술이전수익)은 그 위에 있다.
            if l.replace(" ", "") in ("수출", "내수"):
                continue
            if _HEADER.match(l) or l.replace(" ", "") in skip:
                break
            names.append(l)
        name = names[-1] if names else ""
        v = _num(lines[k])
        if name and v is not None:
            out.append((name, v * mul))
        k = run + 1
    if not out or not total:
        return []
    if len(out) > 1:
        out = [(n, v) for n, v in out if abs(v - total) > abs(total) * 0.02]
    if not out or abs(sum(v for _, v in out) - total) > abs(total) * 0.10:
        return []
    return sorted(out, key=lambda x: -x[1])


def sales_mix_line(mix: list[tuple[str, float]]) -> str:
    """'매출 구성 — 기술용역 93% · 상품 6%'."""
    # 나눌 밑을 '전체 합' 으로 잡으면 안 된다. 삼성전자는 부문 매출에 부문간
    # 내부거래가 들어 있고 그걸 맨 아래에서 음수로 뺀다. 그 음수까지 밑에
    # 넣으면 69+33+5 = 107% 처럼 100을 넘어 읽는 사람이 틀린 줄 안다.
    # 실제로 판 것끼리 견주는 것이므로 양수 항목의 합으로 나눈다.
    tot = sum(v for _, v in mix if v > 0)
    if not mix or tot <= 0:
        return ""
    # 음수 항목(내부거래 제거)은 '무엇을 팔았나' 에 대한 답이 아니라 적지 않는다.
    pos = [(n, v) for n, v in mix if v > 0]
    # 한 부문이 사실상 전부면 '100%' 라고 적는 것보다 그렇게 말해 주는 게 낫다.
    if len(pos) == 1 or (pos and pos[0][1] / tot >= 0.95):
        return f"매출 전부가 {pos[0][0]}"
    bits = [f"{n} {v / tot * 100:.0f}%" for n, v in mix[:3] if v > 0 and v / tot >= 0.03]
    return ("매출 구성 — " + " · ".join(bits)) if bits else ""


def periodic_summary(f: dict, period: str = "") -> str:
    """'상반기 매출 1,405억 · 영업이익 735억(이익률 52%) · 순이익 1,013억' 한 줄."""
    bits = []
    if f.get("매출액") is not None:
        bits.append(f"매출 {_eok(f['매출액'])}")
    op = f.get("영업이익")
    if op is not None:
        if op < 0:
            bits.append(f"영업적자 {_eok(-op)}")
        else:
            rate = ""
            if f.get("매출액"):
                rate = f"(이익률 {op / f['매출액'] * 100:.0f}%)"
            bits.append(f"영업이익 {_eok(op)}{rate}")
    ni = f.get("당기순이익")
    if ni is not None:
        bits.append(f"순적자 {_eok(-ni)}" if ni < 0 else f"순이익 {_eok(ni)}")
    if f.get("부채비율%") is not None:
        bits.append(f"부채비율 {f['부채비율%']:.0f}%")
    if f.get("연구개발비율%") is not None:
        bits.append(f"R&D {f['연구개발비율%']:.0f}%")
    head = f"{period} " if period else ""
    return (head + " · ".join(bits)).strip() if bits else ""


def facts(text: str, report_nm: str = "") -> dict:
    """공시 유형에 맞는 파서만 돌려 핵심 수치를 뽑는다.

    양식이 회사·연도마다 달라 완벽하지 않다. 못 뽑거나 값이 이상하면
    비워 둔다 — 틀린 값을 채워 넣는 것보다 낫다.
    """
    out = {}
    lines = text.splitlines()
    form = form_of(report_nm) if report_nm else None

    def after(label: str, within: int = 4) -> str | None:
        """라벨이 있는 줄 다음 몇 줄 안에서 첫 숫자를 찾는다."""
        for i, l in enumerate(lines):
            if label in l:
                for j in range(i, min(i + within + 1, len(lines))):
                    v = won(lines[j])
                    if v is not None:
                        return lines[j]
        return None

    # ── 자진 상장폐지 의안 ───────────────────────────────
    # 목적이 '유가증권시장상장'이면 코스피 이전을 위한 절차라 부실이 아니다.
    # 같은 '상장폐지'라도 정반대 사건이므로 목적을 반드시 읽는다.
    if form == "delisting":
        for i, l in enumerate(lines):
            if "상장폐지목적" in l:
                for j in range(i, min(i + 5, len(lines))):
                    if "유가증권시장" in lines[j]:
                        out["상장폐지목적"] = "유가증권시장(코스피) 이전상장"
                        out["사건"] = "긍정 — 이전상장 절차 (부실 아님)"
                        break
                    if "해산" in lines[j] or "부실" in lines[j]:
                        out["상장폐지목적"] = lines[j][:60]
                        out["사건"] = "부정 — 확인 필요"
                        break
                break
        out.setdefault("사건", "상장폐지 — 목적이 본문에 안 적혀 있습니다. 자진 상폐(이전상장)와 "
                              "부실 상폐는 정반대이니 거래정지 여부를 함께 보세요.")

    # ── 매출액·손익구조 30% 이상 변동 ────────────────────
    # 이 공시는 늘어도 줄어도 제목이 똑같다. 그래서 제목만 보면 좋은 건지
    # 나쁜 건지 알 수가 없다. 다행히 본문 표가 기계가 읽기 좋은 모양이다.
    #
    #   - 매출액      5,634,817,675  3,152,181,439  2,482,636,236   78.8
    #                 (당해)         (직전)         (증감금액)      (증감비율)
    #
    # 방향은 증감비율이 아니라 '증감금액의 부호'로 본다. 적자 기업은
    # 영업이익이 -165억 → -213억 으로 나빠져도 증감비율이 -28.6% 로 찍혀
    # 부호만 보면 헷갈린다. 금액은 항상 '늘었나 줄었나'를 그대로 말한다.
    ec = earnings_change(lines)
    if ec:
        out["실적변동"] = ec
        out["사건"] = earnings_summary(ec)

    # ── 정기보고서(사업·반기·분기) ────────────────────────
    # 오랫동안 '형식 공시' 로 빼 두고 본문을 아예 안 읽었다. 회사가 스스로
    # 숫자를 다 적어 내는 문서인데 화면에서 통째로 빠져 있었다.
    if any(k in (report_nm or "") for k in ("사업보고서", "반기보고서", "분기보고서")):
        if "첨부정정" in report_nm:
            out.setdefault("사건", "첨부 서류만 다시 냈습니다 — 본문 수치는 원본 보고서 그대로")
        pr = periodic_report(text, report_nm)
        if pr:
            out["정기보고서"] = pr
            line = periodic_summary(pr, period_of(report_nm))
            if line:
                # 사건과 요약에 같은 문장을 넣었더니 화면에 두 번 찍혔다.
                # 요약 자리에는 '무엇을 팔아 번 돈인가' 를 적는다. 매출 1,405억
                # 이라는 한 줄보다 그 93%가 기술용역이라는 게 회사를 말한다.
                out["사건"] = pr.get("사건") or line
                mix = sales_mix(text, pr.get("매출액"))
                if mix:
                    out["매출구성"] = mix
                    out["요약"] = sales_mix_line(mix)

    # ── 감사의견·자본잠식 ────────────────────────────────
    if form == "audit":
        for i, l in enumerate(lines):
            if "개별" in l and "별도" in l:
                for j in range(i, min(i + 3, len(lines))):
                    for op in ("적정", "한정", "부적정", "의견거절"):
                        if op in lines[j] and "부적정등" not in lines[j]:
                            out["감사의견"] = op
                            break
                    if "감사의견" in out:
                        break
                break

        cap = after("자본금")
        equity = after("자본총계")
        if cap and equity:
            c, e = won(cap), won(equity)
            if c and e is not None:
                rate = (c - e) / c * 100
                # 자본잠식률은 통상 -500%~200% 범위다. 벗어나면 잘못 잡은 것이다.
                if -500 <= rate <= 200:
                    out["자본금"] = c
                    out["자본총계"] = e
                    out["자본잠식률%"] = round(rate, 1)
                    out["완전자본잠식"] = e < 0

    # ── 바이오 자율공시 (기술이전·마일스톤·임상) ──────────────
    # 자유 서술문이라 필드로 억지로 밀어넣지 않는다. 금액이 든 문장을
    # 맥락째 뽑고, 확정분인지 조건부인지만 표시한다.
    if form == "bio":
        body = "\n".join(lines)

        # 사건 판정은 '제목'으로만 한다.
        # 본문에는 "품목허가 실패 등 발생시 계약이 해지될 수 있습니다" 같은
        # 표준 조건절이 항상 들어 있어, 본문 단어로 판정하면 체결 공시가
        # 부정으로 뒤집힌다(프로티나 2026-07-09 에서 실제로 겪음).
        title = report_nm
        for i, l in enumerate(lines):
            if l.strip().startswith("1. 제목") and i + 1 < len(lines):
                title = lines[i + 1]        # 공시 자체가 밝힌 제목이 가장 정확하다
                break
        out["제목"] = title[:90]

        bad = [w for w in EVENT_BAD if w in title]
        good = [w for w in EVENT_GOOD if w in title]
        if bad and good:
            out["사건"] = f"혼재 — 긍정({', '.join(good[:2])}) / 부정({', '.join(bad[:2])})"
        elif bad:
            out["사건"] = "부정 — " + ", ".join(bad[:3])
        elif good:
            out["사건"] = "긍정 — " + ", ".join(good[:3])
        else:
            out["사건"] = "제목만으로는 판정 불가"
        sentences = re.split(r"(?<=[.。])\s+|\n", body)
        money_lines = []
        for s in sentences:
            s = s.strip()
            if not s or not MONEY.search(s):
                continue
            # 달성 표현이 있으면 이미 받는 돈이므로 확정으로 본다
            if any(w in s for w in ACHIEVED):
                kind = "확정"
            elif any(w in s for w in CONTINGENT_WORDS):
                kind = "조건부"
            elif any(w in s for w in CONFIRMED_WORDS):
                kind = "확정"
            else:
                kind = "구분불가"
            amounts = [a for a in MONEY.findall(s) if re.search(r"\d", a)]
            if not amounts:
                continue
            money_lines.append({"성격": kind, "금액": amounts, "문장": s[:300]})
        if money_lines:
            out["금액문장"] = money_lines

        # 반환의무 — 계약 해지 시 받은 돈을 토해내야 하는가.
        # 단정하지 않고 해당 문장을 그대로 보여준다. 조건절과 실제 조항을
        # 규칙으로 안정적으로 가르기 어렵기 때문이다.
        for s in re.split(r"(?<=[.。])\s+|\n", body):
            if "반환" not in s:
                continue
            if re.search(r"반환\s*의무[^.]{0,20}(발생하지\s*않|없)", s):
                out["반환의무"] = "없음"
            else:
                # '확인 필요' 라고만 하면 읽는 사람이 원문을 열어야 한다.
                # 실제 조항을 그대로 붙여 주면 여기서 판단이 끝난다.
                out["반환의무"] = f"조건 있음 — {s.strip()[:120]}"
            break

        for i, l in enumerate(lines):
            if l.startswith("※ 관련공시") or "관련공시" in l:
                tail = lines[i + 1] if i + 1 < len(lines) else l
                out["관련공시이력"] = tail[:200]
                break

    # ── 단일판매·공급계약 ───────────────────────────────
    if form == "supply":
        for label, key in [("계약금액", "계약금액"), ("최근 매출액", "최근매출액"),
                           ("매출액 대비", "매출대비%")]:
            v = after(label)
            if v:
                out[key] = won(v)
        for i, l in enumerate(lines):
            if "계약상대" in l and i + 1 < len(lines):
                out["계약상대"] = lines[i + 1][:40]
                break

    # ── 자기주식 취득·처분 ────────────────────────────────
    if ("자기주식" in report_nm and "결과보고서" not in report_nm
            and ("취득" in report_nm or "처분" in report_nm)):
        out.update(treasury_stock(lines, report_nm))

    # ── 스톡옵션 ─────────────────────────────────────────
    if "주식매수선택권" in report_nm and "부여" in report_nm:
        out.update(stock_option(lines))

    # ── 증권 발행결과 · 발행실적 ──────────────────────────
    if "증권" in report_nm and ("발행결과" in report_nm or "발행실적" in report_nm):
        out.update(issue_result(lines))

    # ── 자기주식 결과보고서 ───────────────────────────────
    if "자기주식" in report_nm and "결과보고서" in report_nm:
        out.update(treasury_result(lines, report_nm))

    # ── 유상증자·사채 발행 결정 ───────────────────────────
    if any(k in report_nm for k in ("유상증자", "전환사채", "교환사채",
                                    "신주인수권부사채", "유무상증자")):
        out.update(capital_raise(lines, report_nm))

    # ── 스톡옵션 ──────────────────────────────────────────
    if "주식매수선택권" in report_nm:
        out.update(stock_option(lines))

    # ── 증권 발행결과 · 발행실적 ─────────────────────────
    if "발행결과" in report_nm or "발행실적" in report_nm:
        out.update(issue_result(lines))

    # ── 자기주식 결과보고서 ────────────────────────────────
    if "자기주식" in report_nm and "결과보고서" in report_nm:
        out.update(treasury_result(lines, report_nm))

    # ── 정정 공시: 무엇이 바뀌었나 ────────────────────────
    # 지금까지 "무엇이 바뀌었는지가 핵심입니다" 라고 안내만 하고 정작 그 값을
    # 안 보여 줬다. 본문 앞머리에 정정 전/후 표가 있으니 거기서 뽑는다.
    if "정정" in report_nm or "정 정 신 고" in text[:800] or "정정신고" in text[:800]:
        chg = amendment_summary(text)
        if chg:
            out["정정내용"] = chg
            out.setdefault("사건", f"정정 — {chg}")

    # 유형별 파서가 아무것도 못 잡았으면 본문에서 통째로 뽑아 본다.
    # 여기까지 와서도 빈손이면 그때야 '못 읽었다' 고 말한다.
    if not out.get("사건") and not out.get("금액문장"):
        rough = summarize_any(text, report_nm)
        if rough:
            out["사건"] = rough

    return out


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    rcept = sys.argv[1]
    text = fetch_text(rcept)

    if "--facts" in sys.argv:
        # 제목 없이 호출하면 본문 첫 줄에서 유추한다
        title = sys.argv[2] if len(sys.argv) > 2 and not sys.argv[2].startswith("--") else text.splitlines()[0]
        f = facts(text, title)
        if not f:
            print("자동 추출된 항목이 없습니다. 원문을 확인하세요.")
            return
        print(f"접수번호 {rcept} — 추출된 사실\n")
        if "사건" in f:
            print(f'  ▶ 사건 성격    {f["사건"]}')
            print(f'                (제목·본문 어휘로 짐작한 것이다. 원문 확인 필요)\n')
        for k, v in f.items():
            if k == "사건":
                continue
            if k == "금액문장":
                print("  금액이 언급된 문장")
                for m in v:
                    tag = {"확정": "[확정]  ", "조건부": "[조건부]", "구분불가": "[?]     "}[m["성격"]]
                    print(f'    {tag} {" / ".join(m["금액"])}')
                    print(f'             {m["문장"]}')
                continue
            if isinstance(v, float) and abs(v) > 1000:
                print(f"  {k:<14} {v:>20,.0f}")
            else:
                print(f"  {k:<14} {v}")
        if f.get("금액문장"):
            print("\n  ※ [조건부]는 임상 단계마다 성공해야 받는 돈이다. 언론이 말하는")
            print("     '총 규모'는 대개 여기까지 다 합한 최대치이므로 [확정]과 구분할 것.")
        if str(f.get("반환의무", "")).startswith("조건 있음"):
            print("\n  ⚠ 반환의무 문구가 있다. 계약 해지 시 받은 돈을 돌려줘야 하는지")
            print("    원문에서 반드시 확인할 것.")
        if f.get("완전자본잠식"):
            print("\n  ⚠ 자본총계가 마이너스다. 코스닥은 사업연도말 완전자본잠식이")
            print("    즉시 상장폐지 사유이므로 제목의 인상보다 심각할 수 있다.")
        return

    print(text[:4000])
    print(f"\n... (전체 {len(text):,}자)  핵심만 보려면 --facts")


if __name__ == "__main__":
    main()


# ── 정정 공시: 무엇이 바뀌었나 ────────────────────────────────
# '[기재정정]' 이 붙은 공시는 앞서 낸 것을 고쳐 다시 낸 것이다. 지금까지는
# "무엇이 바뀌었는지가 핵심입니다" 라고 안내만 하고 정작 그 값을 안 뽑았다.
# 다행히 본문 앞머리에 정정 전/후 표가 실려 있다.
#
#   3. 정정사항
#   항 목 · 정정사유 · 정 정 전 · 정 정 후
#   3. 자금조달의 목적
#   최종 발행가액 확정에따른 정정
#   운영자금 (원)   105,357,052,000      <- 전
#   운영자금 (원)    81,794,772,000      <- 후
#
# 전·후가 같은 칸 이름으로 두 번 나오는 모양이라, 항목 단위로 잘라 앞뒤 절반을
# 짝지으면 바뀐 값만 골라낼 수 있다.

_AMEND_END = ("금융위원회", "회 사 명", "귀중", "작 성 책 임 자")
_ITEM = re.compile(r"^\s*\d+\s*\.\s*\S")
# 회계 표는 음수를 괄호로 적는다. 이걸 값으로 못 알아보면 그 줄이 '칸 이름'
# 으로 들어가 정정 전/후 짝이 통째로 어긋난다 — 이뮨온시아 정정 요약에
# '(110,721,053,706) 194억 → 2억' 같은 것이 나온 이유다.
_VALUE = re.compile(r"^-?[\d,]+$|^\([\d,]+\)$|^-$")


def _amend_section(lines: list[str]) -> list[str]:
    """본문에서 정정 표만 잘라낸다. 없으면 빈 목록."""
    start = None
    for i, l in enumerate(lines):
        if "정정사항" in l:
            start = i + 1
            break
    if start is None:
        return []
    for j in range(start, len(lines)):
        if any(k in lines[j] for k in _AMEND_END):
            return lines[start:j]
    return lines[start:start + 400]


def amendment_diff(text: str) -> list[dict]:
    """[{항목, 사유, 바뀜:[(칸, 전, 후)]}]. 못 읽으면 빈 목록."""
    lines = [l.strip() for l in text.splitlines()]
    sec = _amend_section(lines)
    if not sec:
        return []

    # 항목 머리('3. 자금조달의 목적')로 자른다. 표 머리글 줄은 건너뛴다.
    chunks, cur = [], None
    for l in sec:
        if not l or l.startswith("※") or l in ("항 목", "항목", "정정사유",
                                               "정 정 전", "정 정 후",
                                               "정정전", "정정후"):
            continue
        if _ITEM.match(l):
            cur = {"항목": re.sub(r"^\s*\d+\s*\.\s*", "", l), "사유": "", "칸": []}
            chunks.append(cur)
            continue
        if cur is None:
            continue
        inline = re.match(r"^(.{1,30}?)\s*[:：]\s*(-?[\d,]+)$", l)
        if inline:
            cur["칸"].append([inline.group(1), [inline.group(2)]])
            continue
        if _VALUE.match(l.replace(" ", "")):
            if cur["칸"]:
                cur["칸"][-1][1].append(l.replace(" ", ""))
        elif "정정" in l and not cur["사유"] and not cur["칸"]:
            cur["사유"] = l
        else:
            cur["칸"].append([l, []])

    out = []
    for c in chunks:
        # 칸마다 값이 하나씩 붙는다. 앞 절반이 정정 전, 뒤 절반이 정정 후다.
        # 값 없이 이름만 있는 줄('확정발행가')은 아래 칸들을 묶는 머리글이라
        # 앞에 붙여 준다 — 안 그러면 '보통주식' 이 여러 개라 구분이 안 된다.
        flat, prefix = [], ""
        for name, vals in c["칸"]:
            if not vals:
                prefix = name
                continue
            flat.append((f"{prefix} {name}".strip(), vals[0]))
        if len(flat) < 2 or len(flat) % 2:
            continue
        half = len(flat) // 2
        before, after = flat[:half], flat[half:]
        # 앞 절반/뒤 절반으로 가르는 건 표가 좌우 대칭일 때만 맞다. 어긋나면
        # 발행주식수를 금액과 견주는 엉뚱한 짝이 나온다(에이비엘바이오 정정에서
        # '발행주식의 총수 48,047,789 → 2억' 이 그렇게 나왔다). 칸 이름이
        # 서로 맞지 않으면 잘못 가른 것이므로 아예 내보내지 않는다.
        if any(b[0] != a[0] for b, a in zip(before, after)):
            continue
        changed = [(b[0], b[1], a[1])
                   for b, a in zip(before, after) if b[1] != a[1]]
        if changed:
            out.append({"항목": c["항목"], "사유": c["사유"], "바뀜": changed})
    return out


def _money(s: str) -> str:
    """'105,357,052,000' → '1,054억'. 억 미만이거나 숫자가 아니면 그대로."""
    t = s.replace(",", "")
    if not re.fullmatch(r"-?\d+", t):
        return s
    v = int(t)
    return f"{v / 1e8:,.0f}억" if abs(v) >= 1e8 else f"{v:,}"


def amendment_summary(text: str) -> str:
    """'자금조달 목적: 운영자금 1,054억 → 818억' 같은 한 줄. 못 읽으면 빈 문자열."""
    parts = []
    for d in amendment_diff(text)[:3]:
        for name, b, a in d["바뀜"][:2]:
            name = re.sub(r"\s*\(원\)\s*$", "", name).strip()
            parts.append(f"{name} {_money(b)} → {_money(a)}")
    return " · ".join(parts)


# ── 자기주식 취득·처분 ────────────────────────────────────────
# 표가 '이름 줄 다음에 값 줄' 이라 라벨만 알면 뽑힌다. 이 둘은 방향이 정반대다
# — 취득은 회사가 시장에서 물량을 걷어 가는 것이고, 처분은 도로 내놓는 것이다.
# 처분이라도 목적이 소각이면 물량이 사라지므로 나쁘게 볼 일이 아니다.

def _val_after(lines: list[str], label: str, within: int = 6):
    """라벨 줄 다음 몇 줄 안의 첫 정수."""
    key = label.replace(" ", "")
    for i, l in enumerate(lines):
        if key in l.replace(" ", ""):
            for j in range(i + 1, min(i + within + 1, len(lines))):
                t = lines[j].strip().replace(",", "")
                if re.fullmatch(r"\d+", t):
                    return int(t)
    return None


def _word_after(lines: list[str], label: str, within: int = 3) -> str:
    """라벨 줄 다음 몇 줄 안의 첫 '말'. 숫자·빈칸·'-' 은 건너뛴다."""
    key = label.replace(" ", "")
    for i, l in enumerate(lines):
        if key in l.replace(" ", ""):
            for j in range(i + 1, min(i + within + 1, len(lines))):
                t = lines[j].strip()
                if t and t != "-" and not re.fullmatch(r"[\d,.\-]+", t):
                    return t[:50]
    return ""


def treasury_stock(lines: list[str], report_nm: str) -> dict:
    """자기주식 취득/처분 결정에서 규모·목적을 뽑는다."""
    lines = lines[_body_start(lines):]
    buy = "취득" in report_nm
    tag = "취득" if buy else "처분"
    shares = _val_after(lines, f"{tag}예정주식")
    amount = _val_after(lines, f"{tag}예정금액")
    why = _word_after(lines, f"{tag}목적")
    how = _word_after(lines, f"{tag}방법")
    if shares is None and amount is None:
        return {}

    bits = [f"자사주 {tag}"]
    if amount:
        bits.append(_eok(amount))
    if shares:
        bits.append(f"{shares:,}주")
    head = " ".join(bits[:1]) + (" " + " · ".join(bits[1:]) if len(bits) > 1 else "")

    out = {"자사주": {"방향": tag, "주식수": shares, "금액": amount,
                      "목적": why, "방법": how}}
    if buy:
        tone = "호재"
        note = "회사가 시장에서 자기 주식을 사들입니다 — 그만큼 물량이 줄어듭니다."
    elif "소각" in why:
        tone = "호재"
        note = "처분이지만 목적이 소각입니다 — 주식 수가 영구히 줄어듭니다."
    elif any(k in why for k in ("임직원", "상여", "성과", "스톡", "우리사주")):
        tone = "참고"
        note = "임직원에게 주는 물량입니다. 시장에 바로 쏟아지지는 않지만 언젠가 나옵니다."
    else:
        tone = "악재"
        note = "회사가 갖고 있던 물량을 시장에 내놓습니다 — 그만큼 물량이 늘어납니다."
    out["사건"] = f"{head}" + (f" · 목적: {why}" if why else "")
    out["자사주"]["톤"] = tone
    out["자사주"]["뜻"] = note
    return out


# ── 스톡옵션 · 증자 결과 · 자사주 결과보고서 ───────────────────
# 셋 다 '이름 줄 다음에 값 줄' 인 표라 라벨만 알면 뽑힌다. 지금까지 화면에
# '유형 미인식 — 원문 확인 필요' 로만 나가던 것들이다.

def stock_option(lines: list[str]) -> dict:
    """주식매수선택권(스톡옵션) 부여. 지금이 아니라 나중에 희석되는 물량이다."""
    lines = lines[_body_start(lines):]
    shares = _val_after(lines, "당해부여 주식")
    people = _val_after(lines, "부여대상자")
    price = _val_after(lines, "행사가격")
    if not shares:
        return {}
    bits = [f"스톡옵션 {shares:,}주"]
    if people:
        bits.append(f"{people}명")
    if price:
        bits.append(f"행사가 {price:,}원")
    return {"스톡옵션": {"주식수": shares, "인원": people, "행사가": price},
            "사건": " · ".join(bits)}


def issue_result(lines: list[str]) -> dict:
    """증권 발행결과 · 발행실적. '얼마를 실제로 조달했나' 가 여기 있다.

    결정 공시의 금액은 계획이고, 청약이 미달되면 그만큼 덜 들어온다.
    실제 금액을 예정과 나란히 적어 미달 여부가 바로 보이게 한다.
    """
    lines = lines[_body_start(lines):]
    got_n = _val_after(lines, "실제발행주식수")
    # 발행실적보고서는 칸 이름이 다르다. 표가 '구분/발행총액/비고' 머리글 뒤에
    # 값이 오는 모양이라 조금 넓게 본다.
    got_w = _val_after(lines, "실제발행금액") or _val_after(lines, "발행총액", within=8)
    plan_w = _val_after(lines, "발행예정금액")
    if not (got_n or got_w):
        return {}
    bits = ["발행 완료"]
    if got_w:
        bits.append(_eok(got_w))
    if got_n:
        bits.append(f"{got_n:,}주")
    out = {"발행결과": {"주식수": got_n, "금액": got_w, "예정금액": plan_w}}
    if plan_w and got_w:
        rate = got_w / plan_w * 100
        out["발행결과"]["달성률%"] = round(rate, 1)
        bits.append("예정대로" if rate >= 99.5 else f"예정의 {rate:.0f}%")
    out["사건"] = " · ".join(bits)
    return out


def treasury_result(lines: list[str], report_nm: str) -> dict:
    """자기주식 취득·처분 '결과' 보고서. 결정이 아니라 실제로 끝난 물량이다."""
    tag = "취득" if "취득" in report_nm else "처분"
    n = None
    for i, l in enumerate(lines):
        if "주식수" in l.replace(" ", "") and "종류" in l.replace(" ", ""):
            for j in range(i, min(i + 4, len(lines))):
                m = re.search(r"([\d,]+)\s*주", lines[j])
                if m:
                    n = int(m.group(1).replace(",", ""))
                    break
            if n:
                break
    if not n:
        n = _val_after(lines, f"{tag}보고 주식")

    # 대형주는 요약 줄 없이 날짜별 체결 표만 싣는다. 한 줄이
    #   [날짜, 종류, 주문수량, 체결수량, 1주당가액, 총액, 증권사, 고유번호]
    # 라 자리가 고정이다. 보통주 체결분만 더한다.
    days, money = 0, 0
    for i, l in enumerate(lines):
        if not re.fullmatch(r"\d{4}년\s*\d{1,2}월\s*\d{1,2}일", l.strip()):
            continue
        cells = [x.strip() for x in lines[i + 1:i + 6]]
        if len(cells) < 5 or cells[0] not in ("보통주식", "기타주식"):
            continue
        try:
            got = int(cells[2].replace(",", ""))
            tot = int(cells[4].replace(",", ""))
        except ValueError:
            continue
        if cells[0] == "보통주식":
            days += got
            money += tot
    if days:
        n = n or days
    if not n:
        return {}

    out = {"자사주결과": {"방향": tag, "주식수": n, "금액": money or None}}
    bits = [f"자사주 {tag} 완료 {n:,}주"]
    if money:
        bits.append(_eok(money))
    out["사건"] = " · ".join(bits)
    return out


# ── 유상증자 · 사채 발행 결정 ─────────────────────────────────
# 표 모양이 자사주와 같다. 여기서 중요한 건 세 가지다 —
# 얼마를 조달하나, 주식 수가 얼마나 늘어나나(희석), 그 돈을 어디에 쓰나.
# 같은 증자라도 시설자금이면 설비투자이고 채무상환이면 버티는 돈이다.

USE_OF_FUNDS = [
    ("시설자금", False), ("영업양수자금", False), ("타법인 증권취득자금", False),
    ("운영자금", True), ("채무상환자금", True), ("기타자금", False),
]


def _body_start(lines: list[str]) -> int:
    """정정 표를 건너뛰고 '진짜 보고서' 가 시작하는 줄.

    [기재정정] 공시는 앞머리에 '정정 전/후' 표를 싣고 그 뒤에 고쳐진 보고서
    본문을 통째로 다시 싣는다. 앞에서부터 값을 찾으면 정정 표의 값이나
    설명 문장에 걸려 엉뚱한 숫자가 나온다 — SK하이닉스 유상증자에서
    실제 40조(400,231억)를 431,408억으로 읽었다.
    """
    if not any("정 정 신 고" in l or "정정신고" in l for l in lines[:40]):
        return 0
    # 주요사항보고서류는 정정 표 뒤에 '금융위원회 / 회 사 명' 머리가 다시 온다.
    for i, l in enumerate(lines):
        if i >= 3 and ("금융위원회" in l or "회 사 명" in l or "회사명" in l):
            return i
    # 거래소 공시(신규시설투자 등)에는 그 머리가 없다. 대신 고쳐진 본문이
    # 항목 번호 '1.' 부터 다시 시작한다. 정정 표가 끝난 바로 뒤의 '1.' 을
    # 쓴다 — 마지막 '1.' 을 잡으면 각주까지 건너뛰어 본문을 통째로 놓친다.
    tail = max((i for i, l in enumerate(lines[:80])
                if any(k in l for k in ("정 정 후", "정정후", "정정항목", "정정사항"))),
               default=-1)
    if tail < 0:
        return 0
    for i in range(tail + 1, len(lines)):
        if re.match(r"^\s*1\s*[.．]\s*\S", lines[i].strip()):
            return i
    return 0


def capital_raise(lines: list[str], report_nm: str) -> dict:
    """유상증자·전환사채·신주인수권부사채 발행 결정."""
    lines = lines[_body_start(lines):]
    new_sh = _val_after(lines, "신주의 종류와 수")
    before = _val_after(lines, "증자전 발행주식총수")
    bond = _val_after(lines, "사채의 권면총액") or _val_after(lines, "사채의 권면(전자등록)총액")

    uses, total, survival_amt = {}, 0, 0
    for label, is_survival in USE_OF_FUNDS:
        v = _val_after(lines, label, within=2)
        if not v:
            continue
        uses[label] = v
        total += v
        if is_survival:
            survival_amt += v

    money = total or bond
    if not (money or new_sh):
        return {}

    # '유무상증자' 에는 '유상증자' 글자가 없어 "사채 발행" 으로 적혔었다.
    bits = ["유상증자" if "증자" in report_nm else "사채 발행"]
    if money:
        bits.append(_eok(money))
    if new_sh and before:
        bits.append(f"희석 {new_sh / before * 100:.1f}%")
    elif new_sh:
        bits.append(f"신주 {new_sh:,}주")
    if uses:
        top = max(uses, key=uses.get)
        bits.append(f"주용도 {top}")
    if money and survival_amt:
        bits.append(f"연명성 {survival_amt / money * 100:.0f}%")

    return {"조달": {"금액": money, "신주": new_sh, "증자전주식수": before,
                     "용도": uses, "연명성금액": survival_amt},
            "사건": " · ".join(bits)}


# ── 어떤 공시든 본문에서 핵심을 뽑는다 (마지막 관문) ──────────────
# 유형별 파서가 못 잡은 공시를 '원문 확인 필요' 로 내보내면, 정작 읽기 어려운
# 부분을 사용자에게 도로 떠넘기는 셈이 된다. 이 도구를 쓰는 이유가 그것인데.
#
# 다행히 DART 공시는 유형이 달라도 모양이 같다 — 'N. 항목이름' 다음 줄에 값이
# 온다. 항목 이름만 보고 무엇이 중요한지 고르면, 처음 보는 유형에도 통한다.

_BOILER = ("회 사 명", "회사명", "대 표 이 사", "대표이사", "본 점 소 재 지",
           "작 성 책 임 자", "전 화", "홈페이지", "금융위원회", "한국거래소",
           "금융감독원", "귀중", "귀하", "관련공시", "정보제공자", "정보제공대상자",
           "공시책임자", "공시담당자", "관련부서", "사외이사", "감사위원",
           "이사회결의일", "결의일", "비고")

_ITEM_LINE = re.compile(r"^\s*(\d{1,2})\s*[.．]\s*(\S.*)$")
_MONEY_KEY = ("금액", "규모", "총액", "가액", "자금", "투자", "대여", "보증", "매수",
              "매도", "양수", "양도", "증여", "차입", "출자")
# 앞에 있는 것일수록 '무슨 일인지' 를 직접 말한다. 순서에 뜻이 있다.
_WHAT_ORDER = ("재해", "사유", "목적", "계획", "내용", "조건", "효과",
               "대책", "조치", "방법", "방식", "요인", "기대", "일정")
_WHAT_KEY = _WHAT_ORDER
_WHO_KEY = ("성명", "법인명", "상대", "관계", "대상", "거래상대방",
            "수증자", "양수인", "양도인", "차입처", "대여처", "매도인", "매수인",
            "보증대상", "출자", "임차인", "임대인")


def _blocks(lines: list[str]) -> list[tuple[str, list[str]]]:
    """'N. 이름' 을 머리로, 다음 항목 전까지를 값으로 묶는다."""
    out, cur = [], None
    for raw in lines:
        l = raw.strip()
        if not l or any(b in l for b in _BOILER):
            continue
        m = _ITEM_LINE.match(l)
        if m:
            cur = (m.group(2).strip(), [])
            out.append(cur)
        elif cur is not None and not l.startswith("※"):
            cur[1].append(l)
    return out


# 표에는 견줄 대상(자기자본·자산총액)이 같이 실린다. 가장 큰 값을 고르면
# 그쪽이 잡힌다 — 대여금 181억짜리 공시에서 자기자본 1,119억을 집었다.
# 항목 이름 앞의 '-' 는 '앞 항목에 딸린 참고값' 이라는 뜻이라 건너뛴다.
_CONTEXT_KEY = ("자기자본", "자산총액", "매출액", "총자산", "발행주식", "대비")


def _pairs(vals: list[str]):
    """블록 안에서 (항목이름, 숫자) 짝을 만든다. 값은 이름 다음 줄에 온다."""
    label = ""
    for v in vals:
        t = v.replace(",", "").strip()
        if re.fullmatch(r"-?\d+", t) and label:
            yield label, int(t)
            label = ""
        elif not re.fullmatch(r"[\d,.\-]*", t):
            label = v.strip()


def _pick_money(blocks, scale: int = 1) -> tuple[str, int] | None:
    """이 공시가 말하는 '본 금액'. 참고로 붙은 값은 빼고 첫 번째를 쓴다.

    표 머리의 '(단위 : 백만 원)' 을 안 보면 111억이 11,100 으로 읽혀 그냥
    버려진다(SK하이닉스 증여 공시가 그랬다).
    """
    for name, vals in blocks:
        if not any(k in name for k in _MONEY_KEY):
            continue
        for label, n in _pairs(vals):
            if label.startswith("-") or any(k in label for k in _CONTEXT_KEY):
                continue
            # 배율은 '작은 숫자' 에만 건다. 원 단위 금액은 원래 자릿수가 크다.
            # 문서 어딘가의 '(단위 : 백만원)' 을 원 단위 값에까지 곱했더니
            # 181억이 1억8천만억이 됐다.
            v = n if abs(n) >= 1_000_000 else n * scale
            if abs(v) >= 1_000_000:            # 백만원 미만은 안 적는다
                return (label if "원" in label or "금액" in label else name, v)

    # 안쪽 짝이 하나도 없을 때만 마지막으로 본다. '3. 증여가액 / 11,100' 처럼
    # 항목 이름이 곧 금액 이름인 경우다. 짝보다 뒤에 두는 이유는, 앞에 두면
    # 블록의 첫 숫자를 덥석 집어 엉뚱한 값이 나오기 때문이다
    # (채무보증 공시에서 보증금액 대신 차입금액을 집었다).
    for name, vals in blocks:
        if not any(k in name for k in _MONEY_KEY):
            continue
        solo = [int(t) for t in (v.replace(",", "").strip() for v in vals)
                if re.fullmatch(r"-?\d+", t)]
        if solo:
            v = solo[0] if abs(solo[0]) >= 1_000_000 else solo[0] * scale
            if abs(v) >= 1_000_000:
                return (name, v)
    return None


def _pick_text(blocks) -> str:
    """사람이 읽을 만한 설명 한 줄.

    항목 이름의 '급'을 먼저 따진다. 무작정 제일 긴 문장을 고르면 사고 내용
    대신 '재발방지대책 수립 예정' 같은 뒷말이 뽑힌다. 급이 정해지면 그
    항목 안에서 가장 내용이 있는 줄을 쓴다.
    """
    for key in _WHAT_ORDER:
        for name, vals in blocks:
            if key not in name:
                continue
            best = ""
            for v in vals:
                t = v.strip().lstrip("-").strip()
                if t in ("", "해당없음", "미해당") or re.fullmatch(r"[\d,.\-]+", t):
                    continue
                if 6 <= len(t) and len(t) > len(best):
                    best = t
            if best:
                return best
    return ""


def _pick_who(blocks) -> str:
    who, rel = "", ""
    for name, vals in blocks:
        for v in vals:
            if v in ("-", ""):
                continue
            if not who and any(k in name for k in _WHO_KEY) and "관계" not in name:
                who = v[:40]
            if not rel and "관계" in name and len(v) <= 20:
                rel = v
    return f"{rel} {who}".strip() if who else rel


def summarize_any(text: str, report_nm: str = "") -> str:
    """유형을 몰라도 본문에서 '누가·얼마·무엇을' 을 뽑아 한 줄로 만든다."""
    lines = text.splitlines()
    lines = lines[_body_start(lines):]      # 정정 표는 건너뛴다
    blocks = _blocks(lines)
    if not blocks:
        return ""
    scale = _scale(lines, len(lines) - 1)      # 표 머리의 '(단위 : …)'
    bits = []
    who = _pick_who(blocks)
    if who:
        bits.append(who)
    money = _pick_money(blocks, scale)
    if money:
        label, amount = money
        label = re.sub(r"\s*\(원\)\s*$", "", label).strip()
        bits.append(f"{label} {_eok(amount)}")
    what = _pick_text(blocks)
    if what:
        bits.append(what if len(what) <= 90 else what[:88] + "…")
    return " · ".join(bits)
