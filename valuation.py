"""밸류에이션 두 가지를 계산한다.

1) 밴드   이 종목이 '자기 3년 역사' 대비 어디쯤인가 (백분위)
2) 상대   같은 그룹 종목들과 비교해 얼마나 할인/할증돼 있는가

절대적으로 싼 것보다 이 둘이 더 쓸모 있다. 자동차 부품주는 업종 전체가
구조적으로 저PBR이라 'PBR 0.3이니 싸다'가 성립하지 않기 때문이다.

계산 방식과 그 한계
  일별 시가총액 = 당일 종가 x 현재 상장주식수
      → 과거 유상증자·자사주 소각을 반영하지 않는 근사치다.
  당일에 적용할 재무 = 그 시점에 이미 공시돼 있던 직전 사업보고서
      → 12월 결산·3월 공시를 가정해 매년 4월에 갈아탄다.
        결산월이 다른 회사는 어긋난다.

실행:  python valuation.py
"""

import csv
import statistics
from collections import defaultdict

import config
import prices
import universe

def _fin_years(n: int = 3) -> list[str]:
    """최근 확정 사업연도 n개. 손으로 적어 두면 해가 바뀐 뒤 옛 재무만 보게 된다.

    사업보고서는 이듬해 3월까지 낸다. 그래서 4월 전이면 재작년이 마지막이다.
    """
    from datetime import date
    t = date.today()
    last = t.year - 1 if t.month >= 4 else t.year - 2
    return [str(y) for y in range(last - n + 1, last + 1)]


FIN_YEARS = _fin_years()


def num(v) -> float | None:
    try:
        return float(v) if v not in (None, "", "-") else None
    except (TypeError, ValueError):
        return None


def load_financials() -> dict[str, dict[str, dict]]:
    """{종목코드: {연도: row}}"""
    out = defaultdict(dict)
    for year in FIN_YEARS:
        path = config.DATA_DIR / f"financials_{year}.csv"
        if not path.exists():
            continue
        with path.open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                out[r["종목코드"]][year] = r
    return out


def applicable_year(datestr: str) -> str | None:
    """그 날짜에 이미 공시돼 있던 사업보고서의 연도."""
    y, m = int(datestr[:4]), int(datestr[5:7])
    base = y - 1 if m >= 4 else y - 2
    return str(base) if str(base) in FIN_YEARS else None


def _span_label(hist: list) -> str:
    """실제로 들고 있는 시세 기간. '3년' 이라 적어 놓고 1년치를 보고 있었다."""
    if not hist:
        return "이력"
    yrs = len(hist) / 242
    return f"{yrs:.0f}년" if yrs >= 1.5 else ("1년" if yrs >= 0.7 else f"{len(hist)}일")


def pctile(series: list[float], value: float) -> float:
    """value 가 series 안에서 하위 몇 %인가."""
    below = sum(1 for v in series if v < value)
    return below / len(series) * 100


