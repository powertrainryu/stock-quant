"""2차 후보 좁히기 — 1차 통과 1,033종목에서 정밀 분석 대상을 고른다.

market_scan.py 는 명백히 아닌 것(너무 작음·거래 안 됨·자본잠식)만 걸렀다.
남은 1,033종목에 deepdive/survival/dilution 을 다 돌리면 시간이 감당이 안 되므로
여기서 한 번 더 좁힌다.

거르는 방식 — '좋은 것 찾기'가 아니라 '볼 이유가 있는 것 남기기'
  risk_scan 에 걸린 종목은 제외한다. 상폐·부실 신호가 있는 종목을
  굳이 정밀 분석할 이유가 없다. 회피가 목적이기 때문이다.

프로파일별로 다른 기준을 쓴다. 제조업과 바이오는 같은 잣대로 볼 수 없다.
  value      흑자 · 저PBR · 부채 감당 가능 — 전통적 저평가
  quality    이익률 높고 부채 적음 — 비싸도 좋은 회사
  turnaround 적자였다가 흑자 전환

실행:  python shortlist.py [연도] [--profile value|quality|turnaround|all]
"""

import csv
import sys
from collections import defaultdict

import config

# 지주회사는 지분법 이익이 영업이익에 잡혀 영업이익률이 수백 %로 나온다.
# 사업으로 번 돈이 아니므로 이익률 기준에서 제외한다(SK스퀘어 623% 가 그 예).
HOLDING_HINTS = ["홀딩스", "지주", "스퀘어", "Holdings"]
MARGIN_CEILING = 60.0     # 이보다 높으면 사업 이익률로 보기 어렵다

# 흑자 전환은 했으나 이익이 미미해 PER 이 폭발한 경우를 거른다.
# 로보티즈 PER 508배가 그 예 — '싸다'와는 무관한 숫자다.
PER_CEILING_TURNAROUND = 60.0


def is_holding(name: str) -> bool:
    return any(h in name for h in HOLDING_HINTS)


PROFILES = {
    "value": {
        "설명": "흑자 · PBR 0.7 미만 · PER 10 미만 · 부채비율 150% 미만",
        "조건": lambda r: (not r["적자"] and r["PBR"] and r["PBR"] < 0.7
                          and r["PER"] and r["PER"] < 10
                          and r["부채비율"] and r["부채비율"] < 150),
    },
    "quality": {
        "설명": "영업이익률 15~60% · 부채비율 100% 미만 · PER 25 미만 (지주사 제외)",
        "조건": lambda r: (r["이익률"] and 15 <= r["이익률"] <= MARGIN_CEILING
                          and not is_holding(r["종목명"])
                          and r["부채비율"] is not None and r["부채비율"] < 100
                          and r["PER"] and r["PER"] < 25),
    },
    "turnaround": {
        "설명": f"직전 적자 → 최근 흑자 전환 · PER {PER_CEILING_TURNAROUND:.0f} 미만",
        "조건": lambda r: (not r["적자"] and r.get("전년적자")
                          and r["PER"] and r["PER"] < PER_CEILING_TURNAROUND),
    },
}


def num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def load_scan(year: str) -> list[dict]:
    path = config.DATA_DIR / f"market_scan_{year}.csv"
    if not path.exists():
        raise SystemExit(f"먼저 market_scan.py {year} 를 실행하세요.")
    with path.open(encoding="utf-8-sig") as f:
        rows = []
        for r in csv.DictReader(f):
            # 자본잠식은 market_scan 이 표시만 달아 남긴다(그 화면에서 제일
            # 위험한 신호이기 때문이다). 고르는 것은 여기서 거른다.
            if str(r.get("자본잠식", "")).strip() == "True":
                continue
            rows.append({
                "종목코드": r["종목코드"], "종목명": r["종목명"], "시장": r["시장"],
                "시총": num(r["시총억"]), "거래대금": num(r["거래대금억"]),
                "매출": num(r["매출억"]), "이익률": num(r["영업이익률%"]),
                "PER": num(r["PER"]), "PBR": num(r["PBR"]),
                "부채비율": num(r["부채비율%"]),
                "적자": r["적자"] == "True",
            })
        return rows


def load_prev_year(year: str) -> set[str]:
    """전년도 적자였던 종목코드. 턴어라운드 판별용."""
    prev = str(int(year) - 1)
    path = config.DATA_DIR / f"market_scan_{prev}.csv"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig") as f:
        return {r["종목코드"] for r in csv.DictReader(f) if r["적자"] == "True"}


def risky_names() -> set[str]:
    """risk_scan 에 걸린 종목. 회피가 목적이므로 후보에서 뺀다."""
    path = config.DATA_DIR / "risk_scan.csv"
    if not path.exists():
        return set()
    with path.open(encoding="utf-8-sig") as f:
        return {r["종목명"] for r in csv.DictReader(f)}


def main() -> None:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    year = args[0] if args else config.last_fiscal_year()
    want = "all"
    if "--profile" in sys.argv:
        want = sys.argv[sys.argv.index("--profile") + 1]

    rows = load_scan(year)
    prev_loss = load_prev_year(year)
    for r in rows:
        r["전년적자"] = r["종목코드"] in prev_loss

    risky = risky_names()
    clean = [r for r in rows if r["종목명"] not in risky]
    print(f"1차 통과 {len(rows):,}  →  위험신호 제외 {len(clean):,}"
          f"  (제외 {len(rows) - len(clean):,})\n")

    picked = defaultdict(list)
    for key, prof in PROFILES.items():
        if want not in ("all", key):
            continue
        hits = [r for r in clean if prof["조건"](r)]
        hits.sort(key=lambda r: -(r["시총"] or 0))
        picked[key] = hits

    all_rows = []
    for key, hits in picked.items():
        prof = PROFILES[key]
        print(f"{'='*96}")
        print(f"  [{key}]  {prof['설명']}  →  {len(hits)}종목")
        print(f"{'='*96}")
        print(f'{"종목명":<16}{"시장":<8}{"시총억":>9}{"거래대금":>8}{"PBR":>7}{"PER":>7}{"이익률%":>8}{"부채%":>8}')
        print("─" * 96)
        for r in hits[:20]:
            f = lambda v, d=1: f"{v:,.{d}f}" if v is not None else "-"
            print(f'{r["종목명"][:14]:<16}{r["시장"]:<8}{f(r["시총"],0):>9}{f(r["거래대금"],0):>7}억'
                  f'{f(r["PBR"],2):>7}{f(r["PER"]):>7}{f(r["이익률"]):>8}{f(r["부채비율"]):>8}')
        if len(hits) > 20:
            print(f'  … 외 {len(hits) - 20}종목 (CSV 참조)')
        print()
        for r in hits:
            all_rows.append({"프로파일": key, **{k: v for k, v in r.items() if k != "전년적자"}})

    # --profile 로 하나만 돌리면 파일을 덮어써 다른 프로파일이 사라진다.
    # 전체를 돌린 경우에만 저장한다.
    if all_rows and want == "all":
        out = config.DATA_DIR / f"shortlist_{year}.csv"
        config.write_csv(out, all_rows)
        print(f"저장 → {out}")
    elif all_rows:
        print(f'(--profile 지정이라 저장하지 않음. 저장하려면 프로파일 없이 실행)')

    print("\n여기 나온 종목은 '후보'이지 결론이 아니다. 재무 숫자만 본 것이므로")
    print("universe.txt 에 넣고 survival/dilution/deepdive 로 정밀 확인할 것.")


if __name__ == "__main__":
    main()
