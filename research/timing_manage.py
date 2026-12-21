"""추천 8 — '언제 뽑고, 들고 있는 동안 어떻게 관리하나' 를 실제 계좌처럼 굴려 본다.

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

결과 — 2026-12-16 재검증(형 코드리뷰 반영: 8칸·칸별 금액·당일 재매수 금지·분할/유증/폐지 구분). 숫자는 backtest/ 기록 참고
  지수(전 종목 같은 비중)          연복리 -2.4% · MDD -46.6%
  Y8-keep(손절 없음)               +7.4% · MDD -52.5% · 이긴 해 5/9
  Y8-keep+SL20(지금 실전 규칙)      +12.8% · MDD -49.2% · 이긴 해 6/9 · 앞(2017~20) -10.4 / 뒤(2020~) +24.3
  Y4-keep+SL20                     +9.1% · MDD -39.9% · 이긴 해 7/9
  ⚠ 11-13 숫자(+7.0%·MDD -38.6)는 10칸·매달 공짜 같은비중 재조정 계산이었다 — 더는 쓰지 않는다.
  ⚠ 수익 대부분이 2020년 뒤에서 나온다. 손절의 낙폭 개선은 칸별 계산에선 작아졌다(-52.5 → -49.2).
한계  매달 15일 종가로만 점검·체결(갭·하한가 미반영) · 배당 제외 · 정지 뒤 재개 사이 움직임은 못 잡음 ·
      주식수 2배+주가 -40% 같은 경우는 분할/유증 구분이 안 된다(test_step_ret.py 마지막 줄, 기업행사 자료 필요).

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
NOREBUY = True       # 12-16: 그달 판 종목은 그날 다시 안 산다(paper.py 와 같게)
DELIST_KEEP = 1.0    # 폐지 종목 회수율(마지막 종가 × 이것). 민감도: --haircut 이면 0.5
STATS = {"dead": 0, "split": 0, "halt": 0}
N_PICK, N_BIG = 8, 2          # 12-16: 실전(recommend.py)과 맞춤 — 전엔 10·3 으로 돌렸다(형 코드리뷰)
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
        if PIT:                                  # 12-17: 실전의 '빼는 조건' 을 그때 기준으로(pit_filters.py)
            import pit_filters as PF
            d6, d1 = R.on_or_before(PF._minus(d, 182)), R.on_or_before(PF._minus(d, 30))
            a6, a1 = (R.day(d6) if d6 else {}), (R.day(d1) if d1 else {})
            for c in [c for c, o in self.ok.items() if o]:
                STATS["pit_후보"] = STATS.get("pit_후보", 0) + 1
                md = PF.margin_drop(c, d)
                if md is None:
                    STATS["pit_이익률모름(자료前)"] = STATS.get("pit_이익률모름(자료前)", 0) + 1
                elif c not in PF._qrows():
                    STATS["pit_이익률모름(종목없음)"] = STATS.get("pit_이익률모름(종목없음)", 0) + 1
                why = ("경고공시" if "경고공시" in PIT_ON and PF.warned(c, d) else
                       "이익률급락" if "이익률급락" in PIT_ON and md else
                       "부실" if "부실" in PIT_ON and PF.distress_pts(c, d, a[c], a6.get(c), a1.get(c)) >= 4 else None)
                if why:
                    self.ok[c] = False
                    self.dropped = getattr(self, "dropped", []) + [(c, why)]
                    STATS["pit_" + why] = STATS.get("pit_" + why, 0) + 1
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
    """d0→d1 수익(배수)과 상태. 상태: ok · dead(거래 끊김 → 마지막 종가 × DELIST_KEEP) ·
    split(주식수 0.5~2배 밖 → 시총 비율로 계산) · halt(그새 거래 0일 → 수익 0, 계속 보유).
    12-16 전에는 split·halt 를 수익 0 + 목록에서 제거로 처리했다(형 코드리뷰)."""
    v0 = R.day(d0).get(c)
    if not v0:
        return 1.0, "halt"
    e = R.exit_px(c, d0, d1)
    if not e:
        STATS["halt"] += 1
        return 1.0, "halt"
    close1, sh1, dead = e
    ratio = sh1 / max(v0["shares"], 1)
    if dead:
        STATS["dead"] += 1
        return close1 / v0["close"] * DELIST_KEEP, "dead"
    if not 0.9 <= ratio <= 1.1:              # 12-16: 2:1 분할(정확히 2.0)·1:2 병합(0.5)도 잡히게
        # 분할·병합(주식수 배율이 깔끔한 수이고 값이 거꾸로 움직임)만 시총 비율로. 그 밖(유상증자·합병 등
        # 새 돈이 들어온 경우)은 시총 비율이 수익을 부풀리니 주가 비율만 쓴다(12-16).
        k = ratio if ratio >= 1 else 1 / ratio
        px_k = (v0["close"] / close1) if ratio >= 1 else (close1 / v0["close"])
        if k >= 1.9 and abs(k - round(k * 2) / 2) < 0.03 and 0.6 * k <= px_k <= 1.6 * k:   # 2배 미만은 분할로 안 본다
            STATS["split"] += 1
            return (close1 * sh1) / (v0["close"] * v0["shares"]), "split"
        STATS["issue"] = STATS.get("issue", 0) + 1
        return close1 / v0["close"], "issue"
    return close1 / v0["close"], "ok"


def _comes_back(c, dates, i):
    """거래가 끊긴 종목이 뒤 24달 안의 판단일 시세에 다시 나타나나 — 나타나면 폐지가 아니라 정지·누락.
    (미래 자료지만 '실제로 폐지됐나' 사실 확인용이라 고르는 데는 안 쓴다, 12-16)"""
    return any(c in R.day(dd) for dd in dates[i + 2:i + 26])


PIT_ON = {"경고공시", "이익률급락", "부실"}   # 필터 하나씩 켜고 끄기(ablation)
PIT = False          # --pit: 실전의 경고공시·이익률급락·부실 제외를 판단일 기준으로 적용(12-17)
TREND = None          # 12-18 아이디어 #1: None | "V1"(하락 추세면 전부 현금) | "V2"(절반)
TREND_N = 10          # 이동평균 달 수
TREND_SIG = None      # #8·#9: 판단일별 True=쉬기(현금) 신호 목록
TREND_IDX = None      # 판단일별 시장 지수 값(전체 상장 같은 비중) — research/trend_test.py 가 넣는다
EXEC = "A"           # 체결 모델(12-16 형 리뷰): A 15일 종가 · B 다음 거래일 시가 · C B+슬리피지 · D C+정지·상하한가 지연
SLIP = 0.3           # C·D 슬리피지(%, 한쪽)
LIMIT = 29.0         # 상·하한가로 볼 등락률(%) — 30% 제한폭, 호가 단위 여유


def _next_day(d):
    import bisect
    i = bisect.bisect_right(R.DAYS, d)
    return R.DAYS[i] if i < len(R.DAYS) else None


def _fill(c, d, side):
    """체결 값(d 종가 대비 배수)·체결 여부. side: 'sell' | 'buy'."""
    if EXEC == "A":
        return 1.0, True
    import krx_open as K
    nd = _next_day(d)
    o = K.ohlc_rows(nd).get(c) if nd else None
    close_d = R.day(d)[c]["close"] if c in R.day(d) else None
    if not o or not o["open"] or not close_d:
        if EXEC == "D":
            return None, False                    # 정지·자료 없음 → 이번엔 못 판다/안 산다
        return 1.0, True                          # B·C 는 자료 없으면 종가로(드묾, STATS 로 센다)
    k = o["open"] / close_d
    if EXEC in ("C", "D"):
        k *= (1 - SLIP / 100) if side == "sell" else (1 + SLIP / 100)
    if EXEC == "D" and o["high"] == o["low"]:     # 하루 종일 한 값 = 잠긴 날
        if side == "sell" and o["chg"] <= -LIMIT:
            return None, False                    # 하한가 잠김 → 매도 못 함, 다음 점검으로 이월
        if side == "buy" and o["chg"] >= LIMIT:
            return None, False                    # 상한가 잠김 → 못 삼
    return k, True


def simulate(snaps, dates, timing, mgmt, extra, off, log=None):
    """칸마다 금액을 따로 굴린다(주식 수량 기준과 같다, 12-16). 새로 살 땐 min(현금, 평가액/N).
    EXEC 가 B~D 면 판단은 15일 종가, 체결은 다음 거래일 시가(_fill)."""
    reb = {"M": set(range(12)), "Q": {0, 3, 6, 9}, "Y4": {3}, "Y8": {7}}[timing]
    hold = {}            # 종목 → {"p0": 산 값(손절 기준), "v": 평가액(그달 판단일 종가 기준)}
    cash, curve, trades = 1.0, [1.0], 0
    cost = COST / 100
    for i, d in enumerate(dates[:-1]):
        sn = snaps[d]
        px = R.day(d)
        nav = cash + sum(h["v"] for h in hold.values())
        is_reb = (int(d[4:6]) - 1) in reb or not hold and i == 0
        down, v0_swap = False, False
        if TREND and TREND_IDX and i >= TREND_N:               # 그날까지의 지수 10개월 평균과 비교(앞 자료만)
            down = TREND_IDX[i] < sum(TREND_IDX[i - TREND_N:i]) / TREND_N   # 그달 값 vs 직전 N개월 평균
            if TREND_SIG is not None:                       # 12-21 #8·#9: 미리 계산한 신호(그날까지 자료만)
                down = bool(TREND_SIG[i])
            if TREND == "V0":                                # 대조: 현금화 없음. V1 이 다시 들어갈 달(하락→상승)에 목록으로 통째 교체만
                prev = i - 1 >= TREND_N and TREND_IDX[i - 1] < sum(TREND_IDX[i - 1 - TREND_N:i - 1]) / TREND_N
                v0_swap, down = (prev and not down), False
            if not down and not hold:
                is_reb = True                              # 추세가 돌아오면 다시 채운다
        sells = set()
        if is_reb:
            sells = set(hold) if mgmt == "swap" else {c for c in hold if not sn.ok.get(c)}
        if extra and extra.startswith("SL"):
            cut = 1 - int(extra[2:]) / 100
            sells |= {c for c, h in hold.items() if c in px and px[c]["close"] <= h["p0"] * cut}
        if extra == "PE25":
            sells |= {c for c in hold if (sn.per.get(c) or 0) > 25}
        if is_reb and mgmt == "swap":
            sells -= set(hold) & set(sn.pick(off))
        if down and hold:
            if TREND == "V1":
                cut = list(hold)
            elif TREND == "V2":                              # 12-18 교차검증: 들고 있는 것 중 시총 작은 절반
                byc = sorted(hold, key=lambda c: -(px.get(c, {}).get("cap", 0)))
                cut = byc[len(byc) // 2:] if len(hold) > N_PICK // 2 else []
            else:
                cut = []
            sells |= set(cut)
        if v0_swap:
            sells |= set(hold) - set(sn.pick(off))
        sells = {c for c in sells if c in px}
        adj = {}                                   # 이번 달 첫 구간 보정(체결가 / 판단일 종가)
        sold = set()
        for c in sells:
            k, ok = _fill(c, d, "sell")
            if not ok:
                STATS["sell_blocked"] = STATS.get("sell_blocked", 0) + 1
                continue
            if log is not None:
                log.append((d, c, "SELL", k, c in hold and extra and extra.startswith("SL") and px[c]["close"] <= hold[c]["p0"] * (1 - int(extra[2:]) / 100)))
            cash += hold.pop(c)["v"] * k * (1 - cost)
            sold.add(c)
            trades += 1
        if (is_reb or extra or v0_swap) and not down:
            for c in sn.pick(off) + sn.passers:
                if len(hold) >= (N_PICK if N_PICK < 900 else len(sn.passers)):
                    break
                if c not in hold and c in px and not (NOREBUY and c in sells):
                    slots = N_PICK if N_PICK < 900 else max(1, len(sn.passers))   # 900+ = 후보 전체 같은 비중(12-17)
                    budget = min(cash, nav / slots)
                    if budget <= nav * 0.001:
                        break
                    k, ok = _fill(c, d, "buy")
                    if not ok:
                        STATS["buy_blocked"] = STATS.get("buy_blocked", 0) + 1
                        continue
                    cash -= budget
                    # 체결가가 종가의 k 배면 같은 돈으로 1/k 만큼 산 셈 → 판단일 종가 기준 평가액 = budget/k
                    hold[c] = {"p0": px[c]["close"] * k, "v": budget / (1 + cost) / k}
                    trades += 1
        nav0 = cash + sum(h["v"] for h in hold.values())
        for c in list(hold):
            r, how = step_ret(c, d, dates[i + 1])
            if how == "dead" and _comes_back(c, dates, i):
                STATS["back"] = STATS.get("back", 0) + 1
                how = "halt"
                r = r / DELIST_KEEP if DELIST_KEEP else r
            if log is not None:              # 기여 분석용(analyze_contrib.py): 판단일·종목·칸 값·수익·계좌
                log.append((d, c, hold[c]["v"], r, nav0))
            hold[c]["v"] *= r
            if how == "dead":
                cash += hold.pop(c)["v"]
        curve.append(cash + sum(h["v"] for h in hold.values()))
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
    global DELIST_KEEP, OUT
    global EXEC
    for a in sys.argv:
        if a.startswith("--exec="):
            EXEC = a.split("=")[1]
            OUT = config.DATA_DIR / f"timing_manage_exec{EXEC}.json"
    global PIT
    if "--pit" in sys.argv:
        PIT = True
        OUT = OUT.with_name(OUT.stem + "_pit.json")
    if "--haircut" in sys.argv:     # 폐지 회수율 민감도(마지막 종가의 절반만 회수)
        DELIST_KEEP, OUT = 0.5, config.DATA_DIR / "timing_manage_haircut.json"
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
    print("  처리 건수:", STATS, flush=True)
    json.dump({"결과": res, "지수": {"all": b_all, "mdd": mdd(bc)}, "채택": final},
              open(OUT, "w"), ensure_ascii=False, indent=1)
    print(f"→ {OUT}")


if __name__ == "__main__":
    main()
