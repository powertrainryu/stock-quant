"""내 종목이 시장 대비 어땠나, 그리고 시장은 실제로 어땠나.

지수만 보면 안 되는 이유
  코스피는 시가총액 가중이라 삼성전자·SK하이닉스 몇 개가 끌어올리면
  나머지가 다 눌려도 지수는 오른다. "지수가 올랐다"와 "종목들이 올랐다"는
  전혀 다른 이야기다.

그래서 두 가지를 따로 낸다.
  시장 폭    전 상장종목 중 N영업일 전보다 오른 종목의 비율.
             지수는 오르는데 이 값이 낮으면 상승이 소수에 몰려 있다는 뜻이다.
  중앙값 등락 전 종목을 등락률 순으로 세웠을 때 한가운데 종목의 성적.
             '평범한 종목'이 실제로 겪은 것에 가장 가깝다.

예전에는 자동차 부품주 29종목으로 이걸 계산했는데, 그건 시장이 아니라
그 29종목을 잰 것이었다. 지금은 전 종목(약 2,900개)을 직접 받아서 센다.

실행:  python benchmark.py [기준일수]
       python benchmark.py 60        # 3개월 전과 비교
"""

import csv
import statistics
import sys
from datetime import date
from collections import defaultdict

import config
import prices

WINDOW = 60          # 비교 구간(영업일). 약 3개월
INDICES = ["코스피200", "코스피", "코스닥"]


def load_indices() -> dict[str, dict[str, float]]:
    path = config.DATA_DIR / "macro.csv"
    out = defaultdict(dict)
    if not path.exists():
        return out
    with path.open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            if r["지표"] in INDICES:
                out[r["지표"]][r["일자"]] = float(r["종가"])
    return out


def index_return(series: dict[str, float], bgn: str, end: str) -> float | None:
    """macro.csv 는 'YYYY-MM-DD', 시세 기준일은 'YYYYMMDD' 라 맞춰 준다."""
    def near(target: str, later: bool):
        t = f"{target[:4]}-{target[4:6]}-{target[6:]}"
        keys = sorted(series)
        cand = [k for k in keys if (k >= t if later else k <= t)]
        if not cand:
            return None
        return cand[0] if later else cand[-1]

    a, b = near(bgn, True), near(end, False)
    if not a or not b or a >= b:
        return None
    return (series[b] / series[a] - 1) * 100


def main() -> None:
    window = int(sys.argv[1]) if len(sys.argv) > 1 and sys.argv[1].isdigit() else WINDOW

    # KRX 패널이 있으면 그 안에서 정확히 window 영업일 전을 집는다.
    # 금융위 경로는 '주말만 건너뛰고 데이터 있는 날을 찾는' 방식이라 공휴일이
    # 낀 만큼 구간이 어긋나고, T+1 이라 기준일도 하루씩 밀린다.
    pdays = prices.panel_days()
    if len(pdays) > window and (date.today() - date(int(pdays[-1][:4]), int(pdays[-1][4:6]),
                                                   int(pdays[-1][6:]))).days <= prices.PANEL_MAX_AGE:
        end_dt, bgn_dt = pdays[-1], pdays[-1 - window]
        src = "KRX 패널"
        now = {c: {**v, "시총": v["시가총액"]} for c, v in prices.panel_day(end_dt).items()}
        past = {c: {**v, "시총": v["시가총액"]} for c, v in prices.panel_day(bgn_dt).items()}
    else:
        end_dt = prices._latest_business_day()
        bgn_dt = prices.business_days_back(window)
        src = "금융위(T+1)"
        now = prices.market_day(end_dt)
        past = prices.market_day(bgn_dt)
    print(f"{bgn_dt} → {end_dt} ({window}영업일) · 출처 {src}")
    if not now or not past:
        raise SystemExit("전 종목 시세를 받지 못했습니다. DATA_GO_KR_KEY 를 확인하세요.")

    both = [c for c in now if c in past and now[c]["종가"] and past[c]["종가"]]
    rets = {c: (now[c]["종가"] / past[c]["종가"] - 1) * 100 for c in both}
    print(f"양쪽에 다 있는 종목 {len(both):,}개\n")

    up = sum(1 for v in rets.values() if v > 0)
    breadth = up / len(rets) * 100
    med = statistics.median(rets.values())
    mean = statistics.fmean(rets.values())

    by_mkt = defaultdict(list)
    for c, v in rets.items():
        by_mkt[now[c].get("시장") or "기타"].append(v)

    print(f"■ 시장 실제 모습 ({window}영업일)")
    print(f'  {"오른 종목 비율(시장 폭)":<28}{breadth:>8.1f}%   ({up:,}/{len(rets):,})')
    print(f'  {"전 종목 중앙값 등락":<28}{med:>+8.1f}%   <- 평범한 종목이 겪은 것')
    print(f'  {"전 종목 평균 등락":<28}{mean:>+8.1f}%   <- 급등주에 끌려간 값')
    for mk, vs in sorted(by_mkt.items(), key=lambda x: -len(x[1])):
        u = sum(1 for v in vs if v > 0)
        print(f'  {mk + " 중앙값":<28}{statistics.median(vs):>+8.1f}%   '
              f'(오른 종목 {u / len(vs) * 100:.0f}%, {len(vs):,}종목)')

    idx = load_indices()
    if idx:
        print(f"\n■ 지수 (같은 구간)")
        for nm in INDICES:
            r = index_return(idx.get(nm, {}), bgn_dt, end_dt)
            if r is None:
                continue
            note = {"코스피200": "대형주", "코스피": "시총가중",
                    "코스닥": "중소형주"}.get(nm, "")
            print(f'  {nm + " (" + note + ")":<28}{r:>+8.1f}%')
        kospi = index_return(idx.get("코스피", {}), bgn_dt, end_dt)
        if kospi is not None:
            print(f'\n  → 지수와 중앙값의 차이{"":<10}{kospi - med:>+8.1f}%p'
                  f'   클수록 상승이 소수 종목에 몰린 것')

    # 내 종목
    import universe
    matched, _, _ = universe.resolve()
    mine = [(c["corp_name"], c["group"], rets.get(c["stock_code"]))
            for c in matched if c["group"] in ("보유", "관심")]
    if mine:
        print(f"\n■ 내 종목 ({window}영업일)")
        print(f'{"종목명":<18}{"그룹":<8}{"등락":>9}{"중앙값 대비":>14}{"전 종목 순위":>16}')
        print("─" * 62)
        for name, grp, v in mine:
            if v is None:
                print(f'{name:<18}{grp:<8}{"자료 없음":>9}')
                continue
            # '상위 몇 %' 는 좋은 쪽인지 나쁜 쪽인지 헷갈린다. 등수로 적는다.
            rank = sum(1 for x in rets.values() if x > v) + 1
            print(f'{name:<18}{grp:<8}{v:>+9.1f}%{v - med:>+13.1f}%p'
                  f'{rank:>11,}/{len(rets):,}')

    out = config.DATA_DIR / "benchmark.csv"
    config.write_csv(out, [{
        "기준일": bgn_dt, "비교일": end_dt, "구간영업일": window,
        "종목수": len(rets), f"상승종목비율%({window}일)": round(breadth, 1),
        "중앙값등락%": round(med, 2), "평균등락%": round(mean, 2),
    }])

    print(f"\n저장 → {out}")
    print("\n시장 폭이 낮은데 지수가 올랐다면, 내 종목이 부진한 것은 종목 문제가")
    print("아니라 장 전체가 소수 종목만 끌고 간 결과일 수 있다. 구분해서 읽을 것.")


if __name__ == "__main__":
    main()
