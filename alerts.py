"""내 보유·관심 종목에 공시가 뜨면 폰으로 알린다.

지금은 이것 하나만 한다. 위험 신호·임상 변경·가격은 일부러 뺐다 —
알림은 총량이 늘수록 개별 값어치가 떨어지므로, 하나로 시작해 며칠 받아 보고
필요한 것만 늘리는 편이 낫다.

가격 알림(±5%·±10%)을 뺀 이유는 세어 봤기 때문이다. 16종목 지난 1년에서
±5% 는 1,051건(하루 4.3건), ±10% 도 293건이었다. 그만큼 오면 곧 안 보고,
그 사이 정작 중요한 한 건이 묻힌다. 게다가 사이클이 5분이라 늦고 이 도구는
주문을 넣지 않으므로 그 5분이 쓸모도 없다. 가격은 증권사 앱이 더 잘한다.

언제 오나
  장중 30분마다 공시를 확인하므로, 새로 뜨면 30분 안에 간다.
  저녁 매일 작업(20:10)에서 한 번 더 훑어 놓친 것을 채운다.

한 번 보낸 것은 사람마다 적어 두고 다시 안 보낸다(alerted.json).
공시 건수는 16종목 합쳐 하루 평균 3건이고, 사람마다 담은 종목은 그 일부다.

실행:  python alerts.py            # 보낼 게 있으면 보낸다
       python alerts.py --dry      # 보내지 않고 무엇이 나갈지만 본다
"""

import json
import sys
from datetime import date, timedelta
from pathlib import Path

import config
import push
import universe

USERS = config.SECRETS.parent / "users"

# 지난 일을 지금 알리면 알림이 아니라 소음이다. 처음 만들었을 때 1년 전
# 사업보고서까지 보내려 했다. 사흘이면 주말을 건너뛴 월요일도 덮는다.
FRESH_DAYS = 3


def seen_file(user: str) -> Path:
    return USERS / user / "alerted.json"


def load_seen(user: str) -> set[str]:
    f = seen_file(user)
    if not f.exists():
        return set()
    try:
        return set(json.loads(f.read_text(encoding="utf-8")))
    except (json.JSONDecodeError, OSError):
        return set()


def save_seen(user: str, keys: set[str]) -> None:
    f = seen_file(user)
    f.parent.mkdir(parents=True, exist_ok=True)
    f.write_text(json.dumps(sorted(keys)[-500:], ensure_ascii=False),
                 encoding="utf-8")


# 알림에 적을 판정. '참고' 는 안 적는다 — 주주총회 소집처럼 좋고 나쁨이
# 아예 없는 공시가 3분의 1이라, 매번 '참고' 가 붙으면 판정 자체가 눈에 안 든다.
# '주의'·'혼조' 는 적는다. 방향을 단정할 수 없다는 것도 알아야 할 정보다.
SHOW_TONE = ("호재", "악재", "주의", "혼조")


def tone_of(row: dict, name: str = "", code: str = "") -> tuple[str, str]:
    """이 공시가 좋은 일인가 나쁜 일인가. 모르면 빈 문자열.

    화면 공시 목록에 색을 입히는 데 쓰는 판정을 그대로 쓴다. 화면과 알림이
    같은 공시를 다르게 말하면 안 된다.

    제목 규칙에 기대는 판정이라 틀릴 수 있다. 실제로 '[첨부정정]을 본문으로
    읽기', '상장폐지인데 코스피 이전상장' 같은 오판을 겪었다. 그래서 단정하는
    말('호재')과 보류하는 말('주의')을 굳이 구분해 적는다.
    """
    import explain
    import verdict

    title = row.get("제목", "")
    # 제목만으로는 못 가리는 것이 있다. 같은 '신규시설투자' 라도 증자로 짓는
    # 회사와 벌어서 짓는 회사는 다른 일이다. 회사 사정을 보고 다시 판정한다.
    fixed, why = verdict.refine(name, title, code) if name else ("", "")
    x = explain.explain(title, row.get("사건", ""), "",
                        fixed or row.get("톤", ""))
    t = x.get("톤") or ""
    return (t if t in SHOW_TONE else ""), (why if fixed else "")


# 공시보다 뉴스가 먼저 아는 악재가 있다. 2026-10-07 펩트론 '릴리 기술평가 종료' 는 IR·뉴스로
# 먼저 나와 애프터마켓 하한가였는데 DART 에는 그날 아무것도 없었다 — 알림이 안 갔다.
# 보유 종목만, 하루 안에 이런 말이 든 제목이 2건 이상일 때 종목당 하루 한 번.
NEWS_BAD = ("종료", "불발", "해지", "무산", "실패", "중단", "철회", "반려", "취하",
            "상장폐지", "거래정지", "횡령", "배임", "감사의견", "감자", "하한가")
