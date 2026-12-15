"""깨끗한 자료로 재측정.

패널은 수정주가가 아니고, 거래정지 종목을 거래량 0·같은 가격으로 계속 싣는다.
그래서 (1) 진입·청산일 거래량 0 이면 빼고 (2) 진입 90일 전~청산일에 감자·병합·
분할·무상증자·권리락·주식배당 공시가 있으면 뺀다. 벤치마크·위약도 같은 규칙.
"""
import bisect, csv, random, statistics as st, sys, zlib, datetime as dt
from collections import defaultdict
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config, explain as ex
from tone_test import rule_of, d2

px, vol, days = {}, {}, []
for f in sorted((config.DATA_DIR / "panel").glob("*.csv")):
    p, v = {}, {}
    with f.open(encoding="utf-8-sig") as fh:
        for r in csv.DictReader(fh):
            try:
                c, q = float(r["종가"]), float(r["거래량"] or 0)
            except (TypeError, ValueError):
                continue
            if c > 0:
                p[r["종목코드"]], v[r["종목코드"]] = c, q
    px[f.stem], vol[f.stem] = p, v
    days.append(f.stem)
idx = {d: i for i, d in enumerate(days)}

rows = config.read_csv(config.DATA_DIR / "titles_raw.csv")
CA = ("감자", "병합", "분할", "무상증자", "권리락", "주식배당")
ca = defaultdict(list)
for r in rows:
    t = r["제목"].replace(" ", "")
    if any(k in t for k in CA) and "종속회사" not in t and "자회사" not in t:
        ca[r["종목코드"]].append(r["일자"])
for k in ca:
    ca[k].sort()


def clean(code, e, x):
    if vol[e].get(code, 0) <= 0 or vol[x].get(code, 0) <= 0:
        return False
    ds = ca.get(code)
    if ds:
        lo = (d2(e) - dt.timedelta(days=90)).strftime("%Y%m%d")
        i = bisect.bisect_left(ds, lo)
        if i < len(ds) and ds[i] <= x:
            return False
    return True


def ret(code, e, x):
    a, b = px[e].get(code), px[x].get(code)
    if not a or not b or not clean(code, e, x):
        return None
    return b / a - 1.0


mc = {}
def mkt(e, x):
    if (e, x) not in mc:
        v = [r for c in px[e] if (r := ret(c, e, x)) is not None]
        mc[(e, x)] = st.median(v) if len(v) >= 50 else None
    return mc[(e, x)]


cases = []
for r in rows:
    i = bisect.bisect_right(days, r["일자"])
    if i >= len(days) or (d2(days[i]) - d2(r["일자"])).days > 7 or r["종목코드"] not in px[days[i]]:
        continue
    t = r["제목"]
    cases.append({"code": r["종목코드"], "e": days[i], "mon": r["일자"][:6], "day": r["일자"],
                  "title": t, "tone": ex.explain(t)["톤"], "rule": rule_of(t)})


def line(label, cs, h):
    live = [c for c in cs if idx[c["e"]] + h < len(days)]
    real, months, drop = [], defaultdict(list), 0
    for c in live:
        x = days[idx[c["e"]] + h]
        r, m = ret(c["code"], c["e"], x), mkt(c["e"], x)
        if r is None or m is None:
            drop += 1
            continue
        real.append(r - m); months[c["mon"]].append(r - m)
    if len(real) < 30:
        return None
    rng = random.Random(zlib.crc32(f"{label}{h}".encode()))
    valid = days[: len(days) - h]
    plac = []
    for _ in range(10):
        v = []
        for c in live:
            for _t in range(5):
                e2 = rng.choice(valid)
                if abs(idx[e2] - idx[c["e"]]) > 10:
                    break
            x2 = days[idx[e2] + h]
            r, m = ret(c["code"], e2, x2), mkt(e2, x2)
            if r is not None and m is not None:
                v.append(r - m)
        if len(v) >= 30:
            plac.append(st.median(v) * 100)
    a = st.median(real) * 100
    beat = sum(1 for q in plac if a > q)
    mw = sum(1 for v in months.values() if len(v) >= 5 and st.median(v) > 0)
    mt = sum(1 for v in months.values() if len(v) >= 5)
    win = sum(1 for v in real if v > 0) / len(real) * 100
    return (f"  {label[:18]:<18} {h:>3}일 {len(real):>5}건 시장{a:+5.1f} 승{win:3.0f}% "
            f"월{mw:>2}/{mt:<2}│ 위약{st.median(plac):+5.1f} 실제>위약 {beat:>2}/10 · 제외 {drop}")


def bbk(t):
    t = t.replace(" ", "")
    if "처분" in t or "해지" in t or "결과보고서" in t:
        return None
    return "신탁" if "신탁" in t else ("직접" if "취득결정" in t else None)

dec = sorted([c for c in cases if c["tone"] == ex.GOOD and c["rule"] == "자기주식취득"
              and bbk(c["title"])], key=lambda c: c["day"])
last, dedup = {}, []
for c in dec:
    p = last.get(c["code"])
    if p and (d2(c["day"]) - d2(p)).days < 90:
        continue
    last[c["code"]] = c["day"]
    dedup.append(c)

G = [("[기준] 전체", cases),
     ("[호재] 전체", [c for c in cases if c["tone"] == ex.GOOD]),
     ("자사주결정·90일1건", dedup),
     ("  └ 신탁", [c for c in dedup if bbk(c["title"]) == "신탁"]),
     ("  └ 직접", [c for c in dedup if bbk(c["title"]) == "직접"])]
for rl in ("전환사채", "유상증자", "전환청구권행사", "최대주주변경", "풍문또는보도"):
    G.append((f"주의 {rl}", [c for c in cases if c["tone"] == ex.WARN and c["rule"] == rl]))
for rl in ("상장폐지", "자본잠식", "관리종목", "파생상품거래손실"):
    G.append((f"악재 {rl}", [c for c in cases if c["tone"] == ex.BAD and c["rule"] == rl]))

for lbl, cs in G:
    for h in (5, 21, 63, 126):
        s = line(lbl, cs, h)
        if s:
            print(s, flush=True)
    print(flush=True)

q = defaultdict(list)
for c in dedup:
    q[c["e"][:4] + "-" + str((int(c["e"][4:6]) - 1) // 3 + 1) + "Q"].append(c)
print("자사주결정·90일1건 — 진입분기별")
for k in sorted(q):
    for h in (21, 63):
        s = line(f"  {k}", q[k], h)
        print(s if s else f"    {k} {h}일 표본부족({len(q[k])})", flush=True)
