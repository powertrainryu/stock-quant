"""발굴 규칙 찾기(빡빡한 판) — 조건 1~3개 AND 조합을 전부, 10국면(망한 회사 포함)에서 잰다.

regime_wide 와 같은 판: 결산 2015~2024, 기준일 다음 해 8/18 → 6개월 뒤 2/17,
그때 상장된 전 종목(시총 500억·거래대금 5억 이상), 그새 폐지되면 마지막 종가로 판다.

미리 정한 합격선 (돌리기 전에 적어 둔 것 — 결과를 보고 바꾸지 않는다)
  고르기   2015~2019 결산 5국면만 본다.
           5국면 모두 시장 중앙을 이기고, 국면마다 10종목 이상, 평균 초과 +3%p 이상.
           그중 평균 초과 순으로 상위 20개를 후보로.
  확인     2020~2024 결산 5국면(고를 때 안 본 것).
           4국면 이상 이기고 · 평균 초과 +2%p 이상 · 가장 나쁜 국면 −5%p 보다 낫고 ·
           균등 평균수익(폐지 손실이 그대로 들어가는 쪽)도 시장 평균보다 높아야 한다.
  확정     확인을 통과한 것 중 조건 수가 가장 적은 것, 같으면 10국면 최악 국면이 가장 나은 것.
           통과한 게 없으면 '규칙 없음' 이 답이다(지금 규칙을 유지).

  python research/rule_search.py
결과: DATA_DIR/rule_search.json
"""
import itertools
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config            # noqa: E402
import krx_open          # noqa: E402
import market_scan as MS  # noqa: E402
from research.regime_wide import exit_close, fin_year, median  # noqa: E402

YEARS = range(2015, 2025)
TRAIN = range(2015, 2020)
CACHE = config.DATA_DIR / "rule_search"
OUT = config.DATA_DIR / "rule_search.json"

# 조건 원자 — 뜻이 분명한 것만, 문턱은 흔히 쓰는 둥근 값
ATOMS = {
    "흑자": lambda r: r["op"] is not None and r["op"] > 0,
    "순이익 흑자": lambda r: r["net"] is not None and r["net"] > 0,
    "전년 영업적자→흑자": lambda r: r["op"] is not None and r["op"] > 0 and r["op0"] is not None and r["op0"] < 0,
    "PBR<0.5": lambda r: r["PBR"] is not None and r["PBR"] < 0.5,
    "PBR<0.7": lambda r: r["PBR"] is not None and r["PBR"] < 0.7,
    "PBR<1": lambda r: r["PBR"] is not None and r["PBR"] < 1,
    "PER<7": lambda r: r["PER"] is not None and r["PER"] < 7,
    "PER<10": lambda r: r["PER"] is not None and r["PER"] < 10,
    "PER<15": lambda r: r["PER"] is not None and r["PER"] < 15,
    "ROE≥8%": lambda r: r["ROE"] is not None and r["ROE"] >= 8,
    "ROE≥15%": lambda r: r["ROE"] is not None and r["ROE"] >= 15,
    "이익률≥10%": lambda r: r["이익률"] is not None and r["이익률"] >= 10,
    "이익률≥15%": lambda r: r["이익률"] is not None and 15 <= r["이익률"] <= 60,
    "부채<50%": lambda r: r["부채비율"] is not None and r["부채비율"] < 50,
    "부채<100%": lambda r: r["부채비율"] is not None and r["부채비율"] < 100,
    "부채<150%": lambda r: r["부채비율"] is not None and r["부채비율"] < 150,
    "매출 증가": lambda r: r["매출증가"] is not None and r["매출증가"] > 0,
    "매출 +10%": lambda r: r["매출증가"] is not None and r["매출증가"] >= 10,
    "영업이익 증가": lambda r: r["op"] is not None and r["op0"] is not None and r["op"] > r["op0"] > 0,
    "주식수 안 늘림(6개월 +5% 미만)": lambda r: r["주식수6"] is not None and r["주식수6"] < 5,
    "시총 1000억+": lambda r: r["시총억"] >= 1000,
    "시총 5000억+": lambda r: r["시총억"] >= 5000,
    "시총 3000억 미만": lambda r: r["시총억"] < 3000,
    "6개월 하락": lambda r: r["ret6b"] is not None and r["ret6b"] < 0,
    "6개월 상승": lambda r: r["ret6b"] is not None and r["ret6b"] > 0,
}


