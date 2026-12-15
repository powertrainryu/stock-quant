"""날짜별 수급(외국인·기관·개인 순매수 수량) — 네이버 모바일 API, 종목당 페이지 넘김.

KRX 가 로그인을 거부해(실패 호출 7,400번 뒤) 대체 경로. 수량이라 금액은 종가×수량으로 근사.
DATA_DIR/naver_flows/{code}.csv. 이미 있으면 건너뜀. 연속 3회 실패면 멈춤(재시도 루프 없음).
실행:  python naver_flows_fetch.py 코드 코드 …   또는   python naver_flows_fetch.py --all
"""
import sys, time
from pathlib import Path
import requests
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

OUT = config.DATA_DIR / "naver_flows"
OUT.mkdir(exist_ok=True)
URL = "https://m.stock.naver.com/api/stock/{code}/trend"
SINCE, PAGE = "20190101", 60   # 80부터 HTTP 400
S = requests.Session()
S.headers["User-Agent"] = "Mozilla/5.0 (iPhone; CPU iPhone OS 17_0 like Mac OS X)"


def n(v):
    try:
        return float(str(v).replace(",", "").replace("+", ""))
    except ValueError:
        return 0.0


def fetch(code):
    """최신 60일부터 bizdate 를 거슬러 올라가며 받는다.

    `page` 는 무시된다(1·2·3 페이지가 전부 같은 최신 60일) — 그걸 모르고 무한 반복을
    돌렸다. `bizdate=YYYYMMDD` 는 그 날짜 직전 60일을 준다(끝 날짜 제외).
    """
    rows, seen, end = [], set(), None
    for _ in range(60):                                   # 60×60일 ≈ 14년 상한
        params = {"pageSize": PAGE}
        if end:
            params["bizdate"] = end
        r = S.get(URL.format(code=code), params=params, timeout=15)
        if r.status_code != 200:
            raise RuntimeError(f"HTTP {r.status_code}")
        d = r.json()
        items = d if isinstance(d, list) else d.get("list", [])
        if not items:
            break
        new = [it for it in items if it["bizdate"] not in seen]
        if not new:
            break
        for it in new:
            seen.add(it["bizdate"])
            rows.append({"일자": it["bizdate"], "외인수량": n(it.get("foreignerPureBuyQuant")),
                         "기관수량": n(it.get("organPureBuyQuant")), "개인수량": n(it.get("individualPureBuyQuant")),
                         "종가": n(it.get("closePrice")), "거래량": n(it.get("accumulatedTradingVolume"))})
        oldest = min(it["bizdate"] for it in items)
        if oldest < SINCE or len(items) < PAGE:
            break
        end = oldest
        time.sleep(0.25)
    return sorted((x for x in rows if x["일자"] >= SINCE), key=lambda x: x["일자"])


def main():
    if "--all" in sys.argv:
        codes = sorted({r["종목코드"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")})
    else:
        codes = [a for a in sys.argv[1:] if a.isdigit()]
    todo = [c for c in codes if not (OUT / f"{c}.csv").exists()]
    print(f"대상 {len(codes)} · 받을 것 {len(todo)}", flush=True)
    streak, t0 = 0, time.time()
    for i, c in enumerate(todo, 1):
        try:
            rows = fetch(c)
            config.write_csv(OUT / f"{c}.csv", rows, allow_empty=True)
            streak = 0
        except Exception as e:
            streak += 1
            print(f"  {c} 실패({type(e).__name__}: {str(e)[:50]}) {streak}회째", flush=True)
            if streak >= 3:
                print("  연속 3회 실패 — 멈춥니다", flush=True)
                break
            time.sleep(20)
            continue
        if i % 100 == 0:
            el = time.time() - t0
            print(f"  {i}/{len(todo)} · 경과 {el/60:.0f}분 · 남은 예상 {el/i*(len(todo)-i)/60:.0f}분", flush=True)
        time.sleep(0.3)
    print(f"끝 — 파일 {len(list(OUT.glob('*.csv')))}개", flush=True)


if __name__ == "__main__":
    main()
