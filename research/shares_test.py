"""상장주식수 증가가 상장폐지를 앞서 알려 주나 — verify_deep 174쌍으로 잰다.

listing_rules.py 가 '1년 새 상장주식수 +30%' 를 근거로 보여 주지만 점수는 0 이다
(무상증자·CB 전환·유증을 못 가린다). 여기서 망한 회사와 같은 크기 생존사를 견줘
점수를 줄지 정한다. 판정일(사유일 365/180/90일 전) 기준 직전 1년 주식수 변화.

  python research/shares_test.py
"""
import csv
import sys
from collections import defaultdict
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config     # noqa: E402
import krx_open   # noqa: E402

CUTS = (30, 50, 100)


def growth(name: str, day: str):
    k, rows = krx_open.nearest(day)
    by = {v["name"].replace(" ", ""): c for c, v in rows.items()}
    code = by.get(name.replace(" ", ""))
    if not code:
        return None
    _, old = krx_open.nearest((datetime.strptime(k, "%Y%m%d") - timedelta(days=365)).strftime("%Y%m%d"))
    o = old.get(code)
    if not o or o["shares"] <= 0:
        return None
    return (rows[code]["shares"] / o["shares"] - 1) * 100


def main() -> None:
    rows = list(csv.DictReader(open(config.DATA_DIR / "verify_deep.csv", encoding="utf-8-sig")))
    res = defaultdict(list)          # 시점 → [(폐지g, 대조g)]
    for r in rows:
        if int(r["판정일"][:4]) < 2016:
            continue                  # 1년 전 자료가 2015 전이면 없다
        a, b = growth(r["폐지회사"], r["판정일"]), growth(r["대조회사"], r["판정일"])
        if a is not None and b is not None:
            res[r["시점"]].append((a, b))
    print("직전 1년 상장주식수 증가 — 폐지 회사 % / 같은 크기 생존사 %\n")
    for L in ("365", "180", "90"):
        x = res[L]
        if not x:
            continue
        line = [f"{L}일 전 n={len(x)}"]
        for c in CUTS:
            s = sum(a >= c for a, _ in x) / len(x) * 100
            f = sum(b >= c for _, b in x) / len(x) * 100
            line.append(f"+{c}%↑ {s:4.1f}/{f:4.1f} ({s / f if f else float('inf'):.1f}배)")
        s = sum(a <= -30 for a, _ in x) / len(x) * 100
        f = sum(b <= -30 for _, b in x) / len(x) * 100
        line.append(f"−30%↓ {s:4.1f}/{f:4.1f}")
        print("  " + " · ".join(line))


if __name__ == "__main__":
    main()
