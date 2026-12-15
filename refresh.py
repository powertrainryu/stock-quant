"""보유·관심 종목의 공시·뉴스를 자주 갱신한다.

매일 한 번 도는 작업(20:10)에는 이 둘이 빠져 있었다. 그래서 종목 상세를 열면
어제 뉴스와 어제 공시를 보게 됐다. 장중에 새 공시가 뜨면 그게 제일 중요한데
다음 날에야 보이는 건 늦다.

주기를 나눈 이유
  공시   4종목 목록 조회에 4초. 5분마다 돌려도 부담이 없다.
         새로 뜬 것만 본문을 읽으므로 평소에는 0건이라 더 싸다.
  뉴스   구글 RSS 응답이 느려 4종목에 40초 남짓. 30분에 한 번만 돈다 —
         뉴스는 그 사이에 크게 안 바뀌고, 자주 두드릴 이유도 없다.

실행:  python refresh.py            # 공시 + (15분 지났으면) 뉴스
       python refresh.py --news     # 뉴스도 지금 바로
       python refresh.py --disc     # 공시만
"""

import csv
import sys
import time
from datetime import date, timedelta

import requests

import config
import disclosure
import universe

LIST_API = "https://opendart.fss.or.kr/api/list.json"
LOOKBACK = 14                 # 최근 며칠 공시를 확인할지
NEWS_EVERY = 30 * 60          # 뉴스 최소 간격(초)
NEWS_DAYS = 14
STAMP = config.DATA_DIR / ".news_stamp"


def due(name: str, seconds: int) -> bool:
    """이 작업을 다시 할 때가 됐나. 마지막 실행 시각을 파일로 남긴다."""
    f = config.DATA_DIR / f".stamp_{name}"
    try:
        return time.time() - f.stat().st_mtime >= seconds
    except OSError:
        return True


def mark(name: str) -> None:
    (config.DATA_DIR / f".stamp_{name}").write_text(str(int(time.time())),
                                                    encoding="utf-8")


def targets() -> list[dict]:
    matched, _, _ = universe.resolve()
    return [c for c in matched if c["group"] in ("보유", "관심")]


def recent_reports(corp_code: str, days: int = LOOKBACK) -> list[dict]:
    end = date.today()
    bgn = end - timedelta(days=days)
    try:
        body = config.session().get(LIST_API, timeout=25, params={
            "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
            "bgn_de": bgn.strftime("%Y%m%d"), "end_de": end.strftime("%Y%m%d"),
            "page_count": 100}).json()
    except Exception:
        return []
    return body.get("list", []) if body.get("status") == "000" else []


def path_for(name: str):
    return config.DATA_DIR / f"deepdive_{name}.csv"


def known_receipts(name: str) -> tuple[set[str], list[dict]]:
    """이미 분석해 둔 접수번호와 기존 행들."""
    p = path_for(name)
    if not p.exists():
        return set(), []
    with p.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))
    got = set()
    for r in rows:
        link = r.get("링크") or ""
        if "rcpNo=" in link:
            got.add(link.split("rcpNo=")[-1].strip())
    return got, rows


