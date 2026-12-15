"""장중에 주기적으로 도는 일들을 한 프로세스에서 몰아서 한다.

왜 묶었나
  이 맥에서는 파이썬이 requests 를 읽어 들이는 데만 7~20초가 걸린다.
  스크립트를 따로 띄우면 그 비용을 매번 새로 낸다. 5분마다 네 개를 띄우면
  실제 일보다 준비하는 데 시간을 더 쓴다. 한 번 올려 두고 순서대로 부른다.

하는 일 (순서에 뜻이 있다)
  1. 시세·지수·업종   현재가가 제일 자주 바뀐다
  2. 오늘 급등락       그날 시장에 무슨 일이 있었나
  3. 공시             보유·관심 종목에 새 공시가 떴나 (새 것만 본문 분석)
  4. 뉴스             구글 RSS 가 느려 매번 돌리기엔 무겁다
  5. 화면 다시 만들기
  6. 알림             새 공시·위험·임상 변경이 있으면 폰으로 (없으면 안 보냄)

하나가 실패해도 나머지는 계속한다. 시세를 못 받았다고 공시까지 멈출 이유가 없다.

주기
  현재가·지수·업종   5분
  공시·급등락·뉴스   30분  (간격은 마지막 실행 시각을 파일로 기억해 지킨다)

실행:  python cycle.py
       python cycle.py --now     # 간격 무시하고 전부 지금
"""

import sys
from pathlib import Path
import time

# 현재가만 5분마다 본다. 나머지는 30분에 한 번이면 충분하고, 자주 두드릴수록
# 바깥 서비스(DART·구글·KIS)에 부담만 준다. 공시가 30분 늦게 보이는 것보다
# 요청이 막혀 아예 안 보이는 쪽이 훨씬 나쁘다.
DISC_EVERY = 30 * 60       # 공시 확인 간격(초)
HEAVY_EVERY = 30 * 60      # 오늘 급등락 분석 간격(초)


# 새로 담은 종목이 화면에 반쪽으로 보이는 시간을 줄인다.
# 재무·감사·임상 같은 값은 하루 단위로 바뀌어 매일 작업에만 넣어 뒀는데,
# 방금 담은 사람에게는 그게 "내일까지 기다려" 가 된다. 빠진 종목이 있으면
# 그 자리에서 한 번 채운다. 평소에는 빠진 게 없어 아무 일도 안 한다.
# 순서에 뜻이 있다. 재무제표가 있어야 밸류·생존이 계산되고, 시세 이력이
# 있어야 PBR 백분위와 미니 차트가 나온다.
BACKFILL = [
    ("재무제표", "fetch_financials.py", ["2025", "연간"], ["financials_2025.csv"]),
    # 분기 항목은 아래에서 '최근 몇 분기' 를 계산해 끼워 넣는다. 손으로
    # 적어 두면 해가 바뀐 뒤 새로 담는 종목이 옛 분기만 받게 된다.
    ("시세이력", "fetch_prices.py", ["1"], ["prices_daily.csv"]),
    ("생존", "survival.py", [], ["survival.csv"]),
    ("희석", "dilution.py", ["24"], ["dilution.csv"]),
    ("밸류", "valuation.py", [], ["valuation.csv"]),
    ("임상", "trials.py", ["--watch"], ["trials.csv"]),
    ("실적추세", "trend.py", [], ["trend.csv"]),
    ("내부자", "insiders.py", [], ["insiders.csv", "insider_score.csv"]),
    ("수급", "flows.py", ["30"], ["flows.csv"]),
    ("감사", "audit.py", [], ["audit.csv"]),
]