NEWS_MIN = 2
NEWS_COOLDOWN = 7      # 같은 종목 악재 뉴스는 이 날수 안에 한 번만


def news_recent(seen, name: str, today: date | None = None) -> bool:
    """이 종목 악재 뉴스를 최근 NEWS_COOLDOWN 일 안에 이미 보냈나.

    열쇠가 '종목:날짜' 라서 뉴스가 이어지는 동안 매일 밤 새 알림으로 나갔다.
    펩트론 하한가 뒤 나흘 연속, 알테오젠 사흘 연속으로 왔다. 한 사건은 한 번이면 된다.
    """
    today = today or date.today()
    head = f"news:{name}:"
    for k in seen:
        if not k.startswith(head):
            continue
        try:
            d = date(int(k[-8:-4]), int(k[-4:-2]), int(k[-2:]))
        except ValueError:
            continue
        if 0 <= (today - d).days < NEWS_COOLDOWN:
            return True
    return False


def news_hits(titles, name: str = "") -> list[str]:
    """악재 말이 든 제목만(중복 제거). 순수 함수 — 점검에서 그대로 쓴다.

    name 을 주면 그 이름이 제목에 있는 기사만 센다. 낱말 걸림은 맥클 판단이
    아직 없는 기사의 보조 장치라, 회사 이름도 없는 제목으로 밤에 울리면 안 된다.
    """
    seen, out = set(), []
    for t in titles:
        t = " ".join((t or "").split())
        key = t[:24]
        if key in seen or not any(w in t for w in NEWS_BAD):
            continue
        if name and name not in t:
            continue
        seen.add(key)
        out.append(t)
    return out


def judged_bad_news(name: str, judged: dict, days: int = 2, conf=("상",)) -> list[dict]:
    """맥클이 '악재' 로 읽은 이 종목 최근 뉴스. 알림은 확신 '상' 만 — 밤에 울리는
    알림은 확실한 것이어야 한다. 화면 요약은 '중' 까지 보여 준다."""
    cut = (date.today() - timedelta(days=days)).strftime("%Y%m%d")
    return sorted((r for r in judged.values()
                   if r.get("종류") == "뉴스" and r.get("종목명") == name
                   and r.get("톤") == "악재" and r.get("확신") in conf
                   and (r.get("일자") or "") >= cut),
                  key=lambda r: r.get("일자", ""), reverse=True)


# 이번 실행에서 받아 둔 뉴스. (종목, 날수) → 기사 목록.
#
# 알림 단계가 매번 20초(최대 91초)씩 걸렸다. 재 보니 98%가 여기였다 —
# 사람마다 build() 를 다시 부르는데, 보유 종목 뉴스를 그때마다 구글에
# 새로 물었다. 여섯 명의 보유 종목 16개 중 고유한 것은 12개(알테오젠은
# 세 명, 삼성전자·SK하이닉스는 두 명이 들고 있다)라 네 번은 같은 질의였다.
# 한 번 받은 것은 이 실행이 끝날 때까지 다시 받지 않는다.
#
# 빈 결과는 담아 두지 않는다. news.search 는 통신이 실패해도 빈 목록을
# 주므로, 그걸 담으면 '조회 실패' 가 그 실행 내내 '기사 없음' 으로 굳는다
# (이 도구에서 제일 자주 난 사고다). 다음 사람 차례에 다시 받게 둔다.
_NEWS: dict[tuple[str, int], list[dict]] = {}


def news_of(name: str, days: int = 1) -> list[dict]:
    """뉴스 조회. 같은 질의는 이번 실행에서 한 번만 한다."""
    import news
    got = _NEWS.get((name, days))
    if got is None:
        got = news.search(name, days=days)
        if got:
            _NEWS[(name, days)] = got
    return got


def prefetch_news(names, days: int = 1) -> None:
    """보낼 후보들의 뉴스를 미리, 한꺼번에 받아 둔다.

    조회 하나에 0.5~5초(막힐 때는 25초 시간초과)가 걸리고 그게 종목 수만큼
    쌓였다. 받아 오기만 하는 일이라 동시에 해도 결과가 달라지지 않는다 —
    합계가 아니라 '가장 느린 하나' 만큼으로 줄어든다. 넷씩만 — 알림 때문에
    구글에 한꺼번에 몰아 두드릴 이유는 없다.
    """
    todo = [n for n in dict.fromkeys(names) if (n, days) not in _NEWS]
    if len(todo) < 2:
        return
    from concurrent.futures import ThreadPoolExecutor
    with ThreadPoolExecutor(max_workers=4) as pool:
        list(pool.map(lambda n: news_of(n, days), todo))


