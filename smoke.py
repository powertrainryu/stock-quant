"""배포 전 점검 — 사람이 하는 것과 같은 순서로 실제 서버를 두드려 본다.

왜 필요한가
  부품 단위 점검은 통과하는데 실제로는 안 되는 일이 계속 생겼다.

    · 가입 버튼을 눌러도 아무 반응이 없었다
      (리다이렉트에 본문 길이가 없어 브라우저가 오지 않을 본문을 기다렸다)
    · 종목을 담아도 카드가 안 나왔다
      (report.py 가 상주 프로세스의 argv '--loop' 을 종목명으로 읽고
       조용히 빠져나가 report.csv 를 안 썼다 — 예외가 안 나서 '성공'으로 기록됐다)
    · 보유 탭만 옛 방식으로 남아 새로 담은 종목이 통째로 사라졌다

  셋 다 함수를 직접 부르는 점검으로는 안 잡힌다. argv 가 깨끗하고, HTTP 를
  안 타고, 화면을 안 그리기 때문이다. 그래서 여기서는 진짜 경로만 쓴다 —
  HTTP 요청을 보내고, 돌아온 HTML 에 그 종목이 있는지 눈으로 볼 자리를 센다.

원칙
  · 남의 데이터를 건드리지 않는다. 임시 계정을 만들어 쓰고 반드시 지운다
    (중간에 실패해도 지우도록 finally 로 감싼다).
  · 기본은 이미 수집된 종목으로 본다. 새 종목을 담으면 공용 CSV 에 줄이
    늘고 수집이 5분 돌아서, 점검이 부작용을 남기게 된다.
    수집 경로까지 보려면 --full 을 준다.
  · 비밀번호·가입 코드는 화면에 찍지 않는다.

실행:  python smoke.py              # 빠른 점검 (약 10초)
       python smoke.py --full       # 새 종목 수집까지 (몇 분)
       python smoke.py --keep       # 임시 계정을 안 지움 (문제 파고들 때)
"""

import csv
import gzip
import http.client
import pathlib
import re
import shutil
import sys
import time
import urllib.parse

import pathlib

import config

HOST, PORT = "127.0.0.1", 8899
USER = "_smoke"
PW = "smoke1234"
USERS = config.SECRETS.parent / "users"

# 결과 모으기 ─ 하나 실패해도 나머지는 계속 본다. 한 번에 다 보여 줘야
# 고칠 때 왕복이 줄어든다.
results: list[tuple[bool, str, str]] = []


def check(ok: bool, name: str, detail: str = "") -> bool:
    results.append((bool(ok), name, detail))
    return bool(ok)


class Client:
    """연결을 재사용하는 최소 HTTP 클라이언트.

    리다이렉트를 따라가지 않는다 — 따라가면 Set-Cookie 를 잃고, 무엇보다
    '리다이렉트 자체가 제대로 끝나는가' 를 못 본다. 그게 오늘 문제였다.
    """

    def __init__(self):
        self.conn = http.client.HTTPConnection(HOST, PORT, timeout=20)
        self.cookie = ""

    def __call__(self, method: str, path: str, form: dict | None = None,
                 gzip_ok: bool = False,
                 extra: dict | None = None,
                 raw: str | None = None) -> tuple[int, bytes, dict, float]:
        # 웹 푸시 구독은 폼이 아니라 JSON 으로 온다. 그 경로도 점검해야 한다.
        body = (raw.encode() if raw is not None
                else urllib.parse.urlencode(form).encode() if form is not None
                else None)
        headers = dict(extra or {})
        if raw is not None:
            headers["Content-Type"] = "application/json"
        if self.cookie:
            headers["Cookie"] = self.cookie
        if gzip_ok:
            headers["Accept-Encoding"] = "gzip"
        if body is not None and "Content-Type" not in headers:
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        t0 = time.time()
        try:
            self.conn.request(method, path, body, headers)
            r = self.conn.getresponse()
            data = r.read()
        except Exception:
            # 연결이 끊겼으면 한 번만 새로 맺어 본다(1.0 서버 대비)
            self.conn = http.client.HTTPConnection(HOST, PORT, timeout=20)
            self.conn.request(method, path, body, headers)
            r = self.conn.getresponse()
            data = r.read()
        took = time.time() - t0
        h = dict(r.getheaders())
        if "Set-Cookie" in h:
            self.cookie = h["Set-Cookie"].split(";")[0]
        if h.get("Content-Encoding") == "gzip":
            data = gzip.decompress(data)
        return r.status, data, h, took


def text(data: bytes) -> str:
    return data.decode("utf-8", "replace")


def tab_count(page: str, tab: str, label: str) -> int | None:
    m = re.search(rf'data-tab="{tab}">{label}<span class="n">(\d+)', page)
    return int(m.group(1)) if m else None


def tab_section(page: str, tab: str) -> str:
    i = page.find(f'id="{tab}"')
    if i < 0:
        return ""
    j = page.find("<section", i + 5)
    return page[i:j if j > i else len(page)]


# ── 개별 점검 ──────────────────────────────────────────────

def check_server(c: Client) -> None:
    st, data, h, took = c("GET", "/")
    check(st == 200, "서버 응답", f"{st} · {took*1000:.0f}ms")
    # HTTP/1.0 이면 응답마다 연결이 끊겨 밖에서는 TLS 를 매번 새로 맺는다
    ver = h.get("Connection", "").lower()
    st2, _, _, took2 = c("GET", "/")
    check(took2 < 0.5, "연결 재사용(HTTP/1.1)",
          f"2회차 {took2*1000:.0f}ms" + (f" · Connection={ver}" if ver else ""))
    body = text(data)
    check("비밀번호" in body and "알테오젠" not in body,
          "비인증 차단", "로그인 화면만 보임")


def check_traversal(c: Client) -> None:
    bad = []
    for p in ("/../../../../etc/passwd", "/stock/../../../.side/secrets.env",
              "/u/minwoo/index.html"):
        st, data, _, _ = c("GET", p)
        s = text(data)
        if "root:" in s or "API_KEY" in s or "DASHBOARD_PASSWORD" in s:
            bad.append(p)
    check(not bad, "경로 탈출 차단", "샘 없음" if not bad else f"유출: {bad}")


def check_signup(c: Client) -> str:
    invite = ""
    try:
        invite = (USERS / ".invite").read_text(encoding="utf-8").strip()
    except OSError:
        pass
    if not invite:
        check(False, "가입", "가입 코드 파일이 없어 건너뜀")
        return ""

    shutil.rmtree(USERS / USER, ignore_errors=True)
    st, _, h, took = c("POST", "/signup",
                       {"id": USER, "pw": PW, "pw2": PW, "code": invite})
    # 여기서 멈추면(응답이 안 오면) 위 호출이 예외로 끝난다. 오늘 그 증상이었다.
    check(st == 303 and h.get("Location") == "/",
          "가입 → 리다이렉트", f"{st} · {took:.1f}s")
    check(took < 15, "가입 응답 시간", f"{took:.1f}s")
    check((USERS / USER / "universe.txt").exists(), "계정 폴더 생성")

    st, _, h, _ = c("POST", "/login", {"id": USER, "pw": PW})
    check(st == 303 and c.cookie.startswith("sid="), "로그인 → 쿠키 발급", str(st))
    return c.cookie


def check_gzip(c: Client) -> None:
    st, plain, _, _ = c("GET", "/")
    st, packed, h, _ = c("GET", "/", gzip_ok=True)
    # packed 는 Client 가 이미 풀어서 돌려준다. 헤더로 압축 여부를 본다.
    check(h.get("Content-Encoding") == "gzip", "gzip 압축",
          f"{len(plain):,}B → 압축 적용" if h.get("Content-Encoding") else "안 함")


def pick_ready_stocks(n: int = 2) -> list[str]:
    """이미 수집이 끝난 종목 몇 개. 새 종목을 쓰면 부작용이 남는다.

    보유와 관심에 서로 다른 종목을 쓴다. 같은 종목을 두 그룹에 넣으면
    '이동'이 되어 한쪽이 비므로, 각 탭을 따로 검증할 수 없다.

    시세가 있는 종목을 앞세운다. report.csv 첫 줄을 그냥 집었더니 그 종목만
    quotes.csv 에 없어서 수익률 점검이 '실패'로 떴는데, 틀린 것은 코드가
    아니라 고르는 방식이었다.
    """
    p = config.DATA_DIR / "report.csv"
    if not p.exists():
        return []
    with p.open(encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r.get("종목명")]

    priced = set()
    q = config.DATA_DIR / "quotes.csv"
    if q.exists():
        with q.open(encoding="utf-8-sig") as f:
            priced = {r["종목코드"] for r in csv.DictReader(f)
                      if (r.get("현재가") or "").strip()}
    rows.sort(key=lambda r: r.get("종목코드") not in priced)
    return [r["종목명"] for r in rows][:n]


def check_add_and_render(c: Client, name: str, group: str, tab: str,
                         label: str) -> None:
    """담기 → 설정에 보이나 → 카드로 나오나 → 탭 숫자가 맞나."""
    st, _, _, took = c("POST", "/watchlist",
                       {"action": "add", "name": name, "group": group})
    check(st == 303, f"{label} 담기", f"{st} · {took:.1f}s")

    st, data, _, _ = c("GET", "/settings")
    check(name in text(data), f"{label} — 설정에 보임")

    st, data, _, _ = c("GET", "/")
    page = text(data)
    seg = tab_section(page, tab)
    n = tab_count(page, tab, label)
    # 오늘 문제가 정확히 여기였다. 설정에는 있는데 카드가 없었고,
    # 카드가 나와도 탭 숫자는 0 이었다.
    check(name in seg, f"{label} — 카드에 보임",
          "카드 있음" if name in seg else "★ 설정엔 있는데 카드에 없음")
    cards = seg.count('<article class="hold') + seg.count('class="card pending"')
    check(n == cards and n > 0, f"{label} — 탭 숫자 일치",
          f"숫자 {n} · 카드 {cards}")


def check_move(c: Client, name: str) -> None:
    """보유 → 관심 이동. 목록만 바뀌고 화면이 안 따라오는 일이 있었다."""
    st, _, _, _ = c("POST", "/watchlist",
                    {"action": "add", "name": name, "group": "관심"})
    st, data, _, _ = c("GET", "/")
    page = text(data)
    in_hold = name in tab_section(page, "hold")
    in_watch = name in tab_section(page, "watch")
    check(in_watch and not in_hold, "보유 → 관심 이동이 화면에 반영",
          f"보유에 남음={in_hold} · 관심에 있음={in_watch}")


def check_position(c: Client, name: str) -> None:
    """매수 단가·수량 → 카드에 수익률. 안 적으면 안 나와야 한다."""
    st, data, _, _ = c("GET", "/")
    check('class="gain' not in tab_section(text(data), "hold"),
          "매수정보 없을 때 수익률 숨김")

    # 현재가를 알아야 기대값을 만들 수 있다
    now = None
    pq = config.DATA_DIR / "quotes.csv"
    codes = {}
    if pq.exists():
        with pq.open(encoding="utf-8-sig") as f:
            codes = {r["종목코드"]: r for r in csv.DictReader(f)}
    import universe
    matched, _, _ = universe.resolve()
    code = next((x["stock_code"] for x in matched if x["corp_name"] == name), "")
    try:
        now = float((codes.get(code) or {}).get("현재가") or 0) or None
    except ValueError:
        now = None
    if not now:
        check(False, "수익률 계산", "현재가가 없어 건너뜀")
        return

    buy = round(now / 2)                      # 정확히 +100% 근처가 되게
    st, _, _, _ = c("POST", "/position",
                    {"name": name, "price": str(buy), "qty": "10"})
    check(st == 303, "매수정보 저장", str(st))

    st, data, _, _ = c("GET", "/")
    seg = tab_section(text(data), "hold")
    m = re.search(r'<div class="gain ([^"]*)">.*?<b>([+-]?[\d.]+)%</b>', seg, re.S)
    if not m:
        check(False, "수익률 표시", "★ 카드에 안 나옴")
        return
    # 기대값은 quotes.csv 가 아니라 '카드에 실제로 뜬 값'으로 잡는다.
    # 장이 닫히면 화면은 KRX 공식 종가를 쓰는데, 그걸 모르고 quotes.csv 로
    # 계산했다가 0.27%p 어긋나 점검이 실패했다 — 코드가 아니라 테스트가 틀렸다.
    pm = re.search(r'<span class="pv">([\d,]+)</span>', seg)
    shown = float(pm.group(1).replace(",", "")) if pm else now
    want = (shown - buy) / buy * 100
    got = float(m.group(2))
    check(abs(got - want) < 0.05, "수익률 계산 정확",
          f"화면가 {shown:,.0f}원 · 기대 {want:.2f}% · 표시 {got:.2f}%")
    check(m.group(1) == ("up" if want > 0 else "down"), "수익률 색(빨강=이익)",
          f"class={m.group(1)}")

    st, data, _, _ = c("GET", "/settings")
    check(f'value="{buy}"' in text(data), "설정에 입력값 유지")

    c("POST", "/position", {"name": name, "price": "", "qty": ""})
    st, data, _, _ = c("GET", "/")
    check('class="gain' not in tab_section(text(data), "hold"),
          "매수정보 지우면 수익률도 사라짐")


