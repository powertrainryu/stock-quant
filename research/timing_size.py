"""몇 종목을, 어떻게 섞어 고르나 — '큰 3 + 골고루 7' vs '골고루 N'(2026-11-13 사용자: 큰 3 없이 골고루, 10개보다 적게는?)

굴리는 법은 paper.py 와 같다(timing_ops: 매달 15일 -20% 손절 → 그날 목록에서 채움·같은 날 판 종목 안 삼,
해마다 8월 15일 규칙 탈락 교체). 바꾸는 건 고르는 방식과 칸 수뿐.
  큰3+골고루7 (지금)   골고루 10 / 7 / 5   큰2+골고루3 (5칸)
'골고루' = 규칙 통과 종목을 시총순으로 세워 같은 간격으로 집기. 집는 자리 5벌(0.1~0.9)로 운을 본다.

미리 정한 합격선 (돌리기 전에 적음 — 결과 보고 안 바꾼다)
  기준 '큰3+골고루7'. 다른 방식은 아래를 모두 넘어야 바꾼다.
    ① 연복리(5벌 중앙)가 2017-04~2020-03 에서도, 2020-04~2026-10 에서도 기준보다 높다
    ② 5벌 중 4벌 이상에서 전체 연복리가 기준보다 높다
    ③ MDD(5벌 중앙)가 기준보다 5%p 넘게 나쁘지 않다
    ④ 가장 나쁜 1년(5벌 중 최악)이 기준보다 5%p 넘게 나쁘지 않다 — 종목 수를 줄이면 여기서 걸릴 것
  칸 수를 줄이는 건 '돈이 덜 든다' 는 편의라, 통과 못 해도 얼마나 손해인지 숫자로 보여 준다.

결과(2026-11-13)  연복리(5벌 중앙) · 앞 17~20 · 뒤 20~26 · MDD · 최악 1년
  큰3+골고루7 (기준)  +10.7% · -8.1 · +20.0 · -37.7 · -31.2
  골고루10            +5.6%  · -10.1 · +13.6 · -40.2 · -24.5   불합격 — 큰 종목은 안전판이 아니라 수익원이었다
  골고루7 / 골고루5   +4.0% / +6.4%                           불합격
  큰2+골고루3 (5칸)   +15.6% · -2.7 · +26.5 · -39.4 · -29.3   합격, 5벌 모두 기준보다 높다(+23 +12 +11 +18 +16)
  주변 흔들기(AROUND, 고르는 데 안 씀)  5칸이면 큰 1~3 모두 +15.6~15.7% → 우연한 한 점이 아니다.
                      7칸 큰2+5 +12.5% · 큰3+4 +10.8%(최악 1년 -39.7)
  ⛔뒤집힘  timing_window(시작 시점 굴리기)에서 큰2+골고루3 은 3년 창 4/14 만 이김 — 2025 급등 몇 창 덕. 채택 안 함.
  읽는 법(당시)  '큰 종목을 섞되 칸을 줄이면' 낫다. 다만 앞 3년(17~20)은 모든 방식이 마이너스 — 나쁜 판에선 다 진다.

  python research/timing_size.py            (AROUND 는 VARIANTS 를 바꿔 돌린다)
"""
import statistics as S
import sys
from datetime import datetime
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import config                 # noqa: E402
import market_scan as MS      # noqa: E402
import rule_robust as R       # noqa: E402
import timing_manage as T     # noqa: E402
import timing_ops as O        # noqa: E402

VARIANTS = [("큰3+골고루7", 10, 3), ("골고루10", 10, 0), ("골고루7", 7, 0), ("골고루5", 5, 0), ("큰2+골고루3", 5, 2)]
AROUND = [("큰1+골고루4", 5, 1), ("큰3+골고루2", 5, 3), ("큰2+골고루5", 7, 2), ("큰3+골고루4", 7, 3)]   # 합격한 것 주변 흔들기(고르는 데 안 씀)


def seg_cagr(curve, dates, a, b):
    idx = [i for i, d in enumerate(dates) if a <= d <= b]
    i0, i1 = idx[0], idx[-1]
    yrs = (datetime.strptime(dates[i1], "%Y%m%d") - datetime.strptime(dates[i0], "%Y%m%d")).days / 365.25
    return ((curve[i1] / curve[i0]) ** (1 / yrs) - 1) * 100


def worst_year(curve, dates):
    out = []
    for y in range(2018, 2027):
        idx = [i for i, d in enumerate(dates) if d[:4] == str(y)]
        prev = [i for i, d in enumerate(dates) if d[:4] == str(y - 1)]
        if idx and prev:
            out.append((curve[idx[-1]] / curve[prev[-1]] - 1) * 100)
    return min(out)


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

    base = None
    print("방식          연복리  앞(17~20) 뒤(20~26)  MDD   최악1년  벌별")
    for name, n, big in VARIANTS:
        T.N_PICK, T.N_BIG = n, big
        rs = [O.run(snap, "M", True, off, rebuy=False) for off in T.OFFSETS]
        dates = rs[0][3]
        row = {"all": [r[0] for r in rs],
               "early": S.median(seg_cagr(r[2], dates, "20170401", "20200331") for r in rs),
               "late": S.median(seg_cagr(r[2], dates, "20200401", "20261031") for r in rs),
               "mdd": S.median(r[1] for r in rs),
               "worst": min(worst_year(r[2], dates) for r in rs)}
        verdict = ""
        if base is None:
            base, verdict = row, "← 기준"
        else:
            ok = [row["early"] > base["early"] and row["late"] > base["late"],
                  sum(a > b for a, b in zip(row["all"], base["all"])) >= 4,
                  row["mdd"] >= base["mdd"] - 5,
                  row["worst"] >= base["worst"] - 5]
            verdict = "합격" if all(ok) else "불합격 " + "".join("①②③④"[i] for i, o in enumerate(ok) if not o)
        print(f"{name:<10} {S.median(row['all']):+6.1f}% {row['early']:+7.1f}% {row['late']:+8.1f}% "
              f"{row['mdd']:6.1f}% {row['worst']:+7.1f}%  {' '.join(f'{x:+.0f}' for x in row['all'])}  {verdict}",
              flush=True)


if __name__ == "__main__":
    main()
