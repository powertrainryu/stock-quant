"""대시보드 서버 — 비밀번호로 잠그고, 원하면 공개 주소로도 연다.

두 가지 접근 경로
  Tailscale 안       http://100.x.x.x:8899        내 기기만
  공개 (Funnel)      https://imac.tailad60a5.ts.net  인터넷 전체 + 비밀번호

공개로 열면 봇이 하루에도 수없이 스캔한다. 비밀번호가 유일한 방어선이므로
아래를 갖춘다.
  · 비밀번호는 파일(~/.side/secrets.env)에만 두고 코드에 넣지 않는다
  · 로그인 상태는 서명된 쿠키로 유지 (30일). 매번 입력하지 않아도 된다
  · 같은 IP 에서 5회 틀리면 15분 잠금 — 무차별 대입 차단
  · 비교는 hmac.compare_digest 로 (타이밍 공격 방지)
  · HTTPS 는 Tailscale Funnel 이 처리한다. 평문 HTTP 로 공개하지 말 것

비밀번호가 설정돼 있지 않으면 Tailscale 주소에만 바인딩하고 인증을 건너뛴다.
공개 노출과 무인증이 동시에 일어나지 않게 하기 위해서다.

실행:  python serve.py [포트] [--public]
       --public 이면 127.0.0.1 에 바인딩한다 (Funnel 이 앞단에서 프록시)
"""

import hashlib
import hmac
import json
import re
import html
import http.server
import secrets
import socket
import sys
import time
import urllib.parse
from functools import partial
from http import cookies
from pathlib import Path

# 브랜드 자산(아이콘·manifest·글꼴)은 ~/.side/brand 한 군데서 가져다 쓴다.
# 없어도 서비스가 죽으면 안 되니, 못 읽으면 조용히 brand=None 로 둔다.
sys.path.append(str(Path.home() / ".side" / "brand"))
try:
    import brand_assets as brand
except Exception:
    brand = None

import config
import positions

WEB = config.DATA_DIR / "web"
PORT = 8899
COOKIE = "sid"
# 화면 테마는 기기마다 다르게 두고 싶다(폰은 다크, PC 는 라이트 같은 식).
# 그래서 서버 파일이 아니라 쿠키에 담는다.
THEME_COOKIE = "theme"
THEMES = ("auto", "light", "dark")
SESSION_DAYS = 30
MAX_TRIES = 5
LOCK_SECONDS = 900

TAILNET_PROBE = "100.100.100.100"       # Tailscale MagicDNS. 테일넷에 있으면 항상 존재
SECRET_FILE = config.SECRETS.parent / ".session_key"

_fails: dict[str, list] = {}            # ip -> [실패횟수, 잠금해제시각]


# ── 사용자 ──────────────────────────────────────────────
# 비밀번호마다 다른 사람이다. 같은 주소로 들어와도 비번에 따라 자기 종목만 본다.
#   ~/.side/users/<이름>/universe.txt   그 사람의 보유·관심
#   ~/.side/users/<이름>/pass           그 사람의 비밀번호
# 사용자 폴더가 없으면 예전처럼 단일 비밀번호(DASHBOARD_PASSWORD)로 동작한다.
USERS_DIR = config.SECRETS.parent / "users"


def user_list() -> list[str]:
    if not USERS_DIR.exists():
        return []
    return sorted(d.name for d in USERS_DIR.iterdir()
                  if d.is_dir() and (d / "pass").exists())


def user_password(user: str) -> str:
    """저장된 비밀번호 문자열. 지금은 해시지만 옛 계정은 평문일 수 있다.

    이 값 자체가 쿠키 서명 키의 재료다(session_key). 비밀번호를 바꾸면
    이 문자열이 바뀌므로 기존 로그인이 전부 끊긴다 — 의도한 동작이다.
    """
    try:
        return (USERS_DIR / user / "pass").read_text(encoding="utf-8").strip()
    except OSError:
        return ""


# 비밀번호는 알아볼 수 있는 형태로 두지 않는다.
#
# 이 파일은 내 맥 안에 있고 권한도 600 이지만, 쓰는 사람이 나 혼자가 아니다.
# 사람들은 비밀번호를 여기저기 돌려 쓰기 때문에, 이 파일이 한 번 새면
# 이 화면만 뚫리는 게 아니라 그 사람의 다른 계정까지 같이 샌다.
# 해시로 두면 파일을 통째로 가져가도 원래 글자를 되돌릴 수 없다.
#
# scrypt 는 일부러 느리고 메모리를 많이 쓴다(여기서 76ms · 16MB). 로그인
# 한 번에 76ms 는 안 느껴지지만, 사전 대입을 하려는 쪽에는 그 76ms 가
# 시도 한 번마다 붙는다.
SCRYPT = dict(n=2 ** 14, r=8, p=1, dklen=32)


def hash_pw(pw: str, salt: bytes | None = None) -> str:
    salt = salt or secrets.token_bytes(16)
    h = hashlib.scrypt(pw.encode("utf-8"), salt=salt, **SCRYPT)
    return f"scrypt${salt.hex()}${h.hex()}"


def verify_pw(stored: str, pw: str) -> bool:
    """저장된 값과 맞는가. 옛 평문 계정도 그대로 받아 준다."""
    if not stored:
        return False
    if not stored.startswith("scrypt$"):
        return same(pw, stored)          # 해시 도입 전에 만든 계정
    try:
        _, salt_hex, want = stored.split("$", 2)
        got = hashlib.scrypt(pw.encode("utf-8"), salt=bytes.fromhex(salt_hex),
                             **SCRYPT).hex()
    except (ValueError, TypeError):
        return False
    return hmac.compare_digest(got, want)


def write_user_password(user: str, pw: str) -> bool:
    try:
        f = USERS_DIR / user / "pass"
        f.write_text(hash_pw(pw) + "\n", encoding="utf-8")
        f.chmod(0o600)
        return True
    except OSError:
        return False


# 가입 코드 — 이 주소는 인터넷에 공개돼 있다. 아무나 계정을 만들 수 있게 두면
# 주소를 알아낸 사람이 그대로 들어온다. 코드 파일이 없으면 가입 자체를 막는다.
INVITE_FILE = USERS_DIR / ".invite"
ID_RE = re.compile(r"[A-Za-z0-9가-힣_-]{1,20}$")


def invite_code() -> str:
    try:
        return INVITE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def same(a: str, b: str) -> bool:
    """비밀번호·코드 비교. 길이를 흘리지 않게 상수 시간으로 본다.

    hmac.compare_digest 에 문자열을 그대로 넘기면 안 된다 — 비ASCII 가 하나라도
    섞이면 TypeError 가 나면서 요청 처리가 통째로 죽는다. 한국어 사이트라
    가입 코드나 비밀번호에 한글이 들어가는 일이 실제로 생기고, 그러면 실패
    안내 대신 연결이 끊긴다. 실패 횟수도 안 세어져 시도 제한까지 새어 나갔다.
    바이트로 바꿔서 비교하면 어떤 글자가 와도 같은 성질이 유지된다.
    """
    return hmac.compare_digest((a or "").encode("utf-8"), (b or "").encode("utf-8"))


def create_user(user_id: str, pw: str, code: str) -> str:
    """새 계정. 성공하면 'ok', 아니면 사유."""
    want = invite_code()
    if not want:
        return "closed"
    if not same(code.strip(), want):
        return "badcode"

    user_id = (user_id or "").strip()
    # 폴더 이름이 되므로 형식을 엄격히 본다. '../' 같은 것이 섞이면
    # 엉뚱한 경로에 파일을 만들게 된다.
    if not ID_RE.fullmatch(user_id):
        return "badid"
    if user_id in user_list() or user_id.startswith("."):
        return "dup"
    if len(pw) < 4:
        return "short"

    d = USERS_DIR / user_id
    try:
        d.mkdir(parents=True, exist_ok=False)
        (d / "pass").write_text(hash_pw(pw) + "\n", encoding="utf-8")
        (d / "pass").chmod(0o600)
        # 보유·관심은 비운 채로 시작한다. 나머지(시세·공시·발굴)는 모두 공용이다.
        (d / "universe.txt").write_text("## 보유\n\n## 관심\n", encoding="utf-8")
    except OSError:
        return "fail"
    return "ok"


def check_login(user_id: str, pw: str) -> str | None:
    """아이디+비밀번호를 확인해 사람 이름을 돌려준다. 틀리면 None.

    비밀번호만으로 사람을 가르지 않는다. 두 사람이 같은 비밀번호를 쓰면
    조용히 남의 계정으로 들어가게 되고, 그걸 알아챌 방법이 없다.

    사용자를 안 만들었으면 예전처럼 비밀번호 하나만 보고, 맞으면 빈 문자열('')을
    돌려준다 — '사용자 없음'과 '틀림'을 구분해야 해서 None 과 다르게 둔다.
    """
    names = user_list()
    if not names:
        return "" if (password() and same(pw, password())) else None

    user_id = (user_id or "").strip()
    if user_id not in names:
        # 없는 아이디여도 있는 아이디와 같은 시간이 걸리도록 한 번 비교한다
        same(pw, "x" * 16)
        return None
    up = user_password(user_id)
    if not verify_pw(up, pw):
        return None
    # 평문으로 남아 있던 계정은 맞게 들어온 이 순간에 해시로 바꿔 둔다.
    # (다른 기기에 남아 있던 로그인은 한 번 끊긴다 — 서명 키가 바뀌므로.)
    if not up.startswith("scrypt$"):
        write_user_password(user_id, pw)
    return user_id


def session_key(user: str = "") -> bytes:
    """쿠키 서명용 키 = HMAC(고정 salt, 현재 비밀번호).

    비밀번호에서 파생시키므로 비번을 바꾸면 기존 토큰이 전부 무효가 된다
    — 다른 기기에 남아 있던 로그인까지 한 번에 끊긴다.
    salt 는 파일에 보관해 서버를 재시작해도 로그인이 유지되게 한다.
    """
    if SECRET_FILE.exists():
        salt = SECRET_FILE.read_bytes()
    else:
        salt = secrets.token_bytes(32)
        SECRET_FILE.write_bytes(salt)
        SECRET_FILE.chmod(0o600)
    # 사람마다 다른 키. 한 사람이 비번을 바꿔도 다른 사람 로그인은 안 끊긴다.
    pw = user_password(user) if user else password()
    return hmac.new(salt, f"{user}\x00{pw}".encode("utf-8"), hashlib.sha256).digest()


def password() -> str:
    try:
        return config.get("DASHBOARD_PASSWORD")
    except (ValueError, FileNotFoundError):
        return ""


