"""업종이 몰리지 않게 고르면 나은가 (2026-11-13 사용자: 다양하게. 이번 달 8종목 중 조선 관련 3·증권 2)

판은 timing_fewer 그대로(paper.py 굴리는 법, 큰2+골고루6 = 8칸, 시작 시점 굴리기 3년 창 14개·1년 창 18개).
바꾸는 건 '살 때 이미 가진 종목과 겹치면 건너뛴다' 하나 — 처음 살 때도, 손절 뒤 채울 때도 똑같이.
건너뛰면 골고루 자리의 바로 옆(크기가 가장 비슷한) 종목부터 본다 — 크기 섞임은 그대로 둔다.

  기준   겹침 안 봄(지금)
  업종   DART 표준산업분류 앞 2자리(중분류)가 같으면 겹침 — 증권 2곳은 잡지만 조선은 못 잡는다
         (HD한국조선해양=지주 64, 한화엔진=기계 29, 대양전기=선박 31). 지금 분류라 과거엔 조금 틀릴 수 있다.
  같이움직임  그날 전 52주 주간 수익의 상관이 0.5 넘으면 겹침 — 업종 이름과 상관없이 '같이 오르내리는' 종목.
         조선 테마처럼 분류가 갈라 놓은 것도 잡는다. 그날까지의 값만 쓴다(앞날 안 봄).

미리 정한 합격선 (돌리기 전에 적음 — 결과 보고 안 바꾼다)
  분산은 '덜 다치기' 가 목적이라 수익보다 바닥을 본다. 기준 대비, 골고루 자리 5벌·10벌 두 판 모두에서:
    ① 3년 창 최악이 기준보다 낫다(덜 나쁘다)
    ② 1년 창 최악이 기준보다 3%p 넘게 나쁘지 않다
    ③ 3년 창 중앙 수익이 기준보다 3%p 넘게 낮지 않다
    ④ 3년 창에서 2020 전·뒤 시작 각각 1/3 이상은 기준을 이긴다
  둘 다 합격하면 3년 최악이 더 나은 것. 없으면 지금 그대로.

결과(2026-11-13) — 둘 다 불합격, 겹침 안 보는 지금 그대로
                     3년중앙 · 3년최악 · 1년최악 (자리 5벌 / 10벌)
  기준(겹침 안 봄)    +30.3 · -5.9 · -29.8  /  +23.0 · -10.8 · -27.4   (timing_fewer 큰2+골고루6 과 같은 숫자 — 판 확인)
  업종 중분류 1개씩   +14.7 · -23.6 · -30.0  /  +12.7 · -21.5 · -28.6
  같이움직임 0.5 이하  +8.3 · -24.8 · -26.1  /   +9.4 · -23.2 · -29.5
  읽는 법  흩으면 바닥도 더 깊어졌다. 규칙(싸고 크는 회사)이 몰리는 업종은 그때 실적이 몰려 좋아지는 업종이라,
          흩으면 잘 되는 업종을 덜 담고 덜 되는 업종을 억지로 담게 된다. 쏠림 위험은 -20% 손절이 막는다.
  ⚠ 처음 돌린 판은 '빈 칸 채울 때 이미 가진 종목 옆자리부터' 로 짜서 기준이 +19.9 · -20.1 로 나왔다
     — 채우는 순서만 달라도 ±10%p. 지금 판은 paper.py 와 같은 순서(그날 고른 8 → 나머지 시총순).
  지금 8종목(11-13) 같이움직임: 조선 3(HD한국조선해양·한화엔진·대양전기) 0.64~0.71, 증권 2 0.76.

  python research/timing_diverse.py
"""
import math
import statistics as S
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config                 # noqa: E402
import market_scan as MS      # noqa: E402
import rule_robust as R       # noqa: E402
import timing_manage as T     # noqa: E402
import timing_ops as O        # noqa: E402
from timing_window import windows   # noqa: E402

