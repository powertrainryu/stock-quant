"""굴리는 법(1년 1번·규칙 통과면 유지·-20% 손절)을 실제로 '운영' 할 때 생기는 질문들.

timing_manage 와 같은 판(2017-04 ~ 2026-10, 10칸 같은 비중, 사고팔 때 0.25%, 골고루 자리 5벌).
교체일은 해마다 8월 15일(그 전 영업일).

  Q1 손절을 얼마나 자주 보나     매달 15일 / 매주 금요일 / 매일 종가
  Q2 손절한 칸은                 바로 그날 목록에서 채운다 / 다음 교체일까지 현금
  Q3 중간에 시작하면             교체일(8월)까지 기다렸다 시작 / 아무 달에나 시작(그날 목록으로) — 시작 달 12개 × 그 뒤 1년 수익

결과(2026-11-13)
  Q1·Q2 (연복리 · MDD)  매달+바로 채움 +10.2% · -38%  ← 가장 낫고 손도 가장 덜 간다
                        매주+바로 +7.3% · -47% / 매일+바로 +3.9% · -57% — 자주 볼수록 '빠졌다 다시 오르는' 걸 판다
                        현금 대기는 셋 다 나쁘다(매달 -0.9%, 매주 +4.0%, 매일 -1.3%)
  Q3 시작 달 12개 모두 그 뒤 1년 평균 +6~18% — 아무 달에 시작해도 된다(8월까지 기다릴 이유 없음)
     다만 '그 해 플러스' 는 8번 중 3~6번 — 10종목 1년 성적은 운이 크다
  덤   같은 날 판 종목을 다시 안 사면 +10.7% · MDD -37.7% (다시 사면 +10.2%) — paper.py 는 안 사는 쪽
  주의  timing_manage 의 같은 방식(+7.0%)과 3%p 차이 — 빈 칸 채우는 세부만 달라도 그만큼 흔들린다. '대략 +5~10%' 로 읽을 것.

  python research/timing_ops.py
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

START, END = "20170415", "20261111"


def grid(check):
    ds = [d for d in R.DAYS if START <= d <= END]
    if check == "D":
        return ds
    if check == "W":
        out = []
        for d in ds:
            wk = datetime.strptime(d, "%Y%m%d").isocalendar()[:2]
            if out and datetime.strptime(out[-1], "%Y%m%d").isocalendar()[:2] == wk:
                out[-1] = d
            else:
                out.append(d)
        return out
    return T.months()


def reb_days(dates):
    """해마다 8월 15일 이후 첫 점검일."""
    out, seen = set(), set()
    for d in dates:
        if d[4:6] == "08" and d[6:] >= "15" and d[:4] not in seen:
            out.add(d)
            seen.add(d[:4])
    return out


def run(snap, check, refill, off, start=None, days=None, rebuy=True):
    dates = days or grid(check)
    if start:
        dates = [d for d in dates if d >= start]
    rb = reb_days(dates)
    hold, nav, curve = {}, 1.0, [1.0]
    for i, d in enumerate(dates[:-1]):
        px = R.day(d)
        is_reb = d in rb or i == 0
        sells = {c for c, p0 in hold.items() if c in px and px[c]["close"] <= p0 * 0.8}
        sn = snap(d) if is_reb or (sells and refill) else None
        if is_reb:
            sells |= {c for c in hold if not sn.ok.get(c)}
        for c in sells:
            hold.pop(c)
            nav *= 1 - T.COST / 100 / T.N_PICK
        if sn and (is_reb or refill):
            for c in sn.pick(off) + sn.passers:
                if len(hold) >= T.N_PICK:
                    break
                if c not in hold and c in px and (rebuy or c not in sells):
                    hold[c] = px[c]["close"]
                    nav *= 1 - T.COST / 100 / T.N_PICK
        r_sum, gone = 0.0, []
        for c in list(hold):
            r, dead = T.step_ret(c, d, dates[i + 1])
            r_sum += (r if r is not None else 1.0) - 1
            if dead or r is None:
                gone.append(c)
        nav *= 1 + r_sum / T.N_PICK
        for c in gone:
            hold.pop(c)
        curve.append(nav)
    yrs = (datetime.strptime(dates[-1], "%Y%m%d") - datetime.strptime(dates[0], "%Y%m%d")).days / 365.25
    return ((curve[-1]) ** (1 / yrs) - 1) * 100, T.mdd(curve), curve, dates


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

    print("■ Q1·Q2 — 연복리(5벌 중앙) · MDD · 벌별")
    for check in ("M", "W", "D"):
        for refill in (True, False):
            rs = [run(snap, check, refill, off) for off in T.OFFSETS]
            print(f"  점검 {'매달' if check == 'M' else '매주' if check == 'W' else '매일'} · "
                  f"{'바로 채움' if refill else '현금 대기'}  연복리 {S.median(r[0] for r in rs):+5.1f}% · "
                  f"MDD {S.median(r[1] for r in rs):5.1f}% · 벌별 {' '.join(f'{r[0]:+.0f}' for r in rs)}", flush=True)

    print("\n■ Q3 — 시작 달별 '그 뒤 12개월' 수익(매주 점검·바로 채움, 2017-09 ~ 2025-08 시작, 5벌 평균)")
    wk = grid("W")
    for m in range(1, 13):
        outs = []
        for y in range(2018, 2026):
            s = next((d for d in wk if d >= f"{y}{m:02d}15"), None)
            e = next((d for d in wk if d >= f"{y + 1}{m:02d}15"), None)
            if not s or not e:
                continue
            seg = [d for d in wk if s <= d <= e]
            v = [run(snap, "W", True, off, days=seg)[2][-1] for off in T.OFFSETS]
            outs.append((S.mean(v) - 1) * 100)
        print(f"  {m:>2}월 시작  1년 평균 {S.mean(outs):+5.1f}% · 플러스 {sum(x > 0 for x in outs)}/{len(outs)}", flush=True)


if __name__ == "__main__":
    main()
