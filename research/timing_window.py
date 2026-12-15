"""어느 해에 시작했느냐에 따라 달라지나 — 시작 시점을 굴려 가며 '큰3+골고루7' 과 다른 고르기를 비교한다.
(2026-11-13 사용자: 몇 년도에 돌렸냐에 따라 많이 다를 테니 잘 분별해서 하나만 고르자)

굴리는 법은 paper.py 그대로(매달 15일 -20% 손절 → 바로 채움·같은 날 판 종목 안 삼, 8월 15일 규칙 탈락 교체).
창     3년(모의 계좌로 지켜볼 기간). 시작을 2017-04 부터 6개월마다(4월·10월) 옮긴다 → 3년 창은 2017-04 ~ 2023-10 시작 14개.
       1년 창도 같은 식으로(시작 6개월마다) 보여 준다 — 운이 얼마나 큰지 보는 용도.
각 창  골고루 자리 5벌 평균 수익. 시장 = 같은 날 규칙과 상관없는 전 종목 같은 비중(timing_manage.bench).

미리 정한 합격선 (돌리기 전에 적음 — 결과 보고 안 바꾼다)
  기준 '큰3+골고루7'. 다른 방식으로 바꾸려면 3년 창에서 모두:
    ① 창의 2/3 이상에서 기준보다 높다
    ② 2020년 전 시작한 창과 2020년 뒤 시작한 창 각각에서 절반 넘게 이긴다 — 한 장세 덕이면 떨어진다
    ③ 가장 나쁜 창이 기준의 가장 나쁜 창보다 5%p 넘게 나쁘지 않다
  여럿 합격하면 ①의 이긴 횟수가 많은 것 하나. 없으면 '큰3+골고루7' 유지.

결과(2026-11-13) — 합격 0, '큰3+골고루7' 유지
  3년 창 14개  중앙 · 최악 · 기준보다 높은 창(전체 / 2020 전 / 2020 뒤)
    큰3+골고루7  +23.7 · -16.4   (최악이 넷 중 가장 덜 나쁘다)
    골고루10     +29.2 · -19.4 · 8/14  5/6  3/8   불합격 — 2020 전엔 골고루, 2022-10 이후 시작은 큰3 (장세 따라 갈림)
    큰2+골고루3  +24.4 · -22.1 · 4/14  3/6  1/8   불합격 — timing_size 의 +15.6% 는 2025 대형주 급등(1년 +180%) 몇 창 덕
    골고루5      +11.1 · -31.9 · 5/14             불합격
  1년 창 18개  큰3+골고루7 중앙 +3.9 · 최악 -31 / 큰2+골고루3 +8.6 · -30 / 골고루10 -0.1 / 골고루5 +2.7 — 1년은 운이 지배
  읽는 법  어느 방식이 '이기느냐' 는 시작한 해(장세)가 정한다. 큰3+골고루7 은 어느 장세에서도 중간 — 가장 덜 다친다.
          전체 기간 한 번 돌린 숫자(timing_size)로 고르면 안 된다는 증거.

  python research/timing_window.py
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

VARIANTS = [("큰3+골고루7", 10, 3), ("골고루10", 10, 0), ("큰2+골고루3", 5, 2), ("골고루5", 5, 0)]


def windows(months, years):
    out = []
    for i, d in enumerate(months):
        if d[4:6] not in ("04", "10"):
            continue
        end = f"{int(d[:4]) + years}{d[4:6]}"
        seg = [m for m in months[i:] if m[:6] <= end]
        if seg and seg[-1][:6] == end:
            out.append(seg)
    return out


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
    for years in (3, 1):
        wins = windows(months, years)
        print(f"\n■ {years}년 창 {len(wins)}개 — 창별 수익(5벌 평균, %)  시작월: " + " ".join(w[0][2:6] for w in wins))
        res = {}
        for name, n, big in VARIANTS:
            T.N_PICK, T.N_BIG = n, big
            res[name] = [(S.mean(O.run(snap, "M", True, off, days=w, rebuy=False)[2][-1] for off in T.OFFSETS) - 1) * 100
                         for w in wins]
            print(f"  {name:<10} " + " ".join(f"{x:+4.0f}" for x in res[name]), flush=True)
        base = res["큰3+골고루7"]
        early = [i for i, w in enumerate(wins) if w[0] < "20200101"]
        late = [i for i, w in enumerate(wins) if w[0] >= "20200101"]
        print(f"  {'':<10} 중앙 · 최악 · 기준보다 높은 창(전체 / 2020 전 / 2020 뒤)")
        for name, xs in res.items():
            w_all = sum(a > b for a, b in zip(xs, base))
            w_e = sum(xs[i] > base[i] for i in early)
            w_l = sum(xs[i] > base[i] for i in late)
            verdict = "← 기준" if name == "큰3+골고루7" else ""
            if years == 3 and not verdict:
                ok = [w_all * 3 >= 2 * len(xs), w_e * 2 > len(early) and w_l * 2 > len(late), min(xs) >= min(base) - 5]
                verdict = "합격" if all(ok) else "불합격 " + "".join("①②③"[i] for i, o in enumerate(ok) if not o)
            print(f"  {name:<10} {S.median(xs):+6.1f} · {min(xs):+6.1f} · {w_all:>2}/{len(xs)}  {w_e}/{len(early)}  "
                  f"{w_l}/{len(late)}  {verdict}", flush=True)


if __name__ == "__main__":
    main()
