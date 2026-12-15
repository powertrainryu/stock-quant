"""캐시된 사업보고서 본문에서 수주잔고(backlog)와 매출구성(sales_mix)을 뽑아 CSV 로.

annual_fetch 가 받아 둔 (종목코드, 결산연도) → 접수번호 를 다시 만들고, 캐시가 있는 것만 읽는다.
결과: DATA_DIR/annual_backlog.csv (종목코드·연도·수주금액·종류) · DATA_DIR/annual_mix.csv (종목코드·연도·품목·금액)
한 번 파싱한 접수번호는 건너뛴다(재실행 가능). HDD 라 nice 로 돌릴 것.
"""
import re, sys, glob, json
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config, disclosure, backlog

B_OUT = config.DATA_DIR / "annual_backlog.csv"
M_OUT = config.DATA_DIR / "annual_mix.csv"
DONE = config.DATA_DIR / "annual_parse_done.json"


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
                    ann[int(r["연도"])][r["종목코드"]] = (num(r["영익_당기"]), num(r["영익_전기"]), num(r["매출_당기"]))
    want = set()
    for fy, d in ann.items():
        for c, (o1, o0, _) in d.items():
            if o1 is not None and o0 is not None and o0 < 0 < o1:
                want.add((c, fy)); want.add((c, fy - 1))
    docs = {}
    for r in config.read_csv(config.DATA_DIR / "titles_A.csv"):
        t = r["제목"]
        m = re.search(r"\((\d{4})\.(\d{2})\)", t) if t.startswith("사업보고서") else None
        if m and (r["종목코드"], int(m.group(1))) in want and (r["종목코드"], int(m.group(1))) not in docs:
            docs[(r["종목코드"], int(m.group(1)))] = r["접수번호"]
    cache = config.DATA_DIR / "disclosure_text"
    done = set(json.loads(DONE.read_text())) if DONE.exists() else set()
    brows = config.read_csv(B_OUT) if B_OUT.exists() else []
    mrows = config.read_csv(M_OUT) if M_OUT.exists() else []
    todo = [(k, rc) for k, rc in docs.items() if rc not in done and glob.glob(str(cache / f"{rc}*"))]
    print(f"대상 {len(docs):,} · 캐시 있고 아직 안 읽은 것 {len(todo):,}", flush=True)
    nb = nm = 0
    for i, ((c, fy), rc) in enumerate(todo, 1):
        try:
            text = disclosure.fetch_text(rc)                 # 캐시에서 읽는다(네트워크 없음)
        except Exception:
            continue
        v, kind, why = backlog.backlog(text)
        brows.append({"종목코드": c, "연도": fy, "접수번호": rc, "수주금액": f"{v:.0f}" if v is not None else "",
                      "종류": kind or "", "비고": "" if v is not None else why[:30]})
        nb += v is not None
        total = ann.get(fy, {}).get(c, (None, None, None))[2]
        try:
            mix = disclosure.sales_mix(text, total)
        except Exception:
            mix = []
        for name, amt in mix:
            mrows.append({"종목코드": c, "연도": fy, "접수번호": rc, "품목": name[:40], "금액": f"{amt:.0f}"})
        nm += bool(mix)
        done.add(rc)
        if i % 200 == 0:
            config.write_csv(B_OUT, brows); config.write_csv(M_OUT, mrows); DONE.write_text(json.dumps(sorted(done)))
            print(f"  {i}/{len(todo)} · 수주 읽음 {nb} · 매출구성 읽음 {nm}", flush=True)
    config.write_csv(B_OUT, brows, allow_empty=True); config.write_csv(M_OUT, mrows, allow_empty=True)
    DONE.write_text(json.dumps(sorted(done)))
    print(f"끝 — 문서 {len(todo):,} · 수주 읽음 {nb} · 매출구성 읽음 {nm}", flush=True)


if __name__ == "__main__":
    main()
