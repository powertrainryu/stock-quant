"""1년에 한 번(8월) 갈아치기 vs 6개월마다 (2026-11-13 사용자)

판은 timing_fewer 그대로(paper.py 굴리는 법, 큰2+골고루6 = 8칸, 시작 시점 굴리기 3년 창 14개·1년 창 18개,
골고루 자리 5벌·10벌). 바꾸는 건 '규칙 탈락 종목을 바꾸는 날' 뿐 — 손절(매달 15일)은 셋 다 같다.
  1년    8월 15일
  6개월A 2월·8월 15일   (2월은 재무가 8월과 같은 해 — 값이 올라 PER 15 를 넘은 종목이 빠진다)
  6개월B 4월·10월 15일  (4월은 사업보고서 직후 — 새 재무로 바뀐다)

미리 정한 합격선 (돌리기 전에 적음 — 결과 보고 안 바꾼다)
  기준 '1년'. 6개월로 바꾸려면 자리 5벌·10벌 두 판 모두에서:
    ① 3년 창의 2/3 이상에서 기준보다 높다
    ② 2020 전·뒤 시작 창 각각 절반 넘게 이긴다
    ③ 3년 창 최악이 기준보다 5%p 넘게 나쁘지 않다
  손이 더 가는 쪽이라 '비슷하면' 1년 유지.

결과(2026-11-13) — 둘 다 불합격, 1년(8월) 유지
                  3년중앙 · 3년최악 · 이긴 창 (자리 5벌 / 10벌)
  1년(8월)        +30.3 · -5.9         /  +23.0 · -10.8         기준
  6개월A(2·8월)   +36.2 · -6.7 · 7/14   /  +25.9 · -14.2 · 6/14   반반 — 2020 전엔 이기고 뒤엔 진다. 손만 두 배
  6개월B(4·10월)  +16.4 · -13.9 · 6/14  /   +6.0 · -15.8 · 2/14   나쁘다
  timing_manage(10칸)에서 분기·매달 뽑기가 1년보다 못했던 것과 같은 방향.

  python research/timing_half.py
"""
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

PLANS = [("1년(8월)", ("08",)), ("6개월A(2·8월)", ("02", "08")), ("6개월B(4·10월)", ("04", "10"))]


def reb_for(months):
    def reb_days(dates):
        out, seen = set(), set()
        for d in dates:
            if d[4:6] in months and d[6:] >= "15" and d[:6] not in seen:
                out.add(d)
                seen.add(d[:6])
        return out
    return reb_days


def main() -> None:
    T.N_PICK, T.N_BIG = 8, 2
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
    w3, w1 = windows(months, 3), windows(months, 1)
    early = [i for i, w in enumerate(w3) if w[0] < "20200101"]
    late = [i for i, w in enumerate(w3) if w[0] >= "20200101"]
    for label, offs in (("자리 5벌", (0.1, 0.3, 0.5, 0.7, 0.9)), ("자리 10벌", tuple(0.05 + 0.1 * i for i in range(10)))):
        print(f"\n■ {label}       3년중앙  3년최악  1년중앙  1년최악  이긴창(전체·2020전/뒤)  판정", flush=True)
        res = {}
        for name, ms in PLANS:
            O.reb_days = reb_for(ms)
            res[name] = [[(S.mean(O.run(snap, "M", True, off, days=w, rebuy=False)[2][-1] for off in offs) - 1) * 100
                          for w in ws] for ws in (w3, w1)]
        b3, b1 = res[PLANS[0][0]]
        for name, _ in PLANS:
            x3, x1 = res[name]
            wa = sum(a > b for a, b in zip(x3, b3))
            we = sum(x3[i] > b3[i] for i in early)
            wl = sum(x3[i] > b3[i] for i in late)
            if name == PLANS[0][0]:
                v = "← 기준"
            else:
                ok = [wa * 3 >= 2 * len(x3), we * 2 > len(early) and wl * 2 > len(late), min(x3) >= min(b3) - 5]
                v = "합격" if all(ok) else "불합격 " + "".join("①②③"[i] for i, o in enumerate(ok) if not o)
            print(f"  {name:<14} {S.median(x3):+7.1f} {min(x3):+8.1f} {S.median(x1):+7.1f} {min(x1):+8.1f}   "
                  f"{wa}/{len(x3)} {we}/{len(early)} {wl}/{len(late)}   {v}", flush=True)


if __name__ == "__main__":
    main()
