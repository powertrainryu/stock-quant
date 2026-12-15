"""후보 규칙('PER 15 미만·매출 +10%') 흔들어 보기 + 새 아이디어 시험 — 빡빡한 판.

rule_search 가 고른 규칙이 '그 숫자에서만' 되는 건지(과적합) 여러 방향으로 흔든다.
  A 문턱 흔들기      PER 10~25 × 매출 0~30% — 주변 칸도 되면 진짜, 한 칸만 되면 우연
  B 사는 날·드는 기간  4/15·8/18·11/20 진입 × 3·6·12개월 — 8/18·6개월에서만 되면 의심
  C 쪼개 보기         코스피/코스닥 · 시총 3분위 · 금융(증권·은행·보험·지주) 빼고
  D 비용·평균        왕복 0.5%p 뺀 값, 중앙값 말고 균등 평균(폐지 손실이 그대로 들어감), 폐지 비율
  E 무작위 대조       해마다 같은 수의 종목을 무작위로 2,000번 — 규칙이 몇 % 위인가(p 값)
  F 새 아이디어       규칙에 조건 하나를 더 붙였을 때 — 2016~19 에서 나아지고 2020~24 에서도
                     나아져야(해마다 4번 중 3번+ · 5번 중 3번+ · 평균 +) '채택 후보'
  G 추천 10 고르는 순서 (11-12 첫 실행에서 시총 상위 1/3 이 가장 약하게 나와 추가, 돌리기 전 고정)
                     시총 큰 10 · 시총 작은 10 · 시총 가운데 10 · PER 낮은 10 · 매출증가 큰 10 · 무작위 10(기대값)
                     잼: 10종목 중앙 − 전 종목 중앙. 채택 = 2016~19 평균이 무작위 10 보다 높고
                     2020~24 에서도 무작위 10 보다 높고 해마다 이긴 수가 9번 중 7번+. 없으면 무작위 10.

결과(2026-11-12, 9국면 2016~2024 결산)
  A 문턱 42칸 전부 9번 중 6번+ 이김 · 평균 +2.0~+7.6%p — 한 칸만 되는 게 아니다(PER 15·매출 +10% 는 9/9 +3.8)
  B 진입 3종 × 기간 3종 9칸 모두 플러스. 3개월이 가장 약하고(+1.8~3.2) 12개월이 가장 강하다(+3.6~5.5)
  C 코스닥 9/9 +4.8 · 시총 하·중 1/3 9/9 +5.2~5.3 · 금융 빼도 9/9. 약한 곳: 시총 상위 1/3 6/9 +1.7 · 코스피 7/9 +1.4
  D 비용 0.5%p 빼도 8/9 +3.3 · 균등 평균 7/9 +2.9 · 6개월 안 폐지 0.0%(전체 0.21%)
  E 같은 수 무작위 2,000번 중 규칙보다 나은 것 0번(p=0.0005)
  F 조건 하나 더하기 17개 — 합격 0. (변동성 60%+·회전 1%+ 빼기는 2020~24 5/5 나아졌지만 2016~19 에서 나빠 탈락)
  G 추천 10 순서 — '시총 큰 10' 만 합격선 통과(무작위 대비 2016~19 +1.0 / 2020~24 +13.2). 단 고를 때 쪽
    차이는 작고 최악 -6.7(무작위 10 은 9/9·최악 +0.3) — 2020~ 대형주 장세 덕이 크다.

시세는 거래소 Open API 캐시만 읽는다(새로 부르지 않는다). 재무는 rule_search 캐시 + 빠진 회사만 DART.
  python research/rule_robust.py
결과: DATA_DIR/rule_robust.json
"""
import bisect
import json
import random
import statistics as S
import sys
from datetime import datetime, timedelta
from functools import lru_cache
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config            # noqa: E402
import market_scan as MS  # noqa: E402

KRX = config.DATA_DIR / "krx_open"
FIN = config.DATA_DIR / "regime_wide"
OUT = config.DATA_DIR / "rule_robust.json"
YEARS = range(2016, 2025)                      # 2015 는 전년 매출이 없다
DAYS = sorted(p.stem for p in KRX.glob("*.json") if p.stem.isdigit() and p.stat().st_size > 1000)   # 휴장일은 빈 파일
FINANCE = ("증권", "금융", "지주", "은행", "보험", "캐피탈", "홀딩스", "리츠", "스팩", "투자")