N_PICK, N_BIG = 8, 2
CORR_MAX = 0.5
WEEKS = 52

IND = {r["종목코드"]: (r.get("업종코드") or "")[:2]
       for r in config.read_csv(config.DATA_DIR / "induty.csv")}


def week_grid():
    out = []
    for d in R.DAYS:
        if d < "20160101":
            continue
        from datetime import datetime
        wk = datetime.strptime(d, "%Y%m%d").isocalendar()[:2]
        if out and datetime.strptime(out[-1], "%Y%m%d").isocalendar()[:2] == wk:
            out[-1] = d
        else:
            out.append(d)
    return out


class Corr:
    def __init__(self):
        self.weeks = week_grid()
        self.px = {}
        for d in self.weeks:
            a = R.day(d)
            self.px[d] = {c: (v["close"], v["shares"]) for c, v in a.items() if v["close"] > 0}
        self.cache = {}

    def rets(self, c, d):
        k = (c, d)
        if k not in self.cache:
            ws = [w for w in self.weeks if w < d][-(WEEKS + 1):]
            out = {}
            for w0, w1 in zip(ws, ws[1:]):
                a, b = self.px[w0].get(c), self.px[w1].get(c)
                if a and b and 0.67 <= b[1] / max(a[1], 1) <= 1.5:
                    r = math.log(b[0] / a[0])
                    if abs(r) < 0.5:
                        out[w1] = r
            self.cache[k] = out
        return self.cache[k]

    def corr(self, c1, c2, d):
        a, b = self.rets(c1, d), self.rets(c2, d)
        ks = [k for k in a if k in b]
        if len(ks) < 26:
            return 0.0
        x, y = [a[k] for k in ks], [b[k] for k in ks]
        mx, my = S.mean(x), S.mean(y)
        sx = math.sqrt(sum((v - mx) ** 2 for v in x))
        sy = math.sqrt(sum((v - my) ** 2 for v in y))
        return sum((p - mx) * (q - my) for p, q in zip(x, y)) / (sx * sy) if sx and sy else 0.0


def make_fits(mode, cr):
    def fits(c, held, d):
        if mode == "base":
            return True
        if mode == "ind":
            g = IND.get(c, "")
            return not g or all(IND.get(h, "") != g for h in held)
        return all(cr.corr(c, h, d) <= CORR_MAX for h in held)
    return fits


def order(sn, off, held, fits, d):
    """그날의 '고른 8' 을 겹침 규칙으로 만든 뒤(가진 종목과 상관없이 — paper.py 의 '이번 달 추천' 과 같은 자리),
    나머지 시총순을 붙인다. 가진 종목·가진 것과 겹치는 종목은 사는 쪽(run)에서 건너뛴다.
    겹침 안 볼 때는 timing_ops 의 sn.pick(off) + passers 와 똑같다(smoke: 기준 줄이 timing_fewer 큰2+골고루6 과 같아야 함).
    큰 N_BIG(겹치면 다음 큰 것) + 골고루 자리마다 가장 가까운 안 겹치는 종목."""
    ok = sn.passers
    chosen = []
    out = []

    def take(c):
        out.append(c)
        chosen.append(c)

    big = [c for c in ok[:N_BIG]]
    i = 0
    for _ in range(N_BIG):
        while i < len(ok) and (ok[i] in chosen or not fits(ok[i], chosen, d)):
            i += 1
        if i < len(ok):
            take(ok[i])
            i += 1
    rest = [c for c in ok if c not in big and c not in out]
    k = N_PICK - N_BIG
    if rest:
        step = len(rest) / k
        for j in range(k):
            p = min(int(step * j + step * off), len(rest) - 1)
            for dist in range(len(rest)):
                hit = None
                for q in (p + dist, p - dist):
                    if 0 <= q < len(rest) and rest[q] not in chosen and fits(rest[q], chosen, d):
                        hit = rest[q]
                        break
                if hit:
                    take(hit)
                    break
    return out + [c for c in ok if c not in out]


