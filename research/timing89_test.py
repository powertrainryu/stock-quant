"""#8 추세 다수결 · #9 시장이 쌀 때만 — 사전등록 IDEAS.md '#8·#9'. python research/timing89_test.py → backtest/idea8_9.md"""
import json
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


def fin(y, _c={}):
    if y not in _c:
        p = config.DATA_DIR / "regime_wide" / f"fin_{y}.json"
        _c[y] = json.loads(p.read_text()) if p.exists() else {}
    return _c[y]


def setup(cfg):
    T.PIT, T.PIT_ON, T.EXEC = True, {"경고공시", "이익률급락", "부실"}, "D"
    if cfg == "b3":
        BL.MODE = ("big", 8); T.N_PICK, T.N_BIG = 8, 2
    else:
        BL.MODE = ("all", 0); T.N_PICK, T.N_BIG = 999, 0
    dates, snaps = A.setup()
    for sn in snaps.values():
        keep = [c for c in sn.passers if sn.univ.get(c, {}).get("val", 0) >= 10e8]
        sn.passers = keep
        sn.ok = {c: (c in set(keep)) for c in sn.ok}
    return dates, snaps


def sig_vote(idx):
    out = []
    for i in range(len(idx)):
        v = [idx[i] < sum(idx[i - n:i]) / n for n in (6, 8, 10, 12) if i >= n]
        out.append(len(v) == 4 and sum(v) >= 3)
    return out


def sig_value(dates, snaps):
    ey = []
    for d in dates:
        sn = snaps.get(d)
        if not sn:
            ey.append(None); continue
        f = fin(T.fy_of(d))
        n = cap = 0
        for c, v in sn.univ.items():
            g = f.get(CORP.get(c, ""), {})
            if g.get("당기순이익") is not None:
                n += g["당기순이익"]; cap += v["cap"]
        ey.append(n / cap if cap else None)
    out = []
    for i, x in enumerate(ey):
        past = [y for y in ey[:i] if y is not None]
        out.append(bool(x is not None and len(past) >= 12 and x < St.median(past)))
    return out, ey


def run(cfg, sig):
    dates, snaps = setup(cfg)
    T.TREND_IDX = T.bench(dates, snaps)
    if sig == "vote":
        T.TREND, T.TREND_SIG = "V1", sig_vote(T.TREND_IDX)
    elif sig == "value":
        s, _ = sig_value(dates, snaps); T.TREND, T.TREND_SIG = "V1", s
    else:
        T.TREND, T.TREND_SIG = None, None
    offs = T.OFFSETS if cfg == "b3" else [0.5]
    rs = []
    for o in offs:
        cv, _ = T.simulate(snaps, dates, "Y8", "keep", "SL20", o)
        st = S.stats(cv, dates)
        k = next(i for i, d in enumerate(dates) if d >= "20200401")
        st["mdd_e"], st["mdd_l"] = T.mdd(cv[:k]), T.mdd(cv[k - 1:])
        rs.append(st)
    off_months = sum(bool(x) for x in (T.TREND_SIG or []))
    T.TREND, T.TREND_SIG = None, None
    m = lambda key: St.median(r[key] for r in rs)
    return {k: m(k) for k in ("cagr", "mdd", "sharpe", "mdd_e", "mdd_l")} | {"off": off_months, "n": len(dates)}


def main():
    R = {(c, s): run(c, s) for c in ("b3", "all") for s in ("base", "vote", "value")}
    out = ["# #8 추세 다수결 · #9 시장이 쌀 때만 (사전등록: research/IDEAS.md)", "",
           "| 판 | 실험 | 연복리 | MDD | MDD 앞/뒤 | Sharpe | 쉰 달 |", "|---|---|---|---|---|---|---|"]
    nm = {"base": "기준", "vote": "#8 추세 다수결", "value": "#9 시장 쌀 때만"}
    for (c, s), r in R.items():
        out.append(f"| {'모의2 3번째 판(8)' if c == 'b3' else '후보 전체'} | {nm[s]} | {r['cagr']:+.1f}% | {r['mdd']:.1f}% | "
                   f"{r['mdd_e']:.1f} / {r['mdd_l']:.1f}% | {r['sharpe']:.2f} | {r['off'] if s != 'base' else 0}/{r['n']} |")
    out += ["", "## 판정(사전등록 그대로)", ""]
    for s in ("vote", "value"):
        c1 = all(R[(c, s)]["mdd"] - R[(c, "base")]["mdd"] > 10 for c in ("b3", "all"))
        c2 = all(R[(c, "base")]["cagr"] - R[(c, s)]["cagr"] <= 2 for c in ("b3", "all"))
        c3 = R[("b3", s)]["mdd_e"] > R[("b3", "base")]["mdd_e"] and R[("b3", s)]["mdd_l"] > R[("b3", "base")]["mdd_l"]
        out.append(f"- {nm[s]}: ① MDD 10%p+ {'✅' if c1 else '❌'} · ② 연복리 2%p 이내 {'✅' if c2 else '❌'} · ③ 두 구간 {'✅' if c3 else '❌'} → **{'합격' if c1 and c2 and c3 else '불합격'}**")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea8_9.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
