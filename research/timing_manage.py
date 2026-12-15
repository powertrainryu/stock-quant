"""추천 10 — '언제 뽑고, 들고 있는 동안 어떻게 관리하나' 를 실제 계좌처럼 굴려 본다.

지금 앱은 달마다 새 10종목을 뽑는다. 그런데 산 종목을 언제 팔지·몇 달 들고 있을지는 정해진 게 없다.
규칙(PER<15·매출+10%·시총 500억·거래대금 5억, 큰 3 + 골고루 7)은 그대로 두고 '굴리는 법' 만 바꿔 잰다.

판
  기간    2017-04 ~ 2026-10, 매달 15일(그 전 영업일) 종가로만 사고판다. 재무는 그날의 '최근 사업연도'
          (4월부터 작년, 1~3월은 재작년 — recommend._fy 와 같다).
  계좌    10칸 같은 비중. 판 칸은 다음에 채울 때까지 현금(이자 0). 폐지되면 마지막 종가로 나온다.
  비용    사고팔 때마다 0.25%(왕복 0.5%).
  잼      연복리(CAGR) · 최대 낙폭(MDD) · 해마다 '전 종목 같은 비중 지수' 를 이긴 횟수 · 1년 회전율.
  흔들기  '골고루 7' 은 같은 간격의 어느 자리를 집느냐에 따라 종목이 바뀐다 — 자리 5개(0.1·0.3·0.5·0.7·0.9)로
          5벌을 굴려 운을 본다.

언제 뽑나(타이밍)
  M  매달 · Q 분기(1·4·7·10월) · Y4 해마다 4월(사업보고서 직후) · Y8 해마다 8월
관리
  swap  뽑는 날 10개를 통째로 새 목록으로 갈아탄다
  keep  뽑는 날 '아직 규칙을 통과하는' 종목은 그대로 두고, 빠진 칸만 새 목록에서 채운다
덧붙이는 매도(keep 에만, 매달 점검 · 판 칸은 그날 목록에서 바로 채운다)
  SL20  산 값보다 20% 떨어지면 판다
  PE25  PER 이 25 를 넘으면(값이 많이 올라 비싸지면) 판다

미리 정한 합격선 (돌리기 전에 적음 — 결과 보고 안 바꾼다)
  기준은 지금 앱 그대로인 'M-swap'. 다른 방식은 아래를 모두 넘어야 바꾼다.
    ① 비용 뺀 연복리가 2017-04~2020-03 에서도, 2020-04~2026-10 에서도 기준보다 높다(5벌 중앙)
    ② 5벌 중 4벌 이상에서 전체 기간 연복리가 기준보다 높다
    ③ 최대 낙폭이 기준보다 5%p 넘게 나쁘지 않다(5벌 중앙)
  여럿 통과하면 회전율이 가장 낮은 것(손이 덜 가는 것). 없으면 'M-swap 유지'.

결과(2026-11-13) — 'Y8-keep+SL20' 하나만 합격(15개 중). 손절은 문턱을 바꿔도 늘 도움 → 진짜, 8월이냐 4월이냐는 작은 차이
  지수(전 종목 같은 비중)      연복리 -2.5% · MDD -46.6%
  M-swap(지금 앱, 매달 통째)  +2.3% · MDD -48.1% · 회전 851%/년 · 벌별 +2 -7 +7 +1 +5  ← 운이 크다
  Y4-keep / Y8-keep          +3.2% / +1.4% · 회전 74~78%/년
  Y4-keep+SL20 / Y8-keep+SL20 +4.9% / +7.0% · MDD -42.1 / -38.6 · 5벌 모두 플러스
  손절 문턱 흔들기(--sl, 고르는 데 안 씀) 10·15·20·25·30% 모두 +4.8~7.4%(1년 1번), 손절 없을 때보다 높다.
  분기·매달 뽑기는 손절을 붙여도 1년 1번보다 못하거나 비슷하고 손이 2배 간다.
  → 1년에 한 번 뽑고, 아직 규칙을 통과하면 계속 들고, 산 값보다 20% 빠지면 판다(판 칸은 그달 목록에서 채움).
한계  매달 15일 종가로만 점검한다(달 중간 급락은 못 잡는다). 10종목이라 MDD 가 여전히 -40% 안팎이다.

  python research/timing_manage.py          (--sl : 손절 문턱 흔들기)
결과: DATA_DIR/timing_manage.json
"""
import json
import statistics as S
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config                 # noqa: E402
import market_scan as MS      # noqa: E402
import rule_robust as R       # noqa: E402

OUT = config.DATA_DIR / "timing_manage.json"
COST = 0.25
N_PICK, N_BIG = 10, 3
OFFSETS = (0.1, 0.3, 0.5, 0.7, 0.9)
SPLIT = "20200401"
COMBOS = None


