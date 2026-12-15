"""지금 장이 열려 있는지 판단한다.

왜 필요한가
  화면에 시각만 찍으면 토요일 밤에도 '22:14' 이라고 나와서 방금 받은 값처럼
  보인다. 실제로는 금요일 종가다. 주식 앱들이 '장 마감 · 종가' 라고 적어 주는
  이유가 이것이다. 값이 언제 것인지 모르면 숫자를 잘못 읽는다.

구간 (KRX + 넥스트레이드 통합 기준 — 시세를 UN 으로 받고 있으므로)
  ~08:00        장 시작 전
  08:00~09:00   프리마켓      NXT 08:00~08:50, KRX 장전 시간외 08:30~08:40
  09:00~15:30   장중          정규장
  15:30~20:00   시간외        KRX 시간외단일가 16:00~18:00, NXT 애프터 ~20:00
  20:00~        장 마감
  토·일·공휴일   휴장

휴장일을 어떻게 아는가
  1. 지난 날짜는 추측하지 않는다. panel/YYYYMMDD.csv 는 그날 실제로 거래가
     있었을 때만 생긴다. 평일인데 파일이 없으면 그날은 휴장이었다.
     (251일치로 확인해 보니 결번 18일이 전부 실제 공휴일과 맞았다.)
  2. 앞으로 올 휴일은 파일에 미리 적어 둔다 — ~/.side/data/holidays.txt
     한 줄에 YYYY-MM-DD. 빠뜨려도 그날 하루 '장중'이라고 잘못 뜰 뿐이다.
"""

import functools
import time
from datetime import date, datetime, timedelta

import config

PANEL = config.DATA_DIR / "panel"
HOLIDAYS = config.DATA_DIR / "holidays.txt"

# 구간 경계(분). 09:00 = 540
PRE_OPEN = 8 * 60
OPEN = 9 * 60
CLOSE = 15 * 60 + 30
AFTER_END = 20 * 60

CLOSED, PRE, REGULAR, AFTER, DONE = "휴장", "장 시작 전", "장중", "시간외", "장 마감"


def _extra_holidays() -> set[date]:
    if not HOLIDAYS.exists():
        return set()
    out = set()
    for line in HOLIDAYS.read_text(encoding="utf-8").splitlines():
        line = line.split("#")[0].strip()
        try:
            out.add(date.fromisoformat(line))
        except ValueError:
            continue
    return out


def _traded_days() -> set[date]:
    """패널이 있는 날 = 실제로 거래가 있었던 날."""
    if not PANEL.exists():
        return set()
    out = set()
    for f in PANEL.iterdir():
        d = f.name[:8]
        if f.suffix == ".csv" and len(d) == 8 and d.isdigit():
            try:
                out.add(date(int(d[:4]), int(d[4:6]), int(d[6:])))
            except ValueError:
                pass
    return out


@functools.lru_cache(maxsize=1)
def _cal(_bucket: int) -> tuple[frozenset, frozenset]:
    """(거래일, 휴장일). 5분 단위로만 다시 읽는다 — 매 렌더마다 훑을 이유가 없다."""
    return frozenset(_traded_days()), frozenset(_extra_holidays())


def calendar() -> tuple[frozenset, frozenset]:
    return _cal(int(time.time()) // 300)


def is_trading_day(d: date) -> bool:
    traded, extra = calendar()
    if d in traded:
        return True
    if d.weekday() >= 5 or d in extra:
        return False
    # 아직 패널이 안 만들어진 오늘·미래는 평일이면 거래일로 본다.
    # 지난 평일인데 패널이 없으면 그날은 휴장이었다.
    return d >= max(traded) if traded else True


def last_trading_day(now: datetime | None = None) -> date:
    """지금 화면에 떠 있는 시세가 어느 날 것인지.

    장이 열리기 전(09:00 이전)이면 아직 오늘 값이 아니라 어제 종가다.
    """
    now = now or datetime.now()
    d = now.date()
    if is_trading_day(d) and now.hour * 60 + now.minute >= OPEN:
        return d
    for _ in range(14):
        d -= timedelta(days=1)
        if is_trading_day(d):
            return d
    return d


def state(now: datetime | None = None) -> str:
    now = now or datetime.now()
    if not is_trading_day(now.date()):
        return CLOSED
    m = now.hour * 60 + now.minute
    if m < OPEN:
        return PRE
    if m < CLOSE:
        return REGULAR
    if m < AFTER_END:
        return AFTER
    return DONE


def live(now: datetime | None = None) -> bool:
    """지금 값이 실시간으로 움직이는 중인가."""
    return state(now) in (REGULAR, AFTER)


def should_poll(now: datetime | None = None) -> bool:
    """시세를 받아 올 때인가.

    닫힌 시장을 5분마다 두드려 봐야 같은 숫자만 돌아온다. 장 마감 직후
    종가를 한 번 더 받도록 20:30 까지는 열어 둔다.
    """
    now = now or datetime.now()
    if not is_trading_day(now.date()):
        return False
    return PRE_OPEN <= now.hour * 60 + now.minute <= AFTER_END + 30


def today_is_the_data(now: datetime | None = None) -> bool:
    """화면에 뜬 값이 '오늘' 것인가.

    색(빨강·파랑)은 '지금 이렇게 움직이는 중' 이라는 신호다. 자정을 넘기면
    그 등락률은 어제 장의 결과라, 색을 그대로 두면 오늘 그렇게 움직이는
    것처럼 읽힌다. 날짜가 넘어갔는지로 판단하면 주말·휴일도 같이 맞는다
    (토요일에 보는 금요일 종가도 '오늘 것'이 아니다).
    """
    now = now or datetime.now()
    return last_trading_day(now) == now.date()


def label(now: datetime | None = None) -> str:
    """화면에 적을 한 줄. '장중 14:23' / '장 마감 · 08/04 종가'."""
    now = now or datetime.now()
    s = state(now)
    if s in (REGULAR, AFTER):
        return f"{s} {now:%H:%M}"
    d = last_trading_day(now)
    return f"{s} · {d:%m/%d} 종가"


def main() -> None:
    now = datetime.now()
    traded, extra = calendar()
    print(f"지금        {now:%Y-%m-%d(%a) %H:%M}")
    print(f"상태        {state(now)}")
    print(f"표시        {label(now)}")
    print(f"시세 기준일  {last_trading_day(now)}")
    print(f"시세 수집   {'예' if should_poll(now) else '아니오'}")
    print(f"거래일 기록  {len(traded)}일 · 등록 휴장일 {len(extra)}일")


if __name__ == "__main__":
    main()
