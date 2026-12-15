"""후보 규칙을 분기마다 새로 계산하면 나아지나 — '최근 사업연도' 대신 '최근 4분기 합(TTM)'.

지금 규칙은 사업보고서(1년에 한 번) 숫자로 PER·매출 증가를 본다. 11월엔 이미 10개월 묵은 숫자다.
분기 보고서까지 합쳐 최근 4분기 순이익·매출로 다시 재면 더 나은지 잰다.

미리 정한 판 (돌리기 전에 적음)
  기준일    해마다 4/15(사업보고서 뒤) · 6/1(1분기 뒤) · 9/1(반기 뒤) · 12/1(3분기 뒤), 2016~2025
  두 규칙   A '사업연도' : 그날까지 나온 가장 최근 사업보고서로 PER<15·매출+10%
            T 'TTM'      : 그날까지 제출된 최근 4개 보고서(분기 3개월 값, 4분기 = 연간 − 1~3분기)의 합으로
                           PER = 그날 시총 ÷ 4분기 순이익 합, 매출 증가 = 4분기 매출 합 ÷ 작년 같은 4분기 합
  공통      시총 500억·거래대금 5억 이상, 종가·시총은 거래소 캐시, 폐지되면 마지막 종가
  잼        3·6·12개월 뒤 수익 중앙값 − 전 종목 중앙값
  합격      T 의 6개월 초과가 A 보다 2016~19 기준일 평균에서도, 2020~25 기준일 평균에서도 높고,
            기준일끼리 맞대어 이긴 비율 55% 이상. 통과하면 live 규칙을 TTM 으로 바꾼다.
한계   DART 다중회사 분기 재무는 2016 1분기부터라 TTM 은 2017-06 기준일부터 잴 수 있다(그 전 기준일은 빠진다).
       재무를 낸 회사 목록은 DART 고유번호 파일(지금 기준) — 오래전 폐지된 회사 일부가 빠진다(두 규칙 똑같이).

결과(2026-11-12) — 불합격, 사업연도 규칙 유지
  기준일 36개(2017-04~2025-12) 6개월: A +3.3%p(31/36 이김) · T +3.3%p(32/36) · 2016~19 A +1.2 T +1.9 · 2020~ A +4.3 T +4.0
  12개월: A +4.9(33/35) · T +4.3(29/35). TTM 은 이득이 없다.
  덤: 사업연도 규칙은 '언제 사도' 됐다 — 4개 시기 × 9년 36번 중 6개월 31번·12개월 33번 시장 중앙을 이김.

  python research/ttm_test.py
결과: DATA_DIR/ttm_test.json
"""
import json
import statistics as S
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config                 # noqa: E402
import market_scan as MS      # noqa: E402
import recommend as RC        # noqa: E402
import rule_robust as R       # noqa: E402

CACHE = config.DATA_DIR / "ttm"
OUT = config.DATA_DIR / "ttm_test.json"
RCS = ("11013", "11012", "11014", "11011")        # 1분기·반기·3분기·사업
NET = ("당기순이익", "당기순이익(손실)", "분기순이익", "분기순이익(손실)", "반기순이익", "반기순이익(손실)",
       "연결당기순이익", "연결분기순이익", "연결반기순이익")


def fetch(year: int, rc: str, corps: list[str]) -> dict:
    p = CACHE / f"{year}_{rc}.json"
    if p.exists():
        return json.loads(p.read_text())
    got = {}
    for i in range(0, len(corps), 100):
        for r in RC._fin_batch(corps[i:i + 100], year, rc):
            sc = (r.get("stock_code") or "").strip()
            nm = RC._flat(r.get("account_nm"))
            kind = "s" if nm in RC.SALES else "n" if nm in NET else None
            if not sc or not kind:
                continue
            g = got.setdefault(sc, {})
            if g.get(f"{kind}fs") == "CFS" and r.get("fs_div") != "CFS":
                continue
            g[f"{kind}fs"] = r.get("fs_div")
            g[kind], g[kind + "0"] = RC._num(r.get("thstrm_amount")), RC._num(r.get("frmtrm_amount"))
            g["filed"] = (r.get("rcept_no") or "")[:8]
        time.sleep(0.05)
    CACHE.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(got, ensure_ascii=False))
    print(f"  {year} {rc}: {len(got)}곳", flush=True)
    return got


def ttm(fin, code, asof):
    """asof 전에 제출된 최근 4개 보고서로 (4분기 순이익, 4분기 매출, 작년 같은 4분기 매출). 모자라면 None."""
    reps = []          # (연도, 순번 0~3, 값)
    for (y, rc), d in fin.items():
        g = d.get(code)
        if g and g.get("filed") and g["filed"] < asof:
            reps.append((y, RCS.index(rc), g))
    reps.sort(key=lambda t: (t[0], t[1]))
    if len(reps) < 4:
        return None
    last4 = reps[-4:]
    # 연속된 4개 분기여야 한다
    seq = [y * 4 + q for y, q, _ in last4]
    if seq != list(range(seq[0], seq[0] + 4)):
        return None
    net = sales = sales0 = 0.0
    for y, q, g in last4:
        if q == 3:              # 4분기 = 연간 − 같은 해 1~3분기
            parts = [fin.get((y, rc), {}).get(code) for rc in RCS[:3]]
            if any(p is None for p in parts):
                return None
            try:
                n = g["n"] - sum(p["n"] for p in parts)
                s = g["s"] - sum(p["s"] for p in parts)
                s0 = g["s0"] - sum(p["s0"] for p in parts)
            except (KeyError, TypeError):
                return None
        else:
            n, s, s0 = g.get("n"), g.get("s"), g.get("s0")
            if n is None or s is None or s0 is None:
                return None
        net, sales, sales0 = net + n, sales + s, sales0 + s0
    return net, sales, sales0


