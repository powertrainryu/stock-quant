"""API 키 로더.

키는 OneDrive 바깥(~/.side/secrets.env)에 두고 코드만 동기화한다.
맥·윈도우 양쪽에서 Path.home() 기준으로 같은 위치를 본다.
  맥     ~/.side/secrets.env
  윈도우  C:\\Users\\<user>\\.side\\secrets.env
"""

import time as _time
from pathlib import Path

SECRETS = Path.home() / ".side" / "secrets.env"


def _load() -> dict[str, str]:
    if not SECRETS.exists():
        raise FileNotFoundError(
            f"키 파일이 없습니다: {SECRETS}\n"
            "이 PC에서 처음 실행한다면 파일을 만들고 키를 넣어주세요."
        )
    values = {}
    for line in SECRETS.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        values[k.strip()] = v.strip()
    return values


def get(name: str) -> str:
    value = _load().get(name, "")
    if not value:
        raise ValueError(f"{name} 가 비어 있습니다. {SECRETS} 를 확인하세요.")
    return value


def setup_krx() -> bool:
    """pykrx 는 KRX_ID/KRX_PW 환경변수로 로그인한다.

    KRX 가 비로그인 접근을 막은 뒤로 계정이 없으면 전 함수가 실패한다.
    세션은 약 1시간 뒤 만료되므로 긴 작업은 중간에 다시 부를 수 있다.
    """
    import os
    # 2026-10-31: KRX 정보데이터시스템(KDM)이 '자동화 프로그램 접속' 으로 계정 이용을 제한했다.
    # ~/.side/KRX_OFF 가 있으면 로그인 정보를 넘기지 않는다(자동 접속 전부 중단). 지우면 다시 쓴다.
    if (SECRETS.parent / "KRX_OFF").exists():
        os.environ.pop("KRX_ID", None); os.environ.pop("KRX_PW", None)
        return False
    try:
        values = _load()
    except FileNotFoundError:
        return False
    kid, kpw = values.get("KRX_ID", ""), values.get("KRX_PW", "")
    if not (kid and kpw):
        return False
    os.environ["KRX_ID"], os.environ["KRX_PW"] = kid, kpw
    return True


# 데이터는 OneDrive 밖에 둔다.
#   1) 재생성 가능한 파일이고 주가만 2만 행이 넘어 동기화 대상으로 부적합
#   2) launchd(백그라운드)에서 CloudStorage 를 읽지 못해 자동 실행이 조용히 멈춘다
#      — 이 문제로 서버가 뜨지 않아 한참을 헤맸다
# 코드만 OneDrive 에 두고 맥·윈도우가 각자 데이터를 갖는다(키와 같은 방식).
DATA_DIR = Path.home() / ".side" / "data"
DATA_DIR.mkdir(parents=True, exist_ok=True)


class FetchFailed(Exception):
    """조회가 실패했다. '자료가 없다' 와 절대 섞으면 안 된다."""


_SESSION = None


def session():
    """연결을 다시 쓰는 requests 세션 하나.

    왜 이 함수가 있나 (2026-10-31)
      요청마다 requests.get 으로 새 연결을 열면, 출구 프록시 → iMac ssh 터널(-D)에 채널이 하나씩 생기고
      서버가 연결을 늦게 닫는 동안(DART 등) 터널 양쪽에 반쯤 닫힌 소켓이 쌓인다. iMac 쪽 sshd 는
      파일 256개 한도라 DART 수천 건이면 몇 분 만에 차고, 그때부터 새 연결·이름 풀이가 다 막혀
      터널이 8분마다 재시작됐다(그때마다 Claude 연결도 끊김). 한 연결을 계속 쓰면 채널이 늘지 않는다.
    """
    global _SESSION
    if _SESSION is None:
        import requests
        _SESSION = requests.Session()
    return _SESSION


def fetch_json(url: str, params: dict, *, tries: int = 3, timeout: int = 25) -> dict:
    """JSON 을 받아 온다. 끝내 못 받으면 FetchFailed 를 던진다.

    왜 이 함수가 있나
      수집기마다 `except Exception: return []` 로 끝내고 있었다. 그러면
      '조회 실패' 가 '자료 없음' 과 똑같아진다 — 자금조달을 여러 번 한 회사가
      한 번의 통신 오류로 '조달 이력 없음' 이라는 깨끗한 회사로 보인다.
      실패는 실패로 올려서, 부르는 쪽이 지난 자료를 지킬지 정하게 한다.
    """
    last = None
    for wait in (0, 2, 5)[:tries]:
        if wait:
            _time.sleep(wait)
        try:
            res = session().get(url, params=params, timeout=timeout)
            res.raise_for_status()
            return res.json()
        except Exception as e:
            last = e
    raise FetchFailed(f"{url}: {type(last).__name__}")


