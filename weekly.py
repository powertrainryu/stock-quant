"""주간 한 장 — 일요일에 보유·관심 종목에서 '이번 주에 달라진 위험' 만 폰으로 보낸다.

왜 필요한가
  매일 알림은 새 공시 하나하나다. 그러다 보면 '그래서 이번 주에 내 종목 상태가 나빠졌나' 를
  사람이 이어 붙여야 한다. 이건 그 질문 하나에만 답한다.

보내는 것(사람마다 자기 목록만)
  · 경보 등급이 바뀐 종목(정상→주의, 주의→위험, 거꾸로도) — 겹친 신호 종류 수 기준(report.csv)
  · 물량 달력 경보(주가 ≥ 전환가로 청구 가능 · 90일 안에 열림) — overhang.csv
  · 지금 '위험' 인 보유 종목은 바뀌지 않았어도 매주 다시 적는다(잊으면 안 되는 것)
  바뀐 게 하나도 없으면 보내지 않는다.

지난주 상태는 ~/.side/users/<이름>/weekly_state.json 에 둔다. 처음 돌 때는 비교할 게 없으니
지금 상태만 적어 두고 '이번 주부터 비교' 로 보낸다.

실행:  python weekly.py            → 일요일에만 보냄(매일 작업에서 부른다)
       python weekly.py --force    → 요일 무관
       python weekly.py --dry      → 보내지 않고 출력만
"""
import json
import sys
from datetime import date

import config
import push
import universe

USERS = config.SECRETS.parent / "users"
RANK = {"정상": 0, "주의": 1, "위험": 2}


def state_file(user: str):
    return USERS / user / "weekly_state.json"


def build(user: str, report: dict, overhang: dict) -> tuple[list[str], dict]:
    mine = universe.resolve(user)[0]
    try:
        before = json.loads(state_file(user).read_text())
    except (OSError, ValueError):
        before = {}
    now, lines = {}, []
    for c in mine:
        name, grp = c["corp_name"], c.get("group", "")
        r = report.get(name)
        if not r or not r.get("경보"):
            continue                                  # 못 잰 종목은 '정상' 으로 적지 않는다
        lv, n = r["경보"], r.get("신호종류수", "")
        now[name] = lv
        was = before.get(name)
        why = (r.get("위험근거") or "")[:60]
        if was and was != lv:
            arrow = "▲" if RANK.get(lv, 0) > RANK.get(was, 0) else "▽"
            lines.append(f"{arrow} {name}({grp}) {was}→{lv} · 신호 {n}종류" + (f" · {why}" if why and arrow == "▲" else ""))
        elif not before and lv != "정상":                # 첫 주: 비교할 게 없으니 지금 경보만 알린다
            lines.append(f"● {name}({grp}) 지금 {lv} · 신호 {n}종류 · {why}")
        elif lv == "위험" and grp == "보유":
            lines.append(f"■ {name}(보유) 계속 위험 · 신호 {n}종류 · {why}")
        for o in overhang.get(name, []):
            if o.get("경보") and o.get("상태") != "끝남" and "물량" in o["경보"]:   # 주가<전환가로 곧 열리는 건 검증상 약해서 주간 알림에선 뺀다
                lines.append(f"◆ {name} {o['종류']} {o.get('금액억', '')}억 · {o['경보']}")
    return lines, now


def main() -> None:
    dry, force = "--dry" in sys.argv, "--force" in sys.argv
    if date.today().weekday() != 6 and not (force or dry):
        print("일요일이 아님 — 건너뜀")
        return
    report = {r["종목명"]: r for r in config.read_csv(config.DATA_DIR / "report.csv")}
    overhang = {}
    for r in config.read_csv(config.DATA_DIR / "overhang.csv"):
        overhang.setdefault(r["종목명"], []).append(r)
    if not report:
        raise SystemExit("report.csv 가 비어 있음 — 이번 주는 보내지 않는다(모르는 걸 '변화 없음' 으로 보내지 않기)")
    for user in sorted(x.name for x in USERS.iterdir() if x.is_dir()):
        lines, now = build(user, report, overhang)
        first = not state_file(user).exists()
        if dry:
            print(f"  {user}: {len(lines)}줄" + (" (첫 주)" if first else ""))
            for l in lines:
                print("     ", l)
            continue
        if lines:
            title = f"이번 주 종목 점검 · {len(lines)}건"
            body = "\n".join(lines[:8]) + (f"\n… 외 {len(lines) - 8}건" if len(lines) > 8 else "")
            if first:
                body = "(첫 주라 등급 변화는 다음 주부터 비교)\n" + body
            sent, _ = push.send(user, title, body, "/")
            print(f"  {user}: {len(lines)}건 · 기기 {sent}대")
        else:
            print(f"  {user}: 바뀐 것 없음 — 안 보냄")
        state_file(user).write_text(json.dumps(now, ensure_ascii=False))


if __name__ == "__main__":
    main()