def annual(fin, code, asof):
    best = None
    for (y, rc), d in fin.items():
        g = d.get(code)
        if rc == "11011" and g and g.get("filed") and g["filed"] < asof and (best is None or y > best[0]):
            best = (y, g)
    if not best:
        return None
    g = best[1]
    if g.get("n") is None or g.get("s") is None or g.get("s0") is None:
        return None
    return g["n"], g["s"], g["s0"]


def passes(v, cap):
    if not v:
        return False
    n, s, s0 = v
    return n > 0 and cap / n < 15 and s0 and s0 > 0 and (s / s0 - 1) * 100 >= 10


def main() -> None:
    corp = {str(r["stock_code"]).zfill(6): r["corp_code"]
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
    corps = sorted(set(corp.values()))
    print(f"재무 받기 — 회사 {len(corps)}곳 × 2015~2025 × 4개 보고서", flush=True)
    fin = {}
    for y in range(2015, 2026):
        for rc in RCS:
            fin[(y, rc)] = fetch(y, rc, corps)

    rows = []
    for yr in range(2016, 2026):
        for md in ("0415", "0601", "0901", "1201"):
            t0 = R.on_or_before(f"{yr}{md}")
            a = R.day(t0)
            univ = {c: v for c, v in a.items() if c[-1] == "0" and v["cap"] >= MS.MIN_MARKET_CAP
                    and v["val"] >= MS.MIN_TURNOVER and v["close"] > 0}
            rec = {"기준일": t0}
            for mth in (3, 6, 12):
                ret = {}
                for c, v in univ.items():
                    e = R.exit_px(c, t0, R.shift(t0, mth))
                    if e and 0.5 <= e[1] / max(v["shares"], 1) <= 2:
                        ret[c] = (e[0] / v["close"] - 1) * 100
                if len(ret) < 300:
                    continue
                bm = S.median(ret.values())
                pa = [ret[c] for c in ret if passes(annual(fin, c, t0), univ[c]["cap"])]
                pt = [ret[c] for c in ret if passes(ttm(fin, c, t0), univ[c]["cap"])]
                if len(pa) >= 10 and len(pt) >= 10:
                    rec[f"A{mth}"], rec[f"T{mth}"] = S.median(pa) - bm, S.median(pt) - bm
                    rec[f"nA{mth}"], rec[f"nT{mth}"] = len(pa), len(pt)
            rows.append(rec)
            print(f"  {t0}: " + " · ".join(f"{k} {rec[k]:+.1f}" for k in ("A6", "T6", "A12", "T12") if k in rec)
                  + (f" (A {rec.get('nA6')}곳 / T {rec.get('nT6')}곳)" if "nA6" in rec else ""), flush=True)

    print("\n■ 결과 — 기준일 평균 초과 %p (전 종목 중앙 대비)")
    out = {"기준일별": rows}
    for mth in (3, 6, 12):
        k = [r for r in rows if f"A{mth}" in r]
        if not k:
            continue
        early = [r for r in k if r["기준일"] < "20200101"]
        late = [r for r in k if r["기준일"] >= "20200101"]
        f = lambda rs, key: S.mean(r[key] for r in rs) if rs else float("nan")
        h2h = sum(r[f"T{mth}"] > r[f"A{mth}"] for r in k) / len(k) * 100
        line = (f"  {mth:>2}개월  A {f(k, f'A{mth}'):+.1f} (이김 {sum(r[f'A{mth}'] > 0 for r in k)}/{len(k)}) · "
                f"T {f(k, f'T{mth}'):+.1f} (이김 {sum(r[f'T{mth}'] > 0 for r in k)}/{len(k)}) · "
                f"2016~19 A {f(early, f'A{mth}'):+.1f} T {f(early, f'T{mth}'):+.1f} · "
                f"2020~ A {f(late, f'A{mth}'):+.1f} T {f(late, f'T{mth}'):+.1f} · T 가 이긴 기준일 {h2h:.0f}%")
        print(line)
        out[f"{mth}개월"] = {"A": f(k, f"A{mth}"), "T": f(k, f"T{mth}"), "A_early": f(early, f"A{mth}"),
                            "T_early": f(early, f"T{mth}"), "A_late": f(late, f"A{mth}"), "T_late": f(late, f"T{mth}"),
                            "T승률": h2h, "n": len(k)}
    m6 = out.get("6개월", {})
    ok = bool(m6) and m6["T_early"] > m6["A_early"] and m6["T_late"] > m6["A_late"] and m6["T승률"] >= 55
    out["합격"] = ok
    print(f"\n■ {'합격 — TTM 으로 바꾼다' if ok else '불합격 — 사업연도 규칙 유지'}")
    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1, default=str)
    print(f"→ {OUT}")


if __name__ == "__main__":
    main()
