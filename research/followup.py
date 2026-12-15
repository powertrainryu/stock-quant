"""호재/악재 검증 후속 — A 자사주 세부 · B 악재 탈락(생존편향) · C 주의 규칙별."""
import bisect, random, re, statistics as st, sys, zlib
from collections import defaultdict, Counter
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config, explain as ex
from sweep_local import load_panel, ret, bench
from tone_test import rule_of, d2

H = ((5, "5일"), (21, "1개월"), (63, "3개월"), (126, "6개월"))
px, days = load_panel()
idx = {d: i for i, d in enumerate(days)}
mc = {}
def mkt(e, x):
    if (e, x) not in mc:
        mc[(e, x)] = bench(px, e, x, px[e].keys())
    return mc[(e, x)]

cases = []
for r in config.read_csv(config.DATA_DIR / "titles_raw.csv"):
    i = bisect.bisect_right(days, r["일자"])
    if i >= len(days) or (d2(days[i]) - d2(r["일자"])).days > 7:
        continue
    if r["종목코드"] not in px[days[i]]:
        continue
    t = r["제목"]
    cases.append({"code": r["종목코드"], "e": days[i], "mon": r["일자"][:6], "day": r["일자"],
                  "mk": r["시장"], "title": t, "tone": ex.explain(t)["톤"], "rule": rule_of(t)})


def line(label, cs, h):
    live = [c for c in cs if idx[c["e"]] + h < len(days)]
    real, months, gone = [], defaultdict(list), 0
    for c in live:
        x = days[idx[c["e"]] + h]
        r = ret(px, c["code"], c["e"], x)
        if r is None:
            gone += 1
            continue
        m = mkt(c["e"], x)
        if m is not None:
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
            r, m = ret(px, c["code"], e2, x2), mkt(e2, x2)
            if r is not None and m is not None:
                v.append(r - m)
        if len(v) >= 30:
            plac.append(st.median(v) * 100)
    a = st.median(real) * 100
    beat = sum(1 for q in plac if a > q)
    mw = sum(1 for v in months.values() if len(v) >= 5 and st.median(v) > 0)
    mt = sum(1 for v in months.values() if len(v) >= 5)
    win = sum(1 for v in real if v > 0) / len(real) * 100
    return (f"  {label[:20]:<20} {h:>3}일 {len(real):>5}건 시장{a:+5.1f} 승{win:3.0f}% "
            f"월{mw:>2}/{mt:<2}│ 위약{st.median(plac):+5.1f} 실제>위약 {beat:>2}/10"
            f" · 탈락 {gone}/{len(live)}")


def show(groups, hs=H):
    for lbl, cs in groups:
        for h, _ in hs:
            s = line(lbl, cs, h)
            if s:
                print(s)
        print()


# ── A. 자사주 ─────────────────────────────────────────────
def bb(t):
    t = t.replace(" ", "")
    if "처분" in t or "해지" in t:
        return None
    if "결과보고서" in t:
        return "결과보고서(완료후)"
    if "신탁" in t:
        return "신탁계약체결"
    if "취득결정" in t:
        return "직접취득결정"
    return "기타"

bbs = [c for c in cases if c["tone"] == ex.GOOD and c["rule"] == "자기주식취득"]
sub = defaultdict(list)
for c in bbs:
    k = bb(c["title"])
    if k:
        sub[k].append(c)
# 결정 시점만, 같은 회사 90일 안 반복은 첫 건만 — 겹치는 창을 줄인다
dec = sorted([c for k in ("직접취득결정", "신탁계약체결") for c in sub[k]], key=lambda c: c["day"])
last, dedup = {}, []
for c in dec:
    p = last.get(c["code"])
    if p and (d2(c["day"]) - d2(p)).days < 90:
        continue
    last[c["code"]] = c["day"]
    dedup.append(c)
print("━━ A. 자사주 세부 ━━  세부유형:", dict(Counter(bb(c["title"]) for c in bbs)))
show([(f"자사주 {k}", v) for k, v in sorted(sub.items())]
     + [("결정만·회사당90일1건", dedup),
        ("  └ 유가", [c for c in dedup if c["mk"] == "유가"]),
        ("  └ 코스닥", [c for c in dedup if c["mk"] == "코스닥"])],
     hs=H)
q = defaultdict(list)
for c in dedup:
    q[c["e"][:4] + "-" + str((int(c["e"][4:6]) - 1) // 3 + 1) + "Q"].append(c)
print("  결정만·회사당90일1건 — 진입분기별 1개월/3개월")
for k in sorted(q):
    for h in (21, 63):
        s = line(f"  {k}", q[k], h)
        print(s if s else f"    {k} {h}일 표본부족({len(q[k])})")
print()

# ── B. 악재 탈락 ──────────────────────────────────────────
print("━━ B. 악재 — 탈락(청산일 시세 없음) = 상장폐지·장기정지 가능성 ━━")
bad = defaultdict(list)
for c in cases:
    if c["tone"] == ex.BAD:
        bad[c["rule"]].append(c)
show([(f"악재 {k}", v) for k, v in sorted(bad.items(), key=lambda kv: -len(kv[1]))],
     hs=((63, "3개월"), (126, "6개월")))
for k in ("상장폐지", "자본잠식"):
    pat = Counter(re.sub(r"[\d\s]", "", c["title"])[:34] for c in bad[k])
    print(f"  '{k}' 그룹 제목 상위:")
    for t, n in pat.most_common(6):
        print(f"     {n:>4}  {t}")
print()

# ── C. 주의 규칙별 ───────────────────────────────────────
print("━━ C. 주의 — 규칙별 ━━")
warn = defaultdict(list)
for c in cases:
    if c["tone"] == ex.WARN:
        warn[c["rule"]].append(c)
show([(f"주의 {k}", v) for k, v in sorted(warn.items(), key=lambda kv: -len(kv[1]))
      if len(v) >= 60], hs=((5, "5일"), (21, "1개월"), (63, "3개월")))