def year_rows(fy: int, corp: dict) -> list[dict]:
    p = CACHE / f"rows_{fy}.json"
    if p.exists():
        return json.loads(p.read_text())
    t0, a = krx_open.nearest(f"{fy + 1}0818")
    t1, rows1 = krx_open.nearest(f"{fy + 2}0217")
    _, b6 = krx_open.nearest((datetime.strptime(t0, "%Y%m%d") - timedelta(days=182)).strftime("%Y%m%d"))
    univ = {c: v for c, v in a.items() if c in corp and c[-1] == "0"
            and v["cap"] >= MS.MIN_MARKET_CAP and v["val"] >= MS.MIN_TURNOVER}
    ccs = [corp[c][0] for c in univ]
    fin, prev = fin_year(ccs, fy), (fin_year(ccs, fy - 1) if fy > 2015 else {})
    out = []
    for code, v in univ.items():
        f = fin.get(corp[code][0])
        if not f or v["close"] <= 0:
            continue
        e = exit_close(code, t0, t1)
        if not e or not 0.5 <= e["shares"] / max(v["shares"], 1) <= 2:
            continue
        pf = prev.get(corp[code][0], {})
        cap, net, eq = v["cap"], f.get("당기순이익"), f.get("자본총계")
        sales, op, debt = f.get("매출액"), f.get("영업이익"), f.get("부채총계")
        s0 = pf.get("매출액")
        o6 = b6.get(code)
        out.append({
            "code": code, "name": corp[code][1], "gone": code not in rows1,
            "ret": (e["close"] / v["close"] - 1) * 100,
            "PER": cap / net if net and net > 0 else None,
            "PBR": cap / eq if eq and eq > 0 else None,
            "ROE": net / eq * 100 if net is not None and eq and eq > 0 else None,
            "이익률": op / sales * 100 if sales and op is not None and sales > 0 else None,
            "부채비율": debt / eq * 100 if debt is not None and eq and eq > 0 else None,
            "매출증가": (sales / s0 - 1) * 100 if sales and s0 and s0 > 0 else None,
            "op": op, "op0": pf.get("영업이익") if fy > 2015 else None, "net": net,
            "시총억": cap / 1e8,
            "주식수6": (v["shares"] / o6["shares"] - 1) * 100 if o6 and o6.get("shares") else None,
            "ret6b": (v["close"] / o6["close"] - 1) * 100 if o6 and o6.get("close") and
            0.5 <= v["shares"] / max(o6.get("shares") or 1, 1) <= 2 else None,
        })
    CACHE.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False))
    print(f"  {fy}: {len(out)}종목 (그새 폐지 {sum(r['gone'] for r in out)})", flush=True)
    return out


def evaluate(names, data):
    """국면별 (초과 중앙 %p, 초과 평균 %p, 종목수). 2015 는 전년 자료가 없어 전년 조건이면 빠진다."""
    fs = [ATOMS[n] for n in names]
    res = {}
    for fy, (rows, bm, bmean) in data.items():
        if fy == 2015 and any(n in ("전년 영업적자→흑자", "매출 증가", "매출 +10%", "영업이익 증가") for n in names):
            continue
        pick = [r["ret"] for r in rows if all(f(r) for f in fs)]
        if len(pick) < 10:
            res[fy] = None
            continue
        res[fy] = (median(pick) - bm, sum(pick) / len(pick) - bmean, len(pick))
    return res


