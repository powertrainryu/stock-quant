"""종목 관련 뉴스 — 공시가 말하지 않는 '왜'를 찾는다.

공시는 사실(무엇을)만 적는다. 이유는 안 적는다.
  공시  2026-07-16 "유가증권시장 이전상장 추진 잠정 유보"
  뉴스  2026-06-27 "전태연 알테오젠 대표, 코스피 이전상장 재검토"
       2026-07-16 "코스닥 남는다…코스피 이전 미루고 무상증자"

소스: 구글 뉴스 RSS
  키·결제 불필요. 네이버 검색 API 는 NAVER API HUB(네이버 클라우드)로
  이관되면서 결제수단 등록이 필요해져 쓰지 않기로 했다.

읽는 법 — 뉴스는 공시와 격이 다르다
  공시는 법적 책임이 따르는 문서지만 뉴스는 추측·전망이 섞인다.
  둘이 어긋나면 공시가 이긴다. 뉴스는 배경 설명으로만 쓴다.

실행:  python news.py 알테오젠 [추가검색어] [--days 30]
       python news.py --watch          # 관심 종목 최근 뉴스 훑기
"""

import re
import sys
import time
import urllib.parse
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

import requests

import config
import universe

RSS = "https://news.google.com/rss/search"
UA = {"User-Agent": "Mozilla/5.0"}

# 시황 기사는 이미 아는 정보(주가가 올랐다/내렸다)라 맥락을 주지 않는다.
# 걸러내지 않으면 목록이 "5.79% 상승 마감" 류로 뒤덮인다.
NOISE_PATTERNS = [
    r"\d+(\.\d+)?\s*%",              # 5.79% 상승
    r"\d{1,3},\d{3}원",                # 127,800원
    r"VI\s*발동", r"특징주", r"상한가", r"하한가",
    r"장중", r"마감", r"개장", r"시황", r"코스닥\s*(강|약)세",
    r"순매수", r"순매도", r"주간\s*코스닥", r"급등주", r"급락주",
]
NOISE_RE = None   # 최초 사용 시 컴파일

# 구글 뉴스 검색에 섞여 드는 광고·도박 글. 'LG전자' 검색에 "토토 바카라 입문 노트"
# 가 나왔고, '종료' 한 글자 때문에 악재 뉴스로 세어졌다. 회사 뉴스일 리 없다.
SPAM = ["토토", "바카라", "카지노", "슬롯", "파워볼", "먹튀", "사다리", "홀덤", "룰렛"]


def is_spam(title: str) -> bool:
    return any(w in title for w in SPAM)


def is_noise(title: str) -> bool:
    global NOISE_RE
    if NOISE_RE is None:
        NOISE_RE = re.compile("|".join(NOISE_PATTERNS))
    return bool(NOISE_RE.search(title))


# 사업 실체가 있는 기사에 자주 나오는 말. 있으면 노이즈여도 살린다.
SUBSTANCE = ["계약", "임상", "승인", "허가", "수주", "인수", "합병", "공장", "증설",
             "특허", "기술이전", "라이선스", "마일스톤", "자사주", "대표", "인터뷰",
             "소송", "횡령", "유상증자", "전환사채", "파이프라인", "출시", "국책"]


# 제목만으로도 방향이 읽히는 표현들. 판단이 아니라 분류 힌트다.
#
# 센 말과 약한 말을 나눈다. 처음엔 한 줄짜리 목록 둘로 '부정 하나·긍정 하나면
# 중립' 이었는데, 그러면 "본계약 불발…상업화 경험이 갈랐나" 가 '계약' 에 걸려
# 긍정이 됐다. 불발·종료·금지 같은 센 말이 있으면 긍정말이 몇 개든 부정이다.
STRONG_NEG = ["불발", "무산", "제동", "금지", "폭락", "급락", "하한가", "쇼크", "빈손",
              "급랭", "날벼락", "추락", "패소", "기각", "불허", "미승인", "반려", "취하",
              "철회", "해지", "종료", "중단", "횡령", "배임", "상장폐지", "거래정지",
              "의견거절", "감자", "과징금", "제재", "리콜", "압수수색", "구속", "기소",
              "분식", "관리종목", "실패", "적자전환", "적자 전환", "손실", "급감", "차질"]
NEGATIVE = ["하락", "우려", "지연", "연기", "유보", "소송", "논란", "매도", "약세",
            "부진", "축소", "감소", "적자", "불확실"]
STRONG_POS = ["상한가", "신고가", "흑자전환", "흑자 전환", "체결", "수주", "마일스톤",
              "품목허가", "시판허가", "허가 획득", "허가 취득", "인수", "선정"]
POSITIVE = ["상승", "급등", "계약", "승인", "허가", "성공", "돌파", "최대", "확대",
            "수출", "출시", "매수", "강세", "호조", "개선", "성장", "흑자"]
# 좋은 말을 뒤집는 말. "허가 호재도 못 살린" / "계약 없이 890억 투자" 에서
# 허가·계약은 좋은 소식이 아니다.
NEGATE = ["못 살린", "못살린", "무색", "불구", "없이", "무위", "빛바랜", "빛 바랜"]

