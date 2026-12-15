"""거래소 Open API 일별 전 종목 시세를 2015-01-02 부터 채운다(망한 회사 포함 장부).

과거 날짜 자료엔 그날 거래된 종목이 다 들어 있다 — 나중에 상장폐지된 회사까지.
그래서 이걸로 재는 검증은 '살아남은 회사만 남은 자료'(생존자 편향)를 벗어난다.

  · 하루 2회(코스피·코스닥) × 약 2,600 영업일 ≈ 5,200회 → krx_open 의 하루 상한(3천)에 걸리면 멈춘다.
    다음 날 다시 돌리면 받은 날(캐시)은 건너뛰고 이어서 받는다.
  · 최근 날짜부터 거꾸로 받는다(최근 검증이 먼저 쓸 수 있게).

  python research/krx_backfill.py            # 이어 받기
  python research/krx_backfill.py --count    # 받은 날 수만
"""
import sys
import time
from datetime import date, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import krx_open  # noqa: E402

START = date(2015, 1, 2)


def weekdays():
    d = date.today() - timedelta(days=2)
    while d >= START:
        if d.weekday() < 5:
            yield d.strftime("%Y%m%d")
        d -= timedelta(days=1)


def main() -> None:
    days = list(weekdays())
    have = {p.stem for p in krx_open.CACHE.glob("20*.json")}
    todo = [d for d in days if d not in have]
    print(f"평일 {len(days)}일 · 받은 날 {len(days) - len(todo)} · 남은 날 {len(todo)}", flush=True)
    if "--count" in sys.argv:
        return
    got = empty = fail = 0
    for i, d in enumerate(todo, 1):
        try:
            rows = krx_open.day_rows(d)
            fail = 0
        except krx_open.KrxOpenError as e:
            if "다 썼다" in str(e) or "HTTP" in str(e):
                print(f"멈춤: {e}", flush=True)
                break
            fail += 1
            print(f"  {d} 건너뜀: {e}", flush=True)
            if fail >= 5:
                print("멈춤: 연속 5일 실패 — 출구 길 확인 후 다시", flush=True)
                break
            time.sleep(60)
            continue
        got += bool(rows)
        empty += not rows
        if i % 100 == 0:
            print(f"  {i}/{len(todo)} · {d} · 받음 {got} · 휴장 {empty}", flush=True)
    print(f"끝 — 이번에 받음 {got} · 휴장 {empty}", flush=True)


if __name__ == "__main__":
    main()