@lru_cache(maxsize=400)
def day(d: str) -> dict:
    return json.loads((KRX / f"{d}.json").read_text())


def on_or_before(d: str) -> str | None:
    i = bisect.bisect_right(DAYS, d) - 1
    return DAYS[i] if i >= 0 else None


def shift(d: str, months: int) -> str:
    dt = datetime.strptime(d, "%Y%m%d")
    y, m = dt.year + (dt.month - 1 + months) // 12, (dt.month - 1 + months) % 12 + 1
    return f"{y}{m:02d}{min(dt.day, 28):02d}"


def exit_px(code: str, t0: str, t1: str):
    """t1(그 전 가장 가까운 영업일) 종가. 그새 거래가 끊겼으면 마지막 거래일 종가. (종가, 주식수, 폐지여부)"""
    d1 = on_or_before(t1)
    if not d1 or d1 <= t0 or (datetime.strptime(t1, "%Y%m%d") - datetime.strptime(d1, "%Y%m%d")).days > 10:
        return None                          # 그 날짜 시세가 아직 없다
    r = day(d1).get(code)
    if r:
        return r["close"], r["shares"], False
    i = DAYS.index(d1)
    while i > 0 and DAYS[i] > t0:
        i -= 1
        r = day(DAYS[i]).get(code)
        if r:
            return r["close"], r["shares"], True
    return None


def fin(year: int, ccs: list[str]) -> dict:
    p = FIN / f"fin_{year}.json"
    got = json.loads(p.read_text()) if p.exists() else {}
    miss = [c for c in ccs if c not in got]
    if len(miss) >= 30:
        print(f"    {year} 재무 빠진 {len(miss)}곳 받기", flush=True)
        got.update(MS.financials(miss, str(year)))
        for c in miss:                       # 재무를 안 낸 회사는 빈 칸으로 적어 다음에 다시 안 부른다
            got.setdefault(c, {})
        p.write_text(json.dumps(got, ensure_ascii=False))
    return got


def build(fy: int, entry_md: str, corp: dict) -> tuple[str, list[dict]]:
    t0 = on_or_before(f"{fy + 1}{entry_md}")
    a = day(t0)
    univ = {c: v for c, v in a.items() if c in corp and c[-1] == "0"
            and v["cap"] >= MS.MIN_MARKET_CAP and v["val"] >= MS.MIN_TURNOVER}
    ccs = [corp[c][0] for c in univ]
    f1, f0 = fin(fy, ccs), fin(fy - 1, ccs)
    # 과거 250영업일 종가(변동성·52주 고가·6개월 수익)와 6개월 전 주식수
    i0 = DAYS.index(t0)
    hist = [day(d) for d in DAYS[max(0, i0 - 250):i0 + 1]]
    b6 = day(on_or_before(shift(t0, -6)))
    rows = []
    for code, v in univ.items():
        f, pf = f1.get(corp[code][0]), f0.get(corp[code][0], {})
        if not f or v["close"] <= 0:
            continue
        net, sales, s0, op = f.get("당기순이익"), f.get("매출액"), pf.get("매출액"), f.get("영업이익")
        eq, debt = f.get("자본총계"), f.get("부채총계")
        px = [h[code]["close"] for h in hist if code in h and h[code]["close"] > 0]
        sh = [h[code]["shares"] for h in hist if code in h]
        if len(px) < 120 or (sh and not 0.5 <= sh[-1] / max(sh[0], 1) <= 2):
            continue                                      # 분할·병합이 끼면 과거 시세가 안 맞는다
        rets = [px[k] / px[k - 1] - 1 for k in range(max(1, len(px) - 120), len(px))]
        o6 = b6.get(code)
        r = {"code": code, "name": corp[code][1], "mk": v["mk"], "cap": v["cap"] / 1e8,
             "PER": v["cap"] / net if net and net > 0 else None,
             "sg": (sales / s0 - 1) * 100 if sales and s0 and s0 > 0 else None,
             "op": op, "ROE": net / eq * 100 if net is not None and eq and eq > 0 else None,
             "debt": debt / eq * 100 if debt is not None and eq and eq > 0 else None,
             "PBR": v["cap"] / eq if eq and eq > 0 else None,
             "sh6": (v["shares"] / o6["shares"] - 1) * 100 if o6 and o6.get("shares") else None,
             "mom6": (v["close"] / o6["close"] - 1) * 100 if o6 and o6.get("close") and o6.get("shares")
             and 0.5 <= v["shares"] / o6["shares"] <= 2 else None,
             "vol": S.pstdev(rets) * (250 ** 0.5) * 100, "hi52": (v["close"] / max(px) - 1) * 100,
             "turn": v["val"] / v["cap"] * 100, "fin": any(k in corp[code][1] for k in FINANCE)}
        for mth in (3, 6, 12):
            e = exit_px(code, t0, shift(t0, mth))
            if e and 0.5 <= e[1] / max(v["shares"], 1) <= 2:
                r[f"r{mth}"], r[f"gone{mth}"] = (e[0] / v["close"] - 1) * 100, e[2]
        rows.append(r)
    return t0, rows