def run(snap, off, days, fits):
    rb = O.reb_days(days)
    hold, nav, curve = {}, 1.0, [1.0]
    for i, d in enumerate(days[:-1]):
        px = R.day(d)
        is_reb = d in rb or i == 0
        sells = {c for c, p0 in hold.items() if c in px and px[c]["close"] <= p0 * 0.8}
        sn = snap(d) if is_reb or sells else None
        if is_reb:
            sells |= {c for c in hold if not sn.ok.get(c)}
        for c in sells:
            hold.pop(c)
            nav *= 1 - T.COST / 100 / N_PICK
        if sn:
            for c in order(sn, off, list(hold), fits, d):
                if len(hold) >= N_PICK:
                    break
                if c not in hold and c in px and c not in sells and fits(c, list(hold), d):
                    hold[c] = px[c]["close"]
                    nav *= 1 - T.COST / 100 / N_PICK
        r_sum, gone = 0.0, []
        for c in list(hold):
            r, dead = T.step_ret(c, d, days[i + 1])
            r_sum += (r if r is not None else 1.0) - 1
            if dead or r is None:
                gone.append(c)
        nav *= 1 + r_sum / N_PICK
        for c in gone:
            hold.pop(c)
        curve.append(nav)
    return curve


def main() -> None:
    corp = {str(r["stock_code"]).zfill(6): r["corp_code"]
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
    need = {}
    for d in T.months()[:-1]:
        cc = {corp[c] for c, v in R.day(d).items() if c in corp and c[-1] == "0"
              and v["cap"] >= MS.MIN_MARKET_CAP and v["val"] >= MS.MIN_TURNOVER}
        for y in (T.fy_of(d), T.fy_of(d) - 1):
            need.setdefault(y, set()).update(cc)
    fc, sc = {}, {}

    def finc(y):
        if y not in fc:
            fc[y] = R.fin(y, sorted(need.get(y, ())))
        return fc[y]

    def snap(d):
        if d not in sc:
            sc[d] = T.Snap(d, corp, finc)
        return sc[d]

    cr = Corr()
    months = T.months()
    w3, w1 = windows(months, 3), windows(months, 1)
    early = [i for i, w in enumerate(w3) if w[0] < "20200101"]
    late = [i for i, w in enumerate(w3) if w[0] >= "20200101"]
    modes = [("기준(겹침 안 봄)", "base"), ("업종 중분류 1개씩", "ind"), ("같이움직임 0.5 이하", "corr")]
    for label, offs in (("자리 5벌", (0.1, 0.3, 0.5, 0.7, 0.9)), ("자리 10벌", tuple(0.05 + 0.1 * i for i in range(10)))):
        print(f"\n■ {label}   3년중앙  3년최악  1년최악  이긴창(2020전/뒤)  판정", flush=True)
        res = {}
        for name, mode in modes:
            f = make_fits(mode, cr)
            res[mode] = [[(S.mean(run(snap, off, w, f)[-1] for off in offs) - 1) * 100 for w in ws] for ws in (w3, w1)]
        b3, b1 = res["base"]
        for name, mode in modes:
            x3, x1 = res[mode]
            we = sum(x3[i] > b3[i] for i in early)
            wl = sum(x3[i] > b3[i] for i in late)
            if mode == "base":
                v = "← 기준"
            else:
                ok = [min(x3) > min(b3), min(x1) >= min(b1) - 3, S.median(x3) >= S.median(b3) - 3,
                      we * 3 >= len(early) and wl * 3 >= len(late)]
                v = "합격" if all(ok) else "불합격 " + "".join("①②③④"[i] for i, o in enumerate(ok) if not o)
            print(f"  {name:<14} {S.median(x3):+7.1f} {min(x3):+8.1f} {min(x1):+8.1f}   {we}/{len(early)} {wl}/{len(late)}   {v}",
                  flush=True)


if __name__ == "__main__":
    main()