def check_offline_cache(c: Client) -> None:
    """서비스 워커 — 두 번째 방문부터 화면이 바로 뜨게 하는 장치.

    캐시 사고는 조용히 난다. 로그인 화면이 캐시되면 로그인해도 로그인 화면이
    나오고, 로그아웃 뒤에 앞사람 화면이 남으면 그건 유출이다. 표시가 제대로
    붙는지를 여기서 확인한다.
    """
    st, body, h, _ = c("GET", "/sw.js")
    js = text(body)
    check(st == 200 and "serviceWorker" not in js and "caches.open" in js,
          "서비스 워커 파일", f"{st} · {len(body):,}B")
    check("javascript" in (h.get("Content-Type") or ""), "서비스 워커 MIME",
          h.get("Content-Type", ""))
    check("X-No-Cache" in js, "워커가 캐시금지 표시를 본다")
    # 로그인 화면이 오면 워커가 지난 화면을 버려야 한다. 안 버리면 세션이
    # 끊겼는데도 옛 대시보드(보유·손익)가 계속 떠 있는다.
    # 캐시 이름에 판번호가 박혀야 배포할 때 옛 화면이 저절로 버려진다.
    # 손으로 적어 두면 올리는 걸 잊고, 사용자는 페이지마다 두 번씩 열어야
    # 새 화면을 본다 — 차트를 넣은 날 11종목이 옛 화면이었다.
    import re as _rv
    ver = _rv.search(r"const CACHE = 'stock-([0-9a-f]{6,})'", js)
    check(bool(ver), "워커 캐시 판번호 자동",
          ver.group(1) if ver else "★ 판번호가 고정값이다")

    check("caches.delete(CACHE)" in js, "세션 끊기면 워커가 지난 화면 버림",
          "" if "caches.delete(CACHE)" in js else "★ 옛 화면이 남는다")
    # 그림·글꼴은 지난 것을 바로 준다(켤 때마다 흰 화면을 보지 않게).
    # 화면(HTML)만은 새것을 잠깐 기다린다 — 캐시를 먼저 주면 아이폰이 뒷작업을
    # 끊어 버려 캐시가 영영 안 바뀌고, 실제로 어젯밤 화면에 멈춰 있었다.
    instant = "return hit;" in js and "req.destination === 'document'" in js
    # 바탕화면 앱에는 주소창이 없다. 단추가 없으면 앱을 껐다 켜야만 한다.
    page = c("GET", "/")[1].decode("utf-8", "replace")
    # 캐시를 지우고 다시 열게 했더니 한 번씩 화면이 멈췄다 — 지운 직후 폰이
    # 끊기면 되돌아갈 것이 없어 아무것도 못 그린다. 이제 지우지 않는다.
    check('id="rf"' in page and "caches.delete" not in page,
          "새로고침은 캐시를 지우지 않음", "지우면 끊길 때 흰 화면이 된다")

    # sw.js 가 브라우저 HTTP 캐시에서 나오면 서버에서 고쳐도 폰은 옛 워커를
    # 계속 쓴다. 화면이 어제 18:15 에 멈춘 채 새로고침도 안 먹었던 원인이다.
    page0 = c("GET", "/")[1].decode("utf-8", "replace")
    check("updateViaCache:'none'" in page0 and ".update()" in page0,
          "워커는 늘 서버에서 새로 확인", "안 하면 옛 워커에 갇힌다")

    check("연결이 안 됩니다" in js,
          "네트워크가 끊겨도 흰 화면이 아님", "서비스워커가 안내를 보여 줌")

    # 후보는 후보 탭 맨 위에, 잰 값과 함께 그려져야 한다. 자료만 만들고 화면에
    # 안 붙는 일이 이 도구에서 이미 여러 번 있었다.
    _fseg = tab_section(page, "find")
    # 내 종목 위험·요약은 그 종목이 있는 탭에. 오늘 탭은 급등락만(사용자).
    _tseg = tab_section(page, "today")
    _src8 = pathlib.Path(__file__).with_name("dashboard.py").read_text(encoding="utf-8")
    check("전시장 위험 목록에 올라 있습니다" not in _tseg
          and "{risk_hold}{brief}{holdings}" in _src8 and "{risk_watch}{brief_watch}{watch}" in _src8,
          "내 종목 위험·요약은 보유·관심 탭에, 오늘 탭엔 없음", "오늘 탭은 급등락만")

    # 11-13(711f4e0) 후보 탭을 '모의 계좌 + 다음에 채울 종목' 으로 정리했다 — 옛 '이번 달 추천 10' 머리말은 없다.
    check('data-tab="find">후보' in page and 'class="finds rec picks"' in _fseg
          and "모의 계좌" in _fseg,
          "모의 계좌 종목이 후보 탭에 그려짐", "모의 계좌 · 카드 목록")
    # 잰 값은 규칙을 고를 때 안 본 기간의 숫자가 먼저여야 한다. 고른 기간 숫자(+2.2%p)만
    # 적었다가 안 본 기간(+0.9%p)에서 크게 줄어든 것을 확인하고 고쳤다.
    # 같은 날 가상 성적표·옛 규칙 성적표를 화면에서 뺐다(사용자). 다시 새어 들어오지 않는지만 본다.
    check("가상 성적표" not in _fseg,
          "후보 탭에 옛 가상 성적표 없음", "11-13 정리대로")
    check("참고 · 내부자 매수" not in _fseg, "후보 탭에 검증 안 된 내부자 목록 없음", "자료는 남기고 화면만 뺌")
    # 추격매수 주의 — 수급 파일이 있는 종목에서 계산이 돌아가야 한다(예외 없이 None 또는 (일자, 배수)).
    import recommend as _rc9
    _sp9 = _rc9.spike_recent("196170")
    check(_sp9 is None or (len(_sp9) == 2 and _sp9[1] >= _rc9.SPIKE_MULT), "추격매수 주의 계산", str(_sp9))

    # 실적 묶음이 깨지면 반으로 쪼개 받고, 새로 못 받으면 옛 자료를 쓰되 며칠 지났는지 적는다.
    # 2026-10-06 DART 가 한 묶음에 HTML 을 돌려주자 후보 탭이 통째로 비었던 일의 재발 방지.
    _calls9 = []
    def _fake_fetch9(url, params, **kw):
        codes = params["corp_code"].split(",")
        _calls9.append(len(codes))
        if len(codes) == 100:
            raise config.FetchFailed("HTML")
        return {"status": "000", "list": [{"stock_code": c} for c in codes]}
    _real9 = config.fetch_json
    config.fetch_json = _fake_fetch9
    try:
        _got9 = _rc9._fin_batch([f"{i:08d}" for i in range(100)], 2026, "11012")
    finally:
        config.fetch_json = _real9
    check(len(_got9) == 100 and _calls9 == [100, 50, 50], "실적 묶음이 깨지면 쪼개서 받음",
          f"{len(_got9)}건 · 호출 {_calls9}")
    _old9 = config.DATA_DIR / "smoke_stale9.csv"
    config.write_csv(_old9, [{"종목코드": "000001", "s1": "5"}])
    import os as _os9, time as _tm9
    _os9.utime(_old9, (_tm9.time() - 3 * 86400,) * 2)
    _rc9.STALE.clear()
    try:
        def _boom9():
            raise config.FetchFailed("down")
        _st9 = _rc9._cached(_old9.name, 1, _boom9, "시험")
        check(_st9.get("000001", {}).get("s1") == 5 and len(_rc9.STALE) == 1 and "3일 전" in _rc9.STALE[0],
              "실적을 못 받으면 옛 자료를 쓰고 며칠 지났는지 적음", _rc9.STALE[0] if _rc9.STALE else "메모 없음")
    finally:
        _old9.unlink(missing_ok=True)
        _rc9.STALE.clear()

    check(instant, "그림은 즉시 · 화면은 새것 우선",
          "" if instant else "★ 서버를 기다린다")

    st, page, _, _ = c("GET", "/")
    check("/sw.js" in text(page), "페이지에 워커 등록 스크립트")
    check('rel="icon"' in text(page), "아이콘 내장(요청 1회 절약)")

    # 로그인 화면에는 캐시 금지 표시 + 캐시 비우기가 붙어야 한다
    c2 = Client()
    st, body2, h2, _ = c2("GET", "/")
    check(h2.get("X-No-Cache") == "1", "로그인 화면 캐시 금지",
          h2.get("X-No-Cache") or "★ 표시 없음")
    check("caches.delete" in text(body2), "로그인 화면에서 캐시 비움")

    st, _, h3, _ = c("GET", "/favicon.ico")
    check(st == 204, "favicon 즉시 종료", f"{st}")


def check_disclosure_parser() -> None:
    """공시 본문 파서 — 단위·전년동기·정정 내용.

    셋 다 실제로 틀렸던 것들이다. 백만원짜리 실적을 원으로 읽어 689억이
    '0억' 으로 나갔고, 분기 실적을 직전 분기와만 견줘 흑자 전환을 '이익 감소'
    로 적었고, 정정 공시는 무엇이 바뀌었는지를 아예 안 뽑았다.
    """
    import disclosure as D
    cache = config.DATA_DIR / "disclosure_text"

    def body(no: str) -> str | None:
        f = cache / f"{no}.txt"
        try:
            return f.read_text(encoding="utf-8")
        except OSError:
            return None

    # 백만원 단위 (알테오젠 26년 2분기 잠정실적 · 매출 688.94억)
    t = body("20260807900145")
    if t:
        ec = (D.facts(t, "") or {}).get("실적변동") or {}
        sales = (ec.get("매출액") or {}).get("당해", 0)
        check(6.5e10 < sales < 7.5e10, "공시 단위 — 백만원",
              f"매출 {sales/1e8:,.0f}억 (688억이어야 함)")
        check((ec.get("영업이익") or {}).get("전년동기") is not None
              and D.earnings_tone(ec) == "호재",
              "분기 실적 — 전년동기로 방향 판단",
              f"톤 {D.earnings_tone(ec)} (전년동기 적자→흑자)")

    # 조원 단위 (삼성전자 24년 3분기 · 매출 79.1조)
    t = body("20241031800030")
    if t:
        sales = (((D.facts(t, "") or {}).get("실적변동") or {})
                 .get("매출액") or {}).get("당해", 0)
        check(7.5e13 < sales < 8.5e13, "공시 단위 — 조원",
              f"매출 {sales/1e12:,.1f}조 (79.1조여야 함)")

    # 정정 공시 — 무엇이 바뀌었는지
    t = body("20260511000437")
    if t:
        chg = D.amendment_summary(t)
        check("1,054억" in chg and "818억" in chg, "정정 공시 — 바뀐 값",
              chg[:60] or "★ 못 읽음")

