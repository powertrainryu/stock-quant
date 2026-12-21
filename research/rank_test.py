"""#12 10개로 추리는 순서 — 사전등록 IDEAS.md '#12'. python research/rank_test.py → backtest/idea12_rank.md"""
import json
import zlib
import random
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import config

CORP = {str(r["stock_code"]).zfill(6): r["corp_code"] for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}


def fin(y, _c={}):
    if y not in _c:
        p = config.DATA_DIR / "regime_wide" / f"fin_{y}.json"
        _c[y] = json.loads(p.read_text()) if p.exists() else {}
    return _c[y]


def metrics(c, d, v):
    fy = T.fy_of(d)
    f1, f0 = fin(fy).get(CORP.get(c, ""), {}), fin(fy - 1).get(CORP.get(c, ""), {})
    n, e, debt = f1.get("당기순이익"), f1.get("자본총계"), f1.get("부채총계")
    s1, s0, o1, o0 = f1.get("매출액"), f0.get("매출액"), f1.get("영업이익"), f0.get("영업이익")
    big = 1e18
    return {"R1": v["cap"] / n if n and n > 0 else big,
            "R2": -((s1 / s0 - 1) if s1 and s0 and s0 > 0 else -big),
            "R3": -((o1 / o0 - 1) if o1 is not None and o0 and o0 > 0 else -big),
            "R4": -((n / e) if n is not None and e and e > 0 else -big),
            "R5": (debt / e) if debt is not None and e and e > 0 else big}


ORDER = None
SEED = None


def _pick(self, off):
    ok = self.passers
    n = T.N_PICK
    # 12-21 교차검증(Codex) 수정: ① 빈칸도 같은 순서로 채우게 목록 전체를 순서대로 돌려준다(전엔 n개만 → 빈칸은 시총순)
    # ② 무작위 씨앗을 실행마다 같게(crc32 — 파이썬 hash 는 실행마다 바뀐다)
    if SEED is not None:
        rng = random.Random(zlib.crc32(f"{SEED}-{self.d}".encode()))
        return rng.sample(ok, len(ok))
    if ORDER is None:
        return list(ok)
    m = {c: metrics(c, self.d, self.univ[c]) for c in ok}
    if ORDER == "R6":
        rk = {}
        for key in ("R1", "R2", "R4"):
            for i, c in enumerate(sorted(ok, key=lambda c: m[c][key])):
                rk[c] = rk.get(c, 0) + i
        return sorted(ok, key=lambda c: rk[c])
    return sorted(ok, key=lambda c: m[c][ORDER])
T.Snap.pick = _pick


def prep():
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락", "부실"}, "D"
    dates, snaps = A.setup()
    for sn in snaps.values():
        keep = [c for c in sn.passers if sn.univ.get(c, {}).get("val", 0) >= 10e8]
        sn.passers = keep
        sn.ok = {c: (c in set(keep)) for c in sn.ok}
    return dates, snaps


def run(dates, snaps, n, order=None, seed=None):
    global ORDER, SEED
    ORDER, SEED = order, seed
    T.N_PICK, T.N_BIG = n, 0
    st = S.stats(T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)[0], dates)
    ORDER = SEED = None
    return st


def main():
    dates, snaps = prep()
    rnd = {n: [run(dates, snaps, n, seed=k) for k in range(40)] for n in (8, 10, 15)}
    med = {n: {k: St.median(r[k] for r in rnd[n]) for k in ("cagr", "early", "late", "mdd")} for n in rnd}
    rc10 = sorted(r["cagr"] for r in rnd[10])
    out = ["# #12 10개로 추리는 순서 (사전등록: research/IDEAS.md)", "",
           f"무작위 10개 40벌: 연복리 중앙 {med[10]['cagr']:+.1f}% (5~95%: {rc10[2]:+.1f} ~ {rc10[37]:+.1f}) · MDD 중앙 {med[10]['mdd']:.1f}%", "",
           "| 순서 | 연복리(10개) | 무작위 대비 위치 | 앞/뒤 | MDD | 8개 / 15개 연복리 | 판정 |", "|---|---|---|---|---|---|---|"]
    nm = {"R1": "PER 낮은 순", "R2": "매출 증가 큰 순", "R3": "영업이익 증가 큰 순", "R4": "ROE 높은 순", "R5": "부채비율 낮은 순", "R6": "종합(PER·매출·ROE)"}
    for o in nm:
        r10, r8, r15 = run(dates, snaps, 10, o), run(dates, snaps, 8, o), run(dates, snaps, 15, o)
        pct = sum(x < r10["cagr"] for x in rc10) / len(rc10)
        c = [pct >= 0.95, r10["early"] > med[10]["early"] and r10["late"] > med[10]["late"],
             r8["cagr"] > med[8]["cagr"] and r15["cagr"] > med[15]["cagr"], r10["mdd"] >= med[10]["mdd"] - 5]
        out.append(f"| {nm[o]} | {r10['cagr']:+.1f}% | {pct:.0%} | {r10['early']:+.1f} / {r10['late']:+.1f}% | {r10['mdd']:.1f}% | "
                   f"{r8['cagr']:+.1f} / {r15['cagr']:+.1f}% | {'합격' if all(c) else '불합격'} ({'/'.join('✅' if x else '❌' for x in c)}) |")
        print(out[-1], flush=True)
    out += ["", "판정 칸: ① 무작위 95% 위 ② 두 구간 ③ 8·15개도 ④ MDD 5%p 이내"]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea12_rank.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
