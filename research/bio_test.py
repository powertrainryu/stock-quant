"""#10 바이오 검증된 플랫폼 — 사전등록 IDEAS.md '#10'. python research/bio_test.py → backtest/idea10_bio.md"""
import random
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL
import pit_filters as PF

KEY = ("기술이전", "라이선스", "라이센스", "마일스톤")
BAD = ("해지", "반환", "종료", "취소", "변경", "도입", "옵션")
BIO = {c for c, k in A.ind.items() if k in ("21", "70")}


def sig(c, d):
    n = 0
    for _, t, _n in PF._between(c, PF._minus(d, 730), d):
        f = t.replace(" ", "")
        if any(k in f for k in KEY) and not any(b in f for b in BAD):
            n += 1
    return n >= 2


def setup(mode, seed=None):
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "부실"}, "D"
    BL.MODE = ("all", 0); T.N_PICK, T.N_BIG = 999, 0
    dates, snaps = A.setup()
    cnt = []
    for d, sn in snaps.items():
        univ = [c for c in sorted(sn.univ, key=lambda c: -sn.univ[c]["cap"])
                if c in BIO and sn.univ[c]["val"] >= 10e8 and not (PF.warned(c, d))]
        s = [c for c in univ if sig(c, d)]
        cnt.append(len(s))
        if mode == "sig":
            pick = s
        elif mode == "rand":
            pick = random.Random(hash((seed, d)) & 0xffffffff).sample(univ, min(len(s), len(univ)))
        else:
            pick = univ
        sn.passers = pick
        sn.ok = {c: (c in set(pick)) for c in sn.ok}
        for c in pick:
            sn.ok[c] = True
    return dates, snaps, cnt


def run(mode, seed=None):
    dates, snaps, cnt = setup(mode, seed)
    st = S.stats(T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)[0], dates)
    return st, St.mean(cnt)


def main():
    b, _ = run("all")
    s, avg = run("sig")
    rs = [run("rand", k)[0] for k in range(20)]
    rc = sorted(r["cagr"] for r in rs)
    pct = sum(x < s["cagr"] for x in rc) / len(rc)
    c = [s["cagr"] - b["cagr"] >= 5, s["early"] > b["early"] and s["late"] > b["late"], pct >= 0.9, avg >= 5]
    out = ["# #10 바이오 검증된 플랫폼 (사전등록: research/IDEAS.md)", "",
           "| 실험 | 연복리 | MDD | 앞/뒤(연환산) |", "|---|---|---|---|",
           f"| 바이오 전체(같은 조건) | {b['cagr']:+.1f}% | {b['mdd']:.1f}% | {b['early']:+.1f} / {b['late']:+.1f}% |",
           f"| 신호(기술이전·라이선스 2건+) | {s['cagr']:+.1f}% | {s['mdd']:.1f}% | {s['early']:+.1f} / {s['late']:+.1f}% |",
           f"| 무작위 같은 개수 20벌 | 중앙 {St.median(rc):+.1f}% (범위 {rc[0]:+.1f}~{rc[-1]:+.1f}) | | |", "",
           f"판단일 평균 신호 회사 {avg:.1f}곳 · 신호가 무작위 {pct:.0%} 위", "",
           f"판정: ① +5%p {'✅' if c[0] else '❌'} · ② 두 구간 {'✅' if c[1] else '❌'} · ③ 무작위 90% {'✅' if c[2] else '❌'} · ④ 5곳+ {'✅' if c[3] else '❌'} → **{'합격' if all(c) else '불합격'}**"]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea10_bio.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
