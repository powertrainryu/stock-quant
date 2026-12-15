"""분기 실적이 꺾이는 지점을 찾는다.

밸류에이션이 '거의 다 싸다'고 말하는 국면에서는 싼 것만으로 종목을 못 고른다.
변별은 '누가 먼저 돌아서는가'에서 나온다.

보는 것
  YoY 시퀀스   분기별 전년 동기 대비 증감. 계절성에 속지 않으려면 전분기가 아니라
               전년 동기와 비교해야 한다.
  턴어라운드    직전까지 마이너스였는데 최근 분기가 플러스로 돌아선 경우.
  마진 개선     매출보다 영업이익이 더 빨리 늘면 구조가 좋아지고 있다는 신호.

한계 — 분기 하나의 반등은 일회성(환율·일시적 수주)일 수 있다. 여기서 걸린
종목은 '봐야 할 후보'이지 결론이 아니다. 공시로 원인을 확인해야 한다.

실행:  python turnaround.py
"""

import csv

import config
import universe

# 오래된 것부터. (파일 접미사, 표시명)
def _quarters() -> list[tuple[str, str]]:
    """볼 분기 목록. 화면(trend)이 쓰는 것과 같은 목록을 쓴다.

    따로 적어 두면 어긋난다 — 여기엔 2025 연간이 빠지고 2026 반기가 없어서,
    같은 화면 안에서 추세와 턴어라운드가 서로 다른 분기를 보고 있었다.
    연간(사업보고서)은 YoY 칸이 없으므로 분기 파일만 쓴다.
    """
    try:
        import trend
        return [(t[0], t[1]) for t in trend.SERIES if "_" in t[0]]
    except Exception:
        return []


QUARTERS = _quarters()


def num(v) -> float | None:
    try:
        return float(v) if v not in (None, "", "-") else None
    except (TypeError, ValueError):
        return None


def load(suffix: str) -> dict[str, dict]:
    path = config.DATA_DIR / f"financials_{suffix}.csv"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig") as f:
        return {r["종목코드"]: r for r in csv.DictReader(f)}


def main() -> None:
    data = {suffix: load(suffix) for suffix, _ in QUARTERS}
    available = [(s, label) for s, label in QUARTERS if data[s]]
    if len(available) < 2:
        raise SystemExit("분기 데이터가 부족합니다. fetch_financials.py <연도> <분기> 로 더 모으세요.")

    matched, _, _ = universe.resolve()
    rows = []

    for corp in matched:
        code, name = corp["stock_code"], corp["corp_name"]
        seq_sales, seq_profit, seq_margin = [], [], []

        for suffix, _ in available:
            r = data[suffix].get(code)
            seq_sales.append(num(r["매출YoY%"]) if r else None)
            seq_profit.append(num(r["영익YoY%"]) if r else None)
            seq_margin.append(num(r["영업이익률%"]) if r else None)

        latest_p, latest_s = seq_profit[-1], seq_sales[-1]
        prior_p = [v for v in seq_profit[:-1] if v is not None]

        # 직전까지 마이너스였는데 최근 분기가 플러스로 돌아섰나
        turned = bool(
            latest_p is not None and latest_p > 0
            and prior_p and all(v < 0 for v in prior_p[-2:])
        )
        # 매출보다 영업이익이 더 빨리 늘고 있나 (마진 개선)
        leverage = bool(
            latest_p is not None and latest_s is not None
            and latest_p > latest_s and latest_p > 0
        )
        margin_up = bool(
            seq_margin[-1] is not None and seq_margin[0] is not None
            and seq_margin[-1] > seq_margin[0]
        )

        rows.append({
            "종목코드": code, "종목명": name, "그룹": corp["group"],
            **{f"매출{lb}": seq_sales[i] for i, (_, lb) in enumerate(available)},
            **{f"영익{lb}": seq_profit[i] for i, (_, lb) in enumerate(available)},
            "최근마진%": seq_margin[-1],
            "턴어라운드": turned,
            "마진레버리지": leverage,
            "마진개선": margin_up,
            "_score": sum([turned * 2, leverage, margin_up]),
        })

    # open("w") 로 바로 쓰면 안 된다 — 여는 순간 파일이 0바이트가 되고,
    # 결과가 0건이면 다음 줄에서 터지면서 어제 값까지 같이 사라진다.
    out = config.DATA_DIR / "turnaround.csv"
    config.write_csv(out, [{k: v for k, v in r.items() if k != "_score"}
                           for r in rows])

    rows.sort(key=lambda r: (-r["_score"], -(r["영익" + available[-1][1]] or -999)))

    labels = [lb for _, lb in available]
    print(f'영업이익 YoY 시퀀스 · 전년 동기 대비 % · 최근 분기 {labels[-1]}\n')
    head = f'{"종목명":<16}' + "".join(f"{lb:>9}" for lb in labels) + f'{"마진%":>8}   신호'
    print(head)
    print("─" * (len(labels) * 9 + 40))

    for r in rows:
        cells = "".join(
            f'{r["영익" + lb]:>9,.0f}' if r["영익" + lb] is not None else f'{"-":>9}'
            for lb in labels
        )
        flags = []
        if r["턴어라운드"]: flags.append("턴어라운드")
        if r["마진레버리지"]: flags.append("마진레버리지")
        if r["마진개선"]: flags.append("마진개선")
        m = f'{r["최근마진%"]:>8.1f}' if r["최근마진%"] is not None else f'{"-":>8}'
        print(f'{r["종목명"]:<16}{cells}{m}   {" · ".join(flags)}')

    hits = [r for r in rows if r["턴어라운드"]]
    print(f"\n{len(rows)}건 저장 → {out}")
    print(f"턴어라운드 신호 {len(hits)}건" + (f": {', '.join(r['종목명'] for r in hits)}" if hits else ""))
    print("\n분기 하나의 반등은 일회성일 수 있다. 여기 걸린 종목은 공시로 원인을 확인할 것.")


if __name__ == "__main__":
    main()