def _quarter_steps() -> list[tuple]:
    """최근 분기 재무를 받는 단계들. trend 가 보는 분기와 같은 목록을 쓴다.

    새로 담은 종목은 연간만 받으면 분기 추세가 '자료없음' 으로 남는다 —
    실제로 셀트리온을 넣어 보니 다섯 칸 중 한 칸만 찼다.
    """
    # 화면(trend)이 실제로 보여주는 분기를 그대로 받는다. 따로 계산하면
    # 어긋난다 — 화면은 25년 1Q부터 그리는데 백필은 25년 3Q부터 받아서,
    # 새로 담은 종목의 앞 두 칸이 '- → -' 로 비어 있었다.
    #
    # 아직 파일이 없는 분기(새로 담은 종목만 있는 경우)도 있으므로,
    # 화면 목록이 비면 날짜에서 계산한 최근 분기로 되돌아간다.
    try:
        import trend
        want = [(t[0], t[1], t[2]) for t in trend.SERIES] or trend.recent_series()
    except Exception:
        return []
    out = []
    for tag, label, _cum in want:
        year, _, q = tag.partition("_")
        args = [year] + ([q] if q else ["연간"])
        out.append((f"분기재무 {label}", "fetch_financials.py", args,
                    [f"financials_{tag}.csv"]))
    return out


# 분기 재무는 '실적추세' 보다 먼저 와야 한다. 뒤에 붙이면 첫 백필 때
# 추세가 빈 분기를 보고 계산해 '자료없음' 이 그대로 남는다.
_qs = _quarter_steps()
if _qs:
    _at = next((i for i, b in enumerate(BACKFILL) if b[0] == "실적추세"), len(BACKFILL))
    BACKFILL[_at:_at] = _qs


# 종목이 다 채워졌는지 볼 때 확인하는 파일들.
# survival.csv 하나만 봤더니 구멍이 생겼다 — 재무 수집이 실패해도 생존만
# 성공하면 '다 됐다'로 판정돼, 에이비엘바이오가 재무·밸류 없이 남아 있었다.
# 종목이 있으면 반드시 한 줄이 생기는 파일만 넣는다. 조건부로 비는 파일
# (희석: 조달 이력 없으면 없음 / 임상: 등록 없으면 없음)은 넣으면 안 된다.
REQUIRED = ["survival.csv", "financials_2025.csv", "flows.csv", "audit.csv"]


# 같은 종목을 몇 번까지 다시 시도할지. 넘으면 그날은 포기한다.
#
# 왜 필요한가
#   수집이 '되는데 결과가 안 나오는' 종목이 생길 수 있다. 그러면 아래
#   missing_stocks() 가 그 종목을 영원히 돌려주고, 5분마다 수집기 열 개가
#   통째로 다시 돈다. 실제로 삼성전자가 그랬다 — 감사보고서 조회가
#   대형주에서 빈손으로 와서, 5분마다 3분씩 DART·KIS 를 두드렸다.
#   원인은 따로 고쳤지만, 다음에 또 다른 이유로 같은 일이 나지 않게 막는다.
TRY_MAX = 3
TRY_FILE = ".backfill_tries"


def _tries() -> dict:
    import json
    import config
    try:
        return json.loads((config.DATA_DIR / TRY_FILE).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}


