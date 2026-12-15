"""도구의 호재/악재 판정이 실제 수익률로 이어지는지 — 보유기간별 + 위약 테스트.

판정은 대시보드와 같은 explain.explain(제목) 을 그대로 쓴다. verdict.refine 은
'오늘' 기준 부채비율·증자이력을 봐서 과거 공시에 걸면 미래 정보가 되므로 뺀다.
진입 = 공시 후 7일 이내 첫 거래일 종가. 같은 종목·같은 진입일은 한 번만 센다.
"""
import random, statistics as st, sys, datetime as dt, zlib
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config, explain as ex
from sweep_local import load_panel, sectors, ret, bench

HORIZONS = ((5, "5일"), (21, "1개월"), (63, "3개월"), (126, "6개월"))
TRIALS = 10
MIN_N = 40


def d2(s):
    return dt.date(int(s[:4]), int(s[4:6]), int(s[6:8]))


def rule_of(title):
    """explain 과 같은 순서로 첫 번째로 걸린 규칙의 대표 키워드."""
    t = title.replace(" ", "")
    for keys, _tone, _m, _c in ex.RULES:
        if any(k.replace(" ", "") in t for k in keys):
            return keys[0]
    return "기타"


def main():
    px, days = load_panel()
    idx = {d: i for i, d in enumerate(days)}
    sec = sectors()
    by_sec = defaultdict(list)
    for c, s in sec.items():
        by_sec[s].append(c)

    rows = config.read_csv(Path(sys.argv[1]) if len(sys.argv) > 1
                           else config.DATA_DIR / "titles_raw.csv")
    groups = defaultdict(set)       # 라벨 → {(코드, 진입일, 공시월)}
    for r in rows:
        nxt = [d for d in days if d > r["일자"]]
        if not nxt or (d2(nxt[0]) - d2(r["일자"])).days > 7:
            continue
        if r["종목코드"] not in px[nxt[0]]:
            continue
        case = (r["종목코드"], nxt[0], r["일자"][:6])
        tone = ex.explain(r["제목"])["톤"] or "판정없음"
        groups["[기준] 전체 공시"].add(case)
        groups[f"[{tone}] 전체"].add(case)
        if tone in (ex.GOOD, ex.BAD):
            groups[f"[{tone}] {rule_of(r['제목'])}"].add(case)
    print(f"공시 {len(rows):,}건 → 측정 가능 {len(groups['[기준] 전체 공시']):,}건\n")

    mcache, scache = {}, {}
    def mkt(e, x):
        if (e, x) not in mcache:
            mcache[(e, x)] = bench(px, e, x, px[e].keys())
        return mcache[(e, x)]
    def sct(e, x, code):
        k = (e, x, sec.get(code, ""))
        if k not in scache:
            scache[k] = bench(px, e, x, by_sec.get(k[2], []))
        return scache[k]

    def order(lbl):
        head = {"[기준]": 0, f"[{ex.GOOD}]": 1, f"[{ex.BAD}]": 2}
        return (head.get(lbl.split()[0], 3), " 전체" not in lbl, lbl)

    for h, hl in HORIZONS:
        print(f"━━ {hl} 보유 ━━  (시장·업종 = 같은 기간 중앙값 대비, 위약 = 같은 종목 무작위 날짜)")
        valid = [d for d in days if idx[d] + h < len(days)]
        for lbl in sorted(groups, key=order):
            cases = [c for c in groups[lbl] if idx[c[1]] + h < len(days)]
            real, secx, months = [], [], defaultdict(list)
            for code, e, mon in cases:
                x = days[idx[e] + h]
                r = ret(px, code, e, x)
                m = mkt(e, x)
                if r is None or m is None:
                    continue
                real.append(r - m)
                months[mon].append(r - m)
                s = sct(e, x, code)
                if s is not None:
                    secx.append(r - s)
            if len(real) < MIN_N:
                continue
            rng = random.Random(zlib.crc32(f'{lbl}{h}'.encode()))
            plac = []
            for _ in range(TRIALS):
                v = []
                for code, e, _mon in cases:
                    for _t in range(5):
                        e2 = rng.choice(valid)
                        if abs(idx[e2] - idx[e]) > 10:
                            break
                    x2 = days[idx[e2] + h]
                    r = ret(px, code, e2, x2)
                    m = mkt(e2, x2)
                    if r is not None and m is not None:
                        v.append(r - m)
                if len(v) >= MIN_N:
                    plac.append(st.median(v) * 100)
            a = st.median(real) * 100
            p = st.median(plac) if plac else float("nan")
            beat = sum(1 for q in plac if a > q)
            mw = sum(1 for v in months.values() if len(v) >= 5 and st.median(v) > 0)
            mt = sum(1 for v in months.values() if len(v) >= 5)
            sx = st.median(secx) * 100 if len(secx) >= MIN_N else float("nan")
            win = sum(1 for v in real if v > 0) / len(real) * 100
            print(f"  {lbl[:22]:<22} {len(real):>5}건 시장{a:+5.1f} 업종{sx:+5.1f} "
                  f"승{win:3.0f}% 월{mw:>2}/{mt:<2} │ 위약{p:+5.1f} 실제>위약 {beat:>2}/{TRIALS}")
        print()


if __name__ == "__main__":
    main()
