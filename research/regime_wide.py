"""발굴 기준(value·quality·turnaround)을 10개 국면(2015~2024 결산)에서, 망한 회사까지 넣고 잰다.

verify_regime.py 와 다른 점
  · 그때 상장돼 있던 전 종목을 쓴다(거래소 Open API 과거 일별 자료 — 나중에 폐지된 회사 포함).
    verify_regime 은 오늘 기준으로 만든 market_scan 을 써서 망한 회사가 애초에 빠져 있었다.
  · 6개월 사이에 상장폐지되면 '마지막 거래일 종가' 로 판다(정리매매 포함). 빼지 않는다.
  · 결산 2015~2024 = 10국면 (DART 다중회사 재무는 2015년부터).

미래를 훔쳐보지 않도록 — 기준일은 결산 공개 뒤 8월 18일(그날 또는 전 영업일), 6개월 뒤 2월 17일.
1차 컷은 market_scan 과 같다 — 기준일 시총 500억 이상 · 거래대금 5억 이상.

한계
  · 종가는 수정주가가 아니다. 6개월 사이 상장주식수가 절반 아래·두 배 위로 바뀐 종목은 뺀다(분할·병합).
  · 영업손익 기준 '적자'(market_scan 과 같음). 재무는 DART 다중회사 주요계정.

  python research/regime_wide.py
결과: DATA_DIR/regime_wide.csv (국면 × 기준별 성적)
"""
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config            # noqa: E402
import krx_open          # noqa: E402
import market_scan as MS  # noqa: E402
import shortlist as SL   # noqa: E402

YEARS = range(2015, 2025)
CACHE = config.DATA_DIR / "regime_wide"
OUT = config.DATA_DIR / "regime_wide.csv"


def fin_year(ccs: list[str], year: int) -> dict:
    p = CACHE / f"fin_{year}.json"
    if p.exists():
        got = json.loads(p.read_text())
        miss = [c for c in ccs if c not in got]
        if len(miss) < 50:          # 재무 미제출은 원래 빈다 — 조금 빈 건 다시 안 부른다
            return got
    got = dict(MS.financials(ccs, str(year)))
    if got:
        CACHE.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(got, ensure_ascii=False))
    return got


def exit_close(code: str, t0: str, t1: str):
    """t1 종가. t1 전에 거래가 끊겼으면(폐지) 마지막으로 거래된 날의 종가와 주식수."""
    _, rows = krx_open.nearest(t1)
    if code in rows:
        return rows[code]
    d, end = datetime.strptime(t1, "%Y%m%d"), datetime.strptime(t0, "%Y%m%d")
    while d > end:
        d -= timedelta(days=1)
        if d.weekday() >= 5:
            continue
        r = krx_open.day_rows(d.strftime("%Y%m%d")).get(code)
        if r:
            return r
    return None


def median(xs):
    xs = sorted(xs)
    n = len(xs)
    return xs[n // 2] if n % 2 else (xs[n // 2 - 1] + xs[n // 2]) / 2


def main() -> None:
    corp = {}
    for r in config.read_csv(config.DATA_DIR / "corp_codes.csv"):
        if r.get("stock_code"):
            corp[str(r["stock_code"]).zfill(6)] = (r["corp_code"], r["corp_name"])
    got = {k: [] for k in SL.PROFILES}
    out = []
    print("발굴 기준 × 10국면 (망한 회사 포함, 거래소 Open API)\n")
    for fy in YEARS:
        t0, a = krx_open.nearest(f"{fy + 1}0818")
        t1, _ = krx_open.nearest(f"{fy + 2}0217")
        univ = {c: v for c, v in a.items() if c in corp and c[-1] == "0"
                and v["cap"] >= MS.MIN_MARKET_CAP and v["val"] >= MS.MIN_TURNOVER}
        ccs = [corp[c][0] for c in univ]
        fin, prev = fin_year(ccs, fy), fin_year(ccs, fy - 1) if fy > 2015 else {}
        rows, gone = [], 0
        for code, v in univ.items():
            f = fin.get(corp[code][0])
            if not f:
                continue
            e = exit_close(code, t0, t1)
            if not e or v["close"] <= 0 or not 0.5 <= e["shares"] / max(v["shares"], 1) <= 2:
                continue
            _, rows1 = krx_open.nearest(t1)
            gone += code not in rows1
            cap, net, eq = v["cap"], f.get("당기순이익"), f.get("자본총계")
            sales, op, debt = f.get("매출액"), f.get("영업이익"), f.get("부채총계")
            pf = prev.get(corp[code][0], {})
            rows.append({
                "종목코드": code, "종목명": corp[code][1],
                "ret": (e["close"] / v["close"] - 1) * 100,
                "PER": round(cap / net, 1) if net and net > 0 else None,
                "PBR": round(cap / eq, 2) if eq and eq > 0 else None,
                "이익률": round(op / sales * 100, 1) if sales and op else None,
                "부채비율": round(debt / eq * 100, 1) if debt and eq and eq > 0 else None,
                "적자": bool(op is not None and op < 0),
                "전년적자": bool(pf.get("영업이익") is not None and pf["영업이익"] < 0) if fy > 2015 else False,
            })
        if not rows:
            print(f"{fy}: 자료 없음")
            continue
        bm = median([r["ret"] for r in rows])
        print(f"── {fy}년 결산 · {t0} → {t1} · 전 종목 중앙 {bm:+.1f}% ({len(rows)}종목, 그새 폐지 {gone})")
        for key, prof in SL.PROFILES.items():
            if key == "turnaround" and fy == 2015:
                continue      # 2014 재무가 없다(DART 다중회사는 2015~)
            pick = [r["ret"] for r in rows if prof["조건"](r)]
            if len(pick) < 5:
                print(f"   {key:<12}{len(pick):>5}   표본 부족")
                continue
            pm = median(pick)
            beat = sum(x > bm for x in pick) / len(pick) * 100
            got[key].append(pm - bm)
            out.append({"결산": fy, "기준일": t0, "끝": t1, "기준": key, "종목수": len(pick),
                        "중앙수익%": round(pm, 1), "시장중앙%": round(bm, 1), "초과%p": round(pm - bm, 1),
                        "이긴비율%": round(beat)})
            print(f"   {key:<12}{len(pick):>5}{pm:>8.1f}%{pm - bm:>+8.1f}%p{beat:>7.0f}% 이김")
        print(flush=True)
    config.write_csv(OUT, out)
    print("=" * 58)
    for k, v in got.items():
        if v:
            print(f"{k:<12}{len(v)}개 국면 중 {sum(x > 0 for x in v)}개 앞섬 · "
                  f"평균 {sum(v) / len(v):+.1f}%p · 중앙 {median(v):+.1f}%p")
    print(f"\n→ {OUT}")


if __name__ == "__main__":
    main()