def months():
    out = []
    y, m = 2017, 4
    while (y, m) <= (2026, 10):
        d = R.on_or_before(f"{y}{m:02d}15")
        out.append(d)
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
    out.append(R.on_or_before("20261111"))           # 마지막 달을 닫는 날
    return out


def fy_of(d):
    return int(d[:4]) - 1 if int(d[4:6]) >= 4 else int(d[:4]) - 2


class Snap:
    """한 날짜의 '규칙 통과' 판단과 목록."""

    def __init__(self, d, corp, finc):
        self.d, a = d, R.day(d)
        fy = fy_of(d)
        f1, f0 = finc(fy), finc(fy - 1)
        self.univ = {c: v for c, v in a.items() if c[-1] == "0" and v["cap"] >= MS.MIN_MARKET_CAP
                     and v["val"] >= MS.MIN_TURNOVER and v["close"] > 0}
        self.per, self.ok = {}, {}
        for c, v in a.items():
            if c not in corp or v["close"] <= 0:
                continue
            f, pf = f1.get(corp[c]) or {}, f0.get(corp[c]) or {}
            net, s1, s0 = f.get("당기순이익"), f.get("매출액"), pf.get("매출액")
            per = v["cap"] / net if net and net > 0 else None
            self.per[c] = per
            self.ok[c] = (c in self.univ and per is not None and per < 15 and bool(s1 and s0 and s0 > 0)
                          and (s1 / s0 - 1) * 100 >= 10)
        self.passers = sorted((c for c, o in self.ok.items() if o), key=lambda c: -a[c]["cap"])

    def pick(self, off):
        ok = self.passers
        rest = ok[N_BIG:]
        k = N_PICK - N_BIG
        if len(rest) < k:
            return ok[:N_PICK]
        step = len(rest) / k
        return ok[:N_BIG] + [rest[int(step * i + step * off)] for i in range(k)]


def step_ret(c, d0, d1):
    """d0→d1 종가 수익(배수)과 폐지 여부. 분할 등으로 주식수가 크게 바뀌면 (None)."""
    v0 = R.day(d0).get(c)
    e = R.exit_px(c, d0, d1) if v0 else None
    if not e or not 0.5 <= e[1] / max(v0["shares"], 1) <= 2:
        return None, True
    return e[0] / v0["close"], e[2]


def simulate(snaps, dates, timing, mgmt, extra, off):
    reb = {"M": set(range(12)), "Q": {0, 3, 6, 9}, "Y4": {3}, "Y8": {7}}[timing]
    hold = {}            # 종목 → 산 값
    nav, curve, trades = 1.0, [1.0], 0
    for i, d in enumerate(dates[:-1]):
        sn = snaps[d]
        px = R.day(d)
        is_reb = (int(d[4:6]) - 1) in reb or not hold and i == 0
        sells = set()
        if is_reb:
            sells = set(hold) if mgmt == "swap" else {c for c in hold if not sn.ok.get(c)}
        if extra and extra.startswith("SL"):
            cut = 1 - int(extra[2:]) / 100
            sells |= {c for c, p0 in hold.items() if c in px and px[c]["close"] <= p0 * cut}
        if extra == "PE25":
            sells |= {c for c in hold if (sn.per.get(c) or 0) > 25}
        if is_reb and mgmt == "swap":
            new = sn.pick(off)
            keep = set(hold) & set(new)            # 그대로 남는 건 안 사고판다
            sells -= keep
        for c in sells:
            hold.pop(c, None)
            trades += 1
            nav *= 1 - COST / 100 / N_PICK
        if is_reb or extra:
            for c in sn.pick(off) + sn.passers:
                if len(hold) >= N_PICK:
                    break
                if c not in hold and c in px and (is_reb or extra):
                    hold[c] = px[c]["close"]
                    trades += 1
                    nav *= 1 - COST / 100 / N_PICK
        # 한 달 굴리기
        r_sum, gone = 0.0, []
        for c in list(hold):
            r, dead = step_ret(c, d, dates[i + 1])
            r_sum += (r if r is not None else 1.0) - 1
            if dead or r is None:
                gone.append(c)
        nav *= 1 + r_sum / N_PICK
        for c in gone:
            hold.pop(c)
        curve.append(nav)
    return curve, trades


def bench(dates, snaps):
    nav, curve = 1.0, [1.0]
    for i, d in enumerate(dates[:-1]):
        rs = []
        for c in snaps[d].univ:
            r, _ = step_ret(c, d, dates[i + 1])
            if r is not None:
                rs.append(r - 1)
        nav *= 1 + S.mean(rs)
        curve.append(nav)
    return curve


def cagr(curve, dates, a, b):
    i0 = next(i for i, d in enumerate(dates) if d >= a)
    i1 = max(i for i, d in enumerate(dates) if d <= b)
    yrs = (i1 - i0) / 12
    return ((curve[i1] / curve[i0]) ** (1 / yrs) - 1) * 100


def mdd(curve):
    pk, worst = curve[0], 0.0
    for v in curve:
        pk = max(pk, v)
        worst = min(worst, v / pk - 1)
    return worst * 100


