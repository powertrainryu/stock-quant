"""10종목은 너무 많다 — 줄여도 되나(2026-11-13 사용자: 5개는 아니더라도 조금 줄이고 싶다)

판은 timing_window 그대로(paper.py 굴리는 법, 시작 시점 6개월씩 굴리기, 3년 창 14개·1년 창 18개, 골고루 자리 5벌 평균).
줄이는 건 '돈·손이 덜 든다' 는 편의라, 이기는지가 아니라 '얼마나 덜 나빠지나' 로 본다.

미리 정한 허용선 (돌리기 전에 적음 — 결과 보고 안 바꾼다)
  기준 '큰3+골고루7'(10칸). 줄인 방식은 아래를 모두 지키면 '써도 된다':
    ① 3년 창 중앙 수익이 기준보다 3%p 넘게 낮지 않다
    ② 3년 창 최악이 기준 최악보다 5%p 넘게 나쁘지 않다
    ③ 1년 창 최악이 기준 최악보다 5%p 넘게 나쁘지 않다
    ④ 3년 창에서 2020 전 시작·2020 뒤 시작 각각 1/3 이상은 기준을 이긴다(한 장세에서만 버티는 것 거름)
  허용된 것 중 칸이 가장 적은 것. 같은 칸이면 3년 최악이 덜 나쁜 것. 없으면 10칸 유지.

결과(2026-11-13)  3년중앙 · 3년최악 · 1년최악 · 이긴 창(2020전/뒤)
  자리 5벌(정해 둔 판)                     자리 10벌(같은 판, 집는 자리 운 줄이기 — 확인용)
  큰3+골고루7 10칸 +23.7 · -16.4 · -31.2 기준   +17.7 · -21.6 · -29.4 기준
  큰3+골고루5  8칸 +12.1 · -25.3 · -28.4 안 됨   +24.5 · -15.8 · -30.7 허용
  큰2+골고루6  8칸 +30.3 ·  -5.9 · -29.8 허용   +23.0 · -10.8 · -27.4 허용 (6/6 7/8)  ← 두 판 모두 허용은 이것 하나
  큰2+골고루5  7칸 +18.3 · -20.9 · -21.8 안 됨①  +25.9 ·  -8.5 · -30.7 허용
  큰3+골고루4  7칸 +18.9 · -23.6 · -31.4 안 됨   +12.6 · -16.0 · -27.0 안 됨
  큰2+골고루4  6칸 +39.6 · -21.1 · -28.7 안 됨④  +30.9 · -22.2 · -25.1 허용
  읽는 법  자리 5벌↔10벌만 바꿔도 기준이 +23.7→+17.7 로 움직인다 — 칸 수 차이보다 '어느 종목이 걸리냐' 운이 크다.
          그래도 큰2 쪽(6~8칸)은 두 판 모두 10칸보다 나쁘지 않았다. 두 판 모두 허용 = 큰2+골고루6(8칸).

  python research/timing_fewer.py     (자리 10벌: timing_manage.OFFSETS 를 0.05~0.95 10개로 바꿔 main())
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

VARIANTS = [("큰3+골고루7", 10, 3), ("큰3+골고루5", 8, 3), ("큰2+골고루6", 8, 2),
            ("큰2+골고루5", 7, 2), ("큰3+골고루4", 7, 3), ("큰2+골고루4", 6, 2)]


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
    w3, w1 = windows(months, 3), windows(months, 1)
    early = [i for i, w in enumerate(w3) if w[0] < "20200101"]
    late = [i for i, w in enumerate(w3) if w[0] >= "20200101"]
    res = {}
    for name, n, big in VARIANTS:
        T.N_PICK, T.N_BIG = n, big
        res[name] = [[(S.mean(O.run(snap, "M", True, off, days=w, rebuy=False)[2][-1] for off in T.OFFSETS) - 1) * 100
                      for w in ws] for ws in (w3, w1)]
    b3, b1 = res["큰3+골고루7"]
    print("방식          칸  3년중앙  3년최악  1년최악  이긴창(2020전/뒤)  판정")
    for name, n, big in VARIANTS:
        x3, x1 = res[name]
        we = sum(x3[i] > b3[i] for i in early)
        wl = sum(x3[i] > b3[i] for i in late)
        if name == "큰3+골고루7":
            v = "← 기준"
        else:
            ok = [S.median(x3) >= S.median(b3) - 3, min(x3) >= min(b3) - 5, min(x1) >= min(b1) - 5,
                  we * 3 >= len(early) and wl * 3 >= len(late)]
            v = "허용" if all(ok) else "안 됨 " + "".join("①②③④"[i] for i, o in enumerate(ok) if not o)
        print(f"{name:<10} {n:>3} {S.median(x3):+7.1f} {min(x3):+8.1f} {min(x1):+8.1f}   {we}/{len(early)} {wl}/{len(late)}   {v}",
              flush=True)


if __name__ == "__main__":
    main()
