"""부실 점수·경고 공시가 '수익' 에도 도움이 되나 — 후보 규칙(PER<15·매출+10%) 안에서 잰다.

지금 후보 목록은 (1) 90일 경고 공시(전환사채·유상증자·전환청구·최대주주변경) (2) 부실 탐지 주의/위험 을 뺀다.
(1) 은 옛 흑자전환 후보군에서, (2) 는 '상장폐지 예측' 으로만 검증했다. 새 규칙 안에서 수익을 지키는지는 안 쟀다.

판: rule_robust 와 같다(결산 2016~2024, 8/18 진입, 6·12개월, 전 종목 중앙 대비, 폐지는 마지막 종가).
공시: 그해 규칙을 통과한 회사마다 DART 공시 목록 전체(detector_data.history 캐시 재사용).
점수: distress.py 와 같은 점수표를 진입일 기준으로(동전주는 진입일 종가 1,000원 미만으로 대신 — 시총 500억 이상이라 거의 없음).

미리 정한 합격선 (돌리기 전에 적음)
  X1 부실 4점+ 빼기 · X2 90일 경고 공시 빼기 · X3 둘 다 빼기
      → 뺀 규칙 − 규칙 이 2016~19 평균 > 0 이고 2020~24 평균 > 0 이고 9년 중 5번+ 플러스면 '수익에도 도움'
      (실패해도 빼기는 유지한다 — 폐지 방어는 따로 검증됐다. 대신 화면에 '수익 효과 없음' 이라 적는다)
  S1 보유 중 매도: 6개월 사이 새 공시로 부실 점수가 4점+ 가 되면 다음 거래일 종가에 판다(그 뒤는 현금 0%)
      → 같은 기준으로 '팔기 − 들고 있기' 를 잰다
  비교용: 부실 점수 4점+ 인 규칙 종목만 모은 성적(얼마나 나쁜가)

결과(2026-11-12) — 다섯 개 모두 불합격(수익 효과 없음)
  규칙 통과 종목 중 부실 4점+ 는 해마다 1~8곳(1~5%), 90일 경고는 2~15곳 — 규칙이 이미 부실 회사를 거의 안 고른다.
  X1 -0.28/-0.17 · X2 +0.49/+0.10(4/9) · X3 +0.62/-0.03 · 보유 중 팔기 6개월 -0.37/-0.36 · 12개월 -0.03/+0.28
  → 빼기는 상장폐지 방어로만 유지한다(값이 싸다). 보유 중 매도 규칙은 안 넣는다.
보너스(같은 날, 같은 판) — 몇 곳을 담아야 '그룹 전체' 성적에 가까워지나(큰 3 + 골고루, 6개월)
  5곳 6/9·최악 -9.4 · 10곳 6/9·-2.0 · 20곳 7/9·-0.9 · 30곳 8/9·-0.0 · 50곳 8/9 · 전체 9/9·+0.1
  12개월은 50곳·전체가 9/9. 10곳은 운이 크다.

  python research/distress_returns.py
결과: DATA_DIR/distress_returns.json
"""
import json
import statistics as S
import sys
from collections import Counter
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config                         # noqa: E402
import rule_robust as R               # noqa: E402
from detector_data import history, norm_title  # noqa: E402
import risk_scan as rs                # noqa: E402

OUT = config.DATA_DIR / "distress_returns.json"
WARN = ("전환청구권행사", "최대주주변경", "유상증자", "전환사채")
NOT_WARN = ("종속회사", "자회사", "타법인", "관계회사", "담보제공", "해제", "취소", "철회", "기각")


def counts(items, asof: str):
    """asof 전 1년 정규화 제목 건수 · 3년 경영권분쟁 여부 · 90일 경고 공시 여부."""
    a = datetime.strptime(asof, "%Y%m%d")
    c1, c3, c90 = ((a - timedelta(days=n)).strftime("%Y%m%d") for n in (365, 365 * 3, 90))
    k1, fight, warn = Counter(), False, False
    for d, t in items:
        if not (c3 <= d < asof):
            continue
        if any(kw == "경영권분쟁" for tier, _, kw in rs.classify(t) if tier != "CRITICAL"):
            fight = True
        if d >= c90 and not t.startswith("[") and any(w in t.replace(" ", "") for w in WARN) \
                and not any(n in t.replace(" ", "") for n in NOT_WARN):
            warn = True
        k = norm_title(t)
        if k and d >= c1:
            k1[k] += 1
    return k1, fight, warn


def score(k, fight, sh6, close):
    pts = 0
    if max(k["유상증자결정"], k["전환사채권발행결정"], k["증권발행결과"]) >= 2:
        pts += 3
    if k["소액공모공시서류"] + k["소액공모실적보고서"]:
        pts += 2
    if k["최대주주변경"] + k["최대주주변경을수반하는주식양수도계약체결"]:
        pts += 2
    if k["불성실공시법인지정"] + k["불성실공시법인지정예고"]:
        pts += 2
    if k["의결권대리행사권유참고서류"] >= 2 or fight:
        pts += 2
    if sh6 is not None and sh6 >= 25:
        pts += 1
    if 0 < close < 1000:
        pts += 1
    if k["현금ㆍ현물배당결정"]:
        pts -= 3
    return pts


def next_close(code, d):
    """d 다음 거래일 종가(없으면 None)."""
    i = R.bisect.bisect_right(R.DAYS, d)
    for dd in R.DAYS[i:i + 10]:
        r = R.day(dd).get(code)
        if r:
            return r["close"]
    return None


