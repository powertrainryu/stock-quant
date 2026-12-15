"""요청사항 — 쓰는 사람들이 바라는 것을 한곳에 모은다.

왜 필요한가
  이 화면을 여섯 명이 쓰는데, 불편한 점이나 바라는 것이 각자 머리에만 있다.
  말로 전해지면 흩어지고, 같은 요청이 여러 번 나와도 몇 명이 원하는지 모른다.

무엇이 취합인가
  목록만 쌓아 두면 취합이 아니다. '몇 명이 같은 걸 원하는가' 가 보여야
  무엇부터 할지 정할 수 있다. 그래서 공감(나도) 을 같이 둔다.

파일 하나(requests.csv)에 모은다. 사람마다 나누지 않는다 — 남이 뭘 원하는지
보여야 같은 요청을 또 적지 않고, 대신 공감을 누른다.
"""

import time

import config

PATH = config.DATA_DIR / "requests.csv"
FIELDS = ["번호", "일시", "작성자", "내용", "공감", "상태", "처리메모"]
MAX_LEN = 500          # 한 건에 이만큼이면 충분하다. 더 길면 잘라 둔다
MAX_OPEN_PER_USER = 10  # 한 사람이 열어 둘 수 있는 요청 수


def load() -> list[dict]:
    rows = config.read_csv(PATH)
    for r in rows:
        r.setdefault("공감", "")
        r.setdefault("상태", "접수")
    return rows


def _save(rows: list[dict]) -> None:
    config.write_csv(PATH, [{k: r.get(k, "") for k in FIELDS} for r in rows],
                     allow_empty=True)


def voters(r: dict) -> set:
    return {x for x in (r.get("공감") or "").split("|") if x}


def add(user: str, text: str) -> str:
    """새 요청. 돌려주는 값은 화면에 보여 줄 결과 이름."""
    text = " ".join((text or "").split())[:MAX_LEN]
    if not text:
        return "empty"
    rows = load()
    mine = sum(1 for r in rows if r.get("작성자") == user and r.get("상태") != "완료")
    if mine >= MAX_OPEN_PER_USER:
        return "toomany"
    # 똑같은 내용이 이미 있으면 새로 만들지 말고 공감으로 돌린다
    for r in rows:
        if r.get("내용", "").strip() == text:
            return vote(user, r.get("번호", ""))
    nums = [int(r["번호"]) for r in rows if str(r.get("번호", "")).isdigit()]
    rows.append({
        "번호": str(max(nums) + 1 if nums else 1),
        "일시": time.strftime("%Y-%m-%d %H:%M"),
        "작성자": user, "내용": text,
        "공감": user,                    # 쓴 사람은 당연히 원하는 사람이다
        "상태": "접수", "처리메모": "",
    })
    _save(rows)
    return "added"


def vote(user: str, num: str) -> str:
    """공감 누르기 / 취소."""
    rows = load()
    for r in rows:
        if r.get("번호") == num:
            v = voters(r)
            v.symmetric_difference_update({user})
            r["공감"] = "|".join(sorted(v))
            _save(rows)
            return "voted"
    return "nosuch"


def remove(user: str, num: str, owner: str = "") -> str:
    """지우기. 쓴 사람이나 주인만."""
    rows = load()
    for r in rows:
        if r.get("번호") == num:
            if r.get("작성자") != user and user != owner:
                return "denied"
            rows.remove(r)
            _save(rows)
            return "removed"
    return "nosuch"


def set_state(user: str, num: str, state: str, memo: str = "",
              owner: str = "") -> str:
    """상태 바꾸기. 주인만 — 남이 남의 요청을 닫으면 취합이 안 된다."""
    if user != owner:
        return "denied"
    if state not in ("접수", "검토중", "완료", "보류"):
        return "badstate"
    rows = load()
    for r in rows:
        if r.get("번호") == num:
            r["상태"] = state
            if memo:
                r["처리메모"] = " ".join(memo.split())[:200]
            _save(rows)
            return "stated"
    return "nosuch"


def owner_name() -> str:
    """주인 = 가장 먼저 만든 계정. 따로 설정을 두면 잊고 안 채운다."""
    import universe
    users = universe.user_names()
    if not users:
        return ""
    def made(u):
        try:
            return (universe.USERS / u).stat().st_birthtime
        except OSError:
            return float("inf")
    return min(users, key=made)


def summary() -> dict:
    """취합 — 무엇부터 볼지."""
    rows = load()
    openr = [r for r in rows if r.get("상태") != "완료"]
    openr.sort(key=lambda r: (-len(voters(r)), r.get("일시", "")))
    return {"전체": len(rows), "열림": len(openr), "목록": openr,
            "완료": [r for r in rows if r.get("상태") == "완료"]}