def yearly(curve, dates):
    out = {}
    for y in range(2018, 2027):
        idx = [i for i, d in enumerate(dates) if d[:4] == str(y)]
        prev = [i for i, d in enumerate(dates) if d[:4] == str(y - 1)]
        if idx and prev:
            out[y] = curve[idx[-1]] / curve[prev[-1]] - 1
    return out


def main() -> None:
    if "--sl" in sys.argv:          # 손절 문턱 흔들기(합격 뒤 확인용, 고르는 데 안 쓴다)
        global COMBOS
        COMBOS = [(t, "keep", f"SL{k}") for t in ("Y4", "Y8", "M") for k in (10, 15, 20, 25, 30)]
    corp = {str(r["stock_code"]).zfill(6): r["corp_code"]
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
    dates = months()
    need = {}                 # 사업연도 → 그 재무가 필요한 회사(그 해·다음 해 판단일의 대상 종목)
    for d in dates[:-1]:
        cc = {corp[c] for c, v in R.day(d).items() if c in corp and c[-1] == "0"
              and v["cap"] >= MS.MIN_MARKET_CAP and v["val"] >= MS.MIN_TURNOVER}
        for y in (fy_of(d), fy_of(d) - 1):
            need.setdefault(y, set()).update(cc)
    cache = {}

    def finc(y):
        if y not in cache:
            cache[y] = R.fin(y, sorted(need.get(y, ())))
        return cache[y]

    print(f"달 {len(dates) - 1}개 · {dates[0]} ~ {dates[-1]}", flush=True)
    snaps = {d: Snap(d, corp, finc) for d in dates[:-1]}
    print("  규칙 통과 수(1년마다): " + " · ".join(f"{d[:6]} {len(snaps[d].passers)}" for d in dates[:-1:12]), flush=True)
    bc = bench(dates, snaps)
    by = yearly(bc, dates)
    end = dates[-1]
    combos = COMBOS or [(t, m, None) for t in ("M", "Q", "Y4", "Y8") for m in ("swap", "keep")] + \
             [(t, "keep", x) for t in ("M", "Q", "Y4", "Y8") for x in ("SL20", "PE25")]
    res = {}
    yrs_total = (len(dates) - 1) / 12
    for t, m, x in combos:
        name = f"{t}-{m}" + (f"+{x}" if x else "")
        runs = []
        for off in OFFSETS:
            cv, tr = simulate(snaps, dates, t, m, x, off)
            yy = yearly(cv, dates)
            runs.append({"all": cagr(cv, dates, dates[0], end), "early": cagr(cv, dates, dates[0], "20200331"),
                         "late": cagr(cv, dates, SPLIT, end), "mdd": mdd(cv), "turn": tr / 2 / N_PICK / yrs_total * 100,
                         "win": sum(yy[y] > by[y] for y in yy), "ny": len(yy)})
        med = {k: S.median(r[k] for r in runs) for k in ("all", "early", "late", "mdd", "turn", "win")}
        res[name] = {"벌별": runs, "중앙": med}
        print(f"  {name:<14} 연복리 {med['all']:+5.1f}% (전 {med['early']:+5.1f} / 후 {med['late']:+5.1f}) · "
              f"MDD {med['mdd']:5.1f}% · 지수 이긴 해 {med['win']:.0f}/{runs[0]['ny']} · 회전 {med['turn']:4.0f}%/년 · "
              f"벌별 {' '.join(f'{r['all']:+.0f}' for r in runs)}", flush=True)

    b_all = cagr(bc, dates, dates[0], end)
    print(f"  {'지수(전종목 같은비중)':<14} 연복리 {b_all:+5.1f}% (전 {cagr(bc, dates, dates[0], '20200331'):+5.1f} / "
          f"후 {cagr(bc, dates, SPLIT, end):+5.1f}) · MDD {mdd(bc):5.1f}%")

    base = res["M-swap"]
    passed = []
    for name, v in res.items():
        if name == "M-swap":
            continue
        md, bm = v["중앙"], base["중앙"]
        n_beat = sum(r["all"] > b["all"] for r, b in zip(v["벌별"], base["벌별"]))
        ok = md["early"] > bm["early"] and md["late"] > bm["late"] and n_beat >= 4 and md["mdd"] >= bm["mdd"] - 5
        v["합격"], v["기준보다나은벌"] = ok, n_beat
        if ok:
            passed.append((md["turn"], name))
    final = sorted(passed)[0][1] if passed else "M-swap"
    print(f"\n■ 합격 {[n for _, n in sorted(passed)]} → 채택 {final}")
    if COMBOS:
        return
    json.dump({"결과": res, "지수": {"all": b_all, "mdd": mdd(bc)}, "채택": final},
              open(OUT, "w"), ensure_ascii=False, indent=1)
    print(f"→ {OUT}")


if __name__ == "__main__":
    main()