def _note_try(names: list[str]) -> None:
    """오늘 몇 번 시도했는지 적어 둔다. 날짜가 바뀌면 처음부터 다시 센다."""
    import json
    from datetime import date

    import config
    today = date.today().isoformat()
    rec = _tries()
    for nm in names:
        r = rec.get(nm)
        rec[nm] = {"day": today, "n": (r["n"] + 1 if r and r.get("day") == today else 1)}
    try:
        (config.DATA_DIR / TRY_FILE).write_text(
            json.dumps(rec, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass


def missing_stocks() -> list[str]:
    """요약 정보가 아직 없는 보유·관심 종목.

    오늘 TRY_MAX 번 넘게 시도한 종목은 빼고 돌려준다 — 안 되는 것을 계속
    붙들고 있으면 되는 것까지 못 한다. 내일이면 다시 한 번 해 본다.
    """
    import csv
    from datetime import date

    import config
    import universe

    matched, _, _ = universe.resolve()
    want = {c["corp_name"] for c in matched if c["group"] in ("보유", "관심")}

    missing = set()
    for fn in REQUIRED:
        path = config.DATA_DIR / fn
        have = set()
        if path.exists():
            with path.open(encoding="utf-8-sig") as f:
                have = {r["종목명"] for r in csv.DictReader(f) if r.get("종목명")}
        missing |= want - have

    today = date.today().isoformat()
    rec = _tries()
    giveup = {nm for nm in missing
              if (r := rec.get(nm)) and r.get("day") == today and r["n"] >= TRY_MAX}
    if giveup:
        print(f"  오늘 {TRY_MAX}번 채워 봤지만 안 되는 종목 — 내일 다시: "
              f"{', '.join(sorted(giveup))}", flush=True)
    return sorted(missing - giveup)


def _read(path):
    import csv
    if not path.exists():
        return []
    with path.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def _write(path, rows):
    import config
    config.write_csv(path, rows)


def backfill(names: list[str]) -> None:
    """새로 담은 종목만 수집한다.

    수집기들은 유니버스 전체를 도는 구조라, 새 종목 하나 때문에 여섯 종목을
    다시 받으면 8분이 걸린다. universe.ONLY 로 범위를 좁혀 새 종목만 받는다.

    다만 수집기는 결과 파일을 통째로 새로 쓴다. 범위를 좁힌 채 그냥 두면
    나머지 종목의 줄이 사라진다. 그래서 실행 전 내용을 들고 있다가,
    새 종목 줄만 갈아 끼우고 나머지는 그대로 돌려 놓는다.
    """
    import sys as _sys
    import config
    import universe

    target = set(names)
    print(f"  새 종목 {len(names)}개 — {', '.join(names)}")
    _note_try(names)
    saved_argv = _sys.argv

    # 공시 전수조사 먼저. 이건 종목별 파일이라 병합이 필요 없고, 카드의
    # '재무·공시·뉴스 전부 보기' 를 눌렀을 때 제일 먼저 보이는 내용이다.
    # 30분 주기에만 맡겨 두면 새로 담고 한참을 빈 화면으로 보게 된다.
    import deepdive as _dd
    for nm in names:
        if (config.DATA_DIR / f"deepdive_{nm}.csv").exists():
            continue
        t0 = time.time()
        try:
            _dd.run(nm, years=2)
            print(f"    {'공시':<8} {time.time() - t0:5.1f}s  {nm}")
        except Exception as e:
            print(f"    {'공시':<8} {time.time() - t0:5.1f}s  {nm} 실패 — {type(e).__name__}")

    # 공시에 조달액·희석률·자금용도를 이어붙인다. 공시 전수조사 바로 뒤여야
    # 한다 — 붙일 대상이 그때 생긴다. 종목별 파일이라 병합도 필요 없다.
    import majorfacts as _mf
    t0 = time.time()
    try:
        _sys.argv = ["majorfacts.py"]
        universe.ONLY = target
        _mf.main()
        print(f"    {'공시수치':<8} {time.time() - t0:5.1f}s")
    except Exception as e:
        print(f"    {'공시수치':<8} {time.time() - t0:5.1f}s  실패 — {type(e).__name__}")
    finally:
        universe.ONLY = None
        _sys.argv = saved_argv

    for label, script, args, outs in BACKFILL:
        paths = [config.DATA_DIR / o for o in outs]
        before = {p: _read(p) for p in paths}
        # 파일을 실제로 새로 썼는지 보려고 수정 시각을 기억해 둔다.
        stamp = {p: (p.stat().st_mtime if p.exists() else 0) for p in paths}
        t = time.time()
        try:
            universe.ONLY = target
            _sys.argv = [script] + args
            __import__(script[:-3]).main()
            note = ""
        except SystemExit:
            note = "  건너뜀"
        except Exception as e:
            note = f"  실패 — {type(e).__name__}"
        finally:
            universe.ONLY = None
            _sys.argv = saved_argv
            for p in paths:
                # 수집기가 파일을 안 쓴 경우(대상 없음·건너뜀)에는 손대지 않는다.
                # 그대로 병합하면 기존 줄을 한 번 더 붙여 그 파일이 두 배가 된다
                # (임상 파일이 7줄에서 14줄이 됐다).
                now = p.stat().st_mtime if p.exists() else 0
                if now == stamp[p]:
                    continue
                fresh = _read(p)
                keep = [r for r in before[p]
                        if (r.get("종목명") or r.get("corp_name")) not in target]
                if fresh or keep:
                    _write(p, fresh + keep)
        print(f"    {label:<8} {time.time() - t:5.1f}s{note}")


def sweep_orphans() -> list[str]:
    """목록에서 빠진 종목의 공시 파일을 치운다.

    종목을 빼도 deepdive_*.csv 는 그대로 남는다. 지우지 않고 _removed 로
    옮긴다 — 다시 담을 수 있고, 잘못 지웠을 때 되돌릴 수 있어야 한다.
    """
    import shutil
    import config
    import universe
    matched, _, _ = universe.resolve()
    live = {c["corp_name"] for c in matched}
    away = config.DATA_DIR / "_removed"
    moved = []
    for f in config.DATA_DIR.glob("deepdive_*.csv"):
        name = f.stem[len("deepdive_"):]
        if name in live:
            continue
        away.mkdir(exist_ok=True)
        try:
            shutil.move(str(f), str(away / f.name))
            moved.append(name)
        except OSError:
            pass
    # 종목 상세 화면도 같이 치운다. 파일만 남으면 옛 내용이 그대로 서빙된다
    # — 목록에서 뺀 파마리서치바이오 페이지가 사흘 넘게 남아 있었다.
    live_codes = {c["stock_code"] for c in matched}
    for f in (config.DATA_DIR / "web" / "stock").glob("*.html"):
        if f.stem in live_codes:
            continue
        away.mkdir(exist_ok=True)
        try:
            shutil.move(str(f), str(away / f.name))
            moved.append(f.stem)
        except OSError:
            pass
    if moved:
        print(f"  목록에서 빠진 종목 파일 정리: {', '.join(moved)}", flush=True)
    return moved


def check_outputs() -> list[str]:
    """산출물이 실제로 제대로 나왔는지 본다. 이상하면 사유 목록을 돌려준다.

    왜 필요한가
      report.py 가 인자를 종목명으로 읽는 바람에, 상주 프로세스의 argv 에 남아
      있던 '--loop' 을 종목명으로 알고 상세 보기 모드로 조용히 빠져나갔다.
      예외가 안 나서 사이클은 '리포트 1.1s 성공'으로 기록했고, report.csv 는
      며칠씩 옛것으로 남아 새로 담은 종목이 카드에 영영 안 나타났다.

      단계가 예외 없이 끝났다는 것과 결과가 나왔다는 것은 다른 얘기다.
      여기서는 '결과'만 본다 — 담은 종목이 화면 입력에 다 들어 있는가.
    """
    import csv
    import config
    import universe

    matched, _, _ = universe.resolve()
    want = {c["corp_name"] for c in matched if c["group"] in ("보유", "관심")}
    if not want:
        return []

    problems = []
    path = config.DATA_DIR / "report.csv"
    have = set()
    if path.exists():
        with path.open(encoding="utf-8-sig") as f:
            have = {r["종목명"] for r in csv.DictReader(f) if r.get("종목명")}
    miss = sorted(want - have)
    if miss:
        problems.append(f"report.csv 에 없음: {', '.join(miss)}")
    return problems


def run_report() -> None:
    """리포트를 만든다. argv 를 비우고 부르고, 결과까지 확인한다."""
    import report
    saved = sys.argv
    sys.argv = ["report.py"]
    try:
        step("리포트", report.main)
    finally:
        sys.argv = saved
    sweep_orphans()
    for p in check_outputs():
        print(f"  ! 산출물 이상 — {p}", flush=True)


def step(label: str, fn) -> None:
    t = time.time()
    try:
        fn()
        print(f"  {label:<12} {time.time() - t:5.1f}s")
    except Exception as e:
        print(f"  {label:<12} {time.time() - t:5.1f}s  실패 — {type(e).__name__}: {e}")


def locked():
    """앞선 주기가 아직 돌고 있으면 이번은 건너뛴다.

    새 종목을 채우는 데 5분 넘게 걸릴 수 있는데, 그 사이 5분 타이머가 또
    울린다. 둘이 겹치면 같은 파일을 동시에 쓰고 바깥 API 도 두 배로 두드린다.
    """
    import os
    import config
    f = config.DATA_DIR / ".cycle_lock"
    if f.exists():
        try:
            pid = int(f.read_text(encoding="utf-8").strip())
            os.kill(pid, 0)          # 살아 있으면 예외가 안 난다
            age = time.time() - f.stat().st_mtime
            if age < 30 * 60:        # 30분 넘게 잡고 있으면 죽은 것으로 본다
                return True
        except (ValueError, ProcessLookupError, PermissionError, OSError):
            pass
    f.write_text(str(os.getpid()), encoding="utf-8")
    return False


def unlock():
    import config
    try:
        (config.DATA_DIR / ".cycle_lock").unlink()
    except OSError:
        pass


def main() -> None:
    started = time.time()
    force = "--now" in sys.argv or "--news" in sys.argv

    if locked():
        print("앞선 주기가 아직 도는 중 — 이번은 건너뜀")
        return

    t = time.time()
    import universe
    import quotes
    import today
    import refresh
    import market
    import dashboard
    print(f"  {'모듈 적재':<12} {time.time() - t:5.1f}s")

    matched, _, _ = universe.resolve()
    codes = [c["stock_code"] for c in matched if c["group"] in ("보유", "관심")]

    def do_quotes():
        tok = quotes.token()
        quotes.save_indices(tok)
        quotes.save_sectors(codes, tok)
        quotes.save(codes)

    # 5분마다 — 현재가만. 이것만 그만큼 자주 바뀐다.
    # 장이 닫혀 있으면 두드려 봐야 같은 숫자가 돌아온다. 모의투자 계정은
    # 호출 제한이 빡빡해서, 안 써도 되는 요청은 안 쓰는 편이 낫다.
    if force or market.should_poll():
        step("시세·지수", do_quotes)
    else:
        print(f"  {'시세·지수':<12}     -  ({market.state()})")

    # 새로 담은 종목이 있으면 그 자리에서 채운다(요약 정보가 하루 늦지 않게)
    new = missing_stocks()
    if new:
        step("신규 종목", lambda: backfill(new))
        run_report()

    # 30분마다 — 공시·급등락·뉴스
    if force or refresh.due("disc", DISC_EVERY):
        step("공시", refresh.refresh_disclosures)
        refresh.mark("disc")
    else:
        print(f"  {'공시':<12}     -  (30분 간격)")

    if force or refresh.due("today", HEAVY_EVERY):
        step("오늘 급등락", lambda: today.save(today.analyze()))
        refresh.mark("today")
    else:
        print(f"  {'오늘 급등락':<12}     -  (30분 간격)")

    if force or refresh.news_due():
        step("뉴스", refresh.refresh_news)
        # 새 뉴스·공시에 사람처럼 읽은 판정을 얹는다. 호출 상한이 있어 조용히 멈춘다.
        def _judge():
            import judge
            judge.run(max_calls=1)
        step("맥클 판단", _judge)
    else:
        print(f"  {'뉴스':<12}     -  (30분 간격)")

    step("화면", dashboard.main)

    # 화면을 다 만든 뒤에 알린다 — 알림을 눌러 들어왔는데 옛 화면이면 안 된다.
    # 공시는 여기서 30분마다 확인하므로, 새로 뜬 것을 저녁까지 안 기다리고
    # 30분 안에 알릴 수 있다. 보낼 게 없으면 아무 일도 안 한다.
    def _alert():
        import alerts
        alerts.run()

    step("알림", _alert)

    unlock()
    print(f"합계 {time.time() - started:.1f}s")


# ── 상주 모드 ──────────────────────────────────────────────
# 5분마다 파이썬을 새로 띄우면 그때마다 임포트 비용을 다시 낸다. 이 맥에서는
# 그게 보통 11초, 밤새 놀다 처음 도는 아침에는 79초까지 갔다. 실제로 08:00
# 첫 사이클이 435초가 되면서 08:05 차례가 통째로 날아갔다.
# 한 번 띄워 두고 그 안에서 5분마다 도는 편이 낫다 — 임포트는 하루 한 번뿐이다.

TICK = 5 * 60
WAKE = 5                      # 이 간격으로 깨어 '지금 채워 달라' 표시를 본다
FILL_FLAG = ".fill_now"       # 웹 서버가 종목을 담으면 남기는 표시
RESTART_AFTER = 6 * 3600      # 이만큼 돌면 스스로 끝낸다(launchd 가 다시 띄운다)
LOG_MAX_LINES = 3000
DAILY_LOCK = ".daily_lock"    # 매일 작업이 잡아 두는 표시. 겹쳐 돌지 않게 한다


def request_fill() -> None:
    """'새 종목이 생겼으니 지금 채워 달라' 는 표시를 남긴다(웹 서버가 부른다)."""
    import config
    (config.DATA_DIR / FILL_FLAG).write_text(str(int(time.time())), encoding="utf-8")


def fill_requested() -> bool:
    import config
    return (config.DATA_DIR / FILL_FLAG).exists()


def clear_request() -> None:
    import config
    try:
        (config.DATA_DIR / FILL_FLAG).unlink()
    except OSError:
        pass


def _daily_running() -> bool:
    """매일 작업(20:10)이 도는 중인가.

    둘이 같은 CSV 를 동시에 쓰면 파일이 반쯤 섞인다. 매일 작업이 훨씬 무거우니
    이쪽이 양보한다.

    '표시가 1시간 안에 찍혔나' 로만 보면 안 된다. 표시는 시작할 때 한 번만
    쓰이는데 매일 작업은 55분에서 길게는 그 이상 걸려서, 한 시간이 지나면
    아직 도는 중인데도 이쪽이 끼어들어 같은 파일을 함께 쓴다.
    남긴 PID 가 살아 있는지를 본다. 표시만 남고 프로세스가 없으면(강제 종료·
    재부팅) 죽은 것으로 보고 무시한다.
    """
    import os

    import config
    f = config.DATA_DIR / DAILY_LOCK
    try:
        pid = int(f.read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        return False
    try:
        os.kill(pid, 0)
    except (ProcessLookupError, PermissionError, OSError):
        return False
    # 살아 있어도 하루를 넘겼으면 뭔가 걸린 것이다. 무한정 비켜서지는 않는다.
    try:
        return time.time() - f.stat().st_mtime < 6 * 3600
    except OSError:
        return False


def _trim_log() -> None:
    """로그가 길어지면 앞을 잘라 낸다.

    파일을 바꿔치기(os.replace)하면 안 된다 — 지금 이 프로세스의 표준출력이
    옛 아이노드를 붙들고 있어서, 그 뒤 출력이 지워진 파일로 흘러간다.
    자리에서 앞부분만 밀어내고 길이를 줄인다.
    """
    import config
    p = config.DATA_DIR / "cycle.log"
    try:
        if p.stat().st_size < 400_000:
            return
        with p.open("r+", encoding="utf-8", errors="replace") as f:
            keep = f.readlines()[-LOG_MAX_LINES:]
            f.seek(0)
            f.writelines(keep)
            f.truncate()
    except OSError:
        pass


def loop() -> None:
    from datetime import datetime
    born = time.time()
    print(f"상주 시작 — {TICK // 60}분마다, {RESTART_AFTER // 3600}시간 뒤 자체 재시작",
          flush=True)

    while True:
        # 벽시계에 맞춰 잔다. 08:00 정각에 첫 값이 들어와야 한다.
        # 2초를 더 잔다 — sleep 이 아주 조금 일찍 깨면 07:59:59 에 판단하게 되고,
        # 그러면 '아직 장 전'이라 08:00 조회를 통째로 건너뛴다.
        # (로그에 08:45 대신 08:44 가 찍히면서 드러났다.)
        #
        # 통잠을 안 자고 잘게 쪼개 잔다. 종목을 담으면 웹 서버가 표시를 남기는데,
        # 그걸 빨리 보려면 자주 깨어 있어야 한다. 예전에는 웹이 파이썬을 새로
        # 띄워 처리했는데, 그 프로세스가 pandas·pykrx 를 다시 읽느라 일도 하기
        # 전에 24초를 썼다. 이미 다 올려 둔 이 프로세스가 받는 편이 낫다.
        deadline = time.time() + (TICK - (time.time() % TICK)) + 2
        asked = False
        while time.time() < deadline:
            time.sleep(min(WAKE, max(0.5, deadline - time.time())))
            if fill_requested():
                asked = True
                break

        if asked:
            print(f"──── {datetime.now():%m-%d %H:%M}  종목이 추가됐습니다 — 바로 채웁니다",
                  flush=True)
            clear_request()
            try:
                fill_now()
            except Exception as e:
                unlock()
                print(f"채우기 실패 — {type(e).__name__}: {e}", flush=True)
            _trim_log()
            continue

        if _daily_running():
            print(f"──── {datetime.now():%m-%d %H:%M}  매일 작업 중 — 건너뜀", flush=True)
            continue

        print(f"──── {datetime.now():%m-%d %H:%M}", flush=True)
        try:
            main()
        except Exception as e:
            # 한 번 넘어졌다고 상주를 끝내면 그 뒤로 아무것도 안 돈다.
            unlock()
            print(f"이번 차례 실패 — {type(e).__name__}: {e}", flush=True)
        _trim_log()

        if time.time() - born > RESTART_AFTER:
            print("자체 재시작 (오래 떠 있던 프로세스 정리)", flush=True)
            return
        # 화면 코드를 고쳐 배포했는데 떠 있던 프로세스가 옛 코드로 5분마다 화면을 덮어썼다(11-13 두 번).
        # 앱 폴더의 .py 가 시작 뒤에 바뀌었으면 스스로 끝낸다 — 재시작 경로는 위와 같다.
        changed = [f.name for f in Path(__file__).parent.glob("*.py") if f.stat().st_mtime > born]
        if changed:
            print(f"자체 재시작 (코드 바뀜: {', '.join(changed[:3])})", flush=True)
            return


def fetch_quotes_for(names: list[str]) -> None:
    """그 종목들의 현재가만 받아 quotes.csv 에 합친다.

    quotes.save() 는 파일을 통째로 새로 쓰므로, 넘긴 종목만 받아서 쓰면
    나머지가 사라진다. 기존 줄을 살려 두고 새 것만 얹는다.
    """
    import config
    import quotes
    import universe

    matched, _, _ = universe.resolve()
    codes = [c["stock_code"] for c in matched if c["corp_name"] in set(names)]
    if not codes:
        return
    got = quotes.fetch(codes)
    if not got:
        return
    path = config.DATA_DIR / "quotes.csv"
    keep = [r for r in _read(path) if r.get("종목코드") not in got]
    _write(path, list(got.values()) + keep)


def fill_now() -> None:
    """새로 담은 종목만 지금 채운다.

    설정에서 종목을 담는 순간 웹 서버가 이걸 따로 띄운다. 5분 주기를 기다리면
    평균 2.5분을 그냥 흘려보내는데, 담은 사람은 그동안 반쪽짜리 카드를 본다.

    5분 주기와 같은 잠금을 쓴다 — 둘이 같은 파일을 동시에 쓰면 안 된다.
    이미 도는 중이면 조용히 물러난다. 어차피 그쪽이 같은 일을 한다.
    """
    if locked():
        print("이미 채우는 중 — 이번은 건너뜀")
        return
    try:
        new = missing_stocks()
        if not new:
            print("채울 종목 없음")
            return
        # 현재가부터 받는다. 재무·공시를 다 채워도 값이 '–' 로 비어 있으면
        # 담은 사람 눈에는 아무것도 안 된 것으로 보인다. 이게 제일 먼저 보이는
        # 숫자라 순서를 앞에 둔다 (실제로 이뮨온시아가 시세 없이 떠 있었다).
        step("새 종목 시세", lambda: fetch_quotes_for(new))
        step("신규 종목", lambda: backfill(new))
        run_report()
        import dashboard
        step("화면", dashboard.main)
    finally:
        unlock()


if __name__ == "__main__":
    if "--loop" in sys.argv:
        loop()
    elif "--fill" in sys.argv:
        fill_now()
    else:
        main()