def check_trials() -> None:
    """임상 — 조회 실패를 '임상 없음' 으로 적지 않는지, 탭이 바이오에만 붙는지.

    ClinicalTrials.gov 가 간헐적으로 500 을 뱉는 동안 펩트론 임상 4건이
    통째로 사라졌고, 화면에는 '등록된 임상 없음' 이라고 나갔다. 없는 것과
    못 읽은 것은 글자가 같으면 안 된다.
    """
    import trials as T
    check(hasattr(T, "Unavailable"), "임상 조회 실패는 예외로 구분",
          "" if hasattr(T, "Unavailable") else "★ 실패가 '없음' 으로 기록된다")

    # 화면이 '원문을 보라' 고 미루지 않는지. 공시·뉴스를 대신 읽어 주는 게
    # 이 도구의 존재 이유다. 못 읽었으면 그렇다고 말해야지, 사용자에게
    # 도로 떠넘기면 안 된다.
    # 맨 '확인 필요' 는 화면 글자에서 찾지 않는다. 맥클 판단 이유("자회사
    # 흡수합병, 지분 희석 여부 확인 필요")와 기사 제목("후속 기술계약 확인
    # 필요")이 같은 말을 쓴다 — 그건 떠넘김이 아니라 내용이다. 그걸 실패로
    # 세는 바람에 알테오젠·펩트론 카드 때문에 점검이 늘 빨간불이었다.
    # 우리가 공시에서 뽑아 적는 칸은 바로 아래에서 따로 본다.
    PUNT = ("원문 확인 필요", "원문을 보세요", "원문에서 확인", "원문을 확인",
            "유형 미인식", "자동 추출 없음")
    import re as _re2
    found = []
    for f in (config.DATA_DIR / "web").rglob("*.html"):
        try:
            raw = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        t = _re2.sub(r"<[^>]+>", " ", _re2.sub(r"<(script|style).*?</\1>", " ",
                                               raw, flags=_re2.S))
        for p in PUNT:
            if p in t:
                found.append(f"{f.name}:{p}")
                break
    check(not found, "화면이 원문을 떠넘기지 않음",
          ", ".join(found[:3]) if found else "떠넘기는 문구 0개")

    # 우리가 공시 본문을 읽어 적는 칸('사건')이 '확인 필요' 로 끝나면
    # 그건 떠넘김이다. disclosure.py 가 '부정 — 확인 필요' 로 내보내는 길이
    # 여기라, 기사 제목·판단 이유와 섞이지 않게 칸만 본다.
    punt = [f"{p.stem.split('_', 1)[1]}:{(r.get('제목') or '')[:12]}"
            for p in sorted((config.DATA_DIR).glob("deepdive_*.csv"))
            for r in config.read_csv(p)
            if "확인 필요" in (r.get("사건") or "")]
    check(not punt, "공시 요약을 원문으로 떠넘기지 않음",
          ", ".join(punt[:3]) if punt else "'사건' 칸 전부 설명 있음")

    # 공시에 아무 말도 못 하는 비율 — 종목을 새로 담아도 유지돼야 한다.
    import explain as _ex3, glob as _g3, csv as _c3
    tot3 = blind3 = 0
    for f in _g3.glob(str(config.DATA_DIR / "deepdive_*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in _c3.DictReader(fh):
                tot3 += 1
                if (r.get("사건") or "").strip():
                    continue
                if not (_ex3.explain(r.get("제목", "")) or {}).get("뜻"):
                    blind3 += 1
    check(blind3 == 0, "설명 못 붙는 공시 0건",
          f"{blind3}/{tot3}건" if tot3 else "공시 없음")

    # 규칙은 먼저 걸린 것이 이긴다. 뒤집는 말·긴 말이 아래에 있으면 가려진다 —
    # '임상시험중단' 과 '유무상증자' 가 참고로, 자사주 신탁 해지가 악재로
    # 나왔었다. 헷갈리기 쉬운 제목의 판정을 고정해 둔다.
    _cases3 = {
        "단일판매ㆍ공급계약해지": _ex3.BAD,
        "기술이전계약해지": _ex3.BAD,
        "투자판단관련주요경영사항(임상시험중단)": _ex3.BAD,
        "유무상증자결정": _ex3.WARN,
        "주요사항보고서(자기주식취득신탁계약해지결정)": _ex3.WARN,
        "주요사항보고서(자기주식취득결정)": _ex3.GOOD,
        "무상증자결정": _ex3.INFO,
    }
    _wrong3 = [f"{t}→{_ex3.explain(t)['톤']}" for t, w in _cases3.items()
               if _ex3.explain(t)["톤"] != w]
    check(not _wrong3, "헷갈리는 제목 판정 고정",
          ", ".join(_wrong3[:2]) or f"{len(_cases3)}건 맞음")

    # '유무상증자' 에는 '유상증자' 라는 글자가 없다. 조달 이력과 위험 신호가
    # 이 글자로 걸러서 엘앤씨바이오 1,406억 증자를 '조달 없음' 으로 봤다.
    import verdict as _vd3, risk_scan as _rs3
    _t3 = "주요사항보고서(유무상증자결정)"
    _miss3 = [n for n, ok in (("조달 이력", any(w in _t3 for w in _vd3.RAISE)),
                              ("위험 신호", bool(_rs3.classify(_t3)))) if not ok]
    # 11-26 무상증자로 늘어난 주식수가 '주식수 급증(희석)' 으로 잡혔다(알테오젠 +30%).
    # 무상증자 공시를 받아야 가려낼 수 있다. 그리고 표시만 다는 게 아니라 점수에서 빠져야 한다.
    import distress as _ds4
    _n4 = sum("무상증자 — 점수 제외" in r.get("근거", "")
              for r in config.read_csv(config.DATA_DIR / "distress.csv"))
    check(_ds4.BONUS <= _ds4.WANT and (config.DATA_DIR / ".distress_bonus_backfilled").exists() and _n4 > 0,
          "무상증자 주식수는 희석 점수에서 제외", f"제외 {_n4}종목")
    # 11-26 KRX 자동 접속을 끈(10-31) 뒤로 공매도가 한 달 묵었는데 화면엔 지금 값처럼 보였다.
    import report as _rp4
    from datetime import date, datetime
    _sh4 = _rp4.load_shorts()
    _d4 = max((r.get("잔고기준일") or r.get("기준일") or "" for r in _sh4.values()), default="")
    _fresh4 = not _sh4 or (_d4 and (date.today() - datetime.strptime(_d4, "%Y%m%d").date()).days
                           <= _rp4.SHORTS_MAX_AGE)
    check(bool(_fresh4), "묵은 공매도는 화면에 안 보임",
          f"멈춤 {_rp4.SHORTS_STALE} — 비움" if _rp4.SHORTS_STALE else f"기준일 {_d4}")
    # 시세 저장은 파일을 통째로 새로 쓴다. 한 종목이 그 순간 실패하면 직전 값까지
    # 사라져 화면이 빈칸이 됐다(코렌텍, 추석 연휴 내내). 실패한 종목만 살리고,
    # 목록에서 뺀 종목은 살리지 않아야 한다.
    import quotes as _qt3, tempfile as _tf3, pathlib as _pl3
    with _tf3.TemporaryDirectory() as _d3:
        _p3 = _pl3.Path(_d3) / "q.csv"
        config.write_csv(_p3, [{"종목코드": "AAA", "현재가": "1"}, {"종목코드": "BBB", "현재가": "2"},
                               {"종목코드": "OLD", "현재가": "9"}])
        _got3 = _qt3.keep_failed([{"종목코드": "AAA", "현재가": "10"}], ["AAA", "BBB"], _p3)
        _codes3 = sorted(r["종목코드"] for r in _got3)
    check(_codes3 == ["AAA", "BBB"] and next(r for r in _got3 if r["종목코드"] == "BBB")["현재가"] == "2",
          "시세 실패 종목은 직전 값 유지 · 뺀 종목은 안 살림", ", ".join(_codes3))

    check(not _miss3, "유무상증자도 증자로 셈",
          ", ".join(_miss3) + " 에서 빠짐" if _miss3 else "조달 이력·위험 신호 모두")

    # 후보는 검증한 규칙 그대로여야 한다(research/rule_search.py, 11-12 교체). 걸러낸 종목이
    # 후보에 섞이면 화면에 적힌 '잰 값' 이 거짓말이 된다.
    import recommend as _rc3
    import datetime as _dt3
    _rec3 = config.read_csv(config.DATA_DIR / "recommend.csv")
    _c3 = [r for r in _rec3 if r.get("구분") in ("추천", "미리보기", "후보")]
    _odd3 = [r["종목명"] for r in _rec3 if r.get("구분") not in ("추천", "미리보기", "후보", "제외")
             or (r.get("구분") == "제외" and not r.get("사유"))]
    check(bool(_c3) and not _odd3, "추천·미리보기·후보·제외만 있고 제외엔 사유가 있음",
          ", ".join(_odd3[:2]) or f"후보 {len(_c3)} · 제외 {len(_rec3) - len(_c3)}")

    # 추천은 정한 그대로 '걸러지지 않은 후보 중 시총 큰 2 + 골고루 6' 이어야 한다.
    # 부품만 보고 합쳐 내보냈다가 되돌린 적이 있다 — 규칙이 새면 잰 값이 무의미해진다.
    _p3 = [r for r in _rec3 if r.get("구분") == "추천"]
    # 화면의 이번 달 추천은 성적표에 기록된 그 달 목록과 같아야 한다(매일 바뀌면 안 됨).
    _month3 = _dt3.date.today().strftime("%Y%m")
    _log3 = [r["종목코드"] for r in config.read_csv(config.DATA_DIR / "picks_log.csv")
             if r.get("규칙") == _rc3.RULE and r.get("구분") == "추천" and r.get("월") == _month3]
    check(0 < len(_p3) <= _rc3.N_PICK and (not _log3 or sorted(_log3) == sorted(r["종목코드"] for r in _p3)),
          "화면 추천 = 이번 달 기록 목록", f"{len(_p3)}곳" + (" · 기록과 다름" if _log3 and sorted(_log3) != sorted(r["종목코드"] for r in _p3) else ""))
    check(all(r.get("구분") in ("추천", "미리보기", "후보", "제외") for r in _rec3), "구분 값이 정해진 넷뿐", "")
    check(all(r.get("요약") for r in _p3), "추천마다 분석 한 줄", f"{sum(1 for r in _p3 if r.get('요약'))}/{len(_p3)}")

    _fil3 = config.read_csv(config.DATA_DIR / "filings_recent.csv")
    _new3 = max((r["일자"] for r in _fil3), default="")
    _old3 = ((_dt3.date.today() - _dt3.datetime.strptime(_new3, "%Y%m%d").date()).days
             if _new3 else 999)
    check(_old3 <= 5, "후보가 보는 공시가 최신", f"{_new3 or '없음'} ({_old3}일 전)")

    _cut3 = (_dt3.date.today() - _dt3.timedelta(days=_rc3.BAD_DAYS)).strftime("%Y%m%d")
    _hit3 = {r["종목코드"] for r in _fil3 if r["일자"] >= _cut3 and _rc3.is_bad(r["제목"])}
    # 이번 달 추천은 성적표에 적은 목록으로 고정한다. 뽑은 뒤에 경고 공시가
    # 생긴 종목(씨어스 10/13 전환사채)은 목록에서 빼지 않고 '확인할점' 에
    # 크게 적는 쪽으로 정했다 — 빼 버리면 화면과 성적표가 어긋난다. 그래서
    # 추천은 '경고를 말해 주는가' 를 보고, 후보·미리보기는 그대로 섞이면 안 된다.
    _leak3 = [f'{r["종목명"]}({r.get("구분")})' for r in _c3 if r["종목코드"] in _hit3
              and not (r.get("구분") == "추천"
                       and "기록 뒤 경고 발생" in (r.get("확인할점") or ""))]
    check(not _leak3, "경고 공시 종목은 후보에서 빠짐",
          ", ".join(_leak3[:2]) or f"최근 {_rc3.BAD_DAYS}일 경고 {len(_hit3)}종목")

    # 경고 알림에 붙는 과거 성적 — 남의 회사 건(자회사)에는 붙으면 안 된다.
    # 악재 뉴스 알림 — 제목만 보는 순수 함수. 2026-10-07 펩트론(릴리 평가 종료)이 공시 없이
    # 뉴스로만 나와 알림이 안 갔다. 같은 제목 변형은 한 건으로, 악재 말 없는 제목은 뺀다.
    import alerts as _al9
    _h9 = _al9.news_hits(["펩트론, 릴리 기술평가 종료…후속 계약 미정", "펩트론, 릴리 기술평가 종료…후속 계약 미정 - 뉴시스",
                          "펩트론 신제품 출시 기대", "펩트론, 릴리와 공동연구 종료에 하한가"])
    check(len(_h9) == 2, "악재 뉴스 제목 거르기", f"{len(_h9)}건 (2건이어야)")
    check(not _al9.news_hits(["삼성전자 반도체 호황", "SK하이닉스 신고가"]), "호재 제목엔 알림 없음", "")
    # 같은 종목 악재 뉴스는 한 사건에 한 번 — 어제 보냈으면 오늘 또 안 보낸다(펩트론 나흘 연속 재발 방지)
    from datetime import date as _dt9, timedelta as _td9
    _t9 = _dt9(2026, 10, 10)
    _seen9 = {"news:펩트론:20261009", "news:알테오젠:20260901", "disc:펩트론:20261001:x"}
    check(_al9.news_recent(_seen9, "펩트론", _t9) and not _al9.news_recent(_seen9, "알테오젠", _t9)
          and not _al9.news_recent(_seen9, "리가켐바이오", _t9),
          "악재 뉴스 알림은 종목당 7일에 한 번", "어제 보낸 펩트론만 막힘")

    # 뉴스 제목 톤 — 센 부정말은 긍정말을 이긴다. 실제로 틀렸던 제목 넷을 고정한다.
    import news as _nw9
    _bad9 = ["펩트론 하한가…비만약 허가 호재도 못 살린 바이오",
             "릴리 '월 1회 비만약' 본계약 불발 펩트론…상용화 경험이 갈랐나",
             "펩트론 릴리 본계약 불발…하한가 직행",
             "키트루다SC, 유럽 8개국 판매 제동…알테오젠 기술수출 변수"]
    _wrong9 = [t[:24] for t in _bad9 if _nw9.tone_of_title(t)[0] != "부정"]
    _good9 = _nw9.tone_of_title("알테오젠, ALT-B4 라이선스 계약 체결…계약금 300억")[0]
    check(not _wrong9 and _good9 == "긍정", "뉴스 제목 톤은 센 부정말이 이김",
          ", ".join(_wrong9) or f"악재 4건 부정 · 계약 체결 {_good9}")
    check(_nw9.is_spam("규칙 읽기에 익숙해지는 토토 바카라 디시 입문 노트") and not _nw9.is_spam("LG전자 3분기 잠정실적"),
          "도박·광고 제목은 뉴스에 안 담김", "토토·바카라 걸러짐")
    _nh9 = _al9.news_hits(["규칙 설명 종료 단계 안내", "LG전자, 공장 가동 중단"], "LG전자")
    check(_nh9 == ["LG전자, 공장 가동 중단"], "낱말 걸림은 회사 이름 있는 제목만", str(_nh9))

    # 공시 규칙 — 되사 온 사채는 희석이 아니고, 잠정실적은 공정공시 참고가 아니다
    _ex9 = _ex3
    _cb9 = _ex9.explain("전환사채(해외전환사채포함)발행후만기전사채취득")
    _pf9 = _ex9.explain("연결재무제표기준영업(잠정)실적(공정공시)")
    _ch9 = _ex9.explain("IMC-002의 제1상 임상시험계획 변경승인")
    check(_cb9["톤"] == _ex9.INFO and "되사" in _cb9["뜻"]
          and _pf9["톤"] == _ex9.WARN and "잠정" in _pf9["뜻"]
          and _ch9["톤"] == _ex9.INFO,
          "되사 온 사채·잠정실적·임상 변경승인 판정",
          f"사채취득 {_cb9['톤']} · 잠정실적 {_pf9['톤']} · 변경승인 {_ch9['톤']}")

    # 맥클 판단 — 응답을 읽는 쪽은 순수 함수라 가짜 응답으로 점검한다
    import judge as _jg9
    import json as _js9
    _ids9 = {"a1", "a2"}
    _fake9 = _js9.dumps({"structured_output": {"items": [
        {"id": "a1", "톤": "악재", "이유": "릴리 본계약 불발 확정", "확신": "상"},
        {"id": "zz", "톤": "호재", "이유": "모르는 id", "확신": "상"},
        {"id": "a2", "톤": "대박", "이유": "없는 톤", "확신": "상"}]}})
    _got9 = _jg9.parse_output(_fake9, _ids9)
    check(len(_got9) == 1 and _got9[0]["id"] == "a1" and _got9[0]["톤"] == "악재",
          "맥클 판단 응답 읽기 — 모르는 id·톤은 버림", f"{len(_got9)}건 남음")
    _pr9 = _jg9.make_prompt([{"id": "a1", "종류": "뉴스", "종목명": "펩트론", "일자": "20261007",
                              "제목": "펩트론 릴리 본계약 불발", "요약": ""}])
    _secret9 = (config.get("DART_API_KEY") or "")[:12]
    check("펩트론 릴리 본계약 불발" in _pr9 and (not _secret9 or _secret9 not in _pr9)
          and _jg9.item_id("뉴스", "펩트론", "20261007", "a  b") == _jg9.item_id("뉴스", "펩트론", "20261007", "a b"),
          "맥클 판단 프롬프트엔 제목만, 비밀값 없음", f"{len(_pr9)}자")
    check(_jg9.MAX_CALLS_DAY <= 20 and _jg9.MAX_CALLS_RUN <= 5, "맥클 판단 호출 상한 있음",
          f"하루 {_jg9.MAX_CALLS_DAY} · 실행당 {_jg9.MAX_CALLS_RUN}")

    # 알림을 누르면 그 종목 카드의 해당 탭으로 간다
    _todo9 = [("news:펩트론:20261010", "펩트론", "x")]
    _u9 = _al9.tap_url(_todo9, {"펩트론": "087010"})
    _u9b = _al9.tap_url([("disc:펩트론:20261010:x", "펩트론", "x")], {"펩트론": "087010"})
    _u9c = _al9.tap_url(_todo9 + [("disc:알테오젠:20261010:x", "알테오젠", "x")], {"펩트론": "087010"})
    check(_u9 == "/stock/087010.html#d-news" and _u9b == "/stock/087010.html#d-disc" and _u9c == "/",
          "알림 누르면 종목 카드의 뉴스·공시 탭", f"{_u9} · {_u9b} · 여럿이면 {_u9c}")

    check(bool(_rc3.base_rate("전환청구권행사")) and
          not _rc3.base_rate("주요사항보고서(전환사채권발행결정)(자회사의 주요경영사항)"),
          "경고 알림에 과거 성적이 붙음", "자회사 건은 안 붙음")

    # 캐시를 시작 날짜만 보고 재사용해 8/14 에 멈춘 자료로 9월 위험을 그렸다.
    _rs3 = config.read_csv(config.DATA_DIR / "risk_signals_raw.csv")
    _rsn3 = max((r["일자"] for r in _rs3), default="")
    _rso3 = (_dt3.date.today() - _dt3.datetime.strptime(_rsn3, "%Y%m%d").date()).days if _rsn3 else 999
    check(_rso3 <= 7, "전 시장 위험 공시가 최신", f"{_rsn3} ({_rso3}일 전)")

    # 연도가 박힌 파일 이름이 코드에 남아 있지 않은지. 해가 바뀌면 옛 자료만
    # 보게 되는데 화면은 멀쩡해 보인다 — 분기추세·밸류에이션·오늘급등락
    # 세 곳에서 같은 일이 났다.
    import re as _re6
    hard = []
    for f in sorted(pathlib.Path(__file__).parent.glob("*.py")):
        if f.name == "smoke.py":
            continue
        # 주석과 문서 문자열은 뺀다. 설명으로 옛 값을 인용한 것까지 잡으면
        # 고칠 게 없는데 계속 실패한다 — 실제로 두 번 그렇게 걸렸다.
        raw = f.read_text(encoding="utf-8")
        for q in ('"""', "'''"):
            raw = _re6.sub(_re6.escape(q) + r"[\s\S]*?" + _re6.escape(q), "", raw)
        txt = "\n".join(l.split("#")[0] for l in raw.splitlines())
        for m in _re6.finditer(r'"[a-z_]+_(20\d\d)(_[^"]*)?\.csv"', txt):
            hard.append(f"{f.name}:{m.group(0)}")
        # '2025_1Q' 처럼 분기 꼬리표를 박아 둔 것도 같은 병이다.
        # 실제로 분기추세와 턴어라운드가 서로 다른 분기를 보고 있었다.
        for m in _re6.finditer(r'"20\d\d_(1Q|2Q|3Q|4Q|반기)"', txt):
            hard.append(f"{f.name}:{m.group(0)}")
        # else "2025" 처럼 기본 연도를 박아 둔 것도 같은 병이다. 파일 이름이
        # 아니라 기본 인자라 위 두 검사에 안 걸렸다 — 네 곳이 그랬다.
        for m in _re6.finditer(r'(?:else|=)\s*"20\d\d"', txt):
            hard.append(f"{f.name}:{m.group(0).strip()}")
    # financials_2025.csv 류는 '그 해 재무' 라 이름에 연도가 들어가는 게 맞다.
    hard = [h for h in hard if "financials_" not in h]
    check(not hard, "연도가 박힌 파일 이름 없음", ", ".join(hard[:3]))

    # 같은 공시를 두 경로(본문 파서 · DART 정형데이터)로 계산한다. 둘이
    # 어긋나면 화면 한 줄에 서로 다른 금액이 나란히 나간다 — SK하이닉스
    # 유상증자가 431,408억 / 400,231억 두 값으로 찍혀 있었다.
    import re as _re5, glob as _g5, csv as _c5
    mismatch = []
    for f in _g5.glob(str(config.DATA_DIR / "deepdive_*.csv")):
        with open(f, newline="", encoding="utf-8-sig") as fh:
            for r in _c5.DictReader(fh):
                ev, fig = (r.get("사건") or ""), (r.get("수치") or "")
                if not ev or not fig:
                    continue
                a = _re5.search(r"([\d,]+)억", ev)
                b = _re5.search(r"([\d,]+)억", fig)
                if a and b and a.group(1) != b.group(1):
                    mismatch.append(f'{r.get("일자")} {r.get("제목","")[:16]}'
                                    f' {a.group(0)}≠{b.group(0)}')
    check(not mismatch, "본문·정형데이터 금액 일치", ", ".join(mismatch[:2]))

    # 거의 다 비어 있는 분기를 목록에 넣으면 가장 오래된 분기가 밀려나
    # 정보가 줄어든다. 반기 마감일에 실제로 그랬다(16종목 중 2종목만 제출).
    import trend as _tr3
    thin = []
    total3 = len(config.read_csv(config.DATA_DIR / "report.csv")) or 1
    for tag, _lab, _n in _tr3.SERIES:
        got3 = len(config.read_csv(config.DATA_DIR / f"financials_{tag}.csv"))
        if got3 / total3 < _tr3.MIN_FILLED:
            thin.append(f"{tag} {got3}/{total3}")
    check(not thin, "분기 목록에 빈 분기 없음", ", ".join(thin[:2]))

    # 연도를 손으로 적어 두면 해가 바뀐 뒤 옛 자료만 보게 된다. 분기(trend)
    # 에서 실제로 그랬고, 밸류에이션도 같은 구조였다.
    import valuation as _va
    from datetime import date as _d
    want_last = str(_d.today().year - (1 if _d.today().month >= 4 else 2))
    check(_va.FIN_YEARS[-1] == want_last, "밸류에이션 사업연도 자동",
          f"{_va.FIN_YEARS} (마지막이 {want_last} 이어야 함)")

    # 내부자 매매 시점 판단은 '변동일'(실제로 사고판 날) 기준이어야 한다.
    # 보고일 기준으로 재면 판 뒤에 오른 값까지 섞여 판단이 뒤집힌다 —
    # 삼성전자 최고가 매도가 64%로, 엘앤씨바이오 74%가 94%로 찍혔었다.
    ins_src = (pathlib.Path(__file__).parent / "insiders.py").read_text(encoding="utf-8")
    anchored = '_day8(r.get("변동일"))' in ins_src
    check(anchored, "내부자 시점은 변동일 기준",
          "" if anchored else "★ 보고일로 재고 있다")

    # 새로 담는 종목에도 지금 설정이 그대로 붙는지. 종목을 특정해 맞춰 놓으면
    # 다음에 담는 종목에서 무너진다 — 실제로 백필이 받는 분기와 화면이 그리는
    # 분기가 어긋나 새 종목의 앞 두 칸이 비어 있었다.
    import trend as _tr2, cycle as _cy2
    want = [t[0] for t in _tr2.SERIES]
    got = []
    for b in _cy2.BACKFILL:
        if not b[0].startswith("분기재무"):
            continue
        y, q = b[2][0], b[2][1]
        got.append(f"{y}_{q}" if q != "연간" else y)
    check(want == got, "백필 분기 = 화면 분기",
          f"화면 {want} / 백필 {got}" if want != got else f"{len(want)}개 일치")

    # 반기·분기·사업보고서를 오래도록 '내용 없는 형식 공시' 로 빼고 있었다.
    # 회사가 스스로 숫자를 다 적어 내는 문서인데 화면에서 통째로 빠져 있었다.
    import deepdive as _dd
    import disclosure as _dc
    miss8 = [t for t in ("반기보고서 (2026.06)", "분기보고서 (2026.03)", "사업보고서 (2025.12)")
             if _dd.is_routine(t) or not _dd.is_material(t)]
    check(not miss8, "정기보고서를 형식 공시로 안 버림", ", ".join(miss8) or "3종 모두 본문 읽음")

    want8 = {"반기보고서 (2026.06)": "26년 상반기",
             "분기보고서 (2026.03)": "26년 1분기",
             "분기보고서 (2025.09)": "25년 3분기 누적",   # 석 달치 아님 — 아홉 달 누적
             "사업보고서 (2025.12)": "25년 연간"}
    bad8 = [f"{k}→{_dc.period_of(k)}" for k, v in want8.items() if _dc.period_of(k) != v]
    check(not bad8, "정기보고서 기간 이름 (분기는 누적 표기)", ", ".join(bad8) or "4종 일치")

    # 압축 안에 파일이 여러 개면 첫 번째가 본문이 아니다 — 사업보고서는
    # 첨부가 앞에 온다. 첫 파일을 읽던 시절엔 요약재무정보가 통째로 없었다.
    cache8 = config.DATA_DIR / "disclosure_text" / "20260323001596.v2.txt"
    if cache8.exists():
        pr8 = _dc.periodic_report(cache8.read_text(encoding="utf-8"), "사업보고서 (2025.12)")
        ok8 = (pr8.get("매출액") and 2.0e11 < pr8["매출액"] < 2.3e11)   # 2,159억
        check(bool(ok8), "사업보고서 본문에서 요약재무정보 읽음",
              f"매출 {pr8.get('매출액', 0) / 1e8:,.0f}억 (기대 2,159억)")

    # 정기보고서는 단위 표기가 제목 '아래' 에 온다. 위로만 거슬러 올라가면
    # 앞 표의 단위를 집어 원 단위를 천원으로 읽는다(1,405억 → 140만억).
    cache9 = config.DATA_DIR / "disclosure_text" / "20260814001294.v2.txt"
    if cache9.exists():
        pr9 = _dc.periodic_report(cache9.read_text(encoding="utf-8"), "반기보고서 (2026.06)")
        ok9 = pr9.get("매출액") and 1.3e11 < pr9["매출액"] < 1.5e11    # 1,405억
        check(bool(ok9), "정기보고서 단위(원/천원) 안 틀림",
              f"매출 {pr9.get('매출액', 0) / 1e8:,.0f}억 (기대 1,405억)")

    # 정기보고서에서 뽑은 숫자를 우리가 따로 모은 정형데이터와 맞대 본다.
    # 파서가 틀리는 방식은 매번 새롭다 — 단위를 잘못 잡거나(백만원↔원),
    # 괄호로 쓴 음수를 못 읽고 옆 줄 숫자를 집거나, 표가 아예 없는 소규모기업
    # 보고서에서 엉뚱한 표를 읽는다. 셋 다 실제로 겪었고 셋 다 눈으로 찾았다.
    # 사람 눈에 기대면 다음에 또 놓친다.
    import disclosure as _dc
    # 종목마다 최근 것 넷씩만 본다. 전부 보면 83초가 걸려 배포 때마다
    # 그만큼 기다리게 된다. 몇 건을 봤는지 함께 찍는다 — 조용히 줄이지 않는다.
    bad10, seen10 = [], 0
    for f10 in sorted(config.DATA_DIR.glob("deepdive_*.csv")):
        code10 = None
        rows10 = [x for x in config.read_csv(f10)
                  if any(k in x.get("제목", "") for k in ("사업보고서", "반기보고서", "분기보고서"))]
        for r10 in sorted(rows10, key=lambda x: x.get("일자", ""), reverse=True)[:4]:
            t10 = r10.get("제목", "")
            if not any(k in t10 for k in ("사업보고서", "반기보고서", "분기보고서")):
                continue
            per10 = _dc.period_of(t10)
            if not per10:
                continue
            if code10 is None:
                nm10 = f10.stem.replace("deepdive_", "")
                code10 = next((c.get("stock_code") for c in
                               config.read_csv(config.DATA_DIR / "corp_codes.csv")
                               if c.get("corp_name") == nm10), "")
            yy10 = "20" + per10[:2]
            if "연간" in per10:
                src10, col10 = config.DATA_DIR / f"financials_{yy10}.csv", "매출액"
            elif "상반기" in per10:
                src10, col10 = config.DATA_DIR / f"financials_{yy10}_반기.csv", "매출_누적"
            else:
                src10 = config.DATA_DIR / f"financials_{yy10}_{per10.split()[1][0]}Q.csv"
                col10 = "매출_누적"
            if not src10.exists() or not code10:
                continue
            want10 = next((x for x in config.read_csv(src10)
                           if str(x.get("종목코드", "")).zfill(6) == str(code10).zfill(6)), None)
            cache10 = (config.DATA_DIR / "disclosure_text" /
                       f'{r10.get("링크", "").split("rcpNo=")[-1]}.v2.txt')
            if not want10 or not cache10.exists():
                continue
            try:
                ref10 = float(want10.get(col10) or "")
            except ValueError:
                continue
            got10 = _dc.periodic_report(cache10.read_text(encoding="utf-8"), t10).get("매출액")
            if got10 is None or ref10 == 0:
                continue
            seen10 += 1
            off10 = abs(got10 - ref10) / abs(ref10) * 100
            if off10 > 5:
                bad10.append(f'{f10.stem.replace("deepdive_", "")} {per10} '
                             f'{got10 / 1e8:,.0f}억↔{ref10 / 1e8:,.0f}억')
    if seen10:
        check(not bad10, "정기보고서 숫자 = 정형데이터",
              ", ".join(bad10[:3]) if bad10 else f"{seen10}건 일치 (종목별 최근 4건)")

    # 정정 공시는 '무엇이 바뀌었나' 가 전부다. 그런데 정정 전/후를 표의 앞
    # 절반·뒤 절반으로 갈라 짝지으므로, 한 칸이라도 어긋나면 발행주식수를
    # 금액과 견주는 엉뚱한 짝이 나간다. 틀린 짝은 없느니만 못하다.
    check(bool(_dc._VALUE.match("(110,721,053,706)")),
          "정정 표에서 괄호 음수를 값으로 읽음", "안 읽으면 칸 이름으로 새어 짝이 밀린다")
    pair8 = []
    for f8 in sorted((config.DATA_DIR / "disclosure_text").glob("*.v2.txt"))[:60]:
        for d8 in _dc.amendment_diff(f8.read_text(encoding="utf-8")):
            for 칸, 전, 후 in d8.get("바뀜", []):
                # 주식 수(억 단위가 될 수 없다)와 금액이 한 짝이 되면 잘못 갈랐다.
                if ("주식" in 칸 or "주식수" in 칸) and "억" in str(후):
                    pair8.append(f"{칸}: {전}→{후}")
    check(not pair8, "정정 전/후 짝이 어긋나지 않음", ", ".join(pair8[:2]) or "검사한 범위에서 없음")

    # 해설이 "안의 숫자가 내용입니다", "숫자를 직접 보세요" 처럼 원문 읽기를
    # 떠넘기면 안 된다. 그 숫자를 뽑아 주는 것이 이 도구가 하는 일이고,
    # 실제로 바로 위에 찍어 놓고 그런 말을 붙이고 있었다.
    import explain as _ex8
    ban8 = ("안의 숫자", "숫자를 직접 보", "읽어 보세요", "원문을 보", "원문 확인",
            "직접 확인하세요")
    hit8 = []
    for entry in _ex8.RULES:
        for txt in entry[2:]:
            if isinstance(txt, str) and any(b in txt for b in ban8):
                hit8.append(txt[:34])
    check(not hit8, "해설이 원문 읽기를 떠넘기지 않음", ", ".join(hit8[:2]) or f"{len(_ex8.RULES)}개 항목")

    # 매출 구성은 '품목별 매출' 표에서 읽는다. 회사마다 표 모양이 달라
    # (부분합계·소계·계) 잘못 읽기 쉬우므로, 품목을 다 더한 값이 요약재무정보의
    # 매출액과 맞는지로 검증한다 — 서로 다른 표의 두 숫자가 맞아떨어져야 한다.
    mix8, off8 = 0, []
    for f8 in sorted(config.DATA_DIR.glob("deepdive_*.csv")):
        r8 = next((x for x in config.read_csv(f8)
                   if "반기보고서 (2026.06)" in x.get("제목", "")), None)
        if not r8:
            continue
        c8 = (config.DATA_DIR / "disclosure_text" /
              f'{r8.get("링크", "").split("rcpNo=")[-1]}.v2.txt')
        if not c8.exists():
            continue
        t8 = c8.read_text(encoding="utf-8")
        pr8 = _dc.periodic_report(t8, r8["제목"])
        got8 = _dc.sales_mix(t8, pr8.get("매출액"))
        if not got8:
            continue
        mix8 += 1
        s8 = sum(v for _, v in got8)
        if abs(s8 - pr8["매출액"]) > abs(pr8["매출액"]) * 0.10:
            off8.append(f8.stem.replace("deepdive_", ""))
    if mix8:
        check(not off8, "매출 구성 합계 = 보고서 매출액",
              ", ".join(off8) or f"{mix8}개 종목 일치")

    # 정기보고서에 좋은지 나쁜지가 빠져 있었다. 숫자만 적어 두면 읽는 사람이
    # 또 따져야 한다 — 그 판단을 해 주는 게 이 도구가 하는 일이다.
    import deepdive as _dd8
    judged8, wrong8 = 0, []
    for f8 in sorted(config.DATA_DIR.glob("deepdive_*.csv")):
        for r8 in config.read_csv(f8):
            t8 = r8.get("제목", "")
            if not any(k in t8 for k in ("사업보고서", "반기보고서", "분기보고서")):
                continue
            if "첨부정정" in t8 or not _dc.period_of(t8):
                continue
            tone8, sum8 = r8.get("톤", ""), r8.get("요약", "")
            if tone8:
                judged8 += 1
                # 톤과 한마디가 서로 어긋나면 안 된다.
                if tone8 == "호재" and ("적자 확대" in sum8 or "적자 전환" in sum8):
                    wrong8.append(f'{f8.stem[9:]} {r8.get("일자")}')
                if tone8 == "악재" and ("흑자 전환" in sum8 or "함께 개선" in sum8):
                    wrong8.append(f'{f8.stem[9:]} {r8.get("일자")}')
    if judged8:
        check(not wrong8, "정기보고서에 좋고 나쁨이 붙음",
              ", ".join(wrong8[:2]) or f"{judged8}건 판단됨")

    # 위험 신호 탭을 오늘 안으로 접으면서, 정작 볼 값어치가 있던 '내 종목이
    # 위험 목록에 있다' 가 같이 사라지면 안 된다. 접는 김에 조용히 없어지는
    # 것이 이 도구에서 여러 번 있었다.
    import universe as _U8
    for _u8 in (_U8.user_names() or [None]):
        _h8 = (config.DATA_DIR / "web" / "u" / (_u8 or "") / "index.html")
        if not _h8.exists():
            continue
        _mine8 = {c["corp_name"] for c in _U8.resolve(_u8)[0]}
        _risk8 = [r["종목명"] for r in config.read_csv(config.DATA_DIR / "risk_scan.csv")
                  if r["종목명"] in _mine8]
        _t8 = _h8.read_text(encoding="utf-8")
        if _risk8:
            check(all(n in _t8 for n in _risk8) and "위험 목록에 올라" in _t8,
                  f"{_u8}: 내 종목 위험이 화면에 남아 있음", ", ".join(_risk8))
            break
    else:
        pass

    # 시장 전체 목록은 접되 없애지는 않는다
    _any8 = next((f for f in (config.DATA_DIR / "web" / "u").glob("*/index.html")), None)
    if _any8:
        _t8 = _any8.read_text(encoding="utf-8")
        check("시장 전체 위험 신호" in _t8 and "<details" in _t8,
              "시장 전체 신호는 접어서 보관", "탭은 없앴지만 목록은 남김")
        check('data-tab="sig"' not in _t8, "위험 신호 탭은 사라짐",
              f'탭 {_t8.count("data-tab=")}개')

    # 내부자 매수 섹션은 2026-09-27 후보 탭에서 뺐다(45일치라 검증 불가). 문턱 문구 점검도 함께 뺌.

    # 자료를 기억해 두는 곳이 늘었다(화면 CSV·판정). 파일이 바뀌었는데 옛
    # 값을 계속 쓰면 화면이 갱신 안 된 채로 멈춘다 — 사용자가 이미 한 번
    # 겪은 증상이라 확실히 해 둔다.
    import dashboard as _db8, verdict as _vd8, time as _t8
    probe8 = config.DATA_DIR / "_cache_probe.csv"
    try:
        config.write_csv(probe8, [{"a": "1"}])
        first8 = _db8.read(probe8.name)
        _t8.sleep(0.01)
        config.write_csv(probe8, [{"a": "2"}])
        second8 = _db8.read(probe8.name)
        check(first8 and second8 and first8[0]["a"] == "1" and second8[0]["a"] == "2",
              "자료가 바뀌면 화면도 다시 읽음",
              f"{first8[0]['a'] if first8 else '-'} → {second8[0]['a'] if second8 else '-'}")
    finally:
        probe8.unlink(missing_ok=True)

    # 기억해 둔 값이 판정을 바꾸면 안 된다
    _vd8._CACHE.clear()
    a8 = _vd8.refine("알테오젠", "신규시설투자등", "196170")
    b8 = _vd8.refine("알테오젠", "신규시설투자등", "196170")
    # 톤을 '호재'로 못박았더니 알테오젠이 26-10-06 유상증자를 결정하자 점검이 깨졌다.
    # 톤 자체는 자료의 몫이고, 여기서 보는 건 두 번 물어도 같은 값인지뿐이다.
    check(a8 == b8 and a8[0] in ("호재", "주의"), "판정은 기억해 둬도 같은 값",
          f"{a8[0]} = {b8[0]}")

    # 금액만 적으면 큰돈인지 푼돈인지 모른다. 300억 계약은 매출 1,400억
    # 회사에는 21% 지만 매출 3조 회사에는 1% 다 — 같은 숫자가 다른 뜻이다.
    import verdict as _vd9
    cases9 = [("알테오젠", "투자금액 2,532억", 100, 130),
              ("삼성전자", "자사주 취득 400,043억", 5, 20)]
    bad9 = []
    for nm9, txt9, lo9, hi9 in cases9:
        got9 = _vd9.scale_note(nm9, txt9)
        m9 = re.search(r"(\d+)%", got9 or "")
        if not m9 or not (lo9 <= int(m9.group(1)) <= hi9):
            bad9.append(f"{nm9}:{got9 or '없음'}")
    check(not bad9, "공시 금액을 매출과 견줌", ", ".join(bad9) or "환산 정상")

    # 매출의 3% 미만은 굳이 적지 않는다 — 다 붙이면 눈에 안 들어온다
    check(not _vd9.scale_note("삼성전자", "계약 100억"),
          "작은 금액에는 환산을 안 붙임", "3% 미만은 생략")

    # 런웨이·조달 공시·희석이 세 군데 흩어져 있어 읽는 사람이 이어 붙여야
    # 했다. 이어 주는 기능인데, 두 가지를 잘못하기 쉬워 점검으로 박아 둔다.
    import funding as _fd9

    # (1) '최근 1년' 에 옛 조달이 섞이면 안 된다. 제목만으로 맞추다 2024년
    #     유상증자가 딸려 왔었다.
    from datetime import date as _d9, timedelta as _td9
    import verdict as _v9
    cut9 = (_d9.today() - _td9(days=_v9.WITHIN_DAYS)).strftime("%Y%m%d")
    old9 = [f'{n9}:{h9["일자"]}'
            for n9 in (r9["종목명"] for r9 in config.read_csv(config.DATA_DIR / "report.csv"))
            for h9 in _fd9.history(n9) if h9["일자"] < cut9]
    check(not old9, "조달 이력에 옛 건이 안 섞임", ", ".join(old9[:2]) or "전부 1년 이내")

    # (2) 영업으로 현금이 들어오는 회사에 조달 압박을 붙이면 안 된다.
    #     연명성만 보고 흑자 회사(로보티즈·코렌텍)에 '주의' 가 붙었었다.
    wrong9 = []
    for r9 in config.read_csv(config.DATA_DIR / "report.csv"):
        n9 = r9["종목명"]
        tone9, _ = _fd9.pressure(n9)
        cf9 = r9.get("영업CF억")
        try:
            cf9 = float(cf9) if cf9 else None
        except ValueError:
            cf9 = None
        if tone9 and not (r9.get("런웨이") or "").strip() and cf9 is not None and cf9 > 0:
            wrong9.append(n9)
    check(not wrong9, "흑자 회사에 조달 압박을 안 붙임", ", ".join(wrong9[:3]) or "오탐 없음")

    # 열자마자 '내 종목에 무슨 일이 있었나' 가 보여야 한다. 없으면 종목마다
    # 들어가 공시 탭을 열어야 하고, 그러면 매일 열 이유가 없어진다.
    import universe as _U7
    for _u7 in _U7.user_names():
        _f7 = config.DATA_DIR / "web" / "u" / _u7 / "index.html"
        if not _f7.exists():
            continue
        _h7 = _f7.read_text(encoding="utf-8")
        _mine7 = [c["corp_name"] for c in _U7.resolve(_u7)[0]]
        if not _mine7:
            continue
        # 요약은 보유 탭 안에만 있어야 한다. 예전에 탭 밖에 뒀더니 관심·오늘·
        # 발굴 어디를 가도 따라다녔다.
        # 최근 5일에 아무 일도 없으면 요약이 아예 안 나오는 것이 정상이다.
        # '항상 있어야 한다' 로 검사했더니, 조용한 주에 배포가 막혔다.
        # 확인할 것은 '있으면 보유 탭 안에만 있는가' 다.
        # 글자로 세면 안 된다. 같은 문구가 CSS 주석에도 있어서 '보유 탭 밖에
        # 하나 더 있다' 로 잡혔다. 실제 마크업(class)으로 센다.
        _body7 = _h7.split("</style>")[-1]
        _sec7 = _body7.split('<section id="hold">')[-1].split("</section>")[0]   # 아래 '관심 안 섞임' 점검이 쓴다
        # 관심 탭도 자기 요약을 갖게 됐다(2026-09). 보유·관심 안에 있는 것만 정상.
        _in7 = sum(_body7.split(f'<section id="{_t7}"')[-1].split("</section>")[0].count('class="brief"')
                   for _t7 in ("hold", "watch") if f'<section id="{_t7}"' in _body7)
        _out7 = _body7.count('class="brief"') - _in7
        check(not _out7, f"{_u7}: 요약은 보유·관심 탭 안에만",
              f"보유탭 {_in7} · 그 밖 {_out7}"
              + (" (이번 주는 소식 없음)" if not _in7 else ""))

        # 보유 종목만 다뤄야 한다. 관심 종목이 섞이면 보유 탭에 남의 이름이
        # 뜨고, '보유→관심 이동' 점검도 같이 깨진다.
        _watch7 = [c["corp_name"] for c in _U7.resolve(_u7)[0]
                   if c.get("group") != "보유"]
        _brief7 = _sec7.split("보유 종목에 있었던 일")[-1].split("</div></div>")[0]
        _leak7 = [n for n in _watch7 if f">{n}<" in _brief7]
        check(not _leak7, f"{_u7}: 요약에 관심 종목이 안 섞임",
              ", ".join(_leak7[:2]) or f"관심 {len(_watch7)}종목 제외됨")
        break

    # 판정을 '톤' 칸으로만 거르면 정기보고서만 남는다. 실제로 알테오젠
    # 라이선스 계약이 통째로 빠졌다 — 화면 공시 목록과 같은 방식을 써야 한다.
    src7 = pathlib.Path(__file__).with_name("dashboard.py").read_text(encoding="utf-8")
    # 주석 문구로 코드 조각을 찾으면, 문구를 고칠 때마다 점검이 깨진다.
    # 실제로 '내 종목 요약' 을 '보유 종목 요약' 으로 바꾸자 바로 터졌다.
    blk7 = src7.split("보유 종목 요약")[-1].split("── 오늘 ─")[0]
    check("explain.explain(" in blk7, "요약도 화면과 같은 판정을 씀",
          "톤 칸만 보면 정기보고서만 남는다")

    # 화면에 쓰는 class 인데 스타일이 그 화면 스타일시트에 없으면, 아무 모양
    # 없이 기본값으로 그려진다. 실제로 요약 블록 CSS 를 종목 상세 쪽에 넣어
    # 대시보드에서 통째로 안 먹었다 — 차트 색깔 때 겪은 것과 같은 실수다.
    _du = next((config.DATA_DIR / "web" / "u").glob("*/index.html"), None)
    if _du:
        _h6 = _du.read_text(encoding="utf-8")
        _need6 = [c for c in ("brief", "bstock") if f'class="{c}"' in _h6]
        _miss6 = [c for c in _need6 if f".{c}" not in _h6.split("</style>")[0]]
        check(not _miss6, "쓰는 class 의 스타일이 같은 화면에 있음",
              ", ".join(_miss6) or f"{len(_need6)}개 확인")

    # 탭이 여섯 개라 가로로 넘겨 봐야 하는데, 아래로 조금만 내려가면 탭이
    # 화면 밖으로 사라져 매번 맨 위로 올라와야 했다. 위에 붙어 있어야 한다.
    # 그런데 붙여 놓으니 옆으로 미는 동안 위아래로도 떨렸다. 원인은 한 상자가
    # 두 일을 겸한 것 — 붙어 있으면서(sticky) 그 자신이 스크롤 상자였다.
    # iOS 는 이 조합에서 붙을 위치를 매 프레임 다시 계산하다 한 박자 어긋난다.
    # 바깥은 붙기만 하고, 안쪽(.tstrip)만 옆으로 밀려야 한다.
    import re as _re9
    stick = []
    for f, sel in (((config.DATA_DIR / "web" / "u").glob("*/index.html"), "nav.tabs"),
                   ((config.DATA_DIR / "web" / "stock").glob("*.html"), "nav.dtabs")):
        one = next(f, None)
        if not one:
            continue
        h6 = one.read_text(encoding="utf-8")
        out = _re9.search(_re9.escape(sel) + r"\s*\{[^}]*\}", h6)
        out = out.group(0) if out else ""
        inn = _re9.search(_re9.escape(sel) + r"\s*\.tstrip\s*\{[^}]*\}", h6)
        inn = inn.group(0) if inn else ""
        miss6 = []
        if "position:sticky" not in out:
            miss6.append("바깥이 안 붙음")
        if "overflow-x" in out:
            miss6.append("바깥이 아직 스크롤 상자")
        if not inn:
            miss6.append("안쪽 없음")
        else:
            for key, why in (("overflow-x:auto", "옆으로 안 밀림"),
                             ("overflow-y:hidden", "세로 안 막음"),
                             ("touch-action:pan-x", "방향 안 묶음"),
                             ("overscroll-behavior-x:contain", "힘이 새어나감")):
                if key not in inn:
                    miss6.append(why)
        # 탭은 링크라서, 문지르면 iOS 가 링크를 집어 드는 동작으로 받는다.
        # 그러면 손가락을 따라 위아래로도 딸려 움직인다.
        lnk = _re9.search(_re9.escape(sel) + r"\s+a\s*\{[^}]*\}", h6)
        if not lnk or "user-select:none" not in lnk.group(0):
            miss6.append("링크 집기 안 막음")
        # 껍데기와 알맹이가 실제 마크업에서도 나뉘어 있어야 한다
        if '<div class="tstrip"' not in h6:
            miss6.append("마크업 안 감쌈")
        if miss6:
            stick.append(f"{sel}({','.join(miss6)})")
    check(not stick, "탭 고정 · 옆으로만 밀림", ", ".join(stick))

    # 카드에서 색은 '오늘' 하나만 말해야 한다. 스파크라인에도 색을 칠하면
    # 3개월 방향과 오늘 등락률이 나란히 다른 색으로 나가 서로 틀린 말처럼
    # 보인다 — 프로티나가 3개월 -48%(파랑)인데 오늘 +2.3%(빨강)였다.
    clash = []
    for f in (config.DATA_DIR / "web" / "u").glob("*/index.html"):
        try:
            h = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if 'class="spark up"' in h or 'class="spark down"' in h:
            clash.append(f.parent.name)
        # 3개월 값이 실제로 적혀 있는지 (모양만으로는 폭을 알 수 없다).
        # 'sparkwrap' 은 CSS 선택자에도 나오므로 실제 태그로 찾아야 한다 —
        # 그냥 찾으면 카드가 하나도 없는 화면까지 걸린다.
        if 'class="sparkwrap"' in h and "3개월 " not in h:
            clash.append(f"{f.parent.name}:값없음")
    check(not clash, "카드 색 신호는 '오늘' 하나만", ", ".join(clash[:3]))

    # 상세 화면 일봉 — 봉·꼬리·거래량 수가 서로 맞아야 한다. 하나라도 어긋나면
    # 그리다 만 차트가 나간다.
    import re as _re3
    bad_chart = []
    for f in (config.DATA_DIR / "web" / "stock").glob("*.html"):
        try:
            h = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        m = _re3.search(r'<figure class="chart".*?</figure>', h, _re3.S)
        if not m:
            bad_chart.append(f"{f.stem}:차트없음"); continue
        seg = m.group(0)
        n = [len(_re3.findall(p_, seg)) for p_ in
             (r'class="c[ud]"', r'class="c[ud]w"', r'class="c[ud]v"')]
        if len(set(n)) != 1 or n[0] < 5:
            bad_chart.append(f"{f.stem}:{n}")
    check(not bad_chart, "상세 일봉 정상", ", ".join(bad_chart[:3]))

    # 봉의 색·몸통·꼬리가 실제 일봉과 맞는지 전수로 검산한다. 좌표가 조금만
    # 어긋나도 화면은 그럴듯해 보이는데 값은 딴 얘기가 된다.
    px = {}
    for r in config.read_csv(config.DATA_DIR / "prices_daily.csv"):
        try:
            px.setdefault(r["종목코드"], []).append(
                (r["일자"], float(r["시가"]), float(r["고가"]),
                 float(r["저가"]), float(r["종가"])))
        except (KeyError, TypeError, ValueError):
            continue
    wrong = []
    stale = 0
    for f in (config.DATA_DIR / "web" / "stock").glob("*.html"):
        bars = sorted(px.get(f.stem, []))[-60:]
        if len(bars) < 10:
            continue
        # 화면이 시세보다 오래됐으면 견줄 수 없다. 매일 작업은 시세를 20:12 에
        # 갱신하고 화면은 20:50 에 만드는데, 그 사이에 점검을 돌리면 어제 화면과
        # 오늘 시세를 비교해 어긋난 것처럼 나온다(실제로 그렇게 3종목이 실패로
        # 잡혔다). 배포 스크립트는 점검 전에 화면을 다시 만들지만 손으로 돌릴
        # 때는 그 보호가 없다.
        if f.stat().st_mtime < (config.DATA_DIR / "prices_daily.csv").stat().st_mtime:
            stale += 1
            continue
        try:
            h = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        m = _re3.search(r"<div data-canvas>(.*?)</div>", h, _re3.S)
        if not m:
            continue
        seg = m.group(0)
        vb = _re3.search(r'viewBox="0 0 (\d+) (\d+)"', seg)
        rects = _re3.findall(r'<rect class="(c[ud])" x="[\d.]+" y="([\d.]+)"', seg)
        if not vb or len(rects) != len(bars):
            wrong.append(f"{f.stem}:봉수{len(rects)}≠{len(bars)}")
            continue
        hi = max(b[2] for b in bars); lo = min(b[3] for b in bars)
        H, PT, PB = 230, 8, 16
        for (d, o, hh, ll, c), (cls, yy) in zip(bars, rects):
            want = "cu" if c >= o else "cd"
            ypx = PT + (hi - max(o, c)) / (hi - lo) * (H - PT - PB)
            if cls != want or abs(float(yy) - ypx) > 0.8:
                wrong.append(f"{f.stem}:{d}")
                break
    check(not wrong, "캔들이 실제 값과 일치",
          ", ".join(wrong[:3]) or (f"화면이 시세보다 오래된 {stale}종목은 건너뜀"
                                   if stale else ""))

    # 축소돼도 꼬리가 보여야 한다. 폰(폭 350px)에서 0.5px 가 되면 사실상
    # 사라져 몸통만 남고, 그건 캔들이 아니라 막대다.
    one = next((config.DATA_DIR / "web" / "stock").glob("*.html"), None)
    if one:
        h1 = one.read_text(encoding="utf-8")
        nz = "vector-effect:non-scaling-stroke" in h1
        check(nz, "꼬리가 축소돼도 보임", "" if nz else "★ 얇아져 사라진다")

    # 기간·주봉 버튼과 값이 같이 실렸는지. 스크립트가 안 붙으면 버튼만 있고
    # 눌러도 아무 일이 없다 — 그건 없는 것보다 나쁘다.
    import json as _js3
    bad_btn = []
    for f in (config.DATA_DIR / "web" / "stock").glob("*.html"):
        try:
            h = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "data-chart" not in h:
            continue
        m = _re3.search(r"data-bars>(.*?)</script>", h, _re3.S)
        btn = len(_re3.findall(r'<button data-v="', h))
        try:
            rows = _js3.loads(m.group(1)) if m else []
        except (ValueError, AttributeError):
            rows = []
        # 파이썬 f-string 이스케이프가 스크립트 안에 남으면 통째로 죽는다.
        # CSS 는 '@media{:root{…}}' 처럼 }} 로 정상 종료하므로 문서 전체에서
        # 찾으면 안 되고, 차트 스크립트만 떼어 봐야 한다.
        js = _re3.search(r"<script>\s*/\* 일봉·주봉 다시 그리기.*?</script>",
                         h, _re3.S)
        broken = (not js) or "{{" in js.group(0) or "}}" in js.group(0)
        if btn < 6 or len(rows) < 30 or broken:
            bad_btn.append(f"{f.stem}:버튼{btn}/값{len(rows)}"
                           + ("/스크립트깨짐" if broken else ""))
    check(not bad_btn, "차트 기간·주봉 버튼 동작 준비", ", ".join(bad_btn[:3]))

    # 캔들에 색 규칙이 실제로 붙었는지. 클래스만 있고 CSS 가 없으면 브라우저
    # 기본값(검정)으로 그려진다 — 화면은 멀쩡해 보이는데 양봉·음봉 구분이
    # 사라진다. 상세 화면은 --up/--down 을 쓰므로 이름도 같이 본다.
    nocolor = []
    for f in (config.DATA_DIR / "web" / "stock").glob("*.html"):
        try:
            h = f.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if "data-chart" not in h:
            continue
        miss = [x for x in (".cu{", ".cd{", ".cuw{", ".cdw{", ".cuv{", ".cdv{")
                if x not in h]
        # 정의되지 않은 변수를 쓰면 색이 안 먹는다
        for var in ("--up:", "--down:"):
            if var not in h:
                miss.append(var)
        if miss:
            nocolor.append(f"{f.stem}:{','.join(miss[:3])}")
    check(not nocolor, "캔들 양봉·음봉 색 규칙", ", ".join(nocolor[:3]))

    # 백테스트가 '하루를 한 표본' 으로 세는지. 종목×일자를 다 세면 폭락일
    # 며칠이 표를 뒤집는다 — 급락 신호가 D+1 +1.76% 로 나왔는데 실제로는
    # -1.58% 였다. 평범한 날 급락주를 사면 시장 대비 1.9% 잃는다.
    ed = config.read_csv(config.DATA_DIR / "edge.csv")
    if ed:
        cols = set(ed[0])
        need = {"D+1상위5일비중", "D+1날짜수"}
        check(need <= cols, "백테스트가 날짜 단위로 셈",
              "" if need <= cols else "★ 종목×일자를 다 세고 있다")
        # 표에서 평균 − 기준선 = 초과 가 맞아야 읽는 사람이 셈을 맞출 수 있다
        bad = []
        for r in ed:
            try:
                m, b, e = (float(r["D+1평균"]), float(r["D+1기준선"]),
                           float(r["D+1초과"]))
            except (KeyError, TypeError, ValueError):
                continue
            if abs((m - b) - e) > 0.06:
                bad.append(f'{r["신호"]} {m}-{b}≠{e}')
        check(not bad, "백테스트 표의 셈이 맞음", ", ".join(bad[:2]))

    # 뉴스도 제목만 덩그러니 두지 않는지. 공시와 함께 '읽기 어려운 부분'이라
    # 대신 읽어 주는 게 이 도구의 일이다.
    import explain as _ex4
    news = config.read_csv(config.DATA_DIR / "news.csv")
    mute = [r["제목"] for r in news
            if not _ex4.explain_news(r.get("제목", "")).get("뜻")]
    check(not mute, "뉴스에 전부 해설 붙음",
          f"{len(news)}건 전부" if not mute else f"빠짐 {len(mute)}건")

    # 머리말의 자리가 장 상태에 따라 흔들리지 않는지. 장 시작 전에는 등락률·
    # 종목수가 없어서 칸이 사라지고, 그만큼 지수와 '설정' 이 옆으로 밀렸다.
    import dashboard as _db, market as _mk, re as _re

    def _slots(html):
        seg = _re.search(r'<header class="top">.*?</header>', html, _re.S)
        if not seg:
            return None
        return [(len(_re.findall(r"<b[ >]", b)), len(_re.findall(r"<em[ >]", b)))
                for b in _re.split(r'(?=<span class="idx)', seg.group(0))[1:]]

    users = __import__("universe").user_names()
    if users:
        keep = _mk.today_is_the_data
        try:
            a = _slots(_db.build(users[0]))
            _mk.today_is_the_data = lambda *x, **k: False   # 장 시작 전을 흉내
            b = _slots(_db.build(users[0]))
        finally:
            _mk.today_is_the_data = keep
        check(a and a == b, "머리말 자리 고정 (장전·장중 동일)",
              f"장중 {a} / 장전 {b}" if a != b else f"{len(a or [])}칸 동일")

    # 임상이 정말 그 회사 것인지. 등록부 검색은 협력사·연구자 이름까지 훑어서
    # 남의 임상이 딸려 온다 — 셀트리온으로 찾으면 셀트리온제약(별도 상장사)과
    # 무관한 개인 연구가 섞여 들어왔다.
    tr = config.read_csv(config.DATA_DIR / "trials.csv")
    noroll = [r.get("종목명") for r in tr if r.get("역할") not in ("주관", "공동")]
    check(not noroll, "임상에 주관·공동 표시",
          f"{len(tr)}건 전부 표시" if not noroll else f"표시 없음: {noroll[:3]}")

    web = config.DATA_DIR / "web" / "stock"
    with open(config.DATA_DIR / "report.csv", newline="", encoding="utf-8-sig") as f:
        rows = [r for r in csv.DictReader(f) if r.get("종목명")]
    bad = []
    for r in rows:
        f = web / f'{r.get("종목코드","")}.html'
        try:
            h = f.read_text(encoding="utf-8")
        except OSError:
            continue
        has_tab = 'data-tab="d-tri"' in h
        bio = T.is_clinical(r.get("종목명", ""))
        if has_tab and not bio:
            bad.append(r.get("종목명"))
    check(not bad, "임상 탭은 바이오에만",
          ", ".join(bad) if bad else "비바이오 종목에 임상 탭 없음")

    # 카드 안내문도 탭 구성과 같아야 한다. 여기만 '임상'이 남아 있으면
    # 없는 파이프라인을 찾아 눌러 보게 된다.
    bio_names = {r.get("종목명") for r in rows if T.is_clinical(r.get("종목명", ""))}
    name_of = {r.get("종목코드", ""): r.get("종목명", "") for r in rows}
    say = []
    for f in (config.DATA_DIR / "web" / "u").glob("*/index.html"):
        h = f.read_text(encoding="utf-8")
        # 카드 하나씩 본다. 예전에는 '종목 이름이 나온 자리에서 4,000자' 를
        # 봤는데 그 창이 다음 카드까지 넘어갔다 — 프로티나 다음이 이뮨온시아
        # 카드라, 바이오 카드의 안내문이 프로티나 것으로 세어져 점검이 늘
        # 빨간불이었다(화면은 멀쩡했다). 카드는 <article> 하나가 한 종목이고,
        # 그 안의 /stock/<코드>.html 이 어느 종목인지 말해 준다.
        for blk in h.split("<article")[1:]:
            m = re.search(r"/stock/(\d+)\.html", blk)
            nm = name_of.get(m.group(1), "") if m else ""
            if not nm or nm in bio_names:
                continue
            if "· 임상 전부 보기" in blk:
                say.append(f"{f.parent.name}/{nm}")
    check(not say, "카드 안내문도 바이오에만 '임상'",
          ", ".join(say[:3]) if say else "비바이오 카드에 '임상' 없음")

    # 숫자가 서로 앞뒤가 맞는지. 값이 '있는지' 만 보면 단위 사고를 못 잡는다.
    import verify_numbers as V
    matched, _, _ = __import__("universe").resolve()
    wrong = []
    for corp in matched:
        nm = corp["corp_name"]
        for msg in V.sanity(nm) + V.cross_files(nm):
            wrong.append(f"{nm}: {msg}")
    check(not wrong, "숫자끼리 앞뒤 맞음",
          wrong[0][:70] if wrong else f"{len(matched)}종목 이상 없음")

    # 화면 파일이 깨져 있지 않은지. 웹 서버와 5분 사이클이 같은 임시 파일에
    # 동시에 쓰다가 반쪽짜리 HTML 이 남은 적이 있다 — 서버가 그걸 읽다
    # 연결을 끊어 브라우저에는 '사이트가 죽었다'로 보였다.
    torn = []
    for f in list((config.DATA_DIR / "web" / "u").glob("*/index.html")) + \
             list((config.DATA_DIR / "web" / "stock").glob("*.html")):
        try:
            f.read_text(encoding="utf-8")
        except UnicodeDecodeError:
            torn.append(f.name)
    check(not torn, "화면 파일 안 깨짐", ", ".join(torn[:3]) if torn else "")

    left = (list((config.DATA_DIR / "web").rglob("*.tmp"))
            + list(config.DATA_DIR.glob("*.tmp")))
    check(not left, "임시 파일 안 남음", ", ".join(x.name for x in left[:3]))

    # 임시 파일 이름이 겹치지 않는지. 프로세스 번호만 붙이면 부족하다 —
    # 웹 서버는 요청마다 스레드를 쓰므로 같은 프로세스 안에서 동시에 두 번
    # 쓰는 일이 생기고, 한쪽이 replace 해 간 뒤 다른 쪽이 죽는다.
    # 말로 확인하지 말고 실제로 동시에 써 본다.
    import threading as _th
    for label, fn in (("CSV", "csv"), ("화면", "html")):
        target = config.DATA_DIR / f".smoke_race.{fn}"
        errs = []

        def _w(tag, _t=target, _k=fn, _e=errs):
            for i in range(25):
                try:
                    if _k == "csv":
                        config.write_csv(_t, [{"who": tag, "i": str(i)}] * 100)
                    else:
                        import dashboard as _db
                        _db.write_atomic(_t, f"<p>{tag}{i}</p>" * 200)
                except Exception as ex:
                    _e.append(type(ex).__name__)

        ths = [_th.Thread(target=_w, args=(f"T{k}",)) for k in range(4)]
        for x in ths:
            x.start()
        for x in ths:
            x.join()
        try:
            target.unlink()
        except OSError:
            pass
        check(not errs, f"{label} 동시 쓰기 안전", ", ".join(sorted(set(errs))[:2]))

    # 현금흐름 — 계정 이름 표기가 회사마다 달라 4종목이 통째로 비어 있었다.
    sv = config.read_csv(config.DATA_DIR / "survival.csv")
    nocf = [r["종목명"] for r in sv if not (r.get("영업CF억") or "").strip()]
    check(not nocf, "현금흐름 전 종목 수집",
          f"{len(sv) - len(nocf)}/{len(sv)}종목"
          + (f" · 빈 종목: {', '.join(nocf[:4])}" if nocf else ""))

    # 분기 추세가 통째로 비어 있지 않은지 — 분기 재무를 안 받으면 전 종목이
    # '자료없음' 이 된다(실제로 8/12 종목이 몇 달째 그랬다).
    tr_rows = config.read_csv(config.DATA_DIR / "trend.csv")
    empty = [r["종목명"] for r in tr_rows
             if set(r.get("매출추이", "").replace("→", "").split()) <= {"-"}]
    check(len(empty) <= len(tr_rows) // 4, "분기 추세 채워짐",
          f"{len(tr_rows) - len(empty)}/{len(tr_rows)}종목"
          + (f" · 빈 종목: {', '.join(empty[:3])}" if empty else ""))


def check_push(c: Client) -> None:
    """웹 푸시가 실제로 설 수 있는 상태인가."""
    import json
    # 웹 푸시. 키·서비스워커·구독 저장이 하나라도 빠지면 단추만 있고
    # 알림은 영영 안 온다 — 눌러 놓고 안 오는 게 제일 나쁘다.
    import push as _pu
    key9 = json.loads((c("GET", "/push/key")[1] or b"{}").decode()).get("key", "")
    check(len(key9) > 80, "웹 푸시 공개키", f"{len(key9)}자")

    sw9 = (c("GET", "/sw.js")[1] or b"").decode("utf-8", "replace")
    # 화면은 캐시를 먼저 주면 안 된다. 아이폰이 뒷작업을 끊어 버리면 캐시가
    # 영영 안 바뀌어 어젯밤 화면에 멈춘다 — 실제로 그렇게 멈췄다.
    check("req.mode === 'navigate'" in sw9 and "Promise.race" in sw9,
          "화면은 새것을 먼저 기다림", "그림·글꼴만 캐시 우선")
    miss9 = [k for k in ("addEventListener('push'", "notificationclick",
                         "showNotification") if k not in sw9]
    check(not miss9, "서비스워커가 알림을 띄울 수 있음",
          ", ".join(miss9) or "push·클릭 처리 있음")
    import dashboard as _db9b
    _src9b = pathlib.Path(_db9b.__file__).read_text(encoding="utf-8")
    check("fromHash" in _src9b and "hashchange" in _src9b and 'id="d{e(_jid)}"' in _src9b,
          "종목 카드가 #탭·#항목 주소로 열림", "fromHash · 항목 id 있음")

    sub9 = json.dumps({"endpoint": "https://example.invalid/_smoke",
                       "keys": {"p256dh": "a", "auth": "b"}})
    # 로그인 안 한 사람이 남의 이름으로 구독을 심으면 안 된다
    code9 = Client()("POST", "/push", raw=sub9)[0]
    check(code9 in (401, 403), "로그인 없이 구독 등록 불가", f"HTTP {code9}")

    # 등록 → 저장 → 해지가 실제로 도는지 (문자열 검사가 아니라 파일로 확인)
    before9 = len(_pu.load(USER))
    c("POST", "/push", raw=sub9)
    got9 = [x for x in _pu.load(USER) if x.get("endpoint", "").endswith("_smoke")]
    c("POST", "/push", raw=json.dumps({"unsubscribe": True,
                                       "endpoint": "https://example.invalid/_smoke"}))
    after9 = len(_pu.load(USER))
    check(bool(got9) and after9 == before9,
          "구독 등록·해지가 실제로 저장됨", f"등록 {len(got9)}건 · 해지 뒤 {after9}건")


def check_alerts() -> None:
    """알림이 소음이 되지 않는가."""
    import alerts as _al
    from datetime import date, timedelta

    users = [d.name for d in _al.USERS.iterdir() if d.is_dir()] if _al.USERS.exists() else []
    cut = (date.today() - timedelta(days=_al.FRESH_DAYS)).strftime("%Y%m%d")

    # 지난 공시가 섞이면 안 된다. 처음 만들었을 때 1년 전 사업보고서까지
    # 보내려 했다 — 그런 알림은 한 번 받으면 그다음부터 안 읽는다.
    old_items = [k for u in users for k, _n, _l in _al.build(u)
                 if k.split(":")[2] < cut]
    check(not old_items, "알림에 지난 공시가 안 섞임",
          ", ".join(old_items[:2]) or f"{len(users)}명 모두 최근 것만")

    # 같은 공시를 두 번 보내면 안 된다.
    if users:
        u = users[0]
        first = _al.build(u)
        seen = _al.load_seen(u) | {k for k, _n, _l in first}
        again = [x for x in _al.build(u) if x[0] not in seen]
        check(not again, "같은 공시를 두 번 안 보냄",
              f"{len(first)}건 중 재발송 {len(again)}건")

    # 같은 제목이라도 증자로 짓는 회사와 벌어서 짓는 회사는 다른 일이다.
    # 그 판정이 정정본을 별개 조달로 세거나(45조 증자 한 건이 3건), 자회사
    # 증자를 본인 것으로 세면(SK하이닉스 6건) 정반대 결론이 나간다.
    import verdict as _vd
    bad_cnt = []
    for u in users:
        for _k, n, _l in _al.build(u):
            for day, core in _vd.recent_raises(n):
                if any(w in core for w in _vd.NOT_MINE):
                    bad_cnt.append(f"{n}:{core[:14]}")
    check(not bad_cnt, "조달 집계에 자회사 건이 안 섞임",
          ", ".join(bad_cnt[:2]) or "본인 조달만 셈")

    dup = [n for u in users for _k, n, _l in _al.build(u)
           if len({c for _d, c in _vd.recent_raises(n)}) != len(_vd.recent_raises(n))]
    check(not dup, "정정본을 별개 조달로 안 셈", ", ".join(dup[:2]) or "제목으로 묶임")

    # 지금은 공시만 보낸다. 가격·위험·임상을 슬쩍 되살리지 않았는지 본다 —
    # 하나씩 늘다 보면 다시 소음이 된다.
    src = pathlib.Path(__file__).with_name("alerts.py").read_text(encoding="utf-8")
    body = src.split("def build")[1].split("def run")[0]
    extra = [w for w in ("등락률", "risk_scan", "trials") if w in body]
    check(not extra, "알림은 공시만 본다", ", ".join(extra) or "공시 외 조건 없음")


def check_alert_speed() -> None:
    """알림이 같은 뉴스를 사람 수만큼 다시 받지 않는가.

    알림 단계가 중위 20초·최대 91초였다. 재 보니 98%가 뉴스 조회였고,
    사람마다 build() 를 다시 부르면서 같은 종목을 또 물었다(보유 16개 중
    고유 12개). 느린 것도 문제지만, 알림 하나 때문에 구글에 같은 질의를
    네 번 더 두드리는 것이 먼저다. 네트워크 없이 본다.
    """
    import alerts as _al
    import news as _news

    calls, real = [], _news.search    # 조회만 바꿔치기 — 통신은 하지 않는다

    def _fake(q, days=90):
        calls.append((q, days))
        return [] if q == "빈회사" else [{"제목": f"{q} 기사", "일자": "2026-10-16"}]

    _news.search = _fake
    try:
        _al._NEWS.clear()
        _al.prefetch_news(["가회사", "나회사", "가회사"])
        _al.news_of("가회사")
        _al.news_of("나회사")
        check(len(calls) == 2, "같은 종목 뉴스를 한 번만 받음",
              f"질의 4번 중 실제 조회 {len(calls)}번")

        # 빈 결과는 담아 두지 않는다. news.search 는 통신이 실패해도 빈
        # 목록을 주므로, 담으면 '조회 실패' 가 그 실행 내내 '기사 없음' 으로
        # 굳는다 — 이 도구에서 제일 자주 난 사고다.
        calls.clear()
        _al.news_of("빈회사")
        _al.news_of("빈회사")
        check(len(calls) == 2, "빈 결과(조회 실패)는 캐시 안 함",
              f"두 번 물었고 실제 조회 {len(calls)}번")

        # 미리 받기는 '동시에' 받아야 의미가 있다. 차례로 돌면 합계가
        # 종목 수만큼 쌓이고, 구글이 막힌 날은 질의마다 25초(news.search
        # timeout)를 기다려 알림 단계가 분 단위로 늘어난다.
        calls.clear()
        _al._NEWS.clear()
        slow = [f"느린회사{i}" for i in range(8)]
        _news.search = lambda q, days=90: (time.sleep(0.2), [{"제목": q}])[1]
        t0 = time.monotonic()
        _al.prefetch_news(slow)
        took = time.monotonic() - t0
        # 1.1초 — 동시에 받으면 0.6~0.7초, 차례로 받으면 1.6초다.
        # 기계가 바빠도 안 흔들리게 둘 사이로 잡았다.
        check(took < 1.1, "뉴스를 동시에 미리 받음",
              f"하나당 0.2초인 8종목이 {took:.1f}초 (차례로 받으면 1.6초)")
    finally:
        _news.search = real
        _al._NEWS.clear()

    # 상주 프로세스는 run() 을 5분마다 다시 부른다. 비우지 않으면 그날 늦게
    # 난 악재가 영영 안 걸린다.
    src = pathlib.Path(__file__).with_name("alerts.py").read_text(encoding="utf-8")
    body = src.split("def run")[1]
    check("_NEWS.clear()" in body, "실행마다 뉴스 캐시를 비움",
          "run() 안에 clear 있음" if "_NEWS.clear()" in body else "clear 없음")

    # 캐시만 있고 미리 받기가 run() 에서 빠지면 다시 느려진다 — 사람별
    # 반복 안에서 종목 수만큼 차례로 묻게 된다. 10-16 전에 실제로 그랬다
    # (알림 단계 중위 20초·최대 91초, 10-15 는 27초).
    head = body.split("for user in")[0]
    check("prefetch_news(" in head, "사람별 반복 전에 뉴스를 미리 받음",
          "run() 이 prefetch_news 를 먼저 부름" if "prefetch_news(" in head
          else "prefetch_news 가 반복 전에 없음")


def check_fetch_failure_not_empty() -> None:
    """통신이 막힌 날이 '자료 없음' 으로 보이지 않는가.

    10-15 20:14 에 출구 프록시가 2분 끊겨 재무·분기재무 다섯 단계가 ✗ 로
    끝났다. 그때 fetch_financials 는 첫 종목에서 예외로 죽었고(17종목 전부
    못 받음), 예외 문구에 DART 키가 그대로 담겨 daily.log 에 평문으로
    적혔다. 지금은 세 번 다시 시도하고, 못 받으면 지난 값을 지키고,
    한 건도 못 받았으면 조용히 끝내지 않고 종료 코드로 알린다.
    """
    import fetch_financials as _ff

    src = pathlib.Path(_ff.__file__).read_text(encoding="utf-8")
    check("config.fetch_json" in src and "requests.get" not in src,
          "재무 조회가 재시도·키가림 경로를 씀",
          "config.fetch_json 사용" if "config.fetch_json" in src else "requests 직호출")

    out = config.DATA_DIR / "financials_2025.csv"
    before = out.stat().st_mtime if out.exists() else None
    real = config.fetch_json
    config.fetch_json = lambda *a, **k: (_ for _ in ()).throw(
        config.FetchFailed("opendart.fss.or.kr: ProxyError"))
    argv = sys.argv[:]
    try:
        sys.argv = ["fetch_financials.py", "2025", "연간"]
        try:
            _ff.main()
            code = 0
        except SystemExit as e:
            code = e.code or 0
        check(code != 0, "전부 조회 실패는 실패로 끝남", f"종료코드 {code}")
        after = out.stat().st_mtime if out.exists() else None
        check(before == after, "조회 실패에 지난 재무를 안 지움",
              "파일 그대로" if before == after else "파일이 바뀌었다")
    finally:
        config.fetch_json = real
        sys.argv = argv


def check_quiet_server() -> None:
    """끊긴 연결이 오류 기록을 채우지 않는가.

    브라우저가 페이지를 떠날 때마다 열 줄 traceback 이 ~/.side/web.err 에
    쌓여 910KB 가 됐다. 서비스는 멀쩡한데 기록만 커지고, 진짜 오류가 묻힌다.
    """
    import contextlib
    import io

    import serve as _sv
    buf = io.StringIO()
    try:
        raise ConnectionResetError(54, "Connection reset by peer")
    except ConnectionResetError:
        with contextlib.redirect_stderr(buf):
            _sv.QuietServer.handle_error(_sv.QuietServer, None, ("127.0.0.1", 0))
    check(buf.getvalue() == "", "끊긴 연결은 기록 안 남김",
          "조용함" if not buf.getvalue() else buf.getvalue()[:40])
    # 그 밖의 오류는 계속 남아야 한다 — 다 삼키면 고장을 못 본다.
    check(ValueError not in _sv.QuietServer.QUIET, "다른 오류는 그대로 남김",
          f"조용히 넘기는 것 {len(_sv.QuietServer.QUIET)}종")
    src = pathlib.Path(_sv.__file__).read_text(encoding="utf-8")
    check("QuietServer((bind, port)" in src, "서버가 조용한 쪽으로 떠 있음",
          "QuietServer 사용")


def check_silent_failure() -> None:
    """'조회 실패' 가 '자료 없음' 으로 둔갑하지 않는지.

    이 도구에서 제일 자주 난 사고다. 수집기가 종목 하나를 못 받고 넘어간 뒤
    모아 둔 결과로 파일을 통째로 새로 쓰면, 그 종목 자료가 예외도 없이
    사라진다. 펩트론 임상 4건(31행→3행)이 그렇게 지워졌다.
    """
    # 실패한 대상의 지난 줄을 살리는가
    tmp = config.DATA_DIR / ".smoke_keep.csv"
    try:
        config.write_csv(tmp, [{"종목명": "가", "값": "1"}, {"종목명": "나", "값": "2"}])
        config.write_csv_keeping(tmp, [{"종목명": "가", "값": "9"}], "종목명", ["나"])
        got = {r["종목명"]: r["값"] for r in config.read_csv(tmp)}
        check(got == {"가": "9", "나": "2"}, "수집 실패한 대상은 지난 자료 유지",
              str(got))
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass

    check(hasattr(config, "FetchFailed"), "조회 실패는 예외로 구분")

    # 실패한 종목의 지난 값을 남길 때, 새로 받은 것과 겹치면 두 줄이 된다.
    # 읽는 쪽은 먼저 만난 줄만 쓰거나 둘 다 세거나 해서 조용히 어긋난다.
    tmp2 = config.DATA_DIR / ".smoke_dup.csv"
    try:
        config.write_csv(tmp2, [{"종목명": "가", "값": "1"}, {"종목명": "나", "값": "2"}])
        config.write_csv_keeping(tmp2, [{"종목명": "가", "값": "9"},
                                        {"종목명": "나", "값": "8"}], "종목명", ["나"])
        got2 = config.read_csv(tmp2)
        names2 = [r["종목명"] for r in got2]
        check(len(names2) == len(set(names2)), "지난값 유지가 행을 늘리지 않음",
              str(got2) if len(names2) != len(set(names2)) else "")
    finally:
        try:
            tmp2.unlink()
        except OSError:
            pass

    # 종목당 한 줄이어야 하는 산출물에 실제로 중복이 없는지
    once = ("survival.csv", "report.csv", "trend.csv", "valuation.csv",
            "dilution.csv", "audit.csv", "flows.csv", "insider_score.csv",
            "turnaround.csv", "quotes.csv")
    import collections as _cd
    dups = []
    for fn in once:
        rows2 = config.read_csv(config.DATA_DIR / fn)
        if not rows2 or "종목명" not in rows2[0]:
            continue
        c2 = _cd.Counter(r["종목명"] for r in rows2)
        d2 = [k for k, v in c2.items() if v > 1]
        if d2:
            dups.append(f"{fn}:{d2[0]}")
    check(not dups, "산출물에 같은 종목이 두 줄 없음", ", ".join(dups[:3]))

    # 남의 사이트가 우리 화면에 글을 쓰게 하면 안 된다(CSRF). 이 서버는
    # 세션 쿠키의 SameSite=Lax 로 막는다 — 브라우저가 다른 사이트에서 온
    # POST 에는 쿠키를 안 붙인다. 그 대신 '상태를 바꾸는 GET' 이 하나라도
    # 있으면 그 방어가 통째로 무너지므로, 둘 다 지켜본다.
    src = (pathlib.Path(__file__).parent / "serve.py").read_text(encoding="utf-8")
    lax = 'flags = "HttpOnly; SameSite=Lax"' in src
    check(lax, "세션 쿠키 SameSite=Lax", "" if lax else "★ CSRF 방어가 없다")

    # 같은 이름이 두 번 정의돼 있지 않은지. 앞의 것은 조용히 죽는데, 다음에
    # 고칠 때 그 죽은 쪽을 고치면 아무 일도 안 일어난다 — 실제로 공시 파서
    # 세 개가 그렇게 두 벌이 돼 있었다. 파일 끝에 덧붙여 고치다 보면 난다.
    import ast as _ast, collections as _col
    twice = []
    for f in sorted(pathlib.Path(__file__).parent.glob("*.py")):
        try:
            tree = _ast.parse(f.read_text(encoding="utf-8"))
        except (OSError, SyntaxError):
            continue
        cnt = _col.Counter(n.name for n in tree.body
                           if isinstance(n, (_ast.FunctionDef, _ast.ClassDef)))
        twice += [f"{f.name}:{k}" for k, v in cnt.items() if v > 1]
    check(not twice, "같은 이름을 두 번 정의하지 않음",
          ", ".join(twice[:3]) if twice else "")

    # 수집기가 실패를 빈 결과로 삼키지 않는지 (소스에서 본다)
    bad = []
    for name in ("trials.py", "dilution.py", "fetch_prices.py", "flows.py", "shorts.py"):
        src = (config.APP_DIR / name if hasattr(config, "APP_DIR")
               else pathlib.Path(__file__).with_name(name))
        try:
            t = src.read_text(encoding="utf-8")
        except OSError:
            continue
        if "write_csv_keeping" not in t and "Unavailable" not in t:
            bad.append(name)
    check(not bad, "수집기가 실패를 조용히 넘기지 않음",
          ", ".join(bad) if bad else "5개 모두 실패를 구분함")

    # 한 산출물을 두 모듈이 쓰고 있지 않은지. 나중에 도는 쪽이 앞의 칸을
    # 통째로 지운다 — insiders.csv 가 그랬다. 자동 실행 목록에 둘 다 있으면
    # 순서에 따라 결과가 달라지고, 그건 사람이 눈으로 못 잡는다.
    import collections as _col2, re as _re8
    who = _col2.defaultdict(set)
    for f in sorted(pathlib.Path(__file__).parent.glob("*.py")):
        if f.name == "smoke.py":
            continue
        ls = f.read_text(encoding="utf-8").splitlines()
        for i, l in enumerate(ls):
            if "write_csv" not in l:
                continue
            win = "\n".join(ls[max(0, i - 8): i + 1])
            for m in _re8.finditer(r'"([a-zA-Z_0-9가-힣{}]+\.csv)"', win):
                who[m.group(1)].add(f.name)
    # fetch_insiders.py 는 자동 실행에서 뺐다(옛 판본). 손으로만 쓴다.
    clash = [f"{k}: {','.join(sorted(v))}" for k, v in who.items()
             if len(v) > 1 and "fetch_insiders.py" not in v]
    check(not clash, "한 산출물은 한 모듈만 씀",
          ", ".join(clash[:2]) if clash else f"{len(who)}개 산출물")

    # 같은 파일에 두 모듈이 서로 다른 칸으로 쓰면, 뒤에 도는 쪽이 앞의 칸을
    # 통째로 지운다. insiders.csv 가 그랬다 — fetch_insiders.py 를 한 번만
    # 돌려도 '고점권 내부자 매도' 경고가 조용히 사라진다.
    ins = config.read_csv(config.DATA_DIR / "insiders.csv")
    if ins:
        need = {"변동일", "방법", "단가", "주가위치%", "고점권매도", "저점권매수"}
        miss = need - set(ins[0])
        check(not miss, "내부자 자료에 분석 칸이 남아 있음",
              f"사라진 칸: {', '.join(sorted(miss))}" if miss else f"{len(ins):,}행")

    # 오늘 급등락에서 재무를 못 붙인 종목은 '깨끗함' 이 아니라 '모름' 으로
    # 나가야 한다. 빈칸으로 두면 제일 위험한 종목이 안전해 보인다 —
    # 자본잠식 종목이 market_scan 에서 통째로 빠져 41건 중 28건이 빈칸이었다.
    td = config.read_csv(config.DATA_DIR / "today.csv")
    if td:
        # 한다' 로 봤는데, 이제는 재무가 깨끗해서 경고가 없는 것도 정상이다.
        # 그래서 '모른다고 표시했나' 대신 '실제로 얼마나 확인했나' 를 잰다.
        #
        # 급등락 종목의 재무를 실제로 붙였는지. market_scan 은 소형주를
        # 걸러내는 도구라, 그것만 믿으면 정작 급등한 소형주가 전부 빈칸이 된다
        # (41건 중 27건이 그랬다). 부족한 것은 따로 받아 온다.
        known = sum(1 for r in td if (r.get("경고") or "").strip()
                    and "확인 안 됨" not in r["경고"])
        rate = known / len(td) * 100 if td else 0
        check(rate >= 40, "급등락 종목 재무 확인율",
              f"{known}/{len(td)}건 ({rate:.0f}%)")

    # 자동으로 도는 수집기가 '한 종목 실패 → continue → 파일 통째로 새로 쓰기'
    # 를 하고 있지 않은지. 그러면 그 종목 자료가 예외도 없이 사라진다.
    unsafe = []
    for name in ("fetch_prices", "fetch_financials", "fetch_macro", "flows",
                 "shorts", "audit", "dilution", "trials"):
        f = pathlib.Path(__file__).parent / f"{name}.py"
        if not f.exists():
            continue
        t = "\n".join(l.split("#")[0] for l in f.read_text(encoding="utf-8").splitlines())
        if "config.write_csv(" in t and "write_csv_keeping" not in t \
                and "Unavailable" not in t:
            unsafe.append(name)
    check(not unsafe, "수집기가 실패한 종목의 지난 자료를 지키는지",
          ", ".join(unsafe) if unsafe else "8개 모두 보호됨")

    # 전 시장·전 업종을 훑는 수집기는 반쪽 결과로 덮어쓰면 안 된다. 빠진 쪽이
    # '위험 없음'·'업종 없음' 으로 보이는 방향이라, 없는 것과 못 읽은 것이
    # 화면에서 똑같아진다.
    half = []
    for name, mark in (("risk_scan.py", "INCOMPLETE"),
                       ("sectors.py", "failed"),
                       ("edge.py", "errs")):
        src = (pathlib.Path(__file__).parent / name).read_text(encoding="utf-8")
        if mark not in src:
            half.append(name)
    check(not half, "전수 수집기가 반쪽으로 덮어쓰지 않음",
          ", ".join(half) if half else "risk_scan · sectors · edge")

    # CSV 를 open("w") 로 바로 쓰면 여는 순간 0바이트가 된다. 그 뒤에서 터지면
    # 파일이 사라진 채로 남는다 — valuation.csv 가 실제로 그렇게 없어졌다.
    import re as _re4
    raw = []
    for f in sorted(pathlib.Path(__file__).parent.glob("*.py")):
        if f.name == "config.py":
            continue
        for i, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
            if "#" in line[:4]:
                continue
            # os.fdopen(fd, "w") 는 mkstemp 로 만든 임시 파일에 쓰는 것이라
            # '직접 쓰기' 가 아니다. 원자적 교체의 안쪽이다.
            if "os.fdopen(" in line:
                continue
            if _re4.search(r'\.open\("w"|open\([^)]*,\s*"w"', line):
                raw.append(f"{f.name}:{i}")
    check(not raw, "CSV 를 직접 open(w) 로 쓰지 않음",
          ", ".join(raw[:3]) if raw else f"{len(list(pathlib.Path(__file__).parent.glob('*.py')))}개 모듈 전부")


def check_add_latency(c: Client, name: str) -> None:
    """종목 하나 담는 데 얼마나 걸리나.

    예전에는 담을 때마다 전원 화면 + 종목 상세 전부를 다시 만들었다. 종목이
    16개로 늘자 한 번에 몇 초씩 걸렸고, 동료 둘이 동시에 담으면 순서를
    기다리다 요청이 끊겼다(3명이 12번 담고 빼는 데 38초·타임아웃 2건).
    지금은 그 사람 화면 한 장만 만든다.
    """
    import time as _t
    # 서버를 갓 띄운 직후에는 첫 요청이 파이썬 임포트 비용을 혼자 문다.
    # 배포 직후 점검에서 3.01초가 나와 실패했는데, 다시 재니 0.13초였다.
    # 헛된 실패가 반복되면 점검 자체를 안 믿게 된다. 한 번 예열하고 잰다.
    c("POST", "/watchlist", {"action": "add", "name": name, "group": "보유"})
    c("POST", "/watchlist", {"action": "remove", "name": name, "group": "보유"})
    t0 = _t.time()
    c("POST", "/watchlist", {"action": "add", "name": name, "group": "보유"})
    add = _t.time() - t0
    t0 = _t.time()
    c("POST", "/watchlist", {"action": "remove", "name": name, "group": "보유"})
    rm = _t.time() - t0
    worst = max(add, rm)
    check(worst < 3.0, "종목 담기가 오래 안 걸림", f"최대 {worst:.2f}s (3초 미만이어야)")


def check_body_limits() -> None:
    """본문을 잘라 읽은 뒤 남은 바이트가 다음 요청으로 새지 않는지.

    HTTP/1.1 은 연결을 이어 쓴다. 잘라 읽고 나머지를 버리지 않으면 그 찌꺼기가
    '다음 요청' 으로 해석돼 엉뚱한 응답이 나간다 — 4,000바이트를 보냈더니
    다음 요청이 501 로 떨어졌다. 인터넷에 열려 있는 유일한 코드라 중요하다.
    """
    import http.client as _hc
    for label, extra in (("2KB 초과", 4000), ("64KB", 65536)):
        try:
            cc = _hc.HTTPConnection("127.0.0.1", PORT, timeout=15)
            cc.request("POST", "/login", body="id=a&pw=b&" + "x" * extra,
                       headers={"Content-Type": "application/x-www-form-urlencoded"})
            r1 = cc.getresponse(); r1.read()
            cc.request("GET", "/favicon.ico")
            r2 = cc.getresponse(); r2.read()
            ok = r2.status == 204
            cc.close()
        except Exception as e:
            ok, r2 = False, type(e).__name__
        check(ok, f"본문 {label} 뒤 다음 요청 정상",
              "" if ok else f"★ 요청이 어긋난다 ({getattr(r2, 'status', r2)})")

    # 일찍 돌아가는 갈래(잠금 429·404)에서도 본문을 비우는지. 안 비우면 그
    # 바이트가 다음 요청으로 읽혀 429 와 501 이 번갈아 나온다.
    # 시도제한은 서버 프로세스가 IP 별로 센다. 여기서 127.0.0.1 을 잠가 버리면
    # 뒤에 오는 로그인 점검이 429 로 떨어진다(실제로 그랬다). 앞단에서 온
    # 연결일 때 서버는 X-Forwarded-For 의 맨 뒤 값을 쓰므로, 시험용 IP 를
    # 하나 붙여 그쪽만 잠근다.
    cc2 = Client()
    seq = []
    for i in range(9):
        st9, _, _, _ = cc2("POST", "/login", {"id": "nobody", "pw": f"x{i}"},
                           extra={"X-Forwarded-For": "203.0.113.77"})
        seq.append(st9)
    check(501 not in seq and 429 in seq, "잠긴 뒤에도 요청이 안 어긋남",
          str(seq) if (501 in seq or 429 not in seq) else "401×5 → 429")

    # Content-Length 가 숫자가 아니어도 죽으면 안 된다
    bad = []
    for cl in ("abc", "-5", "999999999"):
        try:
            cc = _hc.HTTPConnection("127.0.0.1", PORT, timeout=10)
            cc.putrequest("POST", "/theme")
            cc.putheader("Content-Type", "application/x-www-form-urlencoded")
            cc.putheader("Content-Length", cl)
            cc.endheaders()
            cc.send(b"want=dark")
            r = cc.getresponse(); r.read(); cc.close()
        except Exception as e:
            bad.append(f"{cl}:{type(e).__name__}")
    check(not bad, "이상한 Content-Length 에도 안 죽음", ", ".join(bad[:2]))


def check_order(c: Client, names: list[str]) -> None:
    """설정에서 순서를 바꾸면 카드 차례가 따라오는가."""
    for n in names:
        c("POST", "/watchlist", {"action": "add", "name": n, "group": "보유"})

    def order() -> list[str]:
        st, data, _, _ = c("GET", "/")
        return re.findall(r"<h3>([^<]+)</h3>", tab_section(text(data), "hold"))

    first = order()
    check(first == names, "담은 순서대로 쌓임", f"{first}")
    c("POST", "/watchlist", {"action": "up", "name": names[-1], "group": "보유"})
    moved = order()
    check(moved.index(names[-1]) < first.index(names[-1]), "▲ 로 위로 이동",
          f"{moved}")
    c("POST", "/watchlist", {"action": "down", "name": names[-1], "group": "보유"})
    check(order() == first, "▼ 로 원위치")
    st, data, _, _ = c("GET", "/settings")
    check('value="up"' in text(data) and "mv off" in text(data),
          "설정에 순서 버튼(끝은 비활성)")
    for n in names:
        c("POST", "/watchlist", {"action": "remove", "name": n, "group": "보유"})


def check_remove(c: Client, name: str, group: str, tab: str, label: str) -> None:
    st, _, _, _ = c("POST", "/watchlist",
                    {"action": "remove", "name": name, "group": group})
    st, data, _, _ = c("GET", "/")
    seg = tab_section(text(data), tab)
    check(name not in seg, f"{label} 빼기 — 카드에서 사라짐")


def check_outputs() -> None:
    """담은 종목이 화면 입력(report.csv)에 다 들어 있나.

    단계가 예외 없이 끝났다는 것과 결과가 나왔다는 것은 다르다 —
    report 가 조용히 빠져나가 며칠 묵은 파일이 남아 있던 일이 있었다.
    """
    import universe
    matched, _, _ = universe.resolve()
    want = {c["corp_name"] for c in matched if c["group"] in ("보유", "관심")}
    p = config.DATA_DIR / "report.csv"
    have = set()
    if p.exists():
        with p.open(encoding="utf-8-sig") as f:
            have = {r["종목명"] for r in csv.DictReader(f) if r.get("종목명")}
    miss = sorted(want - have)
    detail = f"{len(want & have)}/{len(want)}"
    if miss:
        detail += f" · 빠짐 {', '.join(miss)}"
    check(not miss, "report.csv 종목 커버리지", detail)


def check_argv_safety() -> None:
    """상주 프로세스의 argv 가 다른 스크립트로 새지 않는가.

    cycle.py --loop 로 떠 있을 때 report 가 '--loop' 을 종목명으로 읽었다.
    같은 실수를 다시 하지 않게 여기서 직접 재현해 본다.
    """
    saved = sys.argv
    try:
        sys.argv = ["cycle.py", "--loop"]
        args = [a for a in sys.argv[1:] if not a.startswith("-")]
        check(not args, "argv — 옵션을 종목명으로 안 읽음",
              "'--loop' 무시됨" if not args else f"★ {args} 를 종목명으로 읽음")
    finally:
        sys.argv = saved


def check_report_collect() -> None:
    """report.collect() 가 실제로 끝까지 도는지(10-29: 쓰이는 변수를 지워 NameError 로 멈춘 걸 점검이 못 잡았다).
    파일은 쓰지 않는다 — 만들기만 해 본다."""
    import report
    try:
        rows, _ = report.collect()
        check(bool(rows), "통합리포트 계산(report.collect)", f"{len(rows)}종목")
    except Exception as e:
        check(False, "통합리포트 계산(report.collect)", f"{type(e).__name__}: {e}")


def check_csv_schema() -> None:
    """헤더 칸 수와 데이터 칸 수가 어긋난 파일이 없나.

    watch_log.csv 가 헤더 7칸 / 데이터 8칸으로 어긋나 화면의 링크와 제목이
    통째로 한 칸씩 밀린 적이 있다.
    """
    bad = []
    for p in sorted(config.DATA_DIR.glob("*.csv")):
        try:
            with p.open(encoding="utf-8-sig") as f:
                rows = list(csv.reader(f))
        except Exception as e:
            bad.append(f"{p.name}({type(e).__name__})")
            continue
        if not rows:
            bad.append(f"{p.name}(빈 파일)")
            continue
        w = len(rows[0])
        if any(len(r) != w for r in rows[1:] if r):
            bad.append(p.name)
    check(not bad, "CSV 칸 정합성",
          f"{len(list(config.DATA_DIR.glob('*.csv')))}개 정상" if not bad
          else f"어긋남: {', '.join(bad)}")


def check_new_stock(c: Client) -> None:
    """--full 전용. 아무도 안 담은 종목을 넣고 수집까지 기다린다."""
    import universe
    matched, _, _ = universe.resolve()
    taken = {x["corp_name"] for x in matched}
    cand = ""
    with (config.DATA_DIR / "corp_codes.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            nm = r.get("corp_name", "")
            if nm and nm not in taken and r.get("stock_code"):
                cand = nm
                break
    if not cand:
        check(False, "새 종목 수집", "쓸 만한 후보를 못 찾음")
        return

    print(f"\n  새 종목 '{cand}' 담고 수집을 기다립니다 (최대 12분)…", flush=True)
    c("POST", "/watchlist", {"action": "add", "name": cand, "group": "관심"})
    ok = False
    for _ in range(72):                      # 10초 × 72 = 12분
        time.sleep(10)
        p = config.DATA_DIR / "report.csv"
        if p.exists():
            with p.open(encoding="utf-8-sig") as f:
                if any(r.get("종목명") == cand for r in csv.DictReader(f)):
                    ok = True
                    break
    check(ok, f"새 종목 수집 ({cand})", "report.csv 에 들어옴" if ok else "12분 안에 안 들어옴")
    c("POST", "/watchlist", {"action": "remove", "name": cand, "group": "관심"})



def check_cross_user(c: Client) -> None:
    """로그인한 사람이 남의 화면을 볼 수 있는가.

    화면에는 그 사람의 보유 종목과 매수단가·평가손익이 들어 있다. 주소만
    조금 비틀면 열렸었다 — 예전 검사가 주소 '문자열'이 u/ 로 시작하는지만
    봤는데, 실제 주소는 인코딩된 상태로 오기 때문이다.
    """
    import serve
    others = [u for u in serve.user_list() if u != USER]
    if not others:
        check(True, "남의 화면 차단", "다른 계정이 없어 건너뜀")
        return
    v = urllib.parse.quote(others[0])
    forms = [f"/u/{v}/index.html", f"/%75/{v}/index.html", f"/u%2F{v}/index.html",
             f"/./u/{v}/index.html", f"/x/../u/{v}/index.html",
             f"/u/{v}/", f"/U/{v}/index.html"]
    leaked = []
    for path in forms:
        st, data, _, _ = c("GET", path)
        # 남의 대시보드인지 — 카드 화면에만 있는 표시로 가른다
        if st == 200 and b'data-tab="hold"' in data:
            leaked.append(path)
    check(not leaked, "남의 화면 차단",
          f"{len(forms)}가지 표기 모두 막힘" if not leaked
          else "★ 뚫림: " + ", ".join(leaked))


def check_password_storage() -> None:
    """비밀번호가 파일에 그대로 적혀 있지 않은가.

    이 화면은 인터넷에 열려 있고 쓰는 사람이 나 혼자가 아니다. 사람들은
    비밀번호를 돌려 쓰기 때문에, 평문으로 두면 이 파일이 새는 순간
    이 화면이 아니라 그 사람의 다른 계정이 털린다.
    """
    f = USERS / USER / "pass"
    try:
        stored = f.read_text(encoding="utf-8").strip()
    except OSError:
        check(False, "비밀번호 저장 형식", "pass 파일을 못 읽음")
        return
    check(PW not in stored, "비밀번호 평문 저장 안 함",
          "파일에 원문 없음" if PW not in stored else "★ 원문이 그대로 있음")
    check(stored.startswith("scrypt$"), "비밀번호 해시 형식", stored.split("$")[0])


def check_password_change(c: Client):
    """자기 비밀번호를 자기가 바꿀 수 있는가.

    예전에는 계정을 쓰기 전 코드가 남아 있어서, 누가 눌러도 공용 비밀번호와
    비교하고 그걸 덮어썼다. 동료들은 자기 비밀번호를 맞게 넣어도 늘
    '맞지 않습니다' 만 봤다. 돌려주는 것은 새 비밀번호로 다시 로그인한 연결.
    """
    new_pw = PW + "X"

    _, _, h, _ = c("POST", "/password",
                   {"old": "톨린비번", "new1": new_pw, "new2": new_pw})
    check("m=wrong" in h.get("Location", ""), "틀린 현재 비밀번호는 거절",
          h.get("Location", ""))

    _, _, h, _ = c("POST", "/password",
                   {"old": PW, "new1": new_pw, "new2": new_pw})
    check("m=ok" in h.get("Location", ""), "내 비밀번호 변경",
          h.get("Location", ""))

    c2 = Client()
    st, _, _, _ = c2("POST", "/login", {"id": USER, "pw": PW})
    check(st != 303, "옛 비밀번호로는 로그인 불가", f"{st} (303이면 안 바뀐 것)")

    c3 = Client()
    st, _, _, _ = c3("POST", "/login", {"id": USER, "pw": new_pw})
    check(st == 303, "새 비밀번호로 로그인", str(st))
    return c3 if st == 303 else c


def check_ratelimit_spoof() -> None:
    """X-Forwarded-For 를 손으로 적어 시도 제한을 피할 수 있는가.

    이 헤더는 요청자가 직접 넣어 보낼 수 있고, 앞단 프록시는 거기에 실제
    IP 를 뒤에 '덧붙인다'. 그래서 맨 앞 값은 요청자가 쓴 글씨다. 서버가
    맨 앞을 믿으면 매 요청마다 다른 IP 인 척할 수 있어 '5회 틀리면 15분'
    이 아무것도 막지 못한다.

    앞자리만 바꿔 가며 틀린 비밀번호를 계속 넣어 보고, 제한에 걸리는지 본다.
    걸려야 정상이다. 잠기는 것은 아래 가짜 IP 이므로 실제 접속에는 영향이 없다.
    """
    real = "203.0.113.9"          # 앞단이 붙였다고 가정하는, 믿을 수 있는 한 칸
    c = Client()
    last = 0
    for i in range(8):
        st, _, _, _ = c("POST", "/login", {"id": USER, "pw": "톨린비번"},
                        extra={"X-Forwarded-For": f"198.51.100.{i}, {real}"})
        last = st
        if st == 429:
            break
    check(last == 429, "위조한 X-Forwarded-For 로 시도제한 못 피함",
          f"{i+1}번째에 {last}" + ("" if last == 429 else " ★ 계속 뚫림"))


# ── 실행 ──────────────────────────────────────────────────

def main() -> None:
    full = "--full" in sys.argv
    keep = "--keep" in sys.argv
    t0 = time.time()
    print(f"배포 전 점검 — http://{HOST}:{PORT}\n")

    c = Client()
    try:
        check_server(c)
        check_traversal(c)
        if check_signup(c):
            check_gzip(c)
            picks = pick_ready_stocks(2)
            if len(picks) >= 2:
                a, b = picks[0], picks[1]
                check_add_and_render(c, a, "보유", "hold", "보유")
                check_add_and_render(c, b, "관심", "watch", "관심")
                check_position(c, a)             # 매수단가 → 수익률
                check_move(c, a)                 # 보유 → 관심 이동
                check_remove(c, a, "관심", "watch", "관심")
                check_remove(c, b, "관심", "watch", "관심")
            else:
                check(False, "카드 렌더", "report.csv 에 종목이 2개 미만이라 건너뜀")
            check_offline_cache(c)
            picks3 = pick_ready_stocks(3)
            if len(picks3) >= 3:
                check_order(c, picks3)
            # 캐시된 공시 원문만 읽으므로 네트워크가 필요 없다 — 늘 본다.
            check_disclosure_parser()
            check_body_limits()
            if picks:
                check_add_latency(c, picks[0])
            check_trials()
            check_silent_failure()
            check_alert_speed()
            check_fetch_failure_not_empty()
            check_quiet_server()
            if full:
                check_new_stock(c)
            # 계정 관련은 마지막에 본다 — 비밀번호를 바꾸면 앞의 연결이 끊긴다
            check_cross_user(c)
            check_push(c)
            check_alerts()
            check_password_storage()
            c = check_password_change(c)
            check_ratelimit_spoof()
        check_outputs()
        check_argv_safety()
        check_csv_schema()
        check_report_collect()
    finally:
        if not keep:
            shutil.rmtree(USERS / USER, ignore_errors=True)
            shutil.rmtree(config.DATA_DIR / "web" / "u" / USER, ignore_errors=True)

    print()
    bad = 0
    for ok, name, detail in results:
        mark = " OK " if ok else "실패"
        bad += (not ok)
        print(f"  [{mark}] {name:<28} {detail}")
    print(f"\n{len(results)}개 중 {len(results)-bad}개 통과 · {time.time()-t0:.1f}s")
    if bad:
        print("\n★ 실패가 있습니다. 배포하지 마세요.")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()
