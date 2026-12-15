"""알림 전송 — 맥이 서버라 화면 알림은 아무도 못 본다.

이 맥은 SSH 로 접속해 쓰는 서버다. macOS 알림(osascript)을 띄워봐야
보는 사람이 없으므로, 폰으로 받을 수 있는 경로로 보낸다.

지원 채널 — `~/.side/secrets.env` 에 채운 것만 자동으로 쓴다.
  텔레그램   TELEGRAM_TOKEN / TELEGRAM_CHAT_ID     ← 권장. 폰에서 즉시
  디스코드   DISCORD_WEBHOOK
  이메일     SMTP_HOST / SMTP_USER / SMTP_PASS / MAIL_TO
             보내는 계정(SMTP_USER)과 받는 주소(MAIL_TO)는 달라도 된다.
             MAIL_TO 는 콤마로 여러 주소를 넣을 수 있다.

아무것도 없으면 조용히 넘어간다(로그에는 남는다).
회사 PC 와 무관하게 개인 폰으로 받는 것이 목적이므로 텔레그램이 가장 낫다.

실행:  python notify.py "제목" "본문"      # 설정 확인용 테스트
"""

import smtplib
import sys
from email.message import EmailMessage

import requests

import config


def _get(key: str) -> str:
    try:
        return config.get(key)
    except (ValueError, FileNotFoundError):
        return ""


def channels() -> list[str]:
    out = []
    if _get("TELEGRAM_TOKEN") and _get("TELEGRAM_CHAT_ID"):
        out.append("telegram")
    if _get("DISCORD_WEBHOOK"):
        out.append("discord")
    if _get("SMTP_HOST") and _get("MAIL_TO"):
        out.append("email")
    return out


def _telegram(title: str, body: str) -> bool:
    token, chat = _get("TELEGRAM_TOKEN"), _get("TELEGRAM_CHAT_ID")
    text = f"*{title}*\n\n{body}"[:4000]     # 텔레그램 메시지 상한
    try:
        r = requests.post(
            f"https://api.telegram.org/bot{token}/sendMessage",
            json={"chat_id": chat, "text": text, "parse_mode": "Markdown",
                  "disable_web_page_preview": True},
            timeout=15)
        return r.ok
    except Exception:
        return False


def _discord(title: str, body: str) -> bool:
    try:
        r = requests.post(_get("DISCORD_WEBHOOK"),
                          json={"content": f"**{title}**\n{body}"[:1900]}, timeout=15)
        return r.status_code in (200, 204)
    except Exception:
        return False


def _email(title: str, body: str) -> bool:
    host, user = _get("SMTP_HOST"), _get("SMTP_USER")
    pw = _get("SMTP_PASS")
    port = int(_get("SMTP_PORT") or 465)
    # 받는 주소는 콤마로 여러 개 가능 (개인 메일 + 회사 메일 등)
    to = [a.strip() for a in _get("MAIL_TO").split(",") if a.strip()]
    if not to:
        return False

    msg = EmailMessage()
    msg["Subject"] = title
    msg["From"] = user or to[0]
    msg["To"] = ", ".join(to)
    msg.set_content(body)
    try:
        if port == 465:
            with smtplib.SMTP_SSL(host, port, timeout=20) as s:
                if user and pw:
                    s.login(user, pw)
                s.send_message(msg)
        else:                       # 587 등은 STARTTLS
            with smtplib.SMTP(host, port, timeout=20) as s:
                s.starttls()
                if user and pw:
                    s.login(user, pw)
                s.send_message(msg)
        return True
    except Exception as e:
        print(f"    SMTP 오류: {type(e).__name__}: {str(e)[:90]}")
        return False


SENDERS = {"telegram": _telegram, "discord": _discord, "email": _email}


def send(title: str, body: str) -> list[str]:
    """설정된 채널로 모두 보낸다. 성공한 채널 목록을 돌려준다."""
    sent = []
    for name in channels():
        if SENDERS[name](title, body):
            sent.append(name)
        else:
            print(f"  알림 실패: {name}")
    return sent


def main() -> None:
    have = channels()
    if not have:
        print("설정된 알림 채널이 없습니다.")
        print("~/.side/secrets.env 에 아래 중 하나를 채우세요:")
        print("  TELEGRAM_TOKEN / TELEGRAM_CHAT_ID   (권장)")
        print("  DISCORD_WEBHOOK")
        print("  SMTP_HOST / SMTP_USER / SMTP_PASS / MAIL_TO")
        return
    print(f"설정된 채널: {', '.join(have)}")
    title = sys.argv[1] if len(sys.argv) > 1 else "테스트"
    body = sys.argv[2] if len(sys.argv) > 2 else "주식 도구 알림 연결 확인"
    sent = send(title, body)
    print(f"전송 완료: {', '.join(sent) if sent else '없음'}")


if __name__ == "__main__":
    main()
