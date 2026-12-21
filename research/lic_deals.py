"""#11 기술이전 계약 본문 — 사전등록 IDEAS.md '#11'. 225건 본문 받기(캐시) → 항목 뽑기 → 12개월 성과 비교.
  python research/lic_deals.py → backtest/idea11_deals.md · DATA_DIR/lic_deals.csv"""
import csv
import re
import statistics as St
import sys
from pathlib import Path
sys.argv = [sys.argv[0]]
sys.path.insert(0, str(Path.home() / ".side/app"))
import config
import disclosure as D
import timing_manage as T
import analyze_contrib as A

BIG = ("pfizer", "johnson", "janssen", "roche", "genentech", "merck", "msd", "abbvie", "astrazeneca", "novartis",
       "bristol", "sanofi", "lilly", "gsk", "glaxo", "novo nordisk", "takeda", "amgen", "gilead", "boehringer",
       "bayer", "daiichi", "astellas", "biogen", "teva", "moderna", "regeneron", "vertex", "otsuka", "eisai",
       "화이자", "얀센", "로슈", "제넨텍", "머크", "애브비", "아스트라제네카", "노바티스", "사노피", "릴리", "다케다",
       "암젠", "길리어드", "베링거", "바이엘", "다이이찌", "아스텔라스", "바이오젠", "테바", "모더나", "리제네론", "버텍스", "오츠카", "에자이")
CACHE = config.DATA_DIR / "lic_text"


def text(no):
    CACHE.mkdir(exist_ok=True)
    p = CACHE / f"{no}.txt"
    if p.exists():
        return p.read_text()
    try:
        t = D.fetch_text(no)
    except Exception as e:
        return ""
    p.write_text(t)
    return t


def parse(t):
    m = re.search(r"계약\s*상대방?\s*[:：]?\s*([^\n]{2,120})", t)
    partner = (m.group(1) if m else "").strip()
    big = any(k in (partner + " " + t[:1500]).lower() for k in BIG)
    def amt(pat):
        m = re.search(pat + r"[^\n]{0,40}?([\d,]{6,})\s*원", t)
        return float(m.group(1).replace(",", "")) if m else None
    total = amt(r"총\s*계약\s*(?:금액|규모)")
    up = amt(r"(?:계약금|선급금|선수금|upfront|초기\s*기술료|반환\s*의무가\s*없는)")
    hidden = "비공개" in t or "유보" in t
    return partner[:60], big, total, up, hidden


def main():
    rows = [l.split(",", 4) for l in open("/tmp/stk/lic_list.csv").read().splitlines()]
    dates = T.months()
    bio = {c for c, k in A.ind.items() if k in ("21", "70")}
    out_rows, good, other, gy, oy = [], [], [], {"앞": [], "뒤": []}, {"앞": [], "뒤": []}
    for no, d, c, name, title in rows:
        t = text(no)
        partner, big, total, up, hidden = parse(t)
        d0 = T.R.on_or_before(d)
        if not d0:
            continue
        nxt = [x for x in T.R.DAYS if x > d]
        if not nxt:
            continue
        s = nxt[0]
        a = T.R.day(s).get(c)
        cap = a["cap"] if a else None
        j = next((k for k, x in enumerate(dates) if x >= s), None)
        if a is None or j is None or j + 12 >= len(dates):
            continue
        e = T.R.exit_px(c, s, dates[j + 12])
        if not e:
            continue
        r = e[0] / a["close"] - 1
        # 같은 기간 바이오 같은 비중
        u0, u1 = T.R.day(s), T.R.day(T.R.on_or_before(dates[j + 12]))
        bs = [u1[x]["close"] / u0[x]["close"] - 1 for x in u0 if x in bio and x in u1 and u0[x]["cap"] >= 500e8 and u0[x]["close"] > 0
              and 0.5 <= u1[x]["shares"] / max(u0[x]["shares"], 1) <= 2]
        ex = (r - (St.mean(bs) if bs else 0)) * 100
        isgood = big or (up is not None and cap and up / cap >= 0.02)
        (good if isgood else other).append(ex)
        ((gy if isgood else oy)["앞" if d < "20210101" else "뒤"]).append(ex)
        out_rows.append({"접수번호": no, "일자": d, "종목": name, "상대방": partner, "대형제약": big, "총규모억": round(total / 1e8) if total else "",
                         "계약금억": round(up / 1e8, 1) if up else "", "시총억": round(cap / 1e8) if cap else "", "비공개": hidden,
                         "좋은계약": isgood, "12개월초과": round(ex, 1)})
    config.write_csv(config.DATA_DIR / "lic_deals.csv", out_rows)
    g, o = good, other
    c1 = g and o and St.mean(g) - St.mean(o) >= 10
    c2 = g and St.median(g) > 0
    c3 = len(g) >= 15
    c4 = all(gy[k] and oy[k] and St.mean(gy[k]) > St.mean(oy[k]) for k in ("앞", "뒤"))
    res = ["# #11 좋은 기술이전 계약 미리 고르기 (사전등록: research/IDEAS.md)", "",
           f"본문 받은 계약 {len(out_rows)}건(12개월 성과 계산 가능한 것)", "",
           "| 묶음 | 건수 | 12개월 바이오 대비 평균 | 중앙 | 이긴 비율 |", "|---|---|---|---|---|"]
    for nm, v in (("좋은 계약(대형제약 또는 계약금 시총 2%+)", g), ("그 밖 계약", o)):
        if v:
            res.append(f"| {nm} | {len(v)} | {St.mean(v):+.1f}%p | {St.median(v):+.1f}%p | {sum(x > 0 for x in v) / len(v):.0%} |")
    for k in ("앞", "뒤"):
        res.append(f"| ({'2016~2020' if k == '앞' else '2021~'}) 좋은 / 그 밖 | {len(gy[k])} / {len(oy[k])} | "
                   f"{(St.mean(gy[k]) if gy[k] else 0):+.1f} / {(St.mean(oy[k]) if oy[k] else 0):+.1f} | | |")
    res += ["", f"판정: ① +10%p {'✅' if c1 else '❌'} · ② 중앙값 > 0 {'✅' if c2 else '❌'} · ③ 15건+ {'✅' if c3 else '❌'} · ④ 두 구간 {'✅' if c4 else '❌'} → **{'합격' if c1 and c2 and c3 and c4 else '불합격'}**",
            "", "대형제약 판정은 본문 앞부분·상대방 칸의 이름 일치(한·영)라 놓치거나 잘못 잡을 수 있다. 목록: DATA_DIR/lic_deals.csv"]
    txt = "\n".join(res)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "idea11_deals.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