def set_password(new: str) -> bool:
    """secrets.env 의 DASHBOARD_PASSWORD 를 바꾼다. 다른 키는 건드리지 않는다."""
    import re
    try:
        raw = config.SECRETS.read_text(encoding="utf-8")
        if re.search(r'^DASHBOARD_PASSWORD=', raw, re.M):
            raw = re.sub(r'^DASHBOARD_PASSWORD=.*$',
                         f'DASHBOARD_PASSWORD={new}', raw, count=1, flags=re.M)
        else:
            raw += f'\nDASHBOARD_PASSWORD={new}\n'
        config.SECRETS.write_text(raw, encoding="utf-8")
        config.SECRETS.chmod(0o600)
        return True
    except Exception:
        return False


def make_token(key: bytes, user: str = "") -> str:
    """토큰에 사람 이름을 같이 담는다. 서명에도 포함돼 바꿔치기가 안 된다."""
    exp = int(time.time()) + SESSION_DAYS * 86400
    sig = hmac.new(key, f"{user}.{exp}".encode(), hashlib.sha256).hexdigest()[:32]
    return f"{user}.{exp}.{sig}"


def read_token(token: str) -> str | None:
    """토큰이 유효하면 사람 이름('' 이면 단일 사용자), 아니면 None.

    이름을 토큰에서 꺼내 그 사람의 키로 검증한다. 이름만 바꿔 넣으면 서명이
    안 맞아 통과하지 못한다 — 남의 화면을 보려면 그 사람 비밀번호가 필요하다.
    """
    try:
        user, exp_s, sig = token.rsplit(".", 2)
        exp = int(exp_s)
    except (ValueError, AttributeError):
        return None
    if exp < time.time():
        return None
    if user and user not in user_list():
        return None
    # 사용자를 만들기 전에 발급된 토큰은 이름이 비어 있다. 그대로 통과시키면
    # '로그인은 됐는데 누구인지 모르는' 상태가 되어 화면 경로를 못 찾는다.
    if not user and user_list():
        return None
    want = hmac.new(session_key(user), f"{user}.{exp}".encode(),
                    hashlib.sha256).hexdigest()[:32]
    return user if hmac.compare_digest(sig, want) else None


def locked(ip: str) -> int:
    """남은 잠금 초. 0이면 안 잠김."""
    rec = _fails.get(ip)
    if not rec or rec[0] < MAX_TRIES:
        return 0
    left = int(rec[1] - time.time())
    if left <= 0:
        _fails.pop(ip, None)      # 잠금 시간이 지나면 초기화
        return 0
    return left


def note_fail(ip: str) -> None:
    rec = _fails.setdefault(ip, [0, 0])
    rec[0] += 1
    if rec[0] >= MAX_TRIES:
        rec[1] = time.time() + LOCK_SECONDS



# ── 서비스 워커 ────────────────────────────────────────────
# 밖에서는 Funnel(테일스케일 릴레이)을 거치는데, 연결이 식어 있으면 TLS
# handshake 에만 1.7~2.6초가 걸린다. 서버 처리는 1ms 라 손댈 곳이 없고,
# 전송량을 줄여도 소용이 없다(측정해 보니 시간의 70%가 handshake 였다).
# 남은 방법은 왕복 자체를 안 하는 것 — 지난번에 받은 화면을 브라우저가
# 들고 있다가 바로 보여 주는 것이다.
#
# 다만 주식 화면이라 '즉시 뜨는데 어제 값' 이면 안 하느니만 못하다.
# 그래서 네트워크를 먼저 부르고, 정해진 시간 안에 안 오면 그때만 캐시를 쓴다.
#   · 빠른 연결      평소처럼 최신 화면 (캐시는 조용히 갱신)
#   · 느린 연결·끊김  1.5초 뒤 지난 화면이라도 즉시 (기준 시각은 화면에 적혀 있다)
def cache_ver() -> str:
    """화면 만드는 코드가 바뀌면 달라지는 판번호.

    서비스 워커는 캐시 이름이 바뀌면 옛 캐시를 통째로 버린다. 이름을 손으로
    적어 두면 배포할 때마다 올리는 걸 잊게 되고, 그러면 사용자는 페이지마다
    두 번씩 열어야 새 화면을 본다 — 실제로 차트를 넣은 날 알테오젠만 새 걸로
    보이고 나머지 11종목은 옛 화면이었다.

    화면을 만드는 파일들의 수정 시각을 합쳐 쓴다. 배포하면 저절로 바뀐다.

    파일을 몇 개만 골라 두면 안 된다 — 화면 내용은 공시 해설(explain)·본문
    분석(disclosure)·추세(trend) 등 여러 곳이 만들고, 고른 것 밖에서 바뀌면
    판번호가 그대로여서 옛 화면이 남는다. 앱 폴더의 .py 를 전부 본다.
    배포(rsync)는 실제로 바뀐 파일의 시각만 갱신하므로, 안 바뀌면 판번호도
    그대로다.
    """
    import hashlib
    here = Path(__file__).parent
    stamp = "".join(
        f"{f.name}{int(f.stat().st_mtime)}"
        for f in sorted(here.glob("*.py")))
    return hashlib.sha256(stamp.encode()).hexdigest()[:8]


SW_JS = """
const CACHE = 'stock-{CACHE_VER}';

self.addEventListener('install', e => self.skipWaiting());
self.addEventListener('activate', e => e.waitUntil(
  caches.keys().then(ks => Promise.all(
    ks.filter(k => k !== CACHE).map(k => caches.delete(k)))).then(
    () => self.clients.claim())));

// 서버가 보낸 알림을 폰 알림창에 띄운다. 아이폰은 '홈 화면에 추가' 한
// 상태에서만 여기까지 온다(iOS 16.4+).
self.addEventListener('push', e => {
  let d = {title: '주식 모니터', body: '', url: '/'};
  try { d = Object.assign(d, e.data ? e.data.json() : {}); } catch (_) {}
  e.waitUntil(self.registration.showNotification(d.title, {
    body: d.body,
    icon: '/icon.png',
    badge: '/icon.png',
    // 같은 종류의 알림이 여러 번 오면 쌓지 않고 마지막 것만 남긴다.
    tag: d.tag || 'stock',
    renotify: true,
    data: {url: d.url || '/'}
  }));
});

// 알림을 누르면 이미 열려 있는 창을 쓴다. 새 창을 매번 띄우면 창이 쌓인다.
self.addEventListener('notificationclick', e => {
  e.notification.close();
  const to = (e.notification.data && e.notification.data.url) || '/';
  e.waitUntil((async () => {
    for (const c of await self.clients.matchAll({type: 'window', includeUncontrolled: true})) {
      if ('focus' in c) { try { await c.navigate(to); } catch (_) {} return c.focus(); }
    }
    if (self.clients.openWindow) return self.clients.openWindow(to);
  })());
});

// 열려 있는 창을 지금 주소로 다시 보낸다(로그인 화면으로 갈아 끼울 때 쓴다).
async function reopen() {
  for (const c of await self.clients.matchAll({type: 'window'})) {
    try { await c.navigate(c.url); } catch (_) {}
  }
}

self.addEventListener('fetch', e => {
  const req = e.request;
  if (req.method !== 'GET') return;                 // 담기·저장은 건드리지 않는다
  const url = new URL(req.url);
  if (url.origin !== self.location.origin) return;
  if (url.pathname.startsWith('/api/')) return;     // 검색은 항상 최신으로

  e.respondWith((async () => {
    const cache = await caches.open(CACHE);
    const hit = await cache.match(req);

    const fresh = (async () => {
      const res = await fetch(req);
      // 로그인·가입 화면은 캐시하지 않는다. 세션이 끊겨 로그인 화면이 나온 뒤
      // 그게 저장되면, 다시 로그인해도 느린 순간에 로그인 화면이 튀어나온다.
      // 서버가 그런 응답에 X-No-Cache 를 붙여 준다.
      const out = res.headers.get('X-No-Cache') || res.redirected || res.status === 401;
      if (out) {
        // 로그인 화면이 왔다는 것은 '이 브라우저는 더 이상 로그인 상태가 아니다'.
        // 캐시를 그대로 두면 아래에서 지난 화면을 계속 보여준다 — 세션이
        // 끊겼는데도 옛 대시보드(보유·손익)가 화면에 남는다.
        await caches.delete(CACHE).catch(() => {});
        if (hit) await reopen();      // 이미 지난 화면을 보여 줬으면 갈아 끼운다
      } else if (res.ok && !res.redirected) {
        cache.put(req, res.clone()).catch(() => {});
      }
      return res;
    })();

    // 캐시가 없으면 네트워크뿐이다. 그런데 그 요청이 실패하면 respondWith 가
    // 통째로 깨져 흰 화면이 뜬다 — 새로고침 단추가 캐시를 지운 직후 폰이
    // 잠깐 끊기면 바로 이 상황이 됐다. 앱을 껐다 켜야 돌아왔다.
    // 실패하면 최소한 '연결 안 됨' 이라도 보여 준다.
    if (!hit) {
      try {
        return await fresh;
      } catch (_) {
        return new Response(
          '<!doctype html><meta charset="utf-8">' +
          '<meta name="viewport" content="width=device-width,initial-scale=1">' +
          '<body style="font-family:-apple-system,sans-serif;padding:40px;' +
          'text-align:center;color:#666"><p>연결이 안 됩니다.</p>' +
          '<p style="font-size:14px">맥이 꺼져 있거나 네트워크가 끊겼습니다.</p>' +
          '<p><a href="/" style="color:#06c">다시 시도</a></p>',
          {status: 503, headers: {'Content-Type': 'text/html; charset=utf-8'}});
      }
    }

    // 화면(HTML)은 새것을 먼저 기다린다.
    //
    // 예전에는 여기서도 캐시를 바로 주고 새 내용을 뒤에서 받아 다음 번에
    // 썼다. 그런데 아이폰은 응답을 돌려준 뒤 서비스워커를 곧바로 끊어 버리는
    // 일이 잦다. 그러면 뒤에서 받던 것이 캐시에 안 들어가고, 다음에도 같은
    // 옛 화면이 나온다 — 새로고침을 몇 번 해도 어젯밤 화면에 멈춰 있게 된다.
    // 실제로 그렇게 멈췄다.
    //
    // 그래서 화면만은 2초까지 새것을 기다리고, 늦으면 그때 캐시를 준다.
    // 그림·글꼴 같은 것은 바뀌지 않으므로 예전처럼 캐시를 바로 준다.
    const isPage = req.mode === 'navigate' || req.destination === 'document';
    if (isPage) {
      const timeout = new Promise(r => setTimeout(() => r(null), 2000));
      const won = await Promise.race([fresh.catch(() => null), timeout]);
      if (won) return won;
      e.waitUntil(fresh.catch(() => {}));
      return hit;
    }

    e.waitUntil(fresh.catch(() => {}));
    return hit;
  })());
});
"""

# 로그인 화면이 보인다는 것은 '지금 이 브라우저는 로그인 상태가 아니다' 는 뜻이다.
# 기기를 같이 쓰거나 계정을 바꾸면, 캐시에 남은 앞사람 화면이 느린 순간에
# 튀어나올 수 있다. 그 자리에서 지운다.
SW_WIPE = ("<script>if(window.caches)caches.keys()"
           ".then(function(k){k.forEach(function(n){caches.delete(n)})})"
           ".catch(function(){});</script>")