def main() -> None:
    corp = {}
    for r in config.read_csv(config.DATA_DIR / "corp_codes.csv"):
        if r.get("stock_code"):
            corp[str(r["stock_code"]).zfill(6)] = (r["corp_code"], r["corp_name"])
    print("국면별 자료 만들기")
    data = {}
    for fy in YEARS:
        rows = year_rows(fy, corp)
        rets = [r["ret"] for r in rows]
        data[fy] = (rows, median(rets), sum(rets) / len(rets))

    names = list(ATOMS)
    combos = [c for k in (1, 2, 3) for c in itertools.combinations(names, k)]
    print(f"\n조합 {len(combos):,}개 시험 (원자 {len(names)}개 · 1~3개 AND)")
    cand = []
    for c in combos:
        res = evaluate(c, data)
        tr = [res.get(y) for y in TRAIN if y in res]
        if len(tr) < 4 or any(x is None for x in tr):
            continue
        if all(x[0] > 0 for x in tr) and sum(x[0] for x in tr) / len(tr) >= 3:
            cand.append((sum(x[0] for x in tr) / len(tr), c, res))
    cand.sort(key=lambda t: -t[0])
    print(f"고르기 합격(2015~19 모두 이김·평균 +3%p) {len(cand)}개 → 상위 20개를 확인에\n")

    report, passed = [], []
    for tr_mean, c, res in cand[:20]:
        te = [res.get(y) for y in YEARS if y not in TRAIN]
        ok_n = [x for x in te if x]
        wins = sum(x[0] > 0 for x in ok_n)
        te_mean = sum(x[0] for x in ok_n) / len(ok_n) if ok_n else -99
        te_avg = sum(x[1] for x in ok_n) / len(ok_n) if ok_n else -99
        worst = min((x[0] for x in ok_n), default=-99)
        allv = [x[0] for x in res.values() if x]
        ok = len(ok_n) == 5 and wins >= 4 and te_mean >= 2 and worst > -5 and te_avg > 0
        row = {"조건": list(c), "고르기평균": round(tr_mean, 1), "확인이김": f"{wins}/{len(ok_n)}",
               "확인평균": round(te_mean, 1), "확인균등평균": round(te_avg, 1), "확인최악": round(worst, 1),
               "10국면최악": round(min(allv), 1), "국면별": {y: [round(x[0], 1), x[2]] if x else None
                                                          for y, x in res.items()},
               "통과": ok}
        report.append(row)
        (passed if ok else []).append(row)
        print(f"  {'✔' if ok else '✗'} {' & '.join(c):<52} 고르기 {tr_mean:+5.1f} | 확인 {wins}/{len(ok_n)} "
              f"{te_mean:+5.1f}%p 균등 {te_avg:+5.1f} 최악 {worst:+5.1f}")

    base = {}
    for nm, c in (("지금 value", ("흑자", "PBR<0.7", "PER<10", "부채<150%")),
                  ("지금 turnaround", ("전년 영업적자→흑자",))):
        fs = [ATOMS[n] for n in c]
        r = {}
        for fy, (rows, bm, _) in data.items():
            pk = [x["ret"] for x in rows if all(f(x) for f in fs)]
            if len(pk) >= 5 and not (fy == 2015 and "전년 영업적자→흑자" in c):
                r[fy] = round(median(pk) - bm, 1)
        base[nm] = r
        v = list(r.values())
        print(f"  (비교) {nm:<16} {sum(x > 0 for x in v)}/{len(v)} 이김 · 평균 {sum(v) / len(v):+.1f}%p")

    final = None
    if passed:
        final = sorted(passed, key=lambda r: (len(r["조건"]), -r["10국면최악"]))[0]
        print(f"\n■ 확정: {' & '.join(final['조건'])} — 확인 {final['확인이김']} · {final['확인평균']:+.1f}%p"
              f" · 10국면 최악 {final['10국면최악']:+.1f}%p")
    else:
        print("\n■ 확인을 통과한 규칙 없음 — 지금 규칙 유지")
    print(f"   상위 20개 중 확인 통과 {len(passed)}개")
    json.dump({"합격선": __doc__.split("미리 정한 합격선")[1].split("python")[0].strip(),
               "고르기합격수": len(cand), "상위20": report, "확정": final, "비교": base,
               "조합수": len(combos)}, open(OUT, "w"), ensure_ascii=False, indent=1)
    print(f"→ {OUT}")


if __name__ == "__main__":
    main()
