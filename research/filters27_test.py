"""#2 BW·EB·리픽싱 · #7 일회성 이익 — 사전등록 IDEAS.md '#2·#7'. python research/filters27_test.py → backtest/idea2_7.md"""
import json
import statistics as St
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL
import ablation as AB
import pit_filters as PF
import config

CORP = {str(r["stock_code"]).zfill(6): r["corp_code"] for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
FIN = {}
KEYS2 = ("신주인수권부사채권발행", "교환사채권발행", "전환가액의조정", "전환가액ㆍ신주인수권행사가액", "행사가액조정")
BAD2 = ("종속회사", "자회사", "해제", "취소", "철회")


def fin(y):
    if y not in FIN:
        p = config.DATA_DIR / "regime_wide" / f"fin_{y}.json"
        FIN[y] = json.loads(p.read_text()) if p.exists() else {}
    return FIN[y]


def f2(c, d):
    for _, t, _n in PF._between(c, PF._minus(d, 90), d):
        f = t.replace(" ", "")
        if any(k in f for k in KEYS2) and not any(b in f for b in BAD2):
            return True
    return False


def f7(c, d):
    g = fin(T.fy_of(d)).get(CORP.get(c, ""), {})
    n, o = g.get("당기순이익"), g.get("영업이익")
    if n is None or o is None:
        return False
    return o <= 0 or n > 2 * o


def run(rule):
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락", "부실"}, "D"
    BL.MODE = ("all", 0); T.N_PICK, T.N_BIG = 999, 0
    dates, snaps = A.setup()
    idx = {d: i for i, d in enumerate(dates)}
    drop, kept_n = defaultdict(list), []
    for d, sn in snaps.items():
        base = [c for c in sn.passers if sn.univ.get(c, {}).get("val", 0) >= 10e8]
        out = [c for c in base if rule and rule(c, d)]
        keep = [c for c in base if c not in set(out)]
        if rule and dates.index(d) + 12 < len(dates) and keep:
            i = idx[d]
            avg = St.mean(AB.fwd(dates, i, c, 12) for c in keep)
            for c in out:
                drop[c].append((AB.fwd(dates, i, c, 12) - avg) * 100)
        kept_n.append(len(out))
        sn.passers = keep
        sn.ok = {c: (c in set(keep)) for c in sn.ok}
    st = S.stats(T.simulate(snaps, dates, "Y8", "keep", "SL20", 0.5)[0], dates)
    co = [St.mean(v) for v in drop.values()]
    return st, (St.mean(co) if co else None), len(co), St.mean(kept_n)


def main():
    b, _, _, _ = run(None)
    out = ["# #2·#7 거르는 조건 (사전등록: research/IDEAS.md)", "",
           f"기준(3번째 판 조건 후보 전체): 연 {b['cagr']:+.1f}% · MDD {b['mdd']:.1f}%", "",
           "| 조건 | 판단일 평균 걸러짐 | 걸러진 회사 수 | 걸러진 회사 12개월(회사별 평균, %p) | 연복리 | MDD | 판정 |", "|---|---|---|---|---|---|---|"]
    for name, rule in (("#2 BW·EB·리픽싱", f2), ("#7 일회성 이익", f7)):
        st, ex, nco, per = run(rule)
        c = [ex is not None and ex <= -3, st["cagr"] >= b["cagr"], st["mdd"] >= b["mdd"] - 1, per >= 1]
        out.append(f"| {name} | {per:.1f} | {nco} | {ex if ex is None else f'{ex:+.1f}'} | {st['cagr']:+.1f}% | {st['mdd']:.1f}% | "
                   f"{'합격' if all(c) else '불합격'} ({'/'.join('✅' if x else '❌' for x in c)}) |")
        print(out[-1], flush=True)
    out += ["", "판정 칸 순서: ① 걸러진 회사 −3%p 이하 ② 연복리 안 낮아짐 ③ MDD 1%p 이내 ④ 판단일 평균 1곳+"]
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea2_7.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