SW_REGISTER = (
    # 워커를 그냥 등록만 하면 브라우저가 sw.js 를 자기 HTTP 캐시에서 꺼내
    # 쓰는 일이 있다. 그러면 서버에서 고쳐도 폰은 옛 워커를 계속 쓴다 —
    # 실제로 화면이 어제 18:15 에 멈춘 채 새로고침도 안 먹었다.
    #   updateViaCache:'none'  sw.js 만은 늘 서버에서 받는다
    #   reg.update()           열 때마다 새 판이 있는지 확인한다
    "<script>if('serviceWorker' in navigator)"
    "navigator.serviceWorker.register('/sw.js',{updateViaCache:'none'})"
    ".then(function(r){try{r.update();}catch(e){}})"
    ".catch(function(){});</script>")

LOGIN_PAGE = """<!doctype html><html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><title>주식 모니터</title><style>
:root{{--bg:#F3F1F6;--panel:#fff;--ink:#1B1722;--faint:#9891A6;--rule:#E7E2EC;--accent:#6C5A8C;--err:#E04A3C;--r:14px}}
@media(prefers-color-scheme:dark){{:root{{--bg:#141119;--panel:#1E1926;--ink:#F0ECF5;--faint:#7E7590;--rule:#302939;--accent:#BDA9DE;--err:#FF8478}}}}
:root[data-theme="light"]{{--bg:#F3F1F6;--panel:#fff;--ink:#1B1722;--faint:#9891A6;--rule:#E7E2EC;--accent:#6C5A8C;--err:#E04A3C}}
:root[data-theme="dark"]{{--bg:#141119;--panel:#1E1926;--ink:#F0ECF5;--faint:#7E7590;--rule:#302939;--accent:#BDA9DE;--err:#FF8478}}
*{{box-sizing:border-box}}
body{{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--bg);color:var(--ink);
font-family:Pretendard,'Apple SD Gothic Neo',system-ui,sans-serif;padding:24px}}
form{{background:var(--panel);border:1px solid var(--rule);padding:26px 24px;width:100%;max-width:320px;
display:flex;flex-direction:column;gap:14px}}
h1{{margin:0;font-size:17px;letter-spacing:-.02em}}
p{{margin:0;font-size:12px;color:var(--faint);font-family:ui-monospace,Menlo,monospace}}
input{{font-size:16px;padding:11px 12px;border:1px solid var(--rule);background:var(--bg);
color:var(--ink);border-radius:2px;width:100%}}
input:focus{{outline:2px solid var(--accent);outline-offset:-1px}}
button{{font-size:15px;font-weight:600;padding:11px;border:0;background:var(--accent);color:#fff;
border-radius:2px;cursor:pointer;font-family:inherit}}
.err{{color:var(--err);font-size:12.5px;font-family:inherit}}
a.alt{{display:block;margin-top:12px;font-size:12.5px;color:var(--accent);text-decoration:none}}
a.alt:hover{{text-decoration:underline}}
</style></head><body>
<form method="post" action="/login">
<h1>주식 모니터</h1>
<p>{note}</p>
{error}
{idfield}
<input type="password" name="pw" placeholder="비밀번호" autocomplete="current-password" required>
<button type="submit">열기</button>
{signup}
</form></body></html>"""


# 입력하는 대로 후보를 보여 주는 자동완성.
# 서버에 물어보는 방식이다 — 상장사 4천 개를 페이지에 심으면 설정 화면이
# 140KB 쯤 무거워지는데, 폰에서 매번 그걸 받을 이유가 없다.
# 자바스크립트가 막혀 있어도 '찾기' 버튼은 그대로 동작한다.
SEARCH_JS = """<script>
(function () {
  var boxes = document.querySelectorAll('input[name="name"]');
  boxes.forEach(function (box) {
    if (box.type !== 'text') return;
    var form = box.closest('form');
    if (!form) return;

    var wrap = document.createElement('div');
    wrap.className = 'acwrap';
    box.parentNode.insertBefore(wrap, box);
    wrap.appendChild(box);
    var list = document.createElement('ul');
    list.className = 'ac';
    list.hidden = true;
    wrap.appendChild(list);

    box.setAttribute('autocomplete', 'off');
    var timer = null, items = [], cur = -1, seq = 0;

    function close() { list.hidden = true; cur = -1; }

    function pick(i) {
      if (i < 0 || i >= items.length) return;
      box.value = items[i].name;
      close();
      var hidden = document.createElement('input');
      hidden.type = 'hidden'; hidden.name = 'action'; hidden.value = 'add';
      form.appendChild(hidden);
      form.submit();
    }

    function draw() {
      list.innerHTML = '';
      items.forEach(function (it, i) {
        var li = document.createElement('li');
        li.className = (i === cur ? 'on' : '');
        li.innerHTML = '<b></b><span></span>';
        li.firstChild.textContent = it.name;
        li.lastChild.textContent = it.code;
        li.addEventListener('mousedown', function (e) { e.preventDefault(); pick(i); });
        list.appendChild(li);
      });
      list.hidden = items.length === 0;
    }

    function ask() {
      var q = box.value.trim();
      if (!q) { items = []; draw(); return; }
      var my = ++seq;
      fetch('/api/search?q=' + encodeURIComponent(q), {credentials: 'same-origin'})
        .then(function (r) { return r.ok ? r.json() : []; })
        .then(function (rows) {
          if (my !== seq) return;      // 늦게 도착한 옛 응답은 버린다
          items = rows; cur = -1; draw();
        })
        .catch(function () {});
    }

    box.addEventListener('input', function () {
      clearTimeout(timer);
      timer = setTimeout(ask, 120);
    });
    box.addEventListener('keydown', function (e) {
      if (list.hidden) return;
      if (e.key === 'ArrowDown') { e.preventDefault(); cur = Math.min(cur + 1, items.length - 1); draw(); }
      else if (e.key === 'ArrowUp') { e.preventDefault(); cur = Math.max(cur - 1, 0); draw(); }
      else if (e.key === 'Enter' && cur >= 0) { e.preventDefault(); pick(cur); }
      else if (e.key === 'Escape') { close(); }
    });
    box.addEventListener('blur', function () { setTimeout(close, 120); });
  });
})();
</script>"""


def start_backfill() -> None:
    """새로 담은 종목을 지금 채워 달라고 표시만 남긴다.

    상주 프로세스(cycle.py --loop)가 5초마다 이 표시를 본다. 파일 하나를 쓰는
    일이라 웹 응답이 전혀 안 막힌다.

    예전에는 여기서 파이썬을 새로 띄웠는데, 그 프로세스가 pandas·pykrx 를
    다시 읽느라 일도 시작하기 전에 24초를 썼다. 이미 다 올려 둔 쪽에 맡긴다.
    """
    try:
        import cycle
        cycle.request_fill()
    except Exception as ex:
        print(f"  채우기 요청 실패: {type(ex).__name__}: {ex}", flush=True)


def rebuild_dashboard(user: str = "") -> None:
    """목록이 바뀌었으니 화면을 바로 다시 만든다.

    안 하면 설정에는 있는데 대시보드에는 없어 "추가가 안 됐다"고 보인다.

    누구 화면을 다시 만드나
      종목을 담는 것은 '그 사람 목록' 이 바뀌는 일이라 그 사람 화면 한 장이면
      된다. 예전에는 여기서 전원 화면 + 종목 상세 전부를 다시 만들었는데,
      종목이 16개로 늘자 한 번에 몇 초씩 걸렸다. 동료 둘이 동시에 담으면
      순서를 기다리다 요청이 끊겼다(3명이 12번 담고 빼는 데 38초, 타임아웃 2건).
      새 종목의 상세 화면은 5분 사이클이 곧 만든다.
    """
    # 모듈을 다시 읽지 않는다. universe 도 dashboard 도 실행할 때마다 파일을
    # 새로 읽으므로 reload 는 얻는 것 없이 1초 넘게 잡아먹는다.
    try:
        import dashboard
        if user:
            dashboard.build_user(user)
        else:
            dashboard.main()
    except Exception as ex:
        print(f"  대시보드 재생성 실패: {type(ex).__name__}: {ex}", flush=True)


SIGNUP_PAGE = LOGIN_PAGE.replace(
    '<form method="post" action="/login">',
    '<form method="post" action="/signup">').replace(
    '<button type="submit">열기</button>',
    '<input type="password" name="pw2" placeholder="비밀번호 확인" '
    'autocomplete="new-password" minlength="4" required>\n'
    '<input type="text" name="code" placeholder="가입 코드" '
    'autocapitalize="off" spellcheck="false" required>\n'
    '<button type="submit">계정 만들기</button>\n'
    '<a class="alt" href="/">로그인으로</a>')


def universe_path(user: str = ""):
    """그 사람의 종목 목록 파일. 사용자를 안 쓰면 공용 목록."""
    import universe
    return universe.user_file(user) if user else universe.UNIVERSE


GROUPS = ("보유", "관심")


def universe_group(group: str = "관심", user: str = "") -> list[str]:
    """해당 그룹의 종목 이름들."""
    try:
        lines = universe_path(user).read_text(encoding="utf-8").splitlines()
    except Exception:
        return []
    out, inside = [], False
    for l in lines:
        s = l.strip()
        if s.startswith("##"):
            inside = s.lstrip("#").strip() == group
        elif inside and s and not s.startswith("#"):
            out.append(s)
    return out


def resolve_name(query: str) -> tuple[str, str] | None:
    """입력한 이름을 DART 등록 정식명으로 확정한다.
    정확히 일치할 때만 받는다 — '현대차'가 '현대차증권'에 붙는 오매칭을 겪었다."""
    import csv
    import config as C
    path = C.DATA_DIR / "corp_codes.csv"
    if not path.exists():
        return None
    with path.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    exact = [r for r in rows if r["corp_name"] == query.strip()]
    if exact:
        return exact[0]["corp_name"], exact[0]["stock_code"]
    return None


_CORPS: tuple[float, list[dict]] = (0.0, [])
_CAPS: tuple[str, dict] = ("", {})


def market_caps() -> dict[str, float]:
    """{종목코드: 시가총액}. 검색 결과를 규모 순으로 세우는 데 쓴다.

    edge.py 가 매일 채우는 전 종목 시세(panel)를 그대로 읽는다.
    없으면 빈 표를 주고, 그때는 이름 길이 순으로 물러선다.
    """
    global _CAPS
    import csv
    import config as C
    d = C.DATA_DIR / "panel"
    if not d.exists():
        return {}
    files = sorted(f.stem for f in d.glob("*.csv"))
    if not files:
        return {}
    last = files[-1]
    if _CAPS[0] == last and _CAPS[1]:
        return _CAPS[1]
    caps = {}
    try:
        with (d / f"{last}.csv").open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                try:
                    caps[r["종목코드"]] = float(r["시총"])
                except (KeyError, TypeError, ValueError):
                    continue
    except OSError:
        return {}
    _CAPS = (last, caps)
    return caps


