"""매일 돌면서 관심 종목에 새 위험 신호가 뜨면 알린다.

주 5시간짜리 부업에서 매번 수동으로 스크립트를 돌릴 수는 없다.
이건 안 보고 있어도 돌아가는 형태다.

두 가지 모드
  --all     시장 전체를 본다 (기본). 내가 아직 모르는 종목의 위험도 잡힌다.
            최근 며칠치만 보므로 risk_scan 전체 스캔과 달리 몇 분이면 끝난다.
  --mine    universe.txt 종목만 본다. 보유 종목 집중 점검용.

동작
  1. 최근 공시를 받는다
  2. risk_scan 과 같은 규칙으로 분류한다
  3. 지난번 실행 이후 새로 뜬 신호만 골라 알린다
  4. 본 것은 기록해 두고 다음엔 다시 알리지 않는다

알림 방식은 stdout + 로그 파일. cron/launchd 로 걸어두고 출력을 메일이나
파일로 받으면 된다. macOS 알림이 필요하면 --notify 를 쓴다.

실행:  python watch.py [일수]                # 전 시장, 기본 3일
       python watch.py 7 --mine --notify   # 내 종목만, 7일
"""

import csv
import json
import sys
import time
from datetime import date, datetime, timedelta

import requests

import config
import disclosure
import risk_scan as rs
import universe

URL = "https://opendart.fss.or.kr/api/list.json"
MARKETS = {"Y": "유가", "K": "코스닥"}
STATE = config.DATA_DIR / "watch_seen.json"
LOG = config.DATA_DIR / "watch_log.csv"

# 칸 이름을 못 박는다. 예전에는 fresh[0].keys() 로 그때그때 만들었는데,
# --market 모드에서만 '관심' 칸이 붙어 헤더(7칸)와 데이터(8칸)가 어긋났다.
# 그러면 읽는 쪽에서 전부 한 칸씩 밀려, 화면에 제목 자리에 등급이 찍힌다.
FIELDS = ["발견일", "공시일", "종목명", "그룹", "관심", "등급", "제목", "링크"]


def load_seen() -> set[str]:
    if not STATE.exists():
        return set()
    try:
        return set(json.loads(STATE.read_text(encoding="utf-8")))
    except Exception:
        return set()


def _realign(path) -> list[list[str]]:
    """칸 수가 뒤섞인 옛 로그를 FIELDS 에 맞춰 편다.

    '관심' 칸이 없던 시절의 행은 7칸이다. 그 자리에 빈 값을 끼워 넣는다.
    등급 값(CRITICAL/WARNING/EARLY)이 어느 칸에 있는지로 판별한다 —
    칸 수만 세면 제목에 쉼표가 든 행에서 틀린다.
    """
    grades = {"CRITICAL", "WARNING", "EARLY"}
    out = []
    with path.open(encoding="utf-8-sig") as f:
        for row in csv.reader(f):
            if not row or row[0] == "발견일":
                continue
            if len(row) == len(FIELDS) - 1 and len(row) > 4 and row[4] in grades:
                row = row[:4] + [""] + row[4:]        # 관심 칸을 끼워 넣는다
            out.append((row + [""] * len(FIELDS))[:len(FIELDS)])
    return out


def save_seen(seen: set[str]) -> None:
    # 무한정 쌓이지 않게 최근 5000건만 유지
    STATE.write_text(json.dumps(sorted(seen)[-5000:], ensure_ascii=False), encoding="utf-8")


def fetch(corp_code: str, bgn: str, end: str) -> list[dict]:
    out, page = [], 1
    while True:
        try:
            body = config.session().get(URL, timeout=20, params={
                "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
                "bgn_de": bgn, "end_de": end, "page_no": page, "page_count": 100,
            }).json()
        except Exception:
            return out
        if body.get("status") != "000":
            return out
        out.extend(body.get("list", []))
        if page >= body.get("total_page", 1):
            return out
        page += 1
        time.sleep(0.05)


def fetch_market(bgn: str, end: str, corp_cls: str) -> list[dict]:
    """corp_code 없이 기간·시장으로 전체 공시를 받는다."""
    out, page = [], 1
    while True:
        try:
            body = config.session().get(URL, timeout=30, params={
                "crtfc_key": config.get("DART_API_KEY"), "bgn_de": bgn, "end_de": end,
                "corp_cls": corp_cls, "page_no": page, "page_count": 100,
            }).json()
        except Exception:
            return out
        if body.get("status") != "000":
            return out
        out.extend(body.get("list", []))
        if page >= body.get("total_page", 1):
            return out
        page += 1
        time.sleep(0.05)


