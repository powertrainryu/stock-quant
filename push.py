"""웹 푸시 — 폰 홈화면 앱으로 바로 알림을 보낸다.

왜 이걸로 했나
  notify.py 에 텔레그램·디스코드·이메일이 이미 있다. 그런데 텔레그램은
  국내에서 인식이 좋지 않아 동료에게 권하기 어렵고, 이메일은 즉시성이 없다.
  지금 쓰는 화면 그대로 알림이 오는 편이 낫다.

되는 조건
  · https 로 열려 있어야 한다 (Tailscale Funnel 로 이미 https)
  · 아이폰은 '홈 화면에 추가' 한 상태에서만 웹 푸시를 받는다 (iOS 16.4+)
  · 사용자가 한 번 허용을 눌러야 한다

구독 정보는 사람마다 다르고 기기마다 다르다(폰·노트북 각각). 그래서
~/.side/users/<이름>/push.json 에 목록으로 쌓는다.

보내다 410/404 가 오면 그 구독은 죽은 것이다(앱 삭제·허용 취소). 지워야
다음부터 헛되이 두드리지 않는다.

실행:  python push.py <사용자> "제목" "본문"      # 시험 발송
"""

import json
import sys
from pathlib import Path

import config

USERS = config.SECRETS.parent / "users"


def subs_file(user: str) -> Path:
    return USERS / user / "push.json"


def load(user: str) -> list[dict]:
    f = subs_file(user)
    if not f.exists():
        return []
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError):
        return []


def save(user: str, subs: list[dict]) -> None:
    f = subs_file(user)
    f.parent.mkdir(parents=True, exist_ok=True)
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(subs, ensure_ascii=False, indent=1), encoding="utf-8")
    tmp.replace(f)


def add(user: str, sub: dict) -> bool:
    """구독을 등록한다. 같은 endpoint 면 갱신만 한다(기기 하나에 하나)."""
    if not isinstance(sub, dict) or not sub.get("endpoint"):
        return False
    subs = [s for s in load(user) if s.get("endpoint") != sub["endpoint"]]
    subs.append(sub)
    save(user, subs[-10:])          # 기기 열 개까지만
    return True


def drop(user: str, endpoint: str) -> None:
    save(user, [s for s in load(user) if s.get("endpoint") != endpoint])


def send(user: str, title: str, body: str, url: str = "/") -> tuple[int, int]:
    """(보낸 수, 지운 수). 키가 없거나 구독이 없으면 조용히 0."""
    subs = load(user)
    if not subs:
        return 0, 0
    try:
        priv = config.get("VAPID_PRIVATE")
        subject = config.get("VAPID_SUBJECT")
    except ValueError:
        print("VAPID 키가 없습니다 — secrets.env 를 확인하세요.")
        return 0, 0

    from pywebpush import WebPushException, webpush

    payload = json.dumps({"title": title, "body": body, "url": url},
                         ensure_ascii=False)
    sent = dead = 0
    for s in list(subs):
        try:
            webpush(subscription_info=s, data=payload,
                    vapid_private_key=priv,
                    vapid_claims={"sub": subject}, timeout=15)
            sent += 1
        except WebPushException as e:
            code = getattr(e.response, "status_code", None)
            # 410 Gone / 404 는 그 구독이 없어진 것이다. 남겨 두면 매번 실패한다.
            if code in (404, 410):
                drop(user, s["endpoint"])
                dead += 1
            else:
                print(f"  발송 실패({code}): {str(e)[:80]}")
    return sent, dead


def send_all(title: str, body: str, url: str = "/") -> tuple[int, int]:
    """전원에게. 사람마다 내용이 달라야 하면 send() 를 따로 부를 것."""
    tot = dead = 0
    if not USERS.exists():
        return 0, 0
    for d in sorted(USERS.iterdir()):
        if d.is_dir():
            a, b = send(d.name, title, body, url)
            tot += a
            dead += b
    return tot, dead


def main() -> None:
    if len(sys.argv) < 4:
        sys.exit(__doc__)
    user, title, body = sys.argv[1], sys.argv[2], sys.argv[3]
    if user == "all":
        sent, dead = send_all(title, body)
    else:
        sent, dead = send(user, title, body)
    print(f"보냄 {sent}건" + (f" · 죽은 구독 {dead}건 정리" if dead else ""))
    if not sent:
        print("구독이 없습니다 — 폰에서 화면을 열고 '알림 받기' 를 눌러야 합니다.")


if __name__ == "__main__":
    main()