def listed_corps() -> list[dict]:
    """상장사 목록. 파일이 바뀔 때만 다시 읽는다.

    자동완성은 글자를 칠 때마다 부르므로 매번 4천 줄을 파싱하면 안 된다.
    """
    global _CORPS
    import csv
    import config as C
    path = C.DATA_DIR / "corp_codes.csv"
    try:
        stamp = path.stat().st_mtime
    except OSError:
        return []
    if _CORPS[0] == stamp and _CORPS[1]:
        return _CORPS[1]
    with path.open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if (r.get("stock_code") or "").strip()]
    _CORPS = (stamp, rows)
    return rows


def search_corps(query: str, limit: int = 25) -> list[tuple[str, str]]:
    """이름 일부나 종목코드로 상장사를 찾는다.

    정식명을 정확히 외우고 있어야 추가되던 것이 불편했다. 'SK하이닉스'를
    '하이닉스'로도, 종목코드 '000660'으로도 찾을 수 있어야 한다.

    순서 — 정확히 일치 > 이름이 그걸로 시작 > 종목코드 > 이름에 포함.
    찾는 사람이 기대하는 순서가 대체로 이렇다.
    """
    q = (query or "").strip()
    if not q:
        return []
    rows = listed_corps()
    if not rows:
        return []
    ql = q.lower().replace(" ", "")

    def rank(r) -> int | None:
        name = r["corp_name"]
        nl = name.lower().replace(" ", "")
        code = r["stock_code"].strip()
        if nl == ql:
            return 0
        if code == q:
            return 1
        if nl.startswith(ql):
            return 2
        if q.isdigit() and code.startswith(q):
            return 3
        if ql in nl:
            return 4
        return None

    # 같은 등급 안에서는 큰 회사부터. 이름 길이로 세우면 '현대' 를 쳤을 때
    # 현대자동차가 스무 번째로 밀려 화면에서 잘려 나간다.
    caps = market_caps()
    scored = []
    for r in rows:
        s = rank(r)
        if s is not None:
            cap = caps.get(r["stock_code"], 0.0)
            # 시세가 없는 종목은 대개 상장폐지·합병으로 사라진 옛 법인이다.
            # corp_codes 에는 남아 있으므로 뒤로 민다(지우지는 않는다 —
            # 옛 이름으로 찾는 경우가 있다).
            live = 0 if cap > 0 else 1
            scored.append((s, live, -cap, len(r["corp_name"]),
                           r["corp_name"], r["stock_code"]))
    scored.sort()
    return [(n, c) for _, _, _, _, n, c in scored[:limit]]


def suggest(query: str, limit: int = 6) -> list[tuple[str, str]]:
    import csv
    import config as C
    path = C.DATA_DIR / "corp_codes.csv"
    if not path.exists() or len(query.strip()) < 2:
        return []
    q = query.strip()
    with path.open(encoding="utf-8-sig") as f:
        hits = [(r["corp_name"], r["stock_code"]) for r in csv.DictReader(f)
                if q in r["corp_name"]]
    return hits[:limit]


def watchlist_reorder(name: str, group: str, delta: int, user: str = "") -> str:
    """그룹 안에서 종목의 자리를 한 칸 옮긴다. delta 는 -1(위) 또는 +1(아래).

    universe.txt 의 줄 순서가 곧 화면의 카드 순서다(수집도 화면도 이 파일을
    그대로 읽는다). 그래서 줄 하나를 옮기는 것으로 끝난다 — 순서를 담을
    별도 파일을 두면 목록과 어긋날 자리가 하나 더 생긴다.

    그룹 헤더('## 보유')와 주석은 건드리지 않고 종목 줄끼리만 자리를 바꾼다.
    """
    if group not in GROUPS:
        return "fail"
    path = universe_path(user)
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except OSError:
        return "fail"

    # 그 그룹에 속한 '종목 줄'의 위치만 모은다
    idx, inside = [], False
    for i, l in enumerate(lines):
        t = l.strip()
        if t.startswith("##"):
            inside = t.lstrip("#").strip() == group
        elif inside and t and not t.startswith("#"):
            idx.append(i)

    here = next((k for k, i in enumerate(idx) if lines[i].strip() == name), None)
    if here is None:
        return "fail"
    there = here + delta
    if not (0 <= there < len(idx)):
        return "edge"          # 이미 맨 위/맨 아래

    a, b = idx[here], idx[there]
    lines[a], lines[b] = lines[b], lines[a]
    try:
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    except OSError:
        return "fail"
    return "sorted"


def watchlist_edit(action: str, name: str, group: str = "관심",
                   user: str = "") -> str:
    """'## 보유' 또는 '## 관심' 그룹에 종목을 넣거나 뺀다.
    한 종목이 두 그룹에 동시에 있으면 안 되므로, 넣을 때 다른 그룹에서는 뺀다."""
    if group not in GROUPS:
        group = "관심"
    path = universe_path(user)
    if not path.exists():          # 새 사용자는 빈 목록부터 만든다
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("## 보유\n\n## 관심\n", encoding="utf-8")
    try:
        lines = path.read_text(encoding="utf-8").splitlines()
    except Exception:
        return "fail"

    def strip_from(src: list[str], name_: str, grp: str) -> list[str]:
        out, inside = [], False
        for l in src:
            s = l.strip()
            if s.startswith("##"):
                inside = s.lstrip("#").strip() == grp
            elif inside and s == name_:
                continue
            out.append(l)
        return out

    if action == "remove":
        lines = strip_from(lines, name, group)
        path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return "removed"

    if name in universe_group(group, user):
        return "dup"
    hit = resolve_name(name)
    if not hit:
        return "notfound"

    # 다른 그룹에 있으면 옮기는 것으로 본다 (관심 → 보유 등)
    moved = False
    for g in GROUPS:
        if g != group and name in universe_group(g, user):
            lines = strip_from(lines, name, g)
            moved = True

    # 그룹의 '끝'에 붙인다. 헤더 바로 밑에 끼우면 담는 족족 맨 위로 올라가서,
    # 셋을 차례로 담으면 화면에는 거꾸로 쌓인다. 순서는 아래 ▲▼ 로 바꾼다.
    out, done, inside = [], False, False
    for l in lines:
        t = l.strip()
        if t.startswith("##"):
            if inside and not done:      # 이 그룹이 끝나는 지점
                out.append(hit[0])
                done = True
            inside = t.lstrip("#").strip() == group
        out.append(l)
    if inside and not done:              # 파일 끝이 이 그룹이었다
        out.append(hit[0])
        done = True
    if not done:
        out += ["", f"## {group}", hit[0]]
    path.write_text("\n".join(out) + "\n", encoding="utf-8")
    return "moved" if moved else "added"