def rule(r, per=15.0, sg=10.0):
    return r["PER"] is not None and r["PER"] < per and r["sg"] is not None and r["sg"] >= sg


def excess(rows, pick, k="r6", stat=S.median, cost=0.0):
    a = [r[k] for r in rows if k in r]
    p = [r[k] for r in rows if k in r and pick(r)]
    if len(p) < 8 or len(a) < 100:
        return None
    return stat(p) - stat(a) - cost


def summary(xs):
    v = [x for x in xs if x is not None]
    return {"n": len(v), "이김": sum(x > 0 for x in v), "평균": round(S.mean(v), 1) if v else None,
            "최악": round(min(v), 1) if v else None, "해마다": [None if x is None else round(x, 1) for x in xs]}


def line(label, s):
    return (f"  {label:<34} {s['이김']}/{s['n']} 이김 · 평균 {s['평균']:+5.1f}%p · 최악 {s['최악']:+5.1f}"
            if s["n"] else f"  {label:<34} 표본 부족")


def main() -> None:
    corp = {str(r["stock_code"]).zfill(6): (r["corp_code"], r["corp_name"])
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
    res = {}
    print("자료 만들기 (진입 3종 × 9국면)")
    data = {}
    for md in ("0415", "0818", "1120"):
        for fy in YEARS:
            t0, rows = build(fy, md, corp)
            data[(md, fy)] = rows
        print(f"  진입 {md} 완료", flush=True)
    base = {fy: data[("0818", fy)] for fy in YEARS}

    print("\n■ A 문턱 흔들기 — 8/18·6개월, 9국면 이긴 수 / 평균 초과 %p")
    grid = {}
    pers, sgs = (8, 10, 12, 15, 18, 20, 25), (0, 5, 10, 15, 20, 30)
    print("   PER\\매출" + "".join(f"{f'+{s}%':>12}" for s in sgs))
    for p in pers:
        cells = []
        for s in sgs:
            sm = summary([excess(base[fy], lambda r, p=p, s=s: rule(r, p, s)) for fy in YEARS])
            grid[f"{p}/{s}"] = sm
            cells.append(f"{sm['이김']}/{sm['n']} {sm['평균']:+5.1f}" if sm["n"] else "-")
        print(f"   <{p:<7}" + "".join(f"{c:>12}" for c in cells))
    res["A"] = grid

    print("\n■ B 사는 날 × 드는 기간 (중앙값 초과)")
    B = {}
    for md in ("0415", "0818", "1120"):
        for k in ("r3", "r6", "r12"):
            sm = summary([excess(data[(md, fy)], rule, k) for fy in YEARS])
            B[f"{md}/{k}"] = sm
            print(line(f"{md[:2]}/{md[2:]} 진입 · {k[1:]}개월", sm))
    res["B"] = B

    print("\n■ C 쪼개 보기 (8/18·6개월) — 비교 대상도 같은 무리의 중앙값")
    C = {}
    for nm, f in (("코스피", lambda r: r["mk"] == "KOSPI"), ("코스닥", lambda r: r["mk"] == "KOSDAQ"),
                  ("금융·지주 빼고", lambda r: not r["fin"])):
        sm = summary([excess([r for r in base[fy] if f(r)], rule) for fy in YEARS])
        C[nm] = sm
        print(line(nm, sm))
    for t, lab in ((0, "시총 하위 1/3"), (1, "시총 중간 1/3"), (2, "시총 상위 1/3")):
        xs = []
        for fy in YEARS:
            caps = sorted(r["cap"] for r in base[fy])
            lo, hi = caps[len(caps) * t // 3], caps[min(len(caps) - 1, len(caps) * (t + 1) // 3)]
            xs.append(excess([r for r in base[fy] if lo <= r["cap"] <= hi], rule))
        C[lab] = summary(xs)
        print(line(lab, C[lab]))
    res["C"] = C

    print("\n■ D 비용·평균·폐지")
    D = {"비용0.5뺀중앙": summary([excess(base[fy], rule, cost=0.5) for fy in YEARS]),
         "균등평균": summary([excess(base[fy], rule, stat=S.mean) for fy in YEARS])}
    for k, v in D.items():
        print(line(k, v))
    g_rule = [r.get("gone6") for fy in YEARS for r in base[fy] if rule(r) and "r6" in r]
    g_all = [r.get("gone6") for fy in YEARS for r in base[fy] if "r6" in r]
    D["폐지율"] = (round(sum(g_rule) / len(g_rule) * 100, 2), round(sum(g_all) / len(g_all) * 100, 2))
    print(f"  6개월 안 상장폐지: 규칙 {D['폐지율'][0]}% · 전체 {D['폐지율'][1]}%")
    res["D"] = D

    print("\n■ E 무작위 대조 — 해마다 같은 수를 무작위로 뽑아 2,000번")
    rnd = random.Random(0)
    real = S.mean(x for fy in YEARS if (x := excess(base[fy], rule)) is not None)
    pool = {fy: [r["r6"] for r in base[fy] if "r6" in r] for fy in YEARS}
    npk = {fy: sum(1 for r in base[fy] if rule(r) and "r6" in r) for fy in YEARS}
    sims = []
    for _ in range(2000):
        sims.append(S.mean(S.median(rnd.sample(pool[fy], npk[fy])) - S.median(pool[fy]) for fy in YEARS))
    pv = (sum(s >= real for s in sims) + 1) / (len(sims) + 1)
    print(f"  규칙 평균 초과 {real:+.2f}%p · 무작위 상위 99% 선 {sorted(sims)[1979]:+.2f}%p · p = {pv:.4f}")
    res["E"] = {"규칙": real, "p": pv, "무작위99": sorted(sims)[1979]}

    print("\n■ F 새 아이디어 — 규칙 + 조건 하나 (8/18·6개월, 규칙만 대비 개선 %p)")
    ideas = {
        "주식수 안 늘림(6개월 +5% 미만)": lambda r: r["sh6"] is not None and r["sh6"] < 5,
        "주식수 줄임(자사주 소각 등, −1%↓)": lambda r: r["sh6"] is not None and r["sh6"] <= -1,
        "6개월 주가 상승(모멘텀)": lambda r: r["mom6"] is not None and r["mom6"] > 0,
        "6개월 주가 하락(역발상)": lambda r: r["mom6"] is not None and r["mom6"] < 0,
        "52주 고가 근처(−20% 이내)": lambda r: r["hi52"] >= -20,
        "52주 고가에서 멀리(−40%↓)": lambda r: r["hi52"] <= -40,
        "변동성 낮음(연 40% 미만)": lambda r: r["vol"] < 40,
        "변동성 높음(연 60%+)": lambda r: r["vol"] >= 60,
        "거래 회전 낮음(일 거래대금/시총 0.3% 미만)": lambda r: r["turn"] < 0.3,
        "거래 회전 높음(1%+)": lambda r: r["turn"] >= 1,
        "영업이익도 흑자": lambda r: r["op"] is not None and r["op"] > 0,
        "ROE 10%+": lambda r: r["ROE"] is not None and r["ROE"] >= 10,
        "부채비율 100% 미만": lambda r: r["debt"] is not None and r["debt"] < 100,
        "PBR 1 미만": lambda r: r["PBR"] is not None and r["PBR"] < 1,
        "금융·지주 빼기": lambda r: not r["fin"],
        "코스피만": lambda r: r["mk"] == "KOSPI",
        "시총 3000억+": lambda r: r["cap"] >= 3000,
    }
    F = {}
    for nm, f in ideas.items():
        d = []
        for fy in YEARS:
            a, b = excess(base[fy], lambda r: rule(r) and f(r)), excess(base[fy], rule)
            d.append(None if a is None or b is None else a - b)
        tr = [x for fy, x in zip(YEARS, d) if fy < 2020 and x is not None]
        te = [x for fy, x in zip(YEARS, d) if fy >= 2020 and x is not None]
        ok = (len(tr) == 4 and len(te) == 5 and sum(x > 0 for x in tr) >= 3 and S.mean(tr) > 0
              and sum(x > 0 for x in te) >= 3 and S.mean(te) > 0)
        n_avg = S.mean(sum(1 for r in base[fy] if rule(r) and f(r)) for fy in YEARS)
        F[nm] = {"개선": summary(d), "고를때": round(S.mean(tr), 1) if tr else None,
                 "확인": round(S.mean(te), 1) if te else None, "채택후보": ok, "평균종목수": round(n_avg)}
        print(f"  {'✔' if ok else ' '} {nm:<30} 2016~19 {F[nm]['고를때'] if tr else '-':>5} "
              f"({sum(x > 0 for x in tr)}/{len(tr)}) | 2020~24 {F[nm]['확인'] if te else '-':>5} "
              f"({sum(x > 0 for x in te)}/{len(te)}) · 평균 {n_avg:.0f}종목")
    res["F"] = F

    print("\n■ G 추천 10 고르는 순서 (8/18·6개월, 전 종목 중앙 대비)")
    def mid10(ps):
        ps = sorted(ps, key=lambda r: r["cap"])
        k = max(0, len(ps) // 2 - 5)
        return ps[k:k + 10]
    orders = {"시총 큰 10": lambda ps: sorted(ps, key=lambda r: -r["cap"])[:10],
              "시총 작은 10": lambda ps: sorted(ps, key=lambda r: r["cap"])[:10],
              "시총 가운데 10": mid10,
              "PER 낮은 10": lambda ps: sorted(ps, key=lambda r: r["PER"])[:10],
              "매출증가 큰 10": lambda ps: sorted(ps, key=lambda r: -r["sg"])[:10]}
    G = {}
    rnd2 = random.Random(1)
    def rand10(fy):
        ps = [r for r in base[fy] if rule(r) and "r6" in r]
        bm = S.median(r["r6"] for r in base[fy] if "r6" in r)
        return S.mean(S.median(r["r6"] for r in rnd2.sample(ps, 10)) - bm for _ in range(500))
    rx = [rand10(fy) for fy in YEARS]
    G["무작위 10"] = summary(rx)
    print(line("무작위 10(500번 평균)", G["무작위 10"]))
    for nm, f in orders.items():
        xs = []
        for fy in YEARS:
            ps = [r for r in base[fy] if rule(r) and "r6" in r]
            bm = S.median(r["r6"] for r in base[fy] if "r6" in r)
            xs.append(S.median(r["r6"] for r in f(ps)) - bm)
        sm = summary(xs)
        tr = S.mean(x - y for fy, x, y in zip(YEARS, xs, rx) if fy < 2020)
        te = S.mean(x - y for fy, x, y in zip(YEARS, xs, rx) if fy >= 2020)
        ok = tr > 0 and te > 0 and sm["이김"] >= 7
        G[nm] = {**sm, "무작위대비_고를때": round(tr, 1), "무작위대비_확인": round(te, 1), "채택": ok}
        print(line(nm, sm) + f" · 무작위 대비 2016~19 {tr:+.1f} / 2020~24 {te:+.1f} {'✔' if ok else ''}")
    res["G"] = G
    json.dump(res, open(OUT, "w"), ensure_ascii=False, indent=1, default=str)
    print(f"\n→ {OUT}")


if __name__ == "__main__":
    main()
