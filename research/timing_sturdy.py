"""더 탄탄하게 — 덜 다치는 규칙이 있나 (2026-11-26 사용자: 추천주가 손실, 좀 더 탄탄한 규칙을 파서 넣어 봐)

계기  모의 계좌(11-12 시작) 8거래일 -8.0%, 같은 기간 전 종목 중앙 -4.7%. 조선 3·증권 2 쏠림,
      8종목 중 4개가 거래대금 기준(60일 평균 5억) 턱걸이.

이미 잰 것(다시 안 잰다)
  업종·같이움직임 흩기(timing_diverse) — 바닥이 더 깊어져 불합격.
  6개월 갈아치기(timing_half) · 칸 줄이기(timing_fewer) · 손절 문턱(timing_manage --sl, 10~30% 다 비슷).
  조건 하나 더하기 17개(rule_robust F: 모멘텀·변동성·회전·부채·ROE·코스피만·시총 3000억+ …) — 합격 0.

이번에 재는 것 — 아직 안 잰 '덜 다치기' 방향 넷
  기준   큰2+골고루6 (8칸, 지금 paper.py)
  N12    큰2+골고루10 (12칸) — 칸을 늘려 한 종목 사고의 무게를 줄인다
  N15    큰3+골고루12 (15칸)
  L10    살 때 60일 평균 거래대금 10억 이상만 (지금 5억) — 얇은 종목이 크게 빠지는지
  MA10   시장 필터: 점검일에 전 종목 같은 비중 지수가 10개월 평균 아래면 전부 팔고 현금, 위로 오면
         그날 목록으로 다시 산다(그날까지의 값만 쓴다). 2018·2022 같은 하락장에서 덜 다치는지

판은 timing_diverse 그대로(paper.py 굴리는 법: 매달 15일 -20% 손절 → 그날 목록에서 바로 채움·같은 날 판 종목
안 삼, 해마다 8월 규칙 탈락 교체, 사고팔 때 0.25%). 시작 시점 굴리기 3년 창 14개·1년 창 18개,
골고루 자리 5벌(0.1~0.9)·10벌(0.05~0.95) 두 판.

미리 정한 합격선 (돌리기 전에 적음 — 결과 보고 안 바꾼다)
  '탄탄' 이 목적이라 바닥을 먼저 본다. 기준 대비, 5벌·10벌 두 판 모두에서:
    ① 3년 창 최악이 기준보다 낫다(덜 나쁘다)
    ② 1년 창 최악이 기준보다 3%p 넘게 나쁘지 않다
    ③ 3년 창 중앙 수익이 기준보다 3%p 넘게 낮지 않다
    ④ 3년 창에서 2020 전·뒤 시작 각각 1/3 이상은 기준을 이긴다
  여럿 합격하면 5벌 3년 최악이 가장 나은 것 하나. 없으면 지금 그대로.

결과(2026-11-26) — 두 판 모두 합격 0, 지금 그대로(큰2+골고루6)
                3년중앙 · 3년최악 · 1년최악 (자리 5벌 / 10벌)
  기준          +30.3 ·  -5.9 · -29.8  /  +23.0 · -10.8 · -27.4   (timing_fewer 큰2+골고루6 과 같은 숫자 — 판 확인)
  N12 (12칸)    +21.0 ·  -4.6 · -30.4  /  +23.3 ·  -9.0 · -25.7   5벌 ③(중앙 -9.3%p)만 걸림, 10벌 합격
  N15 (15칸)    +19.2 · -16.7 · -28.3  /  +18.8 · -15.6 · -28.0   둘 다 불합격
  L10 (10억+)   +24.2 · -17.3 · -37.1  /  +26.0 ·  -5.5 · -26.3   5벌 불합격 — 얇은 종목을 빼도 바닥이 안 얕아진다
  MA10 (시장)   +27.4 · -19.2 · -10.3  /  +38.9 ·  -9.6 ·  -7.4   1년 최악을 -30 → -10 으로 크게 줄이지만
                3년 최악(5벌)이 -19 로 깊어짐. 116달 중 59달 현금 — 들락날락이 잦다(휩소).
  읽는 법  어느 것도 '자리 운' 두 판을 다 넘지 못했다 — 10벌에서만 좋은 건 집는 자리 운이다.
          MA10 은 '나쁜 해를 줄이는' 효과는 뚜렷하나 합격선 ①을 못 넘었다(돌린 뒤 선을 바꾸지 않는다).
          참고: 시장 필터는 2026-07 부터 '현금' 쪽이다.

  python research/timing_sturdy.py
결과: DATA_DIR/timing_sturdy.json
"""
import bisect
import json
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

OUT = config.DATA_DIR / "timing_sturdy.json"
OFF5 = (0.1, 0.3, 0.5, 0.7, 0.9)
OFF10 = tuple(round(0.05 + 0.1 * i, 2) for i in range(10))
#            이름    칸  큰  거래대금하한  시장필터
VARIANTS = [("기준", 8, 2, 0, False), ("N12", 12, 2, 0, False), ("N15", 15, 3, 0, False),
            ("L10", 8, 2, 10e8, False), ("MA10", 8, 2, 0, True)]

_liq = {}


def liq60(d):
    """d 전 60거래일(d 포함) 일 거래대금 평균 — recommend._liquidity 와 같은 뜻."""
    if d not in _liq:
        i = bisect.bisect_right(R.DAYS, d)
        ds = R.DAYS[max(0, i - 60):i]
        tot = {}
        for x in ds:
            for c, v in R.day(x).items():
                tot[c] = tot.get(c, 0) + v.get("val", 0)
        _liq[d] = {c: t / len(ds) for c, t in tot.items()}
    return _liq[d]