SETTINGS_PAGE = """<!doctype html><html lang="ko"><head>
<meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<meta name="color-scheme" content="light dark"><title>설정</title><style>
:root{{--bg:#F3F1F6;--panel:#fff;--ink:#1B1722;--body:#585167;--faint:#9891A6;--rule:#E7E2EC;
--accent:#6C5A8C;--err:#E04A3C;--ok:#2F6BD8;--r:14px;
--lift:0 1px 2px rgba(27,23,34,.05), 0 10px 24px -16px rgba(27,23,34,.28)}}
@media(prefers-color-scheme:dark){{:root{{--bg:#141119;--panel:#1E1926;--ink:#F0ECF5;--body:#B2AABF;
--faint:#7E7590;--rule:#302939;--accent:#BDA9DE;--err:#FF8478;--ok:#7FB0FF;
--lift:0 1px 2px rgba(0,0,0,.4), 0 10px 26px -16px rgba(0,0,0,.7)}}}}
:root[data-theme="light"]{{--bg:#F3F1F6;--panel:#fff;--ink:#1B1722;--body:#585167;--faint:#9891A6;
--rule:#E7E2EC;--accent:#6C5A8C;--err:#E04A3C;--ok:#2F6BD8}}
:root[data-theme="dark"]{{--bg:#141119;--panel:#1E1926;--ink:#F0ECF5;--body:#B2AABF;--faint:#7E7590;
--rule:#302939;--accent:#BDA9DE;--err:#FF8478;--ok:#7FB0FF}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--ink);
font-family:Pretendard,'Apple SD Gothic Neo',system-ui,sans-serif;padding:20px 14px 50px;
font-size:14px;line-height:1.6;-webkit-font-smoothing:antialiased}}
.w{{max-width:420px;margin:0 auto;display:flex;flex-direction:column;gap:14px}}
.bar{{display:flex;justify-content:space-between;align-items:baseline}}
h1{{margin:0;font-size:15.5px;font-weight:700;letter-spacing:-.02em}}
a.back{{color:var(--accent);text-decoration:none;font-size:13px}}
form{{background:var(--panel);border:1px solid var(--rule);padding:16px;
display:flex;flex-direction:column;gap:10px}}
h2{{margin:0;font-size:11px;font-weight:700;letter-spacing:.06em;color:var(--faint)}}
label{{font-size:12px;color:var(--faint);font-family:ui-monospace,Menlo,monospace}}
input{{font-size:16px;padding:9px 10px;border:1px solid var(--rule);background:var(--bg);
color:var(--ink);border-radius:2px;width:100%}}
input:focus{{outline:2px solid var(--accent);outline-offset:-1px}}
button{{font-size:13.5px;font-weight:600;padding:9px;border:0;background:var(--accent);
color:#fff;border-radius:2px;cursor:pointer;font-family:inherit}}
.msg{{font-size:12.5px;padding:9px 11px;border-left:3px solid var(--rule);background:var(--bg)}}
.msg.err{{color:var(--err);border-left-color:var(--err)}}
.msg.ok{{color:var(--ok);border-left-color:var(--ok)}}
.note{{font-size:11.5px;color:var(--faint);line-height:1.7}}
ul.wl{{list-style:none;margin:0;padding:0;display:flex;flex-direction:column;gap:1px;
background:var(--rule);border:1px solid var(--rule)}}
ul.wl li{{background:var(--panel);padding:8px 11px;display:flex;justify-content:space-between;
align-items:center;font-size:13px}}
form.rm{{display:inline;background:none;border:0;padding:0}}
.nmrow{{display:flex;justify-content:space-between;align-items:center;gap:2px}}
.nmrow>span{{margin-right:auto}}
/* 순서 바꾸기 ─ 손가락으로 누를 만한 크기를 확보한다 */
form.mv{{display:inline;background:none;border:0;padding:0}}
.mv button{{background:none;border:0;color:var(--faint);font-size:13px;
padding:6px 7px;cursor:pointer;line-height:1}}
.mv button:hover{{color:var(--accent)}}
button.mv.off{{background:none;border:0;color:var(--rule);font-size:13px;
padding:6px 7px;cursor:default}}
/* 매수 단가·수량 ─ 선택 입력이라 눈에 덜 띄게, 대신 누르기는 쉽게 */
form.buy{{display:flex;gap:6px;margin:6px 0 0;padding:0;background:none;border:0;
flex-wrap:wrap}}
form.buy input{{flex:1;min-width:96px;font-size:16px;padding:6px 9px}}
form.buy button{{flex:none;font-size:12.5px;padding:7px 13px;background:var(--bg);
color:var(--accent);border:1px solid var(--rule)}}
form.buy button:hover{{background:var(--accent);color:#fff;border-color:var(--accent)}}
form.rm button{{background:none;color:var(--faint);border:0;font-size:15px;padding:0 4px;
cursor:pointer;line-height:1}}
form.rm button:hover{{color:var(--err)}}
.whoami{{font-size:12px;font-weight:500;color:var(--faint);margin-left:6px}}
.acwrap{{position:relative}}
ul.ac{{list-style:none;margin:2px 0 0;padding:4px;position:absolute;left:0;right:0;
  z-index:20;background:var(--panel);border:1px solid var(--rule);border-radius:10px;
  box-shadow:var(--lift);max-height:260px;overflow-y:auto}}
ul.ac li{{padding:8px 10px;border-radius:7px;cursor:pointer;display:flex;
  align-items:baseline;gap:8px;font-size:14px}}
ul.ac li b{{font-weight:600}}
ul.ac li span{{font-size:11px;color:var(--faint);margin-left:auto;font-variant-numeric:tabular-nums}}
ul.ac li:hover,ul.ac li.on{{background:var(--accent);color:#fff}}
ul.ac li:hover span,ul.ac li.on span{{color:#fff;opacity:.75}}
.picks{{display:flex;flex-wrap:wrap;gap:6px;margin-top:10px}}
form.pick{{margin:0}}
form.pick button{{margin:0;background:var(--panel);color:var(--ink);
  border:1px solid var(--rule);border-radius:999px;padding:7px 13px;font-size:13px;
  font-weight:600;display:flex;align-items:baseline;gap:7px;cursor:pointer}}
form.pick button span{{font-size:11px;color:var(--faint);font-weight:400}}
form.pick button:hover{{background:var(--accent);color:#fff;border-color:var(--accent)}}
form.pick button:hover span{{color:#fff;opacity:.8}}
.themes{{display:flex;gap:8px;flex-wrap:wrap;margin-bottom:4px}}
.themes button{{flex:1;min-width:88px;margin:0;background:none;color:var(--ink);
  border:1px solid var(--rule);font-weight:600}}
.themes button.on{{background:var(--accent);border-color:var(--accent);color:#fff}}
</style></head><body><div class="w">
<div class="bar"><h1>설정{who}</h1><a class="back" href="/">← 대시보드</a></div>
{msg}
<!-- 목록(삭제 버튼)은 추가 폼 밖에 둔다. HTML 은 폼 안에 폼을 못 넣는다 —
     넣으면 브라우저가 바깥 폼을 그 자리에서 끊어버려서, 아래에 있는 입력칸과
     버튼이 폼 밖으로 밀려나 눌러도 아무 일이 일어나지 않는다. -->
<h2>보유 종목</h2>
{holdings}
<form method="post" action="/watchlist">
  <input type="hidden" name="group" value="보유">
  <label>종목명 일부 또는 종목코드</label>
  <input type="text" name="name" placeholder="예: 하이닉스 · 000660 · 알테오젠" required>
  <button type="submit" name="action" value="search">찾아서 보유에 담기</button>
</form>

<h2>관심 종목</h2>
{watchlist}
<form method="post" action="/watchlist">
  <input type="hidden" name="group" value="관심">
  <label>종목명 일부 또는 종목코드</label>
  <input type="text" name="name" placeholder="예: 하이닉스 · 000660 · 로보틱스" required>
  <button type="submit" name="action" value="search">찾아서 관심에 담기</button>
  <p class="note">일부만 쳐도 됩니다 — '하이닉스' 로 SK하이닉스가, 'SK' 로 SK 들어간
  종목들이 나옵니다. 종목코드도 됩니다.<br>
  후보 중에서 고르는 방식이라 비슷한 이름에 잘못 붙지 않습니다.
  이미 다른 그룹에 있으면 옮겨집니다. 재무·공시는 다음 갱신(매일 20:10) 때 채워집니다.</p>
</form>

<form method="post" action="/theme">
  <h2>화면 테마</h2>
  <div class="themes">{theme_opts}</div>
  <p class="note">'자동'은 기기 설정을 따라갑니다 — 폰이 다크 모드면 어둡게 보입니다.
  이 설정은 기기마다 따로 기억되므로 폰은 어둡게, PC는 밝게 둘 수 있습니다.</p>
</form>

<form method="post" action="/password">
  <h2>비밀번호 변경</h2>
  <label>현재 비밀번호</label>
  <input type="password" name="old" autocomplete="current-password" required>
  <label>새 비밀번호 (4자 이상)</label>
  <input type="password" name="new1" autocomplete="new-password" minlength="4" required>
  <label>새 비밀번호 확인</label>
  <input type="password" name="new2" autocomplete="new-password" minlength="4" required>
  <button type="submit">변경</button>
  <p class="note">이 주소는 인터넷에 공개돼 있습니다. 짧은 비밀번호는
  자동 스캔에 뚫릴 수 있으니 길고 고유한 값을 쓰세요.<br>
  변경하면 다른 기기의 로그인도 모두 풀립니다.</p>
</form>
{script}
</div></body></html>"""


class QuietServer(http.server.ThreadingHTTPServer):
    """끊긴 연결로 오류 기록을 채우지 않는다.

    브라우저가 페이지를 떠나거나 Funnel 이 연결을 접으면 소켓이 그냥 닫히는데,
    기본 구현은 그때마다 열 줄짜리 traceback 을 stderr 에 쏟는다. ~/.side/web.err
    가 그렇게 910KB (최근 2,000줄 중 77건이 전부 이것)까지 찼다. 서비스는
    멀쩡한데 기록만 쌓이고, 그 사이 진짜 오류가 묻힌다. 흔한 끊김은 한 줄도
    남기지 않고, 그 밖의 오류는 평소대로 남긴다.
    """

    QUIET = (ConnectionResetError, ConnectionAbortedError,
             BrokenPipeError, TimeoutError)

    def handle_error(self, request, client_address):
        if isinstance(sys.exc_info()[1], self.QUIET):
            return
        super().handle_error(request, client_address)