# 뒤로 맞추기 — 예전 이름을 쓰는 코드가 있어도 깨지지 않게
NEGATIVE_ALL = STRONG_NEG + NEGATIVE
POSITIVE_ALL = STRONG_POS + POSITIVE


def tone_of_title(title: str) -> tuple[str, list[str]]:
    """(톤, 단서). 센 부정 > 센 긍정 > 약한 말 순으로 본다. 둘 다 약하면 중립."""
    t = title or ""
    sneg = [w for w in STRONG_NEG if w in t]
    neg = [w for w in NEGATIVE if w in t]
    negated = any(w in t for w in NEGATE)
    spos = [] if negated else [w for w in STRONG_POS if w in t]
    pos = [] if negated else [w for w in POSITIVE if w in t]
    clues = (sneg + neg + spos + pos)[:3]
    if sneg:
        return "부정", clues
    if spos and not neg:
        return "긍정", clues
    if neg and not pos:
        return "부정", clues
    if pos and not neg:
        return "긍정", clues
    return "중립", clues


def search(query: str, days: int = 90) -> list[dict]:
    # 'when:Nd' 가 없으면 구글이 관련도순으로 옛 기사를 섞어 줘서 오늘 기사가 빠진다.
    # 2026-10-07 펩트론 릴리 평가 종료 기사 10여 건이 그렇게 news.csv 에서 빠졌다.
    url = f"{RSS}?q={urllib.parse.quote(f'{query} when:{int(days)}d')}&hl=ko&gl=KR&ceid=KR:ko"
    try:
        res = requests.get(url, timeout=25, headers=UA)
        res.raise_for_status()
        root = ET.fromstring(res.content)
    except Exception as e:
        print(f"  뉴스 조회 실패: {type(e).__name__}")
        return []

    cutoff = datetime.now(timezone.utc) - timedelta(days=days)
    out = []
    for it in root.findall(".//item"):
        title = (it.findtext("title") or "").strip()
        pub = it.findtext("pubDate") or ""
        try:
            when = datetime.strptime(pub, "%a, %d %b %Y %H:%M:%S %Z").replace(tzinfo=timezone.utc)
        except ValueError:
            when = None
        if when and when < cutoff:
            continue
        src = it.find("source")
        # 구글 뉴스 제목은 "제목 - 언론사" 형태다
        clean = re.sub(r"\s+-\s+[^-]+$", "", title)
        if is_spam(clean):
            continue          # 광고·도박 글 — 회사와 무관
        has_substance = any(w in clean for w in SUBSTANCE)
        if is_noise(clean) and not has_substance:
            continue          # 시황 기사 — 맥락이 없다
        tone, clues = tone_of_title(clean)
        out.append({
            "일자": when.strftime("%Y-%m-%d") if when else "",
            "제목": clean,
            "언론사": src.text if src is not None else "",
            "링크": it.findtext("link") or "",
            "톤": tone,
            "단서": ", ".join(clues),
            "실체": "○" if has_substance else "",
        })
    out.sort(key=lambda r: r["일자"], reverse=True)
    return out


def show(name: str, extra: str = "", days: int = 90, limit: int = 12) -> None:
    q = f"{name} {extra}".strip()
    rows = search(q, days)
    print(f"\n=== {q} · 최근 {days}일 · {len(rows)}건 ===")
    if not rows:
        print("  기사 없음")
        return
    mark = {"부정": "▼", "긍정": "▲", "중립": " "}
    for r in rows[:limit]:
        print(f'{mark[r["톤"]]}{r["실체"] or " "} [{r["일자"]}] {r["제목"][:64]}')
        print(f'    {r["언론사"]}' + (f'  ({r["단서"]})' if r["단서"] else ""))
    neg = sum(1 for r in rows if r["톤"] == "부정")
    pos = sum(1 for r in rows if r["톤"] == "긍정")
    print(f'\n  톤 분포: 긍정 {pos} · 부정 {neg} · 중립 {len(rows) - pos - neg}')
    print("  ○ 표시 = 사업 내용이 담긴 기사. 시황 기사는 걸러냈다.")
    print("  ※ 톤은 제목 단어로 나눈 것이라 참고용이다. 판단은 기사와 공시를 직접 볼 것.")


def save(names: list[str], days: int = 60) -> None:
    """관심 종목 뉴스를 CSV 로 모아둔다. 대시보드가 이 파일을 읽는다."""
    rows = []
    for nm in names:
        for r in search(nm, days)[:20]:
            rows.append({"종목명": nm, **r})
        time.sleep(0.4)
    if not rows:
        return
    out = config.DATA_DIR / "news.csv"
    config.write_csv(out, rows)
    print(f"뉴스 {len(rows)}건 저장 → {out}")


def main() -> None:
    days = 90
    if "--days" in sys.argv:
        i = sys.argv.index("--days")
        days = int(sys.argv[i + 1])
        del sys.argv[i:i + 2]

    if "--watch" in sys.argv:
        matched, _, _ = universe.resolve()
        names = [c["corp_name"] for c in matched if c["group"] in ("보유", "관심")]
        if "--save" in sys.argv:
            save(names, days)
            return
        for nm in names:
            show(nm, days=30, limit=5)
            time.sleep(0.5)
        return

    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if not args:
        sys.exit(__doc__)
    show(args[0], " ".join(args[1:]), days)


if __name__ == "__main__":
    main()