def last_fiscal_year() -> str:
    """지금 시점에서 '가장 최근 확정 사업연도'.

    사업보고서는 이듬해 3월까지 낸다. 그래서 4월 전이면 재작년이 마지막이다.
    스크립트마다 else "2025" 처럼 적어 두면 해가 바뀐 뒤 옛 해를 기본으로
    쓰게 된다 — 네 군데가 그랬다.
    """
    from datetime import date
    t = date.today()
    return str(t.year - 1 if t.month >= 4 else t.year - 2)


def latest_yearly(stem: str) -> Path | None:
    """'market_scan_2025.csv' 처럼 연도가 붙는 파일 중 가장 최근 것.

    이런 이름을 코드에 박아 두면 해가 바뀐 뒤 옛 자료만 보게 된다.
    실제로 분기 추세·밸류에이션·오늘급등락 세 곳에서 같은 일이 났다.
    """
    got = sorted(DATA_DIR.glob(f"{stem}_[0-9][0-9][0-9][0-9].csv"))
    return got[-1] if got else None


def read_csv(path) -> list[dict]:
    """CSV 를 딕셔너리 목록으로. 없거나 못 읽으면 빈 목록."""
    import csv as _csv
    try:
        with open(path, newline="", encoding="utf-8-sig") as f:
            return list(_csv.DictReader(f))
    except OSError:
        return []


def write_csv_keeping(path, rows, key: str, failed) -> bool:
    """rows 로 덮어쓰되, 수집에 실패한 대상의 지난 줄은 그대로 남긴다.

    왜 이 함수가 있나
      수집기들이 한 종목씩 돌면서 실패하면 `continue` 로 넘어가고, 마지막에
      모아 둔 rows 로 파일을 통째로 새로 쓴다. 그러면 그 종목의 자료가
      '조용히' 사라진다 — 예외도 안 나고 종료 코드도 0이라 아무도 모른다.
      실제로 ClinicalTrials.gov 가 500 을 뱉는 동안 펩트론 임상 4건이
      통째로 지워졌고, 화면에는 '등록된 임상 없음' 이라고 나갔다.

      못 받은 것과 없는 것은 다르다. 못 받았으면 지난 것을 남긴다.
    """
    failed = set(failed or ())
    if failed:
        rows = list(rows)
        # 새로 받은 것이 이미 있으면 지난 값을 덧붙이면 안 된다. 같은 종목이
        # 두 줄이 되고, 읽는 쪽은 먼저 만난 줄만 쓰거나(딕셔너리) 둘 다 세거나
        # (합계) 해서 조용히 어긋난다. 부분 성공 뒤 재시도할 때 실제로 난다.
        fresh = {r.get(key) for r in rows}
        keep = [r for r in read_csv(path)
                if r.get(key) in failed and r.get(key) not in fresh]
        if keep:
            rows += keep
            print(f"  (조회 실패 {len(failed)}건 — 지난 자료 {len(keep)}행 그대로 둡니다: "
                  f"{', '.join(sorted(failed))})")
    return write_csv(path, rows)


def _sweep_temps(path: Path) -> None:
    """중간에 끊겨 남은 임시 파일을 치운다.

    쓰다가 프로세스가 죽으면(재부팅·강제종료) .foo.csv.xxxx.tmp 가 남는다.
    지워도 손해는 없지만 쌓이면 무엇이 진짜인지 헷갈린다. 실제로 08-24 09:24
    재부팅 때 하나가 남았다.

    한 시간이 안 된 것은 건드리지 않는다 — 다른 프로세스가 지금 쓰는 중일 수
    있다. 이 도구는 화면과 5분 사이클이 같은 폴더에 동시에 쓴다.
    """
    import time
    try:
        cutoff = time.time() - 3600
        for f in path.parent.glob(f".{path.name}.*.tmp"):
            try:
                if f.stat().st_mtime < cutoff:
                    f.unlink()
            except OSError:
                pass
    except OSError:
        pass