class Handler(http.server.SimpleHTTPRequestHandler):
    # 파이썬 기본값은 HTTP/1.0 이고, 그러면 응답을 보낸 뒤 연결을 끊는다.
    # 밖에서는 Funnel(테일스케일 릴레이)을 거치는데 TLS handshake 에만 몇 초가
    # 걸린다. 연결을 끊으면 그 몇 초를 페이지를 열 때마다 새로 낸다 — 폰에서
    # 유독 느렸던 진짜 이유가 이것이었다. 1.1 로 올려 연결을 재사용한다.
    #
    # 1.1 은 Content-Length 를 정확히 보내야 한다. send_body 가 항상 붙이고,
    # 오류 응답은 부모 구현이 붙여 준다.
    protocol_version = "HTTP/1.1"
    need_auth = True

    @property
    def key(self) -> bytes:
        # 캐시하지 않는다. 비밀번호가 바뀌면 다음 요청부터 바로 무효가 되어야 한다.
        return session_key()

    def log_message(self, fmt, *args):
        pass

    # ── 도구 ──────────────────────────────────────────
    # 시도 제한이 기대는 값이라, 요청자가 마음대로 정할 수 있으면 안 된다.
    TRUSTED = ("127.0.0.1", "::1", "::ffff:127.0.0.1")

    # 본문을 잘라 읽으면 남은 바이트가 소켓에 그대로 남는다. 연결을 이어 쓰는
    # HTTP/1.1 에서는 그 찌꺼기가 '다음 요청' 으로 해석돼 엉뚱한 응답이 나간다
    # (4,000바이트를 보내니 다음 요청이 501 로 떨어졌다). 잘랐으면 나머지는
    # 읽어서 버리고, 애초에 너무 크면 413 으로 끊는다.
    BODY_HARD_MAX = 1 << 20        # 1MB. 이 화면의 어떤 요청도 이보다 크지 않다

    def read_body(self, cap: int) -> dict:
        """폼 본문을 {이름: [값]} 으로. 이상한 Content-Length 에도 안 죽는다."""
        self._body_done = True
        raw = self.headers.get("Content-Length") or "0"
        try:
            total = int(raw)
        except ValueError:
            total = 0                      # 숫자가 아니면 본문이 없다고 본다
        if total < 0:
            total = 0
        if total > self.BODY_HARD_MAX:
            self.send_response(413)
            self.send_header("Content-Length", "0")
            self.send_header("Connection", "close")
            self.end_headers()
            self.close_connection = True
            return {}
        want = min(total, cap)
        body = self.rfile.read(want) if want else b""
        left = total - want
        while left > 0:                    # 남은 것은 읽어서 버린다
            chunk = self.rfile.read(min(left, 65536))
            if not chunk:
                break
            left -= len(chunk)
        return urllib.parse.parse_qs(body.decode("utf-8", "replace"))

    def client_ip(self) -> str:
        """요청을 보낸 사람의 IP. 시도 제한(5회 15분)을 세는 단위다.

        X-Forwarded-For 를 그대로 믿으면 안 된다. 이 값은 요청자가 직접 넣어
        보낼 수 있고, 앞단 프록시는 거기에 실제 IP 를 '덧붙인다'. 그래서
        맨 앞 값은 요청자가 쓴 글씨다 — 매번 다르게 적어 보내면 언제나 새
        IP 로 세어져 5회 제한이 아무 의미가 없어진다.

        · 헤더는 앞단(127.0.0.1 의 Funnel)에서 온 연결일 때만 본다
        · 그중에서도 맨 뒤 값을 쓴다. 그게 앞단이 직접 적은, 믿을 수 있는 한 칸이다
        """
        peer = self.client_address[0]
        if peer not in self.TRUSTED:
            return peer
        fwd = self.headers.get("X-Forwarded-For", "")
        parts = [x.strip() for x in fwd.split(",") if x.strip()]
        return parts[-1] if parts else peer

    def mine_only(self, target) -> bool:
        """web/u/<이름> 아래 파일은 그 사람만 볼 수 있다.

        예전에는 주소 문자열이 'u/' 로 시작하는지만 봤다. 그런데 브라우저가
        보내는 주소는 인코딩된 상태고, 파일을 찾을 때 비로소 풀린다. 그래서
        아래가 전부 검사를 통과한 뒤 남의 화면을 그대로 내려 줬다 —
        직접 넣어 확인했다.

            /%75/철수/index.html     u 를 %75 로
            /u%2F철수/index.html     / 를 %2F 로
            /./u/철수/index.html     앞에 ./ 하나
            /x/../u/철수/index.html  올라갔다 내려오기

        보이는 것이 남의 보유 종목과 매수단가·평가손익이라 그냥 둘 수 없다.
        주소를 뜯어보는 대신, 실제로 열릴 파일 경로를 끝까지 풀어서
        내 폴더 안인지만 본다. 어떻게 적어 보내든 도착지는 하나뿐이다.
        """
        try:
            rp = Path(target).resolve()
        except (OSError, ValueError):
            return False
        if not _under(rp, WEB / "u"):
            return True                      # 사람별 폴더 바깥 — 공용 파일이다
        me = self.who() or ""
        return bool(me) and _under(rp, WEB / "u" / me)

    def translate_path(self, path):
        """기본 핸들러가 파일을 찾을 때 거치는 유일한 길목.

        여기서 한 번 막으면 어떤 표기로 들어와도 같은 판정을 받는다.
        """
        real = super().translate_path(path)
        if not self.mine_only(real):
            # 없는 파일을 가리키게 해서 기본 핸들러가 404 로 끝내게 한다.
            # 이름에 못 쓰는 글자(널 문자)를 넣으면 안 된다 — 파일을 찾는
            # 쪽에서 ValueError 가 나면서 요청 처리가 통째로 죽는다.
            return str(WEB / "__차단됨__")
        return real

    def list_directory(self, path):
        """디렉터리 목록을 만들지 않는다.

        찾는 파일이 없을 때 기본 핸들러가 폴더 내용을 그대로 보여 준다.
        인터넷에 열려 있는 주소라 그것만으로도 구조가 다 드러난다.
        """
        self.send_error(404)
        return None

    def who(self) -> str | None:
        """로그인한 사람 이름. 인증이 꺼져 있으면 '', 아니면 None(미로그인)."""
        if not self.need_auth:
            return ""
        raw = self.headers.get("Cookie", "")
        if not raw:
            return None
        try:
            jar = cookies.SimpleCookie(raw)
        except cookies.CookieError:
            return None
        c = jar.get(COOKIE)
        return read_token(c.value) if c else None

    def authed(self) -> bool:
        return self.who() is not None

    def theme(self) -> str:
        raw = self.headers.get("Cookie", "")
        if raw:
            try:
                c = cookies.SimpleCookie(raw).get(THEME_COOKIE)
            except cookies.CookieError:
                c = None
            if c and c.value in THEMES:
                return c.value
        return "auto"

    def send_static_html(self, path) -> bool:
        """정적 HTML 에 테마를 심어 보낸다.

        페이지는 미리 만들어 둔 파일이라 기기별 설정을 담을 수 없다. 보낼 때
        <html> 에 data-theme 을 붙여 주면 CSS 가 기기 설정 대신 그 값을 쓴다.
        'auto' 면 아무것도 안 붙이고 기기 설정을 그대로 따른다.
        """
        try:
            body = path.read_text(encoding="utf-8")
        except OSError:
            return False
        except UnicodeDecodeError:
            # 반쯤 쓰인 파일을 읽으면 여기서 터진다. 예외를 그대로 두면 요청
            # 처리 자체가 죽어 브라우저에는 '연결이 끊겼다'로 보인다.
            print(f"  깨진 화면 파일 — 다시 만들 때까지 건너뜁니다: {path.name}",
                  flush=True)
            return False
        th = self.theme()
        if th in ("light", "dark"):
            body = body.replace("<html lang=\"ko\">",
                                f'<html lang="ko" data-theme="{th}">', 1)
        self.send_html(body)
        return True

    def _noop(self):
        pass

    # 아이콘을 선언 안 하면 브라우저가 /favicon.ico 를 따로 요청한다. 밖에서는
    # 그 왕복 하나가 0.8초였다 — 페이지 본문보다 오래 걸린다. 데이터 URI 로
    # 박아 두면 요청이 아예 안 나간다. (그래프 모양 · 색은 상승 빨강)
    ICON = ('<link rel="icon" href="data:image/svg+xml,'
            "%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 32 32'%3E"
            "%3Crect width='32' height='32' rx='7' fill='%23141119'/%3E"
            "%3Cpath d='M5 22 L12 14 L18 19 L27 8' stroke='%23E04A3C' "
            "stroke-width='3.2' fill='none' stroke-linecap='round' "
            "stroke-linejoin='round'/%3E%3C/svg%3E" + '">')

    def with_icon(self, body: bytes) -> bytes:
        if b"rel=\"icon\"" in body or b"</head>" not in body:
            return body
        head = brand.head_tags("stock") if brand else self.ICON
        return body.replace(b"</head>",
                            (head + SW_REGISTER).encode("utf-8") + b"</head>", 1)

    # ── 압축 ──────────────────────────────────────────
    # 대시보드 한 장이 120KB 다. 밖에서는 Funnel(테일스케일 릴레이)을 거쳐
    # 들어오는데, 연결이 식어 있으면 handshake 에만 몇 초가 걸린다. 그 위에
    # 120KB 를 그대로 얹으면 폰에서 체감이 확 나빠진다. HTML 은 잘 줄어서
    # gzip 한 번이면 5~7배가 빠진다 — 서버가 쓰는 시간은 몇 ms 뿐이다.
    MIN_GZIP = 1024

    def wants_gzip(self) -> bool:
        return "gzip" in (self.headers.get("Accept-Encoding") or "").lower()

    def send_body(self, raw: bytes, ctype: str, code: int = 200,
                  extra: tuple | None = None) -> None:
        """본문을 보낸다. 클라이언트가 받겠다고 하면 압축해서."""
        import gzip as _gzip
        if ctype.startswith("text/html"):
            raw = self.with_icon(raw)
        enc = None
        if len(raw) >= self.MIN_GZIP and self.wants_gzip():
            packed = _gzip.compress(raw, 6)
            if len(packed) < len(raw):
                raw, enc = packed, "gzip"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(raw)))
        if enc:
            self.send_header("Content-Encoding", enc)
            self.send_header("Vary", "Accept-Encoding")
        if extra:
            self.send_header(*extra)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(raw)

    def send_signup(self, error: str = "") -> None:
        body = SIGNUP_PAGE.format(
            note="새 계정을 만듭니다",
            error=f'<div class="err">{error}</div>' if error else "",
            idfield=('<input type="text" name="id" placeholder="아이디" '
                     'autocapitalize="off" spellcheck="false" autofocus required>'),
            signup="",
        ).encode("utf-8")
        self.send_body(body + SW_WIPE.encode("utf-8"),
                       "text/html; charset=utf-8",
                       extra=("X-No-Cache", "1"))

    def send_login(self, error: str = "", code: int = 200) -> None:
        left = locked(self.client_ip())
        if left:
            error = f"시도가 많아 잠겼습니다. {left // 60 + 1}분 뒤 다시 시도하세요."
        multi = bool(user_list())
        body = LOGIN_PAGE.format(
            note="아이디와 비밀번호를 입력하세요" if multi else "비밀번호를 입력하세요",
            error=f'<div class="err">{error}</div>' if error else "",
            idfield=('<input type="text" name="id" placeholder="아이디" '
                     'autocomplete="username" autocapitalize="off" spellcheck="false" '
                     'autofocus required>' if multi else ""),
            signup=('<a class="alt" href="/signup">계정 만들기</a>'
                    if multi and invite_code() else ""),
        ).encode("utf-8")
        self.send_body(body + SW_WIPE.encode("utf-8"),
                       "text/html; charset=utf-8", code,
                       extra=("X-No-Cache", "1"))

    # HTTP/1.1 은 본문이 어디서 끝나는지 길이로 알려 줘야 한다. 1.0 때는 연결을
    # 끊는 것이 곧 '끝'이라 없어도 됐다. 리다이렉트는 본문이 없는데 길이를 안
    # 보내면, 연결을 유지한 클라이언트가 오지 않을 본문을 계속 기다린다 —
    # 가입 버튼을 눌러도 아무 반응이 없는 것처럼 보인다.
    # 자리를 빠뜨리기 쉬우므로 헤더를 닫는 이 지점에서 한 번에 챙긴다.
    NO_BODY = (204, 205, 301, 302, 303, 304, 307, 308)

    def send_response(self, code, message=None):
        self._code, self._has_len = code, False
        super().send_response(code, message)

    def send_header(self, keyword, value):
        if keyword.lower() == "content-length":
            self._has_len = True
        super().send_header(keyword, value)

    def end_headers(self):
        # keep-alive 연결은 핸들러 인스턴스를 다음 요청에도 그대로 쓴다. 깃발을 안 내리면
        # 아이콘을 한 번 받은 연결에서 그 뒤 응답이 전부 no-store 를 잃는다 — 쓰고 바로 내린다.
        brand_asset = getattr(self, "_brand_asset", False)
        self._brand_asset = False
        if not brand_asset:
            self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        if not getattr(self, "_has_len", True) and getattr(self, "_code", 200) in self.NO_BODY:
            self.send_header("Content-Length", "0")
        super().end_headers()

    # ── 라우팅 ────────────────────────────────────────
    def send_html(self, body: str, code: int = 200, extra: tuple | None = None) -> None:
        self.send_body(body.encode("utf-8"), "text/html; charset=utf-8", code, extra)

    def do_GET(self):
        path = urllib.parse.urlparse(self.path).path
        if path.rstrip("/").endswith("/healthz"):
            # 관제탑이 30초마다 들르는 길. 인증보다 먼저 끊어서 로그인 페이지(2.9KB)를
            # 만들어 돌려주는 일을 없앤다.
            self.send_body(b'{"ok":true,"svc":"stock"}', "application/json")
            return

        # 아이콘 요청은 인증보다 먼저 끊는다. 뒤에 두면 로그인 페이지(2.5KB)를
        # 아이콘 자리에 돌려주게 되고, 그 왕복이 밖에서는 1초였다.
        if brand and brand.serve(self, path, "stock"):
            return

        if path == "/push/key":
            # 공개키는 숨길 것이 없다. 브라우저가 구독을 만들 때 필요하다.
            try:
                key = config.get("VAPID_PUBLIC")
            except ValueError:
                key = ""
            self.send_body(json.dumps({"key": key}).encode(), "application/json")
            return

        if path == "/sw.js":
            # 서비스 워커는 인증 앞에 둔다. 로그인 화면을 받아 등록하면
            # 워커가 아예 안 뜬다.
            self.send_body(SW_JS.replace("{CACHE_VER}", cache_ver()).encode("utf-8"),
                           "application/javascript; charset=utf-8")
            return

        if path == "/favicon.ico":
            self.send_response(204)
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if path == "/signup" and user_list() and invite_code():
            self.send_signup()
            return
        if not self.authed():
            self.send_login()
            return
        if path == "/api/search":
            # 공개 주소이므로 로그인 없이는 아무것도 내보내지 않는다.
            if not self.authed():
                self.send_error(401)
                return
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            hits = search_corps((q.get("q") or [""])[0], limit=12)
            body = json.dumps([{"name": n, "code": c} for n, c in hits],
                              ensure_ascii=False).encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "application/json; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
            return

        if path == "/signup":
            if user_list() and invite_code():
                self.send_signup()
            else:
                self.send_error(404)
            return
        if path == "/settings":
            me = self.who() or ""
            q = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query)
            kind, text = (q.get("m") or [""])[0], ""
            if kind == "ok":
                text = '<div class="msg ok">비밀번호를 변경했습니다. 다시 로그인하세요.</div>'
            elif kind == "mismatch":
                text = '<div class="msg err">새 비밀번호 두 개가 서로 다릅니다.</div>'
            elif kind == "wrong":
                text = '<div class="msg err">현재 비밀번호가 맞지 않습니다.</div>'
            elif kind == "short":
                text = '<div class="msg err">새 비밀번호는 4자 이상이어야 합니다.</div>'
            elif kind == "fail":
                text = '<div class="msg err">저장에 실패했습니다. 파일 권한을 확인하세요.</div>'
            elif kind == "added":
                # 어느 그룹에 담았는지는 요청에 실려 온다. '관심'으로 못 박아 두면
                # 보유에 담아도 "관심 종목에 추가했습니다" 라고 나온다.
                gg = html.escape((q.get("g") or ["관심"])[0])
                text = (f'<div class="msg ok">{gg} 종목에 추가했습니다. '
                        '재무·공시는 몇 분 뒤 채워집니다.</div>')
            elif kind == "moved":
                gg = html.escape((q.get("g") or [""])[0])
                text = (f'<div class="msg ok">{gg or "다른"} 그룹으로 옮겼습니다.</div>')
            elif kind == "removed":
                text = '<div class="msg ok">목록에서 뺐습니다.</div>'
            elif kind == "dup":
                text = '<div class="msg err">이미 그 그룹에 있습니다.</div>'
            elif kind == "pick":
                qq = (q.get("q") or [""])[0]
                gg = (q.get("g") or ["관심"])[0]
                if gg not in GROUPS:
                    gg = "관심"
                hits = search_corps(qq)
                if hits:
                    btns = "".join(
                        '<form method="post" action="/watchlist" class="pick">'
                        f'<input type="hidden" name="name" value="{html.escape(n)}">'
                        f'<input type="hidden" name="group" value="{html.escape(gg)}">'
                        f'<button name="action" value="add">{html.escape(n)}'
                        f'<span>{html.escape(c)}</span></button></form>'
                        for n, c in hits)
                    text = (f'<div class="msg ok">\'{html.escape(qq)}\' 검색 결과 '
                            f'{len(hits)}건 — 누르면 <b>{html.escape(gg)}</b>에 담깁니다'
                            f'<div class="picks">{btns}</div></div>')
                else:
                    text = (f'<div class="msg err">\'{html.escape(qq)}\' 로 찾은 상장사가 '
                            f'없습니다. 이름 일부나 종목코드(예: 000660)로 다시 찾아보세요.</div>')
            elif kind == "sorted":
                text = '<div class="msg ok">순서를 바꿨습니다.</div>'
            elif kind == "edge":
                text = '<div class="msg err">이미 끝입니다.</div>'
            elif kind == "saved":
                text = ('<div class="msg ok">매수 정보를 저장했습니다. '
                        '보유 탭 카드에 수익률이 표시됩니다.</div>')
            elif kind == "notfound":
                q = (q.get("q") or [""])[0]
                cands = suggest(q)
                hint = ("<br>혹시 이것인가요? " + ", ".join(f"<b>{html.escape(n)}</b>" for n, _ in cands)) if cands else ""
                text = (f'<div class="msg err">DART 상장사 목록에 없는 이름입니다.'
                        f'{hint}</div>')

            def group_html(g: str) -> str:
                items = universe_group(g, me)
                if not items:
                    return '<p class="note">아직 없습니다.</p>'
                # 보유에는 매수 단가·수량을 적을 수 있게 한다. 선택 사항이라
                # 비워 두면 카드에 수익률이 안 나올 뿐 나머지는 그대로다.
                pos = positions.load(me) if g == "보유" else {}
                lis = []
                for rank, n in enumerate(items):
                    # 순서 바꾸기 — 카드가 보이는 차례가 이 목록 순서다.
                    # 맨 위/맨 아래에서는 그 방향 버튼을 비활성으로 둔다.
                    def arrow(act, mark, title, off):
                        if off:
                            return f'<button class="mv off" disabled>{mark}</button>'
                        return (f'<form method="post" action="/watchlist" class="mv">'
                                f'<input type="hidden" name="name" value="{html.escape(n)}">'
                                f'<input type="hidden" name="group" value="{g}">'
                                f'<button name="action" value="{act}" '
                                f'title="{title}">{mark}</button></form>')
                    order = (arrow("up", "▲", "위로", rank == 0)
                             + arrow("down", "▼", "아래로", rank == len(items) - 1))
                    rm = (order +
                          f'<form method="post" action="/watchlist" class="rm">'
                          f'<input type="hidden" name="name" value="{html.escape(n)}">'
                          f'<input type="hidden" name="group" value="{g}">'
                          f'<button name="action" value="remove" title="삭제">×</button></form>')
                    buy = ""
                    if g == "보유":
                        v = pos.get(n) or {}
                        pr = f'{v["단가"]:g}' if v.get("단가") else ""
                        qt = f'{v["수량"]:g}' if v.get("수량") else ""
                        buy = (
                            f'<form method="post" action="/position" class="buy">'
                            f'<input type="hidden" name="name" value="{html.escape(n)}">'
                            f'<input type="number" name="price" step="any" min="0" '
                            f'inputmode="decimal" placeholder="매수단가" value="{pr}">'
                            f'<input type="number" name="qty" step="any" min="0" '
                            f'inputmode="decimal" placeholder="수량" value="{qt}">'
                            f'<button type="submit">저장</button></form>')
                    lis.append(f'<li><div class="nmrow"><span>{html.escape(n)}</span>'
                               f'{rm}</div>{buy}</li>')
                return f'<ul class="wl">{"".join(lis)}</ul>'

            cur = self.theme()
            labels = {"auto": "자동 (기기 설정)", "light": "밝게", "dark": "어둡게"}
            opts = "".join(
                f'<button type="submit" name="theme" value="{k}"'
                f'{" class=\"on\"" if k == cur else ""}>{labels[k]}</button>'
                for k in THEMES)
            self.send_html(SETTINGS_PAGE.format(
                msg=text, watchlist=group_html("관심"), holdings=group_html("보유"),
                theme_opts=opts, script=SEARCH_JS,
                who=f' <span class="whoami">{html.escape(me)}</span>' if me else ""))
            return
        if path == "/logout":
            self.send_response(303)
            self.send_header("Location", "/")
            self.send_header("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0")
            self.end_headers()
            return

        # HTML 은 테마를 심어야 하므로 직접 보낸다. 나머지(정적 파일)는 그대로.
        #
        # 사용자를 쓰면 첫 화면은 사람마다 다르다. 주소는 똑같이 '/' 지만
        # 로그인한 사람의 파일(web/u/<이름>/index.html)을 내려 준다.
        # 남의 폴더를 주소로 직접 찍어도 못 보게 /u/ 로 시작하는 요청은 막는다.
        rel = path.lstrip("/") or "index.html"
        first = rel in ("index.html", "")
        if rel.endswith(".html") or rel.endswith("/") or first:
            if first:
                me = self.who() or ""
                target = (WEB / "u" / me / "index.html") if me else (WEB / "index.html")
            else:
                # 주소를 손으로 이어 붙이지 않는다. 기본 핸들러와 똑같이 풀어서
                # 똑같은 판정을 받게 한다 — 여기서만 다르게 풀었던 탓에
                # '/./u/남의이름/index.html' 이 그대로 열렸다.
                target = Path(self.translate_path(self.path))
            if (self.mine_only(target) and target.is_file()
                    and self.send_static_html(target)):
                return
            if first:
                # 그 사람 화면이 아직 안 만들어졌다. 목록으로 새면 안 되므로
                # 다시 로그인 화면을 보여 준다.
                self.send_login("화면을 준비 중입니다. 잠시 후 다시 열어 주세요.")
                return
        super().do_GET()

    def do_POST(self):
        """본문을 반드시 비우고 끝낸다.

        잠금(429)·404 처럼 일찍 돌아가는 갈래에서 본문을 안 읽으면, 그 바이트가
        소켓에 남아 다음 요청으로 해석된다. 실제로 로그인 실패를 연달아 하면
        429 와 501 이 번갈아 나왔다 — 501 은 남은 본문을 요청으로 읽은 것이다.
        갈래마다 고치면 새 갈래가 생길 때마다 또 난다. 여기서 한 번에 막는다.
        """
        self._body_done = False
        try:
            self._do_POST()
        finally:
            if not getattr(self, "_body_done", False):
                try:
                    left = int(self.headers.get("Content-Length") or 0)
                except ValueError:
                    left = 0
                while left > 0:
                    chunk = self.rfile.read(min(left, 65536))
                    if not chunk:
                        break
                    left -= len(chunk)

    def _do_POST(self):
        path = urllib.parse.urlparse(self.path).path

        if path == "/signup":
            if not (user_list() and invite_code()):
                self.send_error(404)
                return
            d = self.read_body(2048)
            uid = (d.get("id") or [""])[0]
            pw1 = (d.get("pw") or [""])[0]
            pw2 = (d.get("pw2") or [""])[0]
            code = (d.get("code") or [""])[0]
            if pw1 != pw2:
                self.send_signup("비밀번호 두 개가 서로 다릅니다.")
                return
            res = create_user(uid, pw1, code)
            msg = {"ok": "", "badcode": "가입 코드가 맞지 않습니다.",
                   "badid": "아이디는 1~20자, 한글·영문·숫자·_- 만 됩니다.",
                   "dup": "이미 있는 아이디입니다.", "short": "비밀번호는 4자 이상.",
                   "closed": "지금은 가입을 받지 않습니다.",
                   "fail": "계정을 만들지 못했습니다."}.get(res, "실패")
            if res != "ok":
                note_fail(self.client_ip())
                self.send_signup(msg)
                return
            # 새 계정은 목록이 비어 있으니 자기 페이지 한 장만 만들면 된다.
            # 전원 재생성을 응답 전에 돌리면 그동안 브라우저가 멈춰 있는다 —
            # 이 서버가 처음 도는 길이면 dashboard 임포트까지 겹쳐 수십 초가 됐고,
            # 사용자는 가입이 실패한 줄 알고 다시 누르게 된다.
            try:
                import dashboard
                dashboard.build_user(uid)
            except Exception as ex:
                print(f"  새 계정 화면 생성 실패: {type(ex).__name__}: {ex}", flush=True)
            self.send_response(303)
            self.send_header("Location", "/")
            self.end_headers()
            return

        if path == "/position":
            if not self.authed():
                self.send_login()
                return
            d = self.read_body(2048)
            name = (d.get("name") or [""])[0].strip()
            me = self.who() or ""
            if name and name in universe_group("보유", me):
                positions.save_one(me, name,
                                   (d.get("price") or [""])[0],
                                   (d.get("qty") or [""])[0])
                rebuild_dashboard(me)
                res = "saved"
            else:
                res = "fail"
            self.send_response(303)
            self.send_header("Location", f"/settings?m={res}&q={urllib.parse.quote(name)}")
            self.end_headers()
            return

        if path == "/theme":
            if not self.authed():
                self.send_login()
                return
            d = self.read_body(512)
            want = (d.get("theme") or ["auto"])[0]
            if want not in THEMES:
                want = "auto"
            self.send_response(303)
            self.send_header("Location", "/settings")
            https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
            flags = "Path=/; Max-Age=31536000; SameSite=Lax" + ("; Secure" if https else "")
            self.send_header("Set-Cookie", f"{THEME_COOKIE}={want}; {flags}")
            self.end_headers()
            return

        if path == "/push":
            # 폰이 브라우저에서 받은 구독 정보를 여기에 맡긴다. 이 정보만으로는
            # 알림을 보낼 수 없고(서명키는 서버에만 있다) 남의 것도 못 만든다.
            if not self.authed():
                self.send_error(401)
                return
            me = self.who() or ""
            raw = self.rfile.read(min(int(self.headers.get("Content-Length") or 0), 8192))
            self._body_done = True
            import push as PUSH
            try:
                sub = json.loads(raw.decode("utf-8"))
            except (ValueError, UnicodeDecodeError):
                self.send_error(400)
                return
            if sub.get("unsubscribe"):
                PUSH.drop(me, sub.get("endpoint", ""))
                ok = True
            else:
                ok = PUSH.add(me, sub)
            self.send_body(json.dumps({"ok": ok}).encode(), "application/json")
            return

        if path == "/request":
            if not self.authed():
                self.send_login()
                return
            d = self.read_body(4096)
            me = self.who() or ""
            act = (d.get("action") or ["add"])[0]
            num = (d.get("num") or [""])[0].strip()
            import requests_box as RB
            owner = RB.owner_name()
            if act == "add":
                res = RB.add(me, (d.get("text") or [""])[0])
            elif act == "vote":
                res = RB.vote(me, num)
            elif act == "remove":
                res = RB.remove(me, num, owner)
            elif act == "state":
                res = RB.set_state(me, num, (d.get("state") or [""])[0],
                                   (d.get("memo") or [""])[0], owner)
            else:
                res = "badaction"
            # 남들 화면에도 보여야 하지만, 여기서 전원 화면을 다시 만들면
            # 요청 하나 적을 때마다 몇 초씩 걸린다. 내 화면만 바로 고치고
            # 나머지는 5분 사이클이 맡는다.
            rebuild_dashboard(me)
            self.send_response(303)
            self.send_header("Location", f"/?r={res}#req")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return

        if path == "/watchlist":
            if not self.authed():
                self.send_login()
                return
            d = self.read_body(4096)
            action = (d.get("action") or ["add"])[0]
            name = (d.get("name") or [""])[0].strip()
            group = (d.get("group") or ["관심"])[0]
            me = self.who() or ""

            # 정식명을 정확히 몰라도 되게 한다. 찾기 버튼을 눌렀거나, 추가하려는
            # 이름이 정확히 일치하지 않으면 후보를 보여 주고 고르게 한다.
            if action == "search" or (action == "add" and name
                                      and not resolve_name(name)):
                self.send_response(303)
                self.send_header("Location",
                                 f"/settings?m=pick&q={urllib.parse.quote(name)}"
                                 f"&g={urllib.parse.quote(group)}")
                self.end_headers()
                return

            if action in ("up", "down") and name:
                res = watchlist_reorder(name, group,
                                        -1 if action == "up" else 1, me)
            else:
                res = (watchlist_edit("remove" if action == "remove" else "add",
                                      name, group, me)
                       if name else "fail")
            # 목록이 바뀐 모든 경우에 화면을 다시 만든다. 'moved'(보유↔관심
            # 이동)를 빠뜨려서, 옮겨도 화면은 그대로였다 — 목록엔 반영됐는데
            # 카드가 안 움직이니 안 먹은 것처럼 보인다.
            if res == "sorted":
                rebuild_dashboard(me)
            if res in ("added", "removed", "moved"):
                # 보유에서 빠진 종목의 매수 정보는 같이 지운다. 안 그러면
                # 나중에 다시 담았을 때 옛날 단가가 되살아난다.
                try:
                    positions.prune(me, set(universe_group("보유", me)))
                except Exception as ex:
                    print(f"  매수정보 정리 실패: {type(ex).__name__}", flush=True)
                rebuild_dashboard(me)
            if res in ("added", "moved"):
                start_backfill()
            self.send_response(303)
            self.send_header("Location",
                             f"/settings?m={res}&q={urllib.parse.quote(name)}"
                             f"&g={urllib.parse.quote(group)}")
            self.end_headers()
            return

        if path == "/password":
            if not self.authed():
                self.send_login()
                return
            d = self.read_body(4096)
            old = (d.get("old") or [""])[0]
            n1, n2 = (d.get("new1") or [""])[0], (d.get("new2") or [""])[0]
            # 바꿀 대상은 '지금 로그인한 사람'의 비밀번호다.
            # 계정을 쓰기 전 코드가 그대로 남아 있어서, 누가 눌러도 공용
            # 비밀번호(secrets.env)와 비교하고 그걸 덮어썼다. 동료들은
            # 자기 비밀번호를 맞게 넣어도 늘 '맞지 않습니다'만 봤고,
            # 어쩌다 통과하면 남의 것을 바꾸는 셈이었다.
            me = self.who() or ""
            if me:
                ok_old = verify_pw(user_password(me), old)
                apply_new = lambda: write_user_password(me, n1)
            else:
                ok_old = same(old, password())
                apply_new = lambda: set_password(n1)

            if not ok_old:
                where = "wrong"
            elif n1 != n2:
                where = "mismatch"
            elif len(n1) < 4:
                where = "short"
            elif apply_new():
                where = "ok"
            else:
                where = "fail"
            self.send_response(303)
            self.send_header("Location", f"/settings?m={where}")
            if where == "ok":
                # 비밀번호가 바뀌면 기존 세션을 모두 끊는다
                self.send_header("Set-Cookie", f"{COOKIE}=; Path=/; Max-Age=0")
            self.end_headers()
            return

        if path != "/login":
            self.send_error(404)
            return

        ip = self.client_ip()
        if locked(ip):
            self.send_login(code=429)
            return

        data = self.read_body(4096)
        given = (data.get("pw") or [""])[0]
        given_id = (data.get("id") or [""])[0]
        user = check_login(given_id, given)
        if user is None:
            note_fail(ip)
            self.send_login("아이디 또는 비밀번호가 맞지 않습니다."
                            if user_list() else "비밀번호가 맞지 않습니다.", code=401)
            return

        _fails.pop(ip, None)
        token = make_token(session_key(user), user)
        # Secure 는 HTTPS 일 때만 붙인다. 평문 HTTP(Tailscale 직접 접속)에서
        # Secure 쿠키를 주면 브라우저가 저장하지 않아 로그인이 풀리지 않는다.
        https = self.headers.get("X-Forwarded-Proto", "").lower() == "https"
        flags = "HttpOnly; SameSite=Lax" + ("; Secure" if https else "")
        self.send_response(303)
        self.send_header("Location", "/")
        self.send_header("Set-Cookie",
                         f"{COOKIE}={token}; Path=/; Max-Age={SESSION_DAYS * 86400}; {flags}")
        self.end_headers()