def news_alerts(picked) -> list[tuple[str, str, str]]:
    """보유 종목 악재 뉴스. 맥클 판단이 있으면 그걸 쓰고, 없으면 제목 낱말로 거른다.

    낱말 거르기는 '불발' 이 들어도 '계약' 이 들어 있으면 놓쳤고, 맥클 판단은
    아직 안 물은 기사엔 없다. 둘 다 본다 — 판단이 있으면 그쪽이 먼저다.
    """
    import judge
    out, today = [], date.today().strftime("%Y%m%d")
    judged = judge.load()
    for c in picked:
        if c.get("group") != "보유":
            continue
        name = c["corp_name"]
        bad = judged_bad_news(name, judged)
        if bad:
            top = bad[0]
            line = (f"악재 뉴스\n   {top['제목'][:60]}"
                    f"\n   → {top['이유']}"
                    + (f"\n   외 {len(bad) - 1}건" if len(bad) > 1 else "")
                    + "\n   (알림을 누르면 뉴스 탭 · 제목을 누르면 원문)")
            out.append((f"news:{name}:{today}", name, line))
            continue
        try:
            items = news_of(name, days=1)
        except Exception:
            continue
        # 맥클이 이미 읽고 악재가 아니라고 한 제목은 낱말로 다시 세지 않는다.
        # 도박 광고 제목이 '종료' 한 글자로 LG전자 악재 3건에 끼었다.
        read = {" ".join((r.get("제목") or "").split()) for r in judged.values()
                if r.get("종류") == "뉴스" and r.get("종목명") == name}
        hits = [t for t in news_hits((r["제목"] for r in items), name) if t not in read]
        if len(hits) < NEWS_MIN:
            continue
        line = (f"악재 뉴스 {len(hits)}건 · 주의\n   {hits[0][:70]}"
                "\n   (알림을 누르면 뉴스 탭 · 제목을 누르면 원문)")
        out.append((f"news:{name}:{today}", name, line))
    return out


def tap_url(todo, codes: dict) -> str:
    """알림을 눌렀을 때 열 곳. 한 종목이면 그 종목 카드의 해당 탭, 여럿이면 첫 화면."""
    names = {n for _, n, _ in todo}
    if len(names) != 1:
        return "/"
    code = codes.get(next(iter(names)), "")
    if not code:
        return "/"
    tab = "d-news" if all(k.startswith("news:") for k, _, _ in todo) else "d-disc"
    return f"/stock/{code}.html#{tab}"


def build(user: str) -> list[tuple[str, str, str]]:
    """(열쇠, 종목명, 한 줄). 열쇠는 같은 공시를 두 번 안 보내려고 쓴다."""
    picked = universe.resolve(user)[0]
    mine = {c["corp_name"] for c in picked}
    codes = {c["corp_name"]: c.get("stock_code", "") for c in picked}
    if not mine:
        return []
    cut = (date.today() - timedelta(days=FRESH_DAYS)).strftime("%Y%m%d")
    import judge as _judge
    _judged = _judge.load()
    out = []
    for name in sorted(mine):
        f = config.DATA_DIR / f"deepdive_{name}.csv"
        if not f.exists():
            continue
        for r in config.read_csv(f):
            day = r.get("일자") or ""
            if day < cut:
                continue
            title = (r.get("제목") or "").strip()
            if not title:
                continue
            # 제목만 보내면 좋은지 나쁜지를 또 열어 봐야 한다. 본문에서 읽어
            # 둔 요약이 있으면 그걸 같이 보낸다 — 그게 이 도구가 하는 일이다.
            fact = (r.get("사건") or r.get("요약") or "").strip()
            tone, why = tone_of(r, name, codes.get(name, ""))
            # 알림은 한 줄이 전부라 규모 감각이 더 중요하다.
            import verdict as _vd
            scale = _vd.scale_note(name, fact or title)
            # 보유 종목 실적 보고서라면 영업이익률이 작년 같은 분기보다 크게
            # 떨어졌는지 본다. 그런 회사는 3개월 뒤 시장보다 평균 -4%p, 9년 모두
            # 마이너스였다(research/pead_test). 판정이 없던 공시면 '주의' 를 단다.
            import recommend as _rc
            mc = None
            if any(k in title for k in ("분기보고서", "반기보고서", "사업보고서")):
                mc = _rc.margin_change(codes.get(name, ""), title, day)
                if mc and mc[2] > _rc.MARGIN_CUT:
                    mc = None
                if mc and not tone:
                    tone = "주의"
            line = title[:40] + (f" · {tone}" if tone else "")
            if fact:
                line += f"\n   {fact[:90]}"
            if scale:
                line += f" ({scale})"
            if why:
                # 왜 그렇게 봤는지 한 줄. 판정만 던지면 믿을 근거가 없다.
                line += f"\n   ({why})"
            # 경고 공시에는 과거에 실제로 어땠는지를 붙인다. '주의' 한 단어보다
            # '3개월 뒤 평균 -6.5%p, 5년 모두' 가 무게를 전한다.
            br = _rc.base_rate(title)
            if br:
                line += f"\n   ({br})"
            if mc:
                line += f"\n   {_rc.margin_line(mc)}"
            jd = _judged.get(_judge.item_id("공시", name, day, title))
            if jd and jd.get("이유"):
                line += f"\n   → {jd['이유']}"
            out.append((f'disc:{name}:{day}:{title[:20]}', name, line))
    out += news_alerts(picked)
    return out