def write_csv(path, rows, *, allow_empty: bool = False, fields=None) -> bool:
    """결과를 CSV 로 쓴다. 비어 있으면 손대지 않는다.

    왜 이 함수가 있나
      수집기들이 하나같이 이렇게 쓰고 있었다.

          with out.open("w", ...) as f:
              w = csv.DictWriter(f, fieldnames=list(rows[0].keys()))

      open("w") 는 여는 순간 파일을 0바이트로 만든다. 그 다음 줄에서 rows 가
      비어 있어 IndexError 가 나면, 이미 파일은 지워진 뒤다. 어제 실제로
      valuation.csv 가 이렇게 사라졌고, 검사해 보니 survival·trend·report 도
      같았다 — report.csv 는 대시보드의 주 입력이라 화면이 통째로 빈다.

      수집 대상이 0건인 상황은 드물지 않다. 범위를 좁혀 돌릴 때, 네트워크가
      끊겼을 때, 이름이 안 맞을 때 모두 0건이 된다. 그때 어제 값이 남아 있는
      쪽이 빈 화면보다 낫다 — 오래된 값은 화면에 날짜가 같이 뜬다.

    임시 파일에 쓰고 바꿔치기한다. 쓰다가 죽어도 원본은 멀쩡하다.
    """
    import csv
    import os

    rows = list(rows or [])
    if not rows and allow_empty:
        # 일부러 비우는 경우(마지막 항목을 지웠을 때)다. 칸 이름을 알 수 없으니
        # fields 로 받거나, 없으면 있던 머리글을 그대로 지킨다.
        head = ",".join(fields) + "\n" if fields else ""
        if not head:
            try:
                with open(path, encoding="utf-8-sig") as f:
                    head = f.readline()
            except OSError:
                pass
        tmp = Path(path).with_suffix(f".{os.getpid()}.tmp")
        try:
            tmp.write_text(head, encoding="utf-8-sig")
            os.replace(tmp, path)
        finally:
            try:
                tmp.unlink()
            except OSError:
                pass
        return True
    if not rows and not allow_empty:
        print(f"  ! {Path(path).name} 쓸 내용이 없어 건드리지 않았습니다 (이전 값 유지)")
        return False

    # 칸 이름은 모든 줄에서 모은다. 첫 줄만 보면, 줄마다 칸이 다를 때
    # (예전 파일과 새로 받은 줄을 합치는 경우) DictWriter 가 '모르는 칸'
    # 이라며 도중에 멈춘다. 없는 칸은 빈칸으로 채운다.
    names = list(rows[0].keys())
    seen = set(names)
    for r in rows[1:]:
        for k in r:
            if k not in seen:
                seen.add(k)
                names.append(k)

    # 임시 이름에 프로세스 번호를 넣는다. 안 넣으면 5분 사이클과 매일 작업(또는
    # 손으로 돌린 수집기)이 같은 '.tmp' 에 동시에 쓰다가, 한쪽이 os.replace 로
    # 가져간 뒤 다른 쪽이 이어 써서 반쪽짜리 CSV 가 남는다. 화면 파일에서
    # 실제로 그 일이 났고(반쯤 쓰인 HTML 을 읽다 서버가 죽었다), 여기도 같은
    # 구조다 — 이쪽이 깨지면 종목 자료가 통째로 어긋난다.
    # 임시 파일 이름은 '겹칠 수 없게' 만든다.
    #
    # 프로세스 번호만 붙이면 부족하다 — 웹 서버는 요청마다 스레드를 쓰므로
    # 같은 프로세스 안에서 동시에 두 번 쓰는 일이 생긴다. 그러면 한쪽이
    # os.replace 로 가져간 뒤 다른 쪽이 같은 이름을 찾다 FileNotFoundError 로
    # 죽는다(스레드 4개로 재현했다). mkstemp 는 이름이 겹치지 않는다.
    import tempfile
    path = Path(path)
    fd, tmp_name = tempfile.mkstemp(dir=path.parent, prefix=f".{path.name}.",
                                    suffix=".tmp")
    tmp = Path(tmp_name)
    try:
        with os.fdopen(fd, "w", newline="", encoding="utf-8-sig") as f:
            w = csv.DictWriter(f, fieldnames=names, restval="")
            w.writeheader()
            w.writerows(rows)
        os.replace(tmp, path)
        _sweep_temps(Path(path))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass
    return True