def _under(target, base) -> bool:
    """target 이 base 안(또는 base 자신)인가.

    경로 글자로 비교하면 안 된다. 맥 파일 시스템은 대소문자를 안 가려서
    '/U/철수/index.html' 이 '/u/철수/index.html' 과 같은 파일인데, 글자로는
    달라 보인다. 실제로 이 한 글자로 남의 화면이 열렸다.
    파일 신원(inode)으로 보면 어떻게 적었든 같은 파일은 같게 나온다.
    """
    try:
        base = Path(base)
        if not base.exists():
            return False
        for p in (Path(target), *Path(target).parents):
            try:
                if p.exists() and p.samefile(base):
                    return True
            except OSError:
                continue
    except (OSError, ValueError):
        return False
    return False


def tailscale_ip() -> str | None:
    """`tailscale` 명령을 부르지 않는다 — launchd 에서 그 subprocess 가 멈춘 적이 있다.
    UDP 소켓을 테일넷 주소로 연결해 커널이 고른 출발지 주소를 읽는다(패킷은 안 나간다)."""
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.settimeout(2)
        s.connect((TAILNET_PROBE, 53))
        ip = s.getsockname()[0]
        s.close()
        return ip if ip.startswith("100.") else None
    except Exception:
        return None


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    port = int(args[0]) if args else PORT
    public = "--public" in sys.argv
    print(f"[serve] 포트 {port} · 모드 {'공개(Funnel 경유)' if public else 'Tailscale 전용'}",
          flush=True)

    # 사용자를 쓰면 첫 화면이 web/u/<이름>/index.html 이라 공용 index.html 은 없다.
    have = (WEB / "index.html").exists() or any(
        (WEB / "u" / u / "index.html").exists() for u in user_list())
    if not have:
        print("대시보드가 없습니다. 먼저: python dashboard.py", flush=True)
        return

    pw = password()
    if public and not pw:
        print("공개 모드인데 DASHBOARD_PASSWORD 가 없습니다.", flush=True)
        print("~/.side/secrets.env 에 비밀번호를 넣어주세요. 무인증 공개는 하지 않습니다.", flush=True)
        return

    if public:
        bind = "127.0.0.1"        # Funnel 이 앞단에서 받아 여기로 넘긴다
    else:
        bind = tailscale_ip()
        if not bind:
            print("[serve] Tailscale 주소를 못 찾아 localhost 로만 엽니다.", flush=True)
            bind = "127.0.0.1"

    Handler.need_auth = bool(pw) or bool(user_list())
    if user_list():
        print(f"[serve] 사용자 {len(user_list())}명: {', '.join(user_list())}", flush=True)
    if not Handler.need_auth:
        print("[serve] 비밀번호 미설정 — Tailscale 안에서만 열고 인증은 생략합니다.", flush=True)

    handler = partial(Handler, directory=str(WEB))
    try:
        srv = QuietServer((bind, port), handler)
    except OSError as e:
        print(f"[serve] 바인딩 실패 {bind}:{port} — {e}", flush=True)
        return

    print(f"[serve] http://{bind}:{port}", flush=True)
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        print("\n종료", flush=True)


if __name__ == "__main__":
    main()
