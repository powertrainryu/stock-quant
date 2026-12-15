"""분기 실적 추세 — 방향이 바뀌고 있는가.

감사보고서는 연 1~2회, 사업보고서도 연 1회다. 그 사이 회사가 나아지는지
나빠지는지는 분기 보고서에만 나온다. 이미 받아 둔 분기 파일들을 이어 붙여
'방향'을 본다.

주의 — 분기 보고서와 사업보고서는 기간이 다르다
  분기·반기 보고서의 '매출액'은 그 3개월치이고, 누적은 별도 칸(매출_누적)에
  따로 있다. 반면 사업보고서는 1년 전체다. 그래서 4분기만 누적에서 빼서 구한다.
  (확인: 알테오젠 25년 1Q 837 + 2Q 186 + 3Q 490 + 4Q 646 = 연간 2,159억)

보는 것
  매출 방향     최근 분기가 그 전 분기보다 늘었는가 (단일 분기 기준)
  적자 방향     영업손실이 줄고 있는가 늘고 있는가
  흑자 전환     적자에서 흑자로, 또는 그 반대

바이오처럼 매출이 원래 거의 없는 회사는 이 지표가 큰 의미가 없다.
그때는 '손실이 커지고 있는가'만 보고, 실제 판단은 임상·계약 쪽에서 한다.

실행:  python trend.py
"""

import csv
import sys

import config

# (파일 이름 조각, 표시 이름, 누적 분기 수)
#
# 예전에는 이 목록이 손으로 적혀 있었다("2025_1Q"...). 해가 바뀌면 그대로
# 옛 분기만 보게 되고, 새 분기를 받아 놔도 화면에는 안 나온다. 오늘 날짜에서
# 최근 다섯 분기를 계산해 쓴다.
QUARTERS = [("1Q", 1), ("반기", 2), ("3Q", 3), ("", 4)]     # "" = 사업보고서(연간)


def recent_series(today=None, n: int = 5) -> list[tuple[str, str, int]]:
    """오늘 기준 최근 n개 분기. 자료가 없는 분기는 load() 에서 알아서 빠진다."""
    from datetime import date
    today = today or date.today()
    # 분기 보고서는 분기 종료 후 45일(사업보고서는 90일) 안에 낸다. 아직 안
    # 나온 분기를 목록에 넣어도 파일이 없어 조용히 빠지므로, 넉넉히 잡는다.
    out = []
    y, qi = today.year, (today.month - 1) // 3      # 0=1Q … 3=4Q
    for _ in range(n + 2):
        tag_q, cum = QUARTERS[qi]
        tag = f"{y}_{tag_q}" if tag_q else f"{y}"
        out.append((tag, f"{y % 100}.{cum}Q", cum))
        qi -= 1
        if qi < 0:
            qi, y = 3, y - 1
    return list(reversed(out))


MIN_FILLED = 0.3      # 이 비율보다 적게 모인 분기는 아직 안 쓴다


def available(series, n: int = 5) -> list[tuple[str, str, int]]:
    """실제로 쓸 만한 분기만, 최근 n개.

    파일이 '있다' 만으로는 부족하다. 반기 마감일에는 몇 종목만 먼저 내는데,
    그 분기를 목록에 넣으면 거의 다 '-' 인 칸이 하나 붙고 대신 가장 오래된
    분기가 밀려난다 — 정보가 늘기는커녕 줄어든다.
    종목 수의 30% 이상이 모였을 때부터 쓴다.
    """
    total = len(config.read_csv(config.DATA_DIR / "report.csv")) or 1
    have = []
    for x in series:
        path = config.DATA_DIR / f"financials_{x[0]}.csv"
        if not path.exists():
            continue
        got = len(config.read_csv(path))
        if got / total >= MIN_FILLED:
            have.append(x)
    return have[-n:] if have else series[-n:]


SERIES = available(recent_series())

BILLION = 1e8      # 억


def num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def load(tag: str) -> dict[str, dict]:
    path = config.DATA_DIR / f"financials_{tag}.csv"
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig") as f:
        return {r["종목명"]: r for r in csv.DictReader(f)}


def single_quarters(name: str, data: dict[str, dict]) -> list[dict]:
    """각 분기의 3개월치만 골라낸다.

    분기·반기 보고서는 '매출액' 칸이 이미 3개월치라 그대로 쓴다.
    사업보고서만 1년치이므로 3분기까지의 누적을 빼서 4분기를 만든다.
    """
    out = []
    for tag, label, nth in SERIES:
        row = data.get(tag, {}).get(name)
        if not row:
            out.append({"분기": label, "매출": None, "영익": None})
            continue
        sales, profit = num(row.get("매출액")), num(row.get("영업이익"))
        if nth == 4:                       # 사업보고서 = 1년치
            # 그 해의 3분기 누적을 빼야 4분기가 나온다. 연도를 박아 두면
            # 2026년 사업보고서에서 2025년 3분기를 빼게 된다 — 해가 바뀌면
            # 4분기 값이 통째로 엉뚱해진다.
            q3 = data.get(f"{tag[:4]}_3Q", {}).get(name, {})
            s3, p3 = num(q3.get("매출_누적")), num(q3.get("영익_누적"))
            sales = sales - s3 if (sales is not None and s3 is not None) else None
            profit = profit - p3 if (profit is not None and p3 is not None) else None
        out.append({"분기": label, "매출": sales, "영익": profit})
    return out


