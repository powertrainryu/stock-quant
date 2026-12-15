"""후보군(흑자전환 이력) 회사의 사업보고서 본문을 받아 캐시한다 — A1·A2 검증용.

titles_A.csv(정기보고서 목록)에서 '사업보고서 (YYYY.12)' 를 고르고, 흑자전환한 해(fy)와
그 전해(fy-1) 것을 disclosure.fetch_text 로 받는다(캐시 .v2.txt). 이미 있으면 건너뜀.
호출 간격 0.6초 · nice · 연속 실패 5회면 멈춤. 재실행하면 이어서 받는다.
"""
import re, sys, time, glob, os
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config, disclosure


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except (TypeError, ValueError):
        return None


def main():
    ann = defaultdict(dict)
    for f in ("qfin.csv", "qfin_delisted.csv"):
        p = config.DATA_DIR / f
        if p.exists():
            for r in config.read_csv(p):
                if r["보고서"] == "4Q":
                    ann[int(r["연도"])][r["종목코드"]] = (num(r["영익_당기"]), num(r["영익_전기"]))
    want = set()                                   # (종목코드, 결산연도)
    for fy, d in ann.items():
        for c, (o1, o0) in d.items():
            if o1 is not None and o0 is not None and o0 < 0 < o1:
                want.add((c, fy)); want.add((c, fy - 1))
    titles = config.read_csv(config.DATA_DIR / "titles_A.csv")
    docs = {}
    for r in titles:
        t = r["제목"]
        if not t.startswith("사업보고서"):
            continue
        m = re.search(r"\((\d{4})\.(\d{2})\)", t)
        if not m:
            continue
        key = (r["종목코드"], int(m.group(1)))
        if key in want and key not in docs:        # 정정본이 있으면 먼저 나온(원본) 것
            docs[key] = r["접수번호"]
    cache = config.DATA_DIR / "disclosure_text"
    todo = [(k, rc) for k, rc in docs.items() if not glob.glob(str(cache / f"{rc}*"))]
    print(f"필요한 사업보고서 {len(docs):,}건(회사·연도) · 이미 캐시 {len(docs) - len(todo):,} · 받을 것 {len(todo):,}", flush=True)
    fail, streak, t0 = 0, 0, time.time()
    for i, (k, rc) in enumerate(todo, 1):
        try:
            t = disclosure.fetch_text(rc)
            if not t:
                raise RuntimeError("빈 본문")
            streak = 0
        except Exception as e:
            fail += 1; streak += 1
            print(f"  {k} {rc} 실패({type(e).__name__})", flush=True)
            if streak >= 5:
                print("  연속 5회 실패 — 멈춥니다", flush=True); break
            time.sleep(20)
        if i % 100 == 0:
            el = time.time() - t0
            print(f"  {i}/{len(todo)} · 경과 {el/60:.0f}분 · 남은 예상 {el/i*(len(todo)-i)/60:.0f}분 · 실패 {fail}", flush=True)
        time.sleep(0.6)
    print(f"끝 — 실패 {fail}", flush=True)


if __name__ == "__main__":
    main()