def main() -> None:
    fin = load_financials()
    matched, _, _ = universe.resolve()
    groups = {c["stock_code"]: c["group"] for c in matched}
    names = {c["stock_code"]: c["corp_name"] for c in matched}

    snap = prices.snapshot(list(names))

    px = defaultdict(list)
    with (config.DATA_DIR / "prices_daily.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            px[r["종목코드"]].append((r["일자"], int(r["종가"])))

    rows = []
    for code, name in names.items():
        s, hist = snap.get(code), px.get(code)
        if not s or not s["상장주식수"] or not hist:
            continue
        shares = s["상장주식수"]

        per_hist, pbr_hist = [], []
        for datestr, close in hist:
            year = applicable_year(datestr)
            f_row = fin.get(code, {}).get(year) if year else None
            if not f_row:
                continue
            cap = close * shares
            net, eq = num(f_row["당기순이익"]), num(f_row["자본총계"])
            if net and net > 0:
                per_hist.append(cap / net)
            if eq and eq > 0:
                pbr_hist.append(cap / eq)

        latest = fin.get(code, {}).get(FIN_YEARS[-1])
        if not latest or not s["시가총액"]:
            continue
        cap = s["시가총액"]
        net, eq = num(latest["당기순이익"]), num(latest["자본총계"])
        per = cap / net if net and net > 0 else None
        pbr = cap / eq if eq and eq > 0 else None

        rows.append({
            "종목코드": code, "종목명": name, "그룹": groups.get(code, "미분류"),
            "PER": round(per, 1) if per else None,
            "PER백분위": round(pctile(per_hist, per), 0) if per and len(per_hist) > 50 else None,
            "PBR": round(pbr, 2) if pbr else None,
            "PBR백분위": round(pctile(pbr_hist, pbr), 0) if pbr and len(pbr_hist) > 50 else None,
            "PBR최저": round(min(pbr_hist), 2) if pbr_hist else None,
            "PBR최고": round(max(pbr_hist), 2) if pbr_hist else None,
            "기간": _span_label(hist),
            # 과거 시총을 '현재' 주식수로 계산한다(옛 주식수를 모른다).
            # 그 사이 주식이 늘었으면 옛 시총이 그만큼 부풀려지고, 그러면
            # 지금 PBR 이 실제보다 싼 구간처럼 보인다 — 희석이 큰 종목일수록
            # 심하고, 하필 희석은 위험 신호다. 그대로 두면 반대로 읽힌다.
            "희석주의": "",
        })

    # 희석이 컸던 종목은 백분위에 표시를 단다
    dil = {r.get("종목명"): r for r in config.read_csv(config.DATA_DIR / "dilution.csv")}
    for r in rows:
        d = dil.get(r["종목명"])
        try:
            pct = float((d or {}).get("누적희석%") or 0)
        except (TypeError, ValueError):
            pct = 0
        if pct >= 10:
            r["희석주의"] = f"희석{pct:.0f}% — 백분위가 실제보다 낮게 나옴"

    # 그룹 중앙값 대비 할인율
    by_group = defaultdict(list)
    for r in rows:
        if r["PBR"]:
            by_group[r["그룹"]].append(r["PBR"])
    medians = {g: statistics.median(v) for g, v in by_group.items() if len(v) >= 3}

    for r in rows:
        med = medians.get(r["그룹"])
        r["그룹대비%"] = round((r["PBR"] - med) / med * 100, 0) if med and r["PBR"] else None

    if not rows:
        # 재무제표나 시세 이력이 없으면 계산할 것이 없다. 새로 담은 종목이
        # 여기 걸린다 — 터지지 말고 왜 비었는지 알려주고 끝낸다.
        print("계산할 종목이 없습니다 (재무제표 또는 시세 이력 부족).")
        return

    out = config.DATA_DIR / "valuation.csv"
    config.write_csv(out, rows)

    rows.sort(key=lambda r: (r["PBR백분위"] is None, r["PBR백분위"] or 0))

    span = rows[0].get("기간", "이력")
    print(f"자기 {span} 역사 대비 낮은 순 · 백분위 0 = {span} 최저\n")
    hdr = (f'{"종목명":<16}{"그룹":<10}{"PBR":>6}{span + "범위":>14}'
           f'{"백분위":>7}{"그룹대비":>8}{"PER":>7}{"백분위":>7}')
    print(hdr)
    print("─" * 80)
    for r in rows:
        band = f'{r["PBR최저"]}–{r["PBR최고"]}' if r["PBR최저"] else "-"
        f_ = lambda v, u="": f"{v:,.0f}{u}" if v is not None else "-"
        print(f'{r["종목명"]:<16}{r["그룹"][:8]:<10}{r["PBR"] if r["PBR"] else "-":>6}'
              f'{band:>14}{f_(r["PBR백분위"],"%"):>7}{f_(r["그룹대비%"],"%"):>8}'
              f'{r["PER"] if r["PER"] else "적자":>7}{f_(r["PER백분위"],"%"):>7}')

    print(f"\n{len(rows)}건 저장 → {out}")
    print("\n백분위가 낮다 = 자기 역사상 싼 구간. 다만 '싸다'와 '오른다'는 다르다 —")
    print("계속 싸지는 중일 수도 있으므로 촉매(실적 반등·수주)를 같이 봐야 한다.")
    warn = [r for r in rows if r.get("희석주의")]
    if warn:
        print("\n※ 과거 시총은 '현재' 주식수로 계산한다(옛 주식수를 모른다).")
        print("  그 사이 주식이 늘었으면 옛 시총이 부풀려져 지금이 더 싸 보인다:")
        for r in warn:
            print(f"    {r['종목명']:<14}{r['희석주의']}")


if __name__ == "__main__":
    main()