def main() -> None:
    corp = {str(r["stock_code"]).zfill(6): (r["corp_code"], r["corp_name"])
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
    data = {}
    for fy in R.YEARS:
        t0, rows = R.build(fy, "0818", corp)
        data[fy] = (t0, rows)
    need = sorted({corp[r["code"]][0] for fy in R.YEARS for r in data[fy][1] if R.rule(r)})
    print(f"규칙 통과 회사 {len(need)}곳 공시 목록 (캐시 재사용)", flush=True)
    for i, cc in enumerate(need, 1):
        history(cc)
        if i % 100 == 0:
            print(f"  {i}/{len(need)}", flush=True)

    res = {k: [] for k in ("X1", "X2", "X3", "S1_6", "S1_12", "flag_only")}
    nflag = []
    for fy in R.YEARS:
        t0, rows = data[fy]
        bm = {h: S.median(r[h] for r in rows if h in r) for h in ("r6", "r12") if any(h in r for r in rows)}
        picks = [r for r in rows if R.rule(r) and "r6" in r]
        for r in picks:
            items = history(corp[r["code"]][0]) or []
            k, fight, warn = counts(items, t0)
            r["ds"] = score(k, fight, r["sh6"], R.day(t0)[r["code"]]["close"])
            r["warn"] = warn
            # 보유 중 매도 — 진입 뒤 공시가 날 때마다 그날 기준 점수를 다시 잰다
            r["sell"] = None
            for d, _ in sorted(x for x in items if t0 < x[0]):
                if d > R.shift(t0, 12):
                    break
                k2, f2, _ = counts(items, (datetime.strptime(d, "%Y%m%d") + timedelta(days=1)).strftime("%Y%m%d"))
                if score(k2, f2, r["sh6"], 1000) >= R_CAUTION:
                    r["sell"] = d
                    break
        base6 = S.median(r["r6"] for r in picks) - bm["r6"]

        def ex(sel, h="r6"):
            p = [r[h] for r in picks if sel(r) and h in r]
            return S.median(p) - bm[h] if len(p) >= 8 else None
        x1, x2, x3 = ex(lambda r: r["ds"] < R_CAUTION), ex(lambda r: not r["warn"]), \
            ex(lambda r: r["ds"] < R_CAUTION and not r["warn"])
        res["X1"].append(None if x1 is None else x1 - base6)
        res["X2"].append(None if x2 is None else x2 - base6)
        res["X3"].append(None if x3 is None else x3 - base6)
        flag = [r["r6"] for r in picks if r["ds"] >= R_CAUTION]
        res["flag_only"].append(S.median(flag) - bm["r6"] if len(flag) >= 5 else None)
        nflag.append((len(picks), sum(r["ds"] >= R_CAUTION for r in picks), sum(r["warn"] for r in picks)))

        for h, mth, key in (("r6", 6, "S1_6"), ("r12", 12, "S1_12")):
            if h not in bm:
                res[key].append(None)
                continue
            hold, sold = [], []
            for r in picks:
                if h not in r:
                    continue
                hold.append(r[h])
                if r["sell"] and r["sell"] <= R.shift(t0, mth):
                    px = next_close(r["code"], r["sell"])
                    v0 = R.day(t0)[r["code"]]["close"]
                    sold.append((px / v0 - 1) * 100 if px else r[h])
                else:
                    sold.append(r[h])
            res[key].append(S.median(sold) - S.median(hold) if hold else None)
        print(f"  {fy}: 규칙 {nflag[-1][0]} · 부실 4점+ {nflag[-1][1]} · 90일 경고 {nflag[-1][2]} · "
              f"보유 중 4점+ 된 곳 {sum(1 for r in picks if r['sell'])}", flush=True)

    print("\n■ 결과 — '규칙만' 대비 차이 %p (6개월, 전 종목 중앙 대비)  [2016 … 2024]")
    out = {}
    for key, lab in (("X1", "X1 부실 4점+ 빼기"), ("X2", "X2 90일 경고 공시 빼기"), ("X3", "X3 둘 다 빼기"),
                     ("S1_6", "S1 보유 중 4점+ 되면 팔기(6개월)"), ("S1_12", "S1 같은 규칙(12개월)")):
        xs = res[key]
        tr = [x for fy, x in zip(R.YEARS, xs) if fy < 2020 and x is not None]
        te = [x for fy, x in zip(R.YEARS, xs) if fy >= 2020 and x is not None]
        v = [x for x in xs if x is not None]
        ok = bool(tr and te and S.mean(tr) > 0 and S.mean(te) > 0 and sum(x > 0 for x in v) >= 5)
        out[key] = {"해마다": [None if x is None else round(x, 2) for x in xs],
                    "2016~19": round(S.mean(tr), 2) if tr else None, "2020~24": round(S.mean(te), 2) if te else None,
                    "플러스": f"{sum(x > 0 for x in v)}/{len(v)}", "합격": ok}
        print(f"  {'✔' if ok else '✗'} {lab:<28} 2016~19 {out[key]['2016~19']} · 2020~24 {out[key]['2020~24']} · "
              f"플러스 {out[key]['플러스']} · {out[key]['해마다']}")
    fo = [x for x in res["flag_only"] if x is not None]
    print(f"  (참고) 규칙 종목 중 부실 4점+ 만: {len(fo)}개 해 평균 {S.mean(fo):+.1f}%p · {[round(x, 1) for x in res['flag_only'] if x is not None]}"
          if fo else "  (참고) 부실 4점+ 표본 부족")
    out["flag_only"] = res["flag_only"]
    out["건수"] = nflag
    json.dump(out, open(OUT, "w"), ensure_ascii=False, indent=1, default=str)
    print(f"→ {OUT}")


R_CAUTION = 4

if __name__ == "__main__":
    main()
