"""제목만으로는 못 가리는 공시를, 그 회사 사정을 같이 보고 판정한다.

왜 필요했나
  알테오젠이 2,532억 설비투자를 냈는데 알림에 아무 판정이 안 붙었다.
  제목 규칙에서 '신규시설투자' 는 참고(방향 없음)였기 때문이다. 그래서
  주의로 옮겼는데, 이번엔 이 회사에는 그것도 맞지 않았다 —

    26년 상반기 영업이익 735억 · 부채비율 35% · 2026년 조달 공시 없음

  빚도 증자도 없이 자기 돈으로 하는 설비투자다. '주의' 라고 붙일 이유가
  없다. 같은 제목이라도 증자로 짓는 회사와 벌어서 짓는 회사는 다른 일이다.
  제목은 그 둘을 구분하지 못하지만 우리는 자료를 이미 갖고 있다.

무엇을 보나
  · 최근 1년 안에 유상증자·전환사채로 돈을 끌어왔는가
  · 부채비율이 감당할 수준인가
  · 영업으로 현금이 들어오고 있는가

확실하지 않으면 판정을 바꾸지 않는다. 자료가 없을 때 좋게 보는 쪽으로
기울면 그게 제일 나쁘다.

실행:  python verdict.py 알테오젠 "신규시설투자등"
"""

import re
import sys
from datetime import date, timedelta

import config

# 회사 사정을 봐야 방향이 갈리는 공시. 돈이 나가는 일들이다.
SPEND = ("신규시설투자", "유형자산취득", "타법인주식", "출자증권취득")

# 돈을 끌어온 공시. 정정본은 원본과 같은 사건이라 날짜·제목으로 한 번만 센다.
# '유무상증자결정' 에는 '유상증자결정' 이라는 글자가 없다. 빠뜨리면 엘앤씨바이오
# 1,406억 증자가 '조달 없음' 으로 잡혀 시설투자를 호재로 판정하게 된다.
RAISE = ("유상증자결정", "유무상증자결정", "전환사채권발행결정", "신주인수권부사채권발행결정")

# 자회사가 증자한 것을 이 회사 자금난으로 세면 안 된다. 실제로 SK하이닉스가
# '최근 1년 조달 6건' 으로 잡혔는데 전부 종속회사 건이었다. risk_scan 도
# 같은 이유로 같은 낱말을 제외하고 있다.
NOT_MINE = ("종속회사", "타법인", "관계회사")

WITHIN_DAYS = 365
DEBT_OK = 100.0          # 부채비율 이 아래면 감당 가능으로 본다


def _num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


# 같은 값을 몇백 번 다시 읽는다. 화면은 공시 한 줄마다 이 함수를 부르는데
# 한 번에 140ms 라, 종목 17개 × 공시 25줄이면 그것만으로 몇십 초가 된다
# (실제로 화면 생성이 3.2초에서 9.8초가 됐다).
#
# 5분 사이클은 프로세스를 띄워 둔 채 화면만 다시 만들기 때문에, 그냥
# 기억해 두면 파일이 바뀌어도 옛 값을 쓴다. 파일이 바뀐 시각과 오늘 날짜를
# 열쇠에 넣어 그때만 다시 읽는다.
_CACHE: dict = {}


def _cached(key, make):
    if key not in _CACHE:
        if len(_CACHE) > 400:       # 오래 떠 있어도 무한정 쌓이지 않게
            _CACHE.clear()
        _CACHE[key] = make()
    return _CACHE[key]


def recent_raises(name: str) -> list[tuple[str, str]]:
    """최근 1년 자금조달 공시 [(일자, 제목)]. 정정본은 한 건으로 묶는다."""
    f = config.DATA_DIR / f"deepdive_{name}.csv"
    if not f.exists():
        return []
    stamp = f.stat().st_mtime_ns
    return _cached(("raise", name, stamp, date.today().toordinal()),
                   lambda: _recent_raises(f))


def _recent_raises(f) -> list[tuple[str, str]]:
    cut = (date.today() - timedelta(days=WITHIN_DAYS)).strftime("%Y%m%d")
    seen, out = set(), []
    for r in config.read_csv(f):
        day, title = r.get("일자") or "", r.get("제목") or ""
        if day < cut or not any(w in title for w in RAISE):
            continue
        if any(w in title for w in NOT_MINE):
            continue
        # 정정본은 원본과 같은 사건이다. 날짜가 달라서 날짜까지 열쇠에 넣으면
        # 한 번의 증자가 세 번으로 세어진다 — SK하이닉스 45조 증자 한 건이
        # '조달 3건' 으로 나왔다. 제목만으로 묶고 가장 이른 날짜를 남긴다.
        core = title.split("]")[-1].strip()
        if core in seen:
            continue
        seen.add(core)
        out.append((day, core))
    return sorted(out)