def direction(vals: list[float | None]) -> tuple[str, str]:
    """(방향, 설명). 값이 모자라면 판단하지 않는다.

    '판단불가' 라고만 적으면 읽는 사람이 뭘 어쩌라는 건지 알 수 없다 —
    자료를 못 받은 건지, 회사가 원래 그런 건지, 우리 코드가 못 읽은 건지가
    다 같은 말로 나갔다. 왜 못 정했는지를 그 자리에 적는다.
    """
    got = [v for v in vals if v is not None]
    if not got:
        return "자료없음", "분기 보고서를 아직 못 받았습니다"
    if len(got) < 2:
        return "자료없음", "분기가 한 개뿐이라 견줄 대상이 없습니다"
    last, before = got[-1], got[-2]
    if before == 0:
        return "비교불가", "직전 분기가 0이라 증감률을 낼 수 없습니다"
    ch = (last - before) / abs(before) * 100
    if ch > 10:
        return "개선", f"직전 분기 대비 {ch:+.0f}%"
    if ch < -10:
        return "악화", f"직전 분기 대비 {ch:+.0f}%"
    return "횡보", f"직전 분기 대비 {ch:+.0f}%"


def analyze(name: str, data: dict[str, dict]) -> dict:
    qs = single_quarters(name, data)
    sales = [q["매출"] for q in qs]
    profit = [q["영익"] for q in qs]

    s_dir, s_why = direction(sales)
    # 적자는 '손실이 줄면 개선'이라 부호 그대로 비교하면 된다(덜 마이너스 = 큼).
    p_dir, p_why = direction(profit)

    got_p = [v for v in profit if v is not None]
    turn = ""
    if len(got_p) >= 2:
        if got_p[-2] < 0 <= got_p[-1]:
            turn = "흑자 전환"
        elif got_p[-2] >= 0 > got_p[-1]:
            turn = "적자 전환"

    latest_sales = next((v for v in reversed(sales) if v is not None), None)
    tiny = latest_sales is not None and latest_sales < 10 * BILLION

    return {
        "종목명": name,
        "분기": " · ".join(q["분기"] for q in qs),
        "매출추이": " → ".join(f'{v/BILLION:,.0f}' if v is not None else "-" for v in sales),
        "영익추이": " → ".join(f'{v/BILLION:,.0f}' if v is not None else "-" for v in profit),
        "매출방향": s_dir, "매출근거": s_why,
        "손익방향": p_dir, "손익근거": p_why,
        "전환": turn,
        "매출미미": "Y" if tiny else "",
    }


def main() -> None:
    data = {tag: load(tag) for tag, _, _ in SERIES}
    if not any(data.values()):
        sys.exit("분기 재무 파일이 없습니다. fetch_financials.py 를 먼저 실행하세요.")

    import universe
    matched, _, _ = universe.resolve()
    names = [c["corp_name"] for c in matched]

    rows = [analyze(n, data) for n in names]
    if not rows:
        print("분기 실적을 계산할 종목이 없습니다.")
        return
    out = config.DATA_DIR / "trend.csv"
    config.write_csv(out, rows)

    print(f'분기별 단일 실적 (억원) · {rows[0]["분기"]}\n')
    for r in rows:
        print(f'■ {r["종목명"]}')
        print(f'   매출  {r["매출추이"]}')
        print(f'   영익  {r["영익추이"]}')
        bits = [f'매출 {r["매출방향"]}({r["매출근거"]})',
                f'손익 {r["손익방향"]}({r["손익근거"]})']
        if r["전환"]:
            bits.append(f'⚑ {r["전환"]}')
        print(f'   → {" · ".join(bits)}')
        if r["매출미미"]:
            print(f'   ※ 매출이 10억 미만이라 매출 방향은 의미가 적다. 손실 추이와 임상·계약으로 볼 것')
        print()

    print(f"저장 → {out}")
    print("\n누적 수치를 단일 분기로 되돌려 비교한 값이다. DART 원문의 분기 매출은")
    print("누적이라 그대로 늘어놓으면 매분기 늘어나는 것처럼 보인다.")


if __name__ == "__main__":
    main()