def run(dry: bool = False) -> None:
    if not USERS.exists():
        print("사용자가 없습니다.")
        return
    users = sorted(x.name for x in USERS.iterdir() if x.is_dir())

    # 상주 프로세스(cycle)가 5분마다 이 함수를 다시 부른다. 지난 차례의
    # 기사를 물려받으면 그날 늦게 난 악재가 영영 안 걸리므로 비우고 시작한다.
    _NEWS.clear()
    # 사람별로 돌기 전에, 뉴스를 볼 종목을 한 번에 받아 둔다. 맥클 판단에
    # 이미 악재가 있는 종목은 조회하지 않으므로(news_alerts 가 그쪽을 먼저
    # 쓴다) 여기서도 뺀다 — 안 쓸 질의를 미리 받으면 더 느려진다.
    import judge as _jg
    _judged = _jg.load()
    want = [c["corp_name"] for u in users for c in universe.resolve(u)[0]
            if c.get("group") == "보유"
            and not judged_bad_news(c["corp_name"], _judged)]
    prefetch_news(want)

    for user in users:
        seen = load_seen(user)
        todo = [x for x in build(user) if x[0] not in seen
                and not (x[0].startswith("news:") and news_recent(seen, x[1]))]
        if not todo:
            print(f"  {user:<10} 새 공시 없음 — 안 보냄")
            continue

        names = sorted({n for _, n, _ in todo})
        if len(todo) == 1:
            # 한 건이면 판정을 제목에 붙인다. 알림창에서 펼치지 않아도 보인다.
            first = todo[0][2].split("\n")[0]
            tail = first.rsplit(" · ", 1)[-1] if " · " in first else ""
            title = f"{names[0]} 공시" + (f" · {tail}" if tail in SHOW_TONE else "")
        else:
            title = f"공시 {len(todo)}건 · {', '.join(names[:3])}"
        body = "\n".join(f"[{n}] {line}" if len(names) > 1 else line
                         for _, n, line in todo[:5])
        if len(todo) > 5:
            body += f"\n… 외 {len(todo) - 5}건"

        if dry:
            print(f"  {user:<10} {title}")
            for l in body.splitlines():
                print(f"      {l}")
            continue
        codes = {c["corp_name"]: c.get("stock_code", "") for c in universe.resolve(user)[0]}
        sent, _ = push.send(user, title, body, tap_url(todo, codes))
        if not sent:
            # 구독이 없으면 '보냈다' 고 적지 않는다.
            #
            # 처음에는 적어 뒀다 — 나중에 알림을 켰을 때 옛 공시가 쏟아지는
            # 것을 막으려고. 그런데 그건 켜지도 않은 사람의 소식을 미리 버리는
            # 짓이었다. 실제로 jwoak 13건·totksh2 10건이 그렇게 사라져,
            # 그 둘이 알림을 켜도 HLB테라퓨틱스 유상증자를 못 볼 참이었다.
            # 어차피 최근 3일치만 보므로 켠 뒤에 와도 쏟아지지 않는다.
            print(f"  {user:<10} 보낼 것 {len(todo)}건 · 구독 없음 — 기록 안 남김")
            continue
        for key, _, _ in todo:
            seen.add(key)
        save_seen(user, seen)
        print(f"  {user:<10} {len(todo)}건 · 기기 {sent}대로 발송")


def main() -> None:
    run(dry="--dry" in sys.argv)


if __name__ == "__main__":
    main()