def refresh_disclosures() -> int:
    """새로 뜬 공시만 본문을 읽어 붙인다. 추가된 건수를 돌려준다."""
    import deepdive as dd
    added_total = 0
    first_done = False

    for corp in targets():
        name = corp["corp_name"]
        seen, rows = known_receipts(name)
        if not rows:
            # 새로 담은 종목이다. 전수조사를 한 번 해 줘야 그 뒤로 증분이 된다.
            # 한 번에 하나씩만 — 종목당 1~2분이라 여러 개를 몰아 하면 주기를 넘긴다.
            if first_done:
                print(f"  {name:<14} 첫 분석 대기 (다음 차례에)")
                continue
            print(f"  {name:<14} 처음 담긴 종목 — 공시 전수조사 시작")
            try:
                dd.run(name, years=2)
                first_done = True
                seen, rows = known_receipts(name)
            except Exception as e:
                print(f"  {name:<14} 전수조사 실패 — {type(e).__name__}")
            if not rows:
                continue

        fresh = [d for d in recent_reports(corp["corp_code"])
                 if d.get("rcept_no") and d["rcept_no"] not in seen
                 and not dd.is_routine(d.get("report_nm", ""))]
        # 새 공시가 없어도 아래 '다시 읽기' 는 거쳐야 한다. 여기서 빠져나가면
        # 못 읽고 넘어간 줄이 영영 그대로 남는다.
        if not fresh:
            print(f"  {name:<14} 새 공시 없음")
            time.sleep(0.1)

        new_rows = []
        for d in fresh:
            title = (d.get("report_nm") or "").strip()
            rc = d["rcept_no"]
            사건 = 요약 = 반환 = 톤 = ""
            real = title
            # 유형이 잡히든 안 잡히든 본문은 읽어 본다. 여기가 '새로 들어오는
            # 공시' 가 지나는 길이라, 전체 재수집 때만 요약기를 거치면 매일
            # 새 공시가 '원문 확인 필요' 로 화면에 올라온다
            # (엘앤씨바이오 파생상품 손실 공시가 그렇게 나갔다).
            try:
                f = disclosure.facts(disclosure.fetch_text(rc), title)
                real = f.get("제목") or title
                사건 = f.get("사건", "")
                요약 = " | ".join(" ".join(m["금액"])
                                 for m in f.get("금액문장", [])[:2])
                반환 = str(f.get("반환의무", ""))[:60]
                # 정기보고서면 좋고 나쁨까지 매긴다. 이 길(30분 증분)에서
                # 안 매기면 같은 공시가 들어온 경로에 따라 다르게 보인다 —
                # 전수조사로 들어온 것만 판정이 붙고, 장중에 뜬 것은 안 붙어
                # 알림에서 악재가 통째로 빠진다.
                if f.get("정기보고서"):
                    사건2, 톤, 판정 = dd.periodic_view(
                        corp.get("stock_code", ""), title, f["정기보고서"])
                    if 판정:
                        요약 = " · ".join(x for x in (사건2, f"→ {판정}") if x)
            except Exception:
                요약 = "본문 아직 없음 — 다음 수집 때 다시 시도"
            if not 사건 and not 요약:
                import explain as _ex
                # 제목만으로 뜻이 나오면 화면이 이미 설명한다. 그때는 비워 둔다.
                if not (_ex.explain(title) or {}).get("뜻"):
                    요약 = "본문에서 수치를 찾지 못했습니다"
            new_rows.append({
                "일자": d.get("rcept_dt", ""), "제목": real, "사건": 사건,
                "요약": 요약, "톤": 톤, "반환의무": 반환,
                "링크": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rc}",
            })
            time.sleep(0.15)

        rows += new_rows

        # 지난번에 못 읽고 넘어간 줄을 다시 시도한다. 공시 직후에는 원문이
        # 아직 안 올라와 있어 실패하는데, 그대로 두면 다음 전수조사(며칠 뒤)
        # 까지 '원문 확인 필요' 가 화면에 남는다. 여기가 30분마다 도는 길이니
        # 여기서 되돌아보는 것이 맞다.
        PENDING = ("유형 미인식", "본문 아직 없음", "본문에서 수치를 찾지 못")
        # 최근 것만 다시 본다. 오래된 공시가 지금까지 안 읽혔다면 앞으로도
        # 안 읽힌다 — 그런 걸 30분마다 계속 두드리면 DART 만 괴롭힌다.
        # '원문이 아직 안 올라왔다' 는 며칠 안쪽에서만 말이 되는 얘기다.
        cutoff = (date.today() - timedelta(days=7)).strftime("%Y%m%d")
        retried = 0
        for r in rows:
            if retried >= 10:              # 한 번에 몰아 두드리지 않는다
                break
            if (r.get("사건") or "").strip():
                continue
            if (r.get("일자") or "") < cutoff:
                continue
            if not any(k in (r.get("요약") or "") for k in PENDING):
                continue
            rc = (r.get("링크") or "").rsplit("=", 1)[-1]
            if not rc.isdigit():
                continue
            try:
                f = disclosure.facts(disclosure.fetch_text(rc), r.get("제목", ""))
            except Exception:
                continue
            if f.get("사건"):
                r["사건"] = f["사건"]
                r["요약"] = ""
                retried += 1
            elif (__import__("explain").explain(r.get("제목", "")) or {}).get("뜻"):
                r["요약"] = ""          # 제목만으로 화면이 설명한다
                retried += 1
        if retried:
            print(f"  {name:<14} 못 읽었던 공시 {retried}건 다시 읽음")

        rows.sort(key=lambda r: r.get("일자", ""))       # 파일은 시간순으로 둔다
        config.write_csv(path_for(name), rows)
        added_total += len(new_rows)
        print(f"  {name:<14} 새 공시 {len(new_rows)}건 추가")
        for r in new_rows:
            print(f"      {r['일자']}  {r['제목'][:52]}")

    return added_total


def news_due() -> bool:
    try:
        return time.time() - STAMP.stat().st_mtime >= NEWS_EVERY
    except OSError:
        return True


def refresh_news() -> None:
    import news
    names = [c["corp_name"] for c in targets()]
    news.save(names, NEWS_DAYS)
    STAMP.write_text(str(int(time.time())), encoding="utf-8")


def main() -> None:
    argv = sys.argv[1:]
    only_news = "--news" in argv
    only_disc = "--disc" in argv

    if not only_news:
        t = time.time()
        n = refresh_disclosures()
        print(f"공시 확인 {time.time() - t:.1f}s · 새로 붙인 것 {n}건")

    if only_disc:
        return
    if only_news or news_due():
        t = time.time()
        refresh_news()
        print(f"뉴스 갱신 {time.time() - t:.1f}s")
    else:
        left = NEWS_EVERY - (time.time() - STAMP.stat().st_mtime)
        print(f"뉴스는 건너뜀 ({left / 60:.0f}분 뒤 갱신)")


if __name__ == "__main__":
    main()
