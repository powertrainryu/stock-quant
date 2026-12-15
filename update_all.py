"""데이터 전체 갱신 진입점.

의존 관계가 있어 순서가 중요하다.
  기업코드 → (universe 매칭) → 재무 → 시세/공시/지분/수급/매크로 → 분석 → 통합

실행:  python update_all.py              # 전부
       python update_all.py --quick      # 기업코드 재다운로드 생략
       python update_all.py --daily      # 매일 돌릴 것만 (시세·공시·수급·통합)
       python update_all.py --market     # 전 종목 1차 스크리닝 포함
"""

import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).parent
PY = sys.executable

YEARS = ["2023", "2024", "2025"]
QUARTERS = [("2025", "1Q"), ("2025", "반기"), ("2025", "3Q"), ("2026", "1Q")]
DISCLOSURE_DAYS = "180"
INSIDER_DAYS = "365"
PRICE_YEARS = "3"
MACRO_YEARS = "3"
DILUTION_MONTHS = "24"   # 12개월만 보면 직전 자금조달을 놓친다(펩트론에서 겪음)
FLOW_DAYS = "90"

# (스크립트, 인자, 매일 돌릴 것인가)
STEPS = [
    ("fetch_corp_codes.py", (), False),
    *[("fetch_financials.py", (y,), False) for y in YEARS],
    *[("fetch_financials.py", (y, q), False) for y, q in QUARTERS],
    # fetch_disclosures.py 는 뺐다. 공시 '목록'만 받아 disclosures.csv 에 쌓던
    # 옛 단계인데, deepdive.py 가 목록 + 본문 + 해석까지 한다. 읽는 코드가
    # 하나도 없는 파일을 만드느라 DART 를 두드리고 있었다.
    # fetch_insiders.py 는 뺐다. insiders.py 가 같은 insiders.csv 에 훨씬 많은
    # 칸(변동일·방법·단가·주가위치%·고점권매도…)을 쓰는데, 이쪽이 뒤에 돌면
    # 그 칸들이 통째로 사라진다. 화면의 '고점권 내부자 매도' 경고가 그 값으로
    # 만들어지므로, 한 번만 돌아도 위험 신호가 조용히 없어진다.
    ("fetch_prices.py", (PRICE_YEARS,), True),
    ("fetch_macro.py", (MACRO_YEARS,), True),
    ("survival.py", (), False),
    ("dilution.py", (DILUTION_MONTHS,), False),
    ("flows.py", (FLOW_DAYS,), True),
    ("valuation.py", (), False),
    ("turnaround.py", (), False),
    ("benchmark.py", (), True),
    ("screen.py", (YEARS[-1],), True),
    ("trials.py", ("--watch",), False),   # 바이오 임상. report 보다 먼저
    ("report.py", (), True),              # 통합 — 항상 마지막
]

# --market 에서만 도는 전 종목 스크리닝
MARKET_STEPS = [
    ("market_scan.py", (YEARS[-1],)),
    ("market_scan.py", (YEARS[-2],)),     # 턴어라운드 판별에 전년도가 필요
    ("shortlist.py", (YEARS[-1],)),
]


def run(script: str, *args: str) -> bool:
    label = f"{script} {' '.join(args)}".strip()
    print(f"\n{'─' * 62}\n▶ {label}\n{'─' * 62}")
    result = subprocess.run([PY, str(HERE / script), *args], cwd=HERE)
    if result.returncode != 0:
        print(f"✗ {label} 실패 (코드 {result.returncode})")
        return False
    return True


def main() -> None:
    quick = "--quick" in sys.argv
    daily = "--daily" in sys.argv
    market = "--market" in sys.argv
    started = time.time()

    steps = [s for s in STEPS if (s[2] if daily else True)]
    if quick or daily:
        steps = [s for s in steps if s[0] != "fetch_corp_codes.py"]
    if market:
        for i, (s, a) in enumerate(MARKET_STEPS):
            steps.insert(i, (s, a, False))

    failed = []
    for script, args, _ in steps:
        if not run(script, *args):
            failed.append(script)

    print(f"\n{'═' * 62}")
    print(f"완료 · {time.time() - started:.0f}초 · {len(steps)}단계")
    if failed:
        print(f"실패: {', '.join(failed)}")
    else:
        print("전 단계 정상")
    print("\n다음:")
    print("  python report.py <종목명>      종목 통합 (재무·자금·수급·임상)")
    print("  python deepdive.py <종목명>    공시 전수조사")
    print("  python news.py <종목명>        뉴스 맥락")
    print("  python trials.py <종목명>      임상 현황")
    print("  python watch.py 3              최근 3일 위험 신호 (시장 전체)")
    print("  python shortlist.py            2차 후보 (--profile value|quality|turnaround)")


if __name__ == "__main__":
    main()
