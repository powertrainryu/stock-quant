"""재무(DART) + 시세(시가총액)를 합쳐 밸류에이션 표를 만든다.

PER·PBR 은 KRX 제공값을 쓰지 않고 직접 계산한다.
  PER = 시가총액 / 당기순이익      (연간 사업보고서 기준)
  PBR = 시가총액 / 자본총계
KRX PER 은 최근 4분기 기준이라 우리 재무(연간)와 기준이 어긋나므로,
같은 재무제표에서 일관되게 계산하는 편이 비교에 낫다.

실행:  python screen.py [사업연도]
"""

import csv
import sys

import config
import prices


def load_financials(year: str) -> dict[str, dict]:
    path = config.DATA_DIR / f"financials_{year}.csv"
    if not path.exists():
        raise FileNotFoundError(f"먼저 fetch_financials.py {year} 를 실행하세요.")
    with path.open(encoding="utf-8-sig") as f:
        return {r["종목코드"]: r for r in csv.DictReader(f)}


def num(v) -> float | None:
    try:
        return float(v) if v not in (None, "", "-") else None
    except (TypeError, ValueError):
        return None


def main() -> None:
    year = sys.argv[1] if len(sys.argv) > 1 else config.last_fiscal_year()
    fin = load_financials(year)

    snap = prices.snapshot(list(fin.keys()))

    rows = []
    for code, f in fin.items():
        s = snap.get(code)
        if not s or not s["시가총액"]:
            continue
        cap = s["시가총액"]
        net = num(f["당기순이익"])
        eq = num(f["자본총계"])

        rows.append({
            "종목코드": code,
            "종목명": f["종목명"],
            "종가": s["종가"],
            "시가총액": cap,
            "PER": round(cap / net, 1) if net and net > 0 else None,
            "PBR": round(cap / eq, 2) if eq and eq > 0 else None,
            "영업이익률%": num(f["영업이익률%"]),
            "매출증감%": num(f["매출증감%"]),
            "부채비율%": num(f["부채비율%"]),
            "적자": bool(net is not None and net <= 0),
        })

    out = config.DATA_DIR / f"screen_{year}.csv"
    config.write_csv(out, rows)

    # PER 낮은 순 (적자·미산출은 뒤로)
    rows.sort(key=lambda r: (r["PER"] is None, r["PER"] or 0))

    print(f"\n{year} 재무 기준 · PER 낮은 순 · 시총 단위 억원\n")
    print(f'{"종목명":<16}{"종가":>9}{"시가총액":>10}{"PER":>7}{"PBR":>7}{"이익률%":>8}{"매출증감%":>9}{"부채비율%":>9}')
    print("─" * 76)
    for r in rows:
        fmt = lambda v, d=1: f"{v:,.{d}f}" if v is not None else ("적자" if r["적자"] else "-")
        print(f'{r["종목명"]:<16}{r["종가"]:>9,}{r["시가총액"]/1e8:>10,.0f}'
              f'{fmt(r["PER"]):>7}{fmt(r["PBR"], 2):>7}{fmt(r["영업이익률%"]):>8}'
              f'{fmt(r["매출증감%"]):>9}{fmt(r["부채비율%"]):>9}')

    print(f"\n{len(rows)}건 저장 → {out}")
    print("\n주의: PER·PBR 은 연간 재무 기준이라 시장에 표시되는 값(최근 4분기 기준)과 다를 수 있음")


if __name__ == "__main__":
    main()
