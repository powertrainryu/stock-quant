"""#6 지속성 — 사전등록 research/IDEAS.md '#6'. python research/persist_test.py → backtest/idea6_persist.md"""
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
import timing_manage as T
import analyze_contrib as A
import sensitivity as S
import baseline as BL
import config

CORP = {str(r["stock_code"]).zfill(6): r["corp_code"] for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
_fin = {}


def fin(y):
    if y not in _fin:
        p = T.R.FIN / f"fin_{y}.json" if hasattr(T.R, "FIN") else None
        import json
        _fin[y] = json.loads(p.read_text()) if p and p.exists() else {}
    return _fin[y]


def three_profit(c, d):
    fy = T.fy_of(d)
    ok = 0
    for y in (fy, fy - 1, fy - 2):
        f = fin(y).get(CORP.get(c, ""), {})
        n = f.get("당기순이익")
        if n is None:
            return False
        ok += n > 0
    return ok == 3


def long_loser(c, d):
    d3 = T.R.on_or_before(f"{int(d[:4]) - 3}{d[4:]}")
    if not d3:
        return False
    a, b = T.R.day(d3).get(c), T.R.day(d).get(c)
    if not a or not b or a["close"] <= 0:
        return False
    return (b["cap"] / a["cap"] - 1) * 100 <= -50          # 시총 비율 = 분할 보정(증자 희석은 그대로 반영)


def run(mode, cfg, minval=None):
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락"}, "D"
    if cfg == "b1":
        BL.MODE = ("even", 30); T.N_PICK, T.N_BIG = 30, 0
    else:
        BL.MODE = ("all", 0); T.N_PICK, T.N_BIG = 999, 0
    dates, snaps = A.setup()
    for d, sn in snaps.items():
        keep = sn.passers
        if mode == "V1":
            keep = [c for c in keep if three_profit(c, d)]
        elif mode == "V2":
            keep = [c for c in keep if not long_loser(c, d)]
        if minval:
            keep = [c for c in keep if sn.univ.get(c, {}).get("val", 0) >= minval]
        if len(keep) >= 10:
            sn.passers = keep
            sn.ok = {c: (c in set(keep)) for c in sn.ok}
    offs = T.OFFSETS if cfg == "b1" else [0.5]
    rs = [S.stats(T.simulate(snaps, dates, "Y8", "keep", "SL20", o)[0], dates) for o in offs]
    m = lambda k: St.median(r[k] for r in rs)
    return {k: m(k) for k in ("cagr", "mdd", "sharpe", "early", "late")}


def main():
    print("FIN 경로", getattr(T.R, "FIN", None), flush=True)
    R = {}
    for cfg in ("b1", "all"):
        for mode in ("base", "V1", "V2"):
            R[(cfg, mode)] = run(mode, cfg); print(cfg, mode, R[(cfg, mode)], flush=True)
    R[("b1", "liq10")] = run("base", "b1", minval=10e8); print("liq10", R[("b1", "liq10")], flush=True)
    out = ["# #6 지속성 (사전등록: research/IDEAS.md)", "", "| 판 | 실험 | 연복리 | MDD | Sharpe | 앞/뒤(연환산) |", "|---|---|---|---|---|---|"]
    nm = {"base": "기준", "V1": "V1 3년 연속 흑자", "V2": "V2 3년 -50% 이하 제외", "liq10": "거래대금 10억+"}
    for (cfg, mode), r in R.items():
        out.append(f"| {'B1(30)' if cfg == 'b1' else '후보 전체'} | {nm[mode]} | {r['cagr']:+.1f}% | {r['mdd']:.1f}% | {r['sharpe']:.2f} | {r['early']:+.1f} / {r['late']:+.1f}% |")
    out += ["", "## 판정(사전등록 그대로)", ""]
    for mode in ("V1", "V2"):
        b, v, ba, va = R[("b1", "base")], R[("b1", mode)], R[("all", "base")], R[("all", mode)]
        c = [v["cagr"] - b["cagr"] >= 1.5, v["mdd"] - b["mdd"] >= -3, v["early"] > b["early"] and v["late"] > b["late"], va["cagr"] - ba["cagr"] >= 1.5]
        out.append(f"- {nm[mode]}: ①{'✅' if c[0] else '❌'} ②{'✅' if c[1] else '❌'} ③{'✅' if c[2] else '❌'} ④{'✅' if c[3] else '❌'} → **{'합격' if all(c) else '불합격'}**")
    l = R[("b1", "liq10")]; b = R[("b1", "base")]
    out.append(f"- 거래대금 10억+: 연복리 손해 {b['cagr'] - l['cagr']:+.1f}%p → {'B2 후보(1%p 이내)' if b['cagr'] - l['cagr'] <= 1 else '손해 큼'}")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea6_persist.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