def debt_ratio(code: str) -> float | None:
    """가장 최근 분기·반기·연간 재무에서 부채비율."""
    files = sorted(config.DATA_DIR.glob("financials_*.csv"))
    stamp = tuple(f.stat().st_mtime_ns for f in files)
    # 종목마다 파일 9개를 다시 읽으면 종목 수만큼 곱해진다. 한 번 읽어
    # {종목코드: 부채비율} 로 만들어 두고 찾는다 (화면 생성 8.4초 → 1초 아래).
    table = _cached(("debt-table", stamp), lambda: _debt_table(files))
    return table.get(str(code).zfill(6))


def _debt_table(files) -> dict[str, float]:
    out: dict[str, float] = {}
    for p in files:                     # 파일 이름순 = 연도순이라 뒤가 최신
        for r in config.read_csv(p):
            v = _num(r.get("부채비율%"))
            if v is not None:
                out[str(r.get("종목코드", "")).zfill(6)] = v
    return out


# 공시에 적힌 금액이 이 회사에게 큰돈인가 푼돈인가.
# 300억 계약은 매출 1,400억 회사에는 21% 지만 매출 3조 회사에는 1% 다.
# 같은 숫자가 전혀 다른 뜻인데, 지금은 읽는 사람이 매번 머릿속으로 나눴다.
# 두 숫자를 이미 갖고 있으니 대신 계산해 준다.
_AMT = re.compile(r"([\d,]+(?:\.\d+)?)\s*억")


def revenue(name: str) -> float | None:
    """이 회사의 최근 연매출(원). 모르면 None."""
    def load():
        for r in config.read_csv(config.DATA_DIR / "report.csv"):
            if r.get("종목명") == name:
                return _num(r.get("매출액"))
        return None

    f = config.DATA_DIR / "report.csv"
    if not f.exists():
        return None
    return _cached(("rev", name, f.stat().st_mtime_ns), load)


def scale_note(name: str, text: str) -> str:
    """'112억' → '매출의 16%'. 견줄 수 없으면 빈 문자열.

    매출이 거의 없는 회사(바이오 등)에서는 비율이 수백·수천 %가 되어 뜻을
    잃는다. 그때는 '매출의 30배' 처럼 배수로 적는다 — 그쪽이 더 와닿는다.
    """
    rev = revenue(name)
    if not rev or rev <= 0 or not text:
        return ""
    m = _AMT.search(text)
    if not m:
        return ""
    try:
        amt = float(m.group(1).replace(",", "")) * 1e8
    except ValueError:
        return ""
    r = amt / rev
    if r < 0.03:
        return ""                      # 3% 미만은 굳이 적을 만한 규모가 아니다
    if r >= 3:
        return f"연매출의 {r:.0f}배"
    return f"연매출의 {r * 100:.0f}%"


def refine(name: str, title: str, code: str = "") -> tuple[str, str]:
    """(톤, 근거). 바꿀 이유가 없으면 ('', '') — 제목 규칙을 그대로 둔다."""
    if not any(w in title for w in SPEND):
        return "", ""

    raises = recent_raises(name)
    debt = debt_ratio(code) if code else None

    if raises:
        last = raises[-1]
        when = f"{last[0][2:4]}년 {int(last[0][4:6])}월"
        what = "유상증자" if "증자" in last[1] else "전환사채"
        return "주의", (f"{when} {what}로 돈을 끌어왔습니다"
                       + (f" (1년간 {len(raises)}건)" if len(raises) > 1 else ""))

    if debt is not None and debt < DEBT_OK:
        return "호재", f"증자·사채 없이 자기 돈으로 · 부채비율 {debt:.0f}%"

    # 부채비율을 모르면 조달이 없다는 것만으로 좋게 보지 않는다.
    return "", ""


def main() -> None:
    if len(sys.argv) < 3:
        sys.exit(__doc__)
    name, title = sys.argv[1], sys.argv[2]
    code = next((r["종목코드"] for r in config.read_csv(config.DATA_DIR / "report.csv")
                 if r["종목명"] == name), "")
    tone, why = refine(name, title, code)
    print(f"{name} · {title}")
    print(f"  판정 {tone or '(제목 규칙 그대로)'}" + (f" — {why}" if why else ""))
    print(f"  최근 1년 조달: {recent_raises(name) or '없음'}")
    print(f"  부채비율: {debt_ratio(code)}")


if __name__ == "__main__":
    main()