def regime(months):
    """월 점검일마다 '시장이 10개월 평균 위인가'. 전 종목 같은 비중 지수(그날 시총 500억·거래대금 5억 이상,
    다음 점검일 종가가 있는 종목만, 분할 등 주식수 급변 제외) — 그날까지의 값만 쓴다."""
    lvl, up = [1.0], {}
    for a, b in zip(months, months[1:]):
        pa, pb = R.day(a), R.day(b)
        rs = [pb[c]["close"] / v["close"] - 1 for c, v in pa.items()
              if c in pb and v["close"] > 0 and pb[c]["close"] > 0 and v["cap"] >= MS.MIN_MARKET_CAP
              and v["val"] >= MS.MIN_TURNOVER and 0.67 <= pb[c]["shares"] / max(v["shares"], 1) <= 1.5]
        lvl.append(lvl[-1] * (1 + S.mean(min(r, 3.0) for r in rs)))
    for i, d in enumerate(months):
        up[d] = i < 10 or lvl[i] >= S.mean(lvl[i - 9:i + 1])
    return up


def order(sn, off, n, big, floor, d):
    ok = sn.passers
    if floor:
        lq = liq60(d)
        ok = [c for c in ok if lq.get(c, 0) >= floor]
    rest = ok[big:]
    k = n - big
    if len(rest) < k:
        pick = ok[:n]
    else:
        step = len(rest) / k
        pick = ok[:big] + [rest[int(step * i + step * off)] for i in range(k)]
    return pick + [c for c in ok if c not in pick]


def run(snap, off, days, n, big, floor, up):
    rb = O.reb_days(days)
    hold, nav, curve = {}, 1.0, [1.0]
    for i, d in enumerate(days[:-1]):
        px = R.day(d)
        is_reb = d in rb or i == 0
        sells = {c for c, p0 in hold.items() if c in px and px[c]["close"] <= p0 * 0.8}
        risk_on = up is None or up.get(d, True)
        if not risk_on:
            sells |= set(hold)
        # 시장 필터가 없으면 timing_ops.run 과 똑같이(빈 칸은 손절·교체 날에만 채운다) — 기준 숫자가 맞아야 한다
        back = up is not None and risk_on and len(hold) < n
        sn = snap(d) if (is_reb or sells or back) else None
        if is_reb and sn:
            sells |= {c for c in hold if not sn.ok.get(c)}
        for c in sells:
            hold.pop(c)
            nav *= 1 - T.COST / 100 / n
        if sn and risk_on:
            for c in order(sn, off, n, big, floor, d):
                if len(hold) >= n:
                    break
                if c not in hold and c in px and c not in sells:
                    hold[c] = px[c]["close"]
                    nav *= 1 - T.COST / 100 / n
        r_sum, gone = 0.0, []
        for c in list(hold):
            r, dead = T.step_ret(c, d, days[i + 1])
            r_sum += (r if r is not None else 1.0) - 1
            if dead or r is None:
                gone.append(c)
        nav *= 1 + r_sum / n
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

    months = T.months()
    up = regime(months)
    down = [d for d in months if not up[d]]
    print(f"시장 필터 '현금' 달 {len(down)}/{len(months)}: " + " ".join(d[2:6] for d in down), flush=True)
    w3, w1 = windows(months, 3), windows(months, 1)
    early = [i for i, w in enumerate(w3) if w[0] < "20200101"]
    late = [i for i, w in enumerate(w3) if w[0] >= "20200101"]
    out = {}
    for tag, offs in (("5벌", OFF5), ("10벌", OFF10)):
        res = {}
        for name, n, big, floor, ma in VARIANTS:
            res[name] = [[(S.mean(run(snap, off, w, n, big, floor, up if ma else None)[-1] for off in offs) - 1) * 100
                          for w in ws] for ws in (w3, w1)]
            print(f"  [{tag}] {name} 끝", flush=True)
        b3, b1 = res["기준"]
        print(f"\n■ {tag}  방식   칸  3년중앙  3년최악  1년중앙  1년최악  이긴창(2020전/뒤)  판정")
        rows = {}
        for name, n, big, floor, ma in VARIANTS:
            x3, x1 = res[name]
            we = sum(x3[i] > b3[i] for i in early)
            wl = sum(x3[i] > b3[i] for i in late)
            ok = [min(x3) > min(b3), min(x1) >= min(b1) - 3, S.median(x3) >= S.median(b3) - 3,
                  we * 3 >= len(early) and wl * 3 >= len(late)]
            v = "← 기준" if name == "기준" else ("합격" if all(ok) else
                                               "불합격 " + "".join("①②③④"[i] for i, o in enumerate(ok) if not o))
            rows[name] = {"3년": x3, "1년": x1, "합격": name != "기준" and all(ok), "판정": v}
            print(f"  {name:<6} {n:>3} {S.median(x3):+8.1f} {min(x3):+8.1f} {S.median(x1):+8.1f} {min(x1):+8.1f}"
                  f"   {we}/{len(early)} {wl}/{len(late)}   {v}", flush=True)
        out[tag] = rows
    both = [nm for nm, *_ in VARIANTS if nm != "기준" and out["5벌"][nm]["합격"] and out["10벌"][nm]["합격"]]
    best = max(both, key=lambda nm: min(out["5벌"][nm]["3년"])) if both else None
    print(f"\n두 판 모두 합격: {', '.join(both) or '없음'} → {'채택 ' + best if best else '지금 그대로'}")
    out["채택"] = best
    out["현금달"] = down
    OUT.write_text(json.dumps(out, ensure_ascii=False, indent=1))


if __name__ == "__main__":
    main()
