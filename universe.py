"""universe.txt 의 관심 종목을 DART 기업코드에 매칭한다.

이름이 부분 일치하면 후보로 잡고, 여러 개가 걸리면 알려준다.
(사명 변경·유사명 때문에 자동 매칭만 믿으면 안 되므로 결과를 눈으로 확인할 것)

실행:  python universe.py
"""

import csv
from pathlib import Path

import config

# 관심 종목 목록은 사용자가 고치는 파일이라 ~/.side 에 둔다.
#   · 웹 설정 화면에서 추가/삭제할 수 있어야 하고
#   · 코드 동기화(stock-sync.sh)에 덮어써지면 안 되기 때문
# 없으면 코드 폴더의 기본 목록을 한 번 복사해 만든다.
UNIVERSE = config.SECRETS.parent / "universe.txt"
_SEED = Path(__file__).parent / "universe.txt"
if not UNIVERSE.exists() and _SEED.exists():
    UNIVERSE.write_text(_SEED.read_text(encoding="utf-8"), encoding="utf-8")

# 사람마다 보유·관심 종목이 다르다. 사용자를 두면 여기에 한 명씩 폴더가 생긴다.
#   ~/.side/users/<이름>/universe.txt
# 폴더가 없으면 예전처럼 단일 목록(UNIVERSE)만 쓴다.
USERS = config.SECRETS.parent / "users"

CORPS = config.DATA_DIR / "corp_codes.csv"


def user_names() -> list[str]:
    if not USERS.exists():
        return []
    return sorted(d.name for d in USERS.iterdir()
                  if d.is_dir() and (d / "universe.txt").exists())


def user_file(user: str | None) -> Path:
    """사용자 목록 경로. user 가 없으면 공용 목록."""
    return (USERS / user / "universe.txt") if user else UNIVERSE


def parse(path: Path) -> list[tuple[str, str]]:
    out, group = [], "미분류"
    if not path.exists():
        return out
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("##"):
            group = line.lstrip("#").strip()
        elif line and not line.startswith("#"):
            out.append((line, group))
    return out


# 특정 종목만 처리하고 싶을 때 여기에 이름을 넣는다.
# 새로 담은 종목 하나 때문에 수집기가 전 종목을 다시 도는 것을 막는 용도다.
# 수집기들은 이 목록을 그대로 쓰므로, 여기만 좁히면 전부 따라 좁혀진다.
ONLY: set[str] | None = None


def wanted(user: str | None = None) -> list[tuple[str, str]]:
    """[(종목명, 그룹)]. '## 이름' 줄이 그룹 구분자다.

    user 를 주면 그 사람 목록만, 안 주면 전원의 합집합을 돌려준다.
    수집 스크립트는 합집합으로 한 번만 돌리고, 화면만 사람별로 나눈다 —
    같은 종목을 사람 수만큼 중복 수집할 이유가 없다.
    """
    def narrow(items):
        return [x for x in items if ONLY is None or x[0] in ONLY]

    if user is not None:
        return narrow(parse(user_file(user)))

    names = user_names()
    if not names:
        return narrow(parse(UNIVERSE))

    out, seen = [], set()
    for u in names:
        for name, group in parse(user_file(u)):
            if name not in seen:
                seen.add(name)
                out.append((name, group))
    return narrow(out)


def corps() -> list[dict[str, str]]:
    if not CORPS.exists():
        raise FileNotFoundError("먼저 fetch_corp_codes.py 를 실행하세요.")
    with CORPS.open(encoding="utf-8-sig") as f:
        return list(csv.DictReader(f))


def resolve(user: str | None = None) -> tuple[list[dict], list[tuple[str, list[dict]]], list[str]]:
    """(확정, 확인필요, 못찾음).

    정확히 일치할 때만 확정으로 친다. 부분 일치는 개수와 무관하게 확인 대상이다
    — '현대차'가 '현대차증권'에 걸리는 식의 오매칭이 조용히 통과하지 않도록.
    """
    all_corps = corps()
    matched, review, missing = [], [], []

    for name, group in wanted(user):
        exact = [c for c in all_corps if c["corp_name"] == name]
        if exact:
            matched.append({**exact[0], "query": name, "group": group})
            continue

        partial = [c for c in all_corps if name in c["corp_name"]]
        if partial:
            review.append((name, partial))
        else:
            missing.append(name)

    return matched, review, missing


def main() -> None:
    matched, review, missing = resolve()

    print(f"확정 {len(matched)}건 (정확 일치)\n")
    for c in matched:
        print(f'  {c["stock_code"]}  {c["corp_code"]}  {c["corp_name"]}')

    if review:
        print(f"\n확인 필요 {len(review)}건 — 부분 일치. universe.txt 를 정식명으로 고치세요")
        for name, hits in review:
            names = ", ".join(f'{c["corp_name"]}({c["stock_code"]})' for c in hits[:5])
            print(f"  {name} → {names}")

    if missing:
        print(f"\n못 찾음 {len(missing)}건 — 사명 변경·상장폐지·비상장 가능성")
        for name in missing:
            print(f"  {name}")


if __name__ == "__main__":
    main()