def notify(title: str, body: str) -> None:
    """폰으로 보낸다.

    이 맥은 SSH 로 쓰는 서버라 화면 알림은 보는 사람이 없다.
    notify.py 가 secrets.env 에 설정된 채널(텔레그램·디스코드·이메일)로 보낸다.
    설정이 없으면 조용히 넘어가고 로그에는 남는다.
    """
    try:
        import notify as N
        sent = N.send(title, body)
        if sent:
            print(f"   알림 전송: {', '.join(sent)}")
        else:
            print("   알림 채널 미설정 — 로그에만 기록")
    except Exception as e:
        print(f"   알림 실패: {type(e).__name__}")


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    days = int(args[0]) if args and args[0].isdigit() else 3
    want_notify = "--notify" in sys.argv
    mine_only = "--mine" in sys.argv

    end = date.today()
    bgn = end - timedelta(days=days)
    bgn_s, end_s = bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d")
    seen = load_seen()

    matched, _, _ = universe.resolve()
    watchlist = {c["corp_name"]: c["group"] for c in matched}
    fresh = []

    if mine_only:
        print(f"{bgn} ~ {end} · 관심 {len(matched)}종목 점검")
        items = []
        for corp in matched:
            for it in fetch(corp["corp_code"], bgn_s, end_s):
                it["_group"] = corp["group"]
                items.append(it)
            time.sleep(0.05)
    else:
        print(f"{bgn} ~ {end} · 시장 전체 점검")
        items = []
        for cls, label in MARKETS.items():
            got = fetch_market(bgn_s, end_s, cls)
            print(f"  {label} {len(got):,}건")
            items.extend(got)

    for it in items:
        title = (it.get("report_nm") or "").strip()
        if rs.is_amendment(title):
            continue
        hits = rs.classify(title)
        if not hits:
            continue
        rcept = it.get("rcept_no", "")
        if rcept in seen:
            continue
        seen.add(rcept)
        name = it.get("corp_name", "").strip()
        tier = min((t for t, _, _ in hits),
                   key=lambda t: ["CRITICAL", "WARNING", "EARLY"].index(t))
        # 반복이 있어야 의미 있는 신호는 전 시장 모드에서 단독으로 알리지 않는다
        if not mine_only and name not in watchlist:
            if all(kw in rs.REPEAT_ONLY for _, _, kw in hits):
                continue
        fresh.append({
            "발견일": datetime.now().strftime("%Y-%m-%d"),
            "공시일": it.get("rcept_dt", ""),
            "종목명": name,
            "그룹": it.get("_group") or watchlist.get(name, "시장"),
            "관심": "★" if name in watchlist else "",
            "등급": tier, "제목": title,
            "링크": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rcept}",
        })

    save_seen(seen)

    if not fresh:
        print("\n새 위험 신호 없음.")
        return

    order = {"CRITICAL": 0, "WARNING": 1, "EARLY": 2}
    # 관심 종목을 항상 위로 올린다
    fresh.sort(key=lambda r: (r["관심"] == "", order[r["등급"]], r["공시일"]))

    mark = {"CRITICAL": "🔴", "WARNING": "🟠", "EARLY": "🟡"}
    print(f"\n새 위험 신호 {len(fresh)}건\n")
    for r in fresh:
        print(f'{mark[r["등급"]]}{r["관심"] or " "} {r["공시일"]}  {r["종목명"][:14]:<14} {r["제목"][:50]}')
        # 제목만으로는 오해하기 쉬운 공시는 본문에서 사실을 뽑아 함께 보여준다
        if r["등급"] == "CRITICAL" or r["관심"]:
            try:
                rc = r["링크"].split("rcpNo=")[-1]
                f = disclosure.facts(disclosure.fetch_text(rc), r["제목"])
            except Exception:
                f = {}
            if f:
                summary = " · ".join(
                    f"{k} {v:,.0f}" if isinstance(v, float) and abs(v) > 1000 else f"{k} {v}"
                    for k, v in f.items())
                print(f'   └ 본문: {summary[:100]}')
        print(f'   {r["링크"]}')

    # 로그에 append
    # 이미 있는 파일의 헤더가 지금 칸 구성과 다르면 통째로 다시 쓴다.
    # 어긋난 채로 덧붙이면 어긋남이 영구히 남는다.
    old_rows = []
    if LOG.exists():
        with LOG.open(encoding="utf-8-sig") as f:
            rd = csv.DictReader(f)
            if rd.fieldnames == FIELDS:
                old_rows = None                  # 그대로 덧붙이면 된다
            else:
                old_rows = [dict(zip(FIELDS, r)) for r in _realign(LOG)]
                print(f"  로그 칸이 어긋나 있어 {len(old_rows)}행을 다시 씁니다")

    if old_rows is None:
        with LOG.open("a", newline="", encoding="utf-8-sig") as f:
            csv.DictWriter(f, fieldnames=FIELDS, extrasaction="ignore").writerows(fresh)
    else:
        config.write_csv(LOG, [{k: r.get(k, "") for k in FIELDS}
                               for r in list(old_rows) + list(fresh)])

    if want_notify:
        mine = [r for r in fresh if r["관심"]]
        lines = []
        for r in (mine or fresh)[:8]:
            lines.append(f'{mark[r["등급"]]} {r["종목명"]} — {r["제목"][:44]}')
            lines.append(f'   {r["링크"]}')
        extra = len(mine or fresh) - 8
        if extra > 0:
            lines.append(f'… 외 {extra}건')
        head = (f'관심종목 위험 신호 {len(mine)}건' if mine
                else f'시장 위험 신호 {len(fresh)}건')
        notify(head, "\n".join(lines))

    print(f"\n로그 → {LOG}")


if __name__ == "__main__":
    main()
