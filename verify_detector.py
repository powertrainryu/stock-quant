"""감지기가 실제로 예측력이 있는지 검증한다.

문제의식
  risk_scan 의 규칙은 셀리버리 한 사례에서 뽑았다. 한 사례로 만든 규칙은
  과적합이기 쉽다. 검증 없이 믿고 투자 판단을 하는 것이 가장 위험하다.

방법 — 시점을 되돌려 본다
  1. 상장폐지 사유가 발생한 종목을 찾고, 그 발생일을 정답 시점으로 삼는다.
  2. 발생일 LEAD_DAYS 이전까지의 공시만으로 감지기를 돌린다.
     (그 시점에 실제로 알 수 있었던 정보만 쓴다 — 미래 정보 누출 방지)
  3. 몇 %가 걸리는지 본다 = 민감도

  대조군으로 정상 종목에도 같은 걸 돌린다. 위험군만 보면 '다 걸린다'고
  착각하기 쉽다. 정상군에서도 많이 걸리면 그 규칙은 변별력이 없는 것이다.

읽는 법
  민감도 높고 오탐 낮음  → 규칙이 유효
  양쪽 다 높음          → 변별력 없음. 부실 소형주의 일반적 특징을 본 것뿐
  민감도 낮음           → 셀리버리가 예외적 케이스였음

통합 점수 검증 (--combined)
  공시 키워드 단독으로는 민감도 52.5% 에 그쳤다. report.py 의 위험점수처럼
  재무 축(적자 연속·자본잠식)을 함께 보면 올라가는지 확인한다.
  판정 시점 이전에 공시된 재무만 쓴다 — 미래 정보를 넣으면 검증이 무의미해진다.

실행:  python verify_detector.py [검증종목수] [--combined]
"""

import csv
import sys
import time
from collections import defaultdict
from datetime import datetime, timedelta

import requests

import config
import risk_scan as rs
import universe

URL = "https://opendart.fss.or.kr/api/list.json"
LEAD_DAYS = 180          # 상폐 사유 발생 며칠 전 시점에서 판정할 것인가
HISTORY_YEARS = 3        # 그 시점 이전 몇 년치 공시를 볼 것인가

# 이 문구가 뜨면 그 시점이 '이미 늦은' 시점이다
TRIGGER_WORDS = ["상장폐지", "감사의견거절", "의견거절", "비적정", "부적정", "상장적격성"]


def history(corp_code: str, bgn: str, end: str) -> list[dict]:
    out, page = [], 1
    while True:
        try:
            body = config.session().get(URL, timeout=30, params={
                "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
                "bgn_de": bgn, "end_de": end, "page_no": page, "page_count": 100,
            }).json()
        except Exception:
            return out
        if body.get("status") != "000":
            return out
        out.extend(body.get("list", []))
        if page >= body.get("total_page", 1):
            return out
        page += 1
        time.sleep(0.05)


def trigger_date(items: list[dict]) -> str | None:
    """상폐 사유가 처음 발생한 날."""
    dates = []
    for it in items:
        t = (it.get("report_nm") or "").strip()
        if rs.is_amendment(t):
            continue
        for w in TRIGGER_WORDS:
            if w in t and not any(x in t for x in rs.EXCLUDE.get(w, [])):
                dates.append(it.get("rcept_dt", ""))
                break
    return min(dates) if dates else None


def financial_signal(corp_code: str, cutoff: str) -> tuple[int, list[str]]:
    """판정 시점에 이미 공시돼 있던 재무만으로 위험 신호를 센다.

    cutoff 연도의 직전 사업보고서까지만 본다. 그 시점의 투자자가
    실제로 알 수 있었던 정보만 쓰기 위해서다.
    """
    year = int(cutoff[:4]) - (1 if int(cutoff[4:6]) >= 4 else 2)
    score, reasons = 0, []
    streak = 0
    for y in range(year, year - 3, -1):
        try:
            body = config.session().get("https://opendart.fss.or.kr/api/fnlttSinglAcnt.json",
                timeout=20, params={"crtfc_key": config.get("DART_API_KEY"),
                "corp_code": corp_code, "bsns_year": str(y), "reprt_code": "11011"}).json()
        except Exception:
            break
        if body.get("status") != "000":
            break
        rows = {i["account_nm"].strip(): i for i in body.get("list", [])
                if i.get("fs_div") in ("CFS", "OFS")}
        def val(*names):
            for n in names:
                if n in rows:
                    v = (rows[n].get("thstrm_amount") or "").replace(",", "")
                    try:
                        return float(v)
                    except ValueError:
                        return None
            return None
        op = val("영업이익", "영업이익(손실)")
        eq, cap = val("자본총계"), val("자본금")
        if y == year:
            if eq is not None and eq <= 0:
                score += 40; reasons.append("완전자본잠식")
            elif eq and cap and (cap - eq) / cap >= 0.5:
                score += 30; reasons.append("자본잠식50%+")
        if op is not None and op < 0:
            streak += 1
        else:
            break
        time.sleep(0.05)
    if streak >= 3:
        score += 25; reasons.append(f"적자{streak}년")
    elif streak == 2:
        score += 10; reasons.append("적자2년")
    return score, reasons


def score_before(items: list[dict], cutoff: str) -> tuple[int, list[str]]:
    """cutoff 이전 공시만으로 점수를 낸다. CRITICAL 은 제외 — 그건 결과지 예측이 아니다."""
    counts = defaultdict(int)
    for it in items:
        d = it.get("rcept_dt", "")
        if d >= cutoff:
            continue
        t = (it.get("report_nm") or "").strip()
        if rs.is_amendment(t):
            continue
        for tier, _, kw in rs.classify(t):
            if tier == "CRITICAL":
                continue  # 상폐 신호 자체를 예측 근거로 쓰면 순환논리다
            counts[kw] += 1

    score, reasons = 0, []
    for tier, weight, words in rs.TIERS:
        if tier == "CRITICAL":
            continue
        for w in words:
            n = counts.get(w, 0)
            if not n:
                continue
            if w in rs.REPEAT_ONLY and n < rs.REPEAT_MIN:
                continue
            score += weight * n
            reasons.append(f"{w}x{n}")
    return score, reasons


def corp_codes() -> dict[str, str]:
    path = config.DATA_DIR / "corp_codes.csv"
    with path.open(encoding="utf-8-sig") as f:
        return {r["corp_name"]: r["corp_code"] for r in csv.DictReader(f)}


def evaluate(name: str, corp_code: str, anchor: str | None) -> dict | None:
    """anchor 가 있으면 그 시점 기준, 없으면 오늘 기준으로 판정."""
    end = datetime.strptime(anchor, "%Y%m%d") if anchor else datetime.now()
    bgn = end - timedelta(days=365 * HISTORY_YEARS)
    items = history(corp_code, bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
    if not items:
        return None

    if anchor:
        trig = trigger_date(items)
        if not trig:
            return None
        cutoff = (datetime.strptime(trig, "%Y%m%d") - timedelta(days=LEAD_DAYS)).strftime("%Y%m%d")
    else:
        trig, cutoff = None, end.strftime("%Y%m%d")

    score, reasons = score_before(items, cutoff)
    if COMBINED:
        fs, fr = financial_signal(corp_code, cutoff)
        score += fs
        reasons += fr
    return {"종목명": name, "상폐사유일": trig or "-", "판정시점": cutoff,
            "점수": score, "탐지": score > 0, "근거": " · ".join(reasons[:6])}


COMBINED = False


def main() -> None:
    global COMBINED
    COMBINED = "--combined" in sys.argv
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    limit = int(args[0]) if args else 30
    print("모드:", "통합(공시 + 재무)" if COMBINED else "공시 단독")
    codes = corp_codes()

    scan = config.DATA_DIR / "risk_scan.csv"
    if not scan.exists():
        raise SystemExit("risk_scan.py 를 먼저 실행하세요.")
    with scan.open(encoding="utf-8-sig") as f:
        rows = list(csv.DictReader(f))

    # 위험군 — 실제로 상폐 사유가 발생한 종목
    cases = [r["종목명"] for r in rows if r["등급"] == "CRITICAL"][:limit]
    # 대조군 — 우리 유니버스.
    #
    # 여기에 한계가 있다. 이 목록에는 NAVER·현대차 같은 대형주가 섞여 있는데,
    # 위험군은 상폐를 앞둔 소형주다. 그러면 감지기가 가려낸 것이 '상폐할 회사'
    # 인지 '작은 회사' 인지 구분이 안 된다. 오탐률이 실제보다 낮게 나온다.
    # 제대로 하려면 비슷한 규모·업종의 살아남은 종목을 대조군으로 써야 한다.
    controls = [c["corp_name"] for c in universe.resolve()[0]]

    print(f"위험군 {len(cases)}종목 · 대조군 {len(controls)}종목")
    print(f"판정 시점: 상폐 사유 발생 {LEAD_DAYS}일 전 (대조군은 현재)\n")

    def run(names, anchored):
        out = []
        for i, nm in enumerate(names, 1):
            cc = codes.get(nm)
            if not cc:
                continue
            # 위험군은 오늘까지의 이력을 받아 상폐 사유일을 찾은 뒤 그 이전으로 자른다.
            # 대조군은 오늘 시점 그대로 판정한다.
            r = evaluate(nm, cc, datetime.now().strftime("%Y%m%d") if anchored else None)
            if r:
                out.append(r)
                mark = "탐지" if r["탐지"] else "놓침"
                print(f'  [{i:2}/{len(names)}] {nm[:14]:<16} {mark}  {r["점수"]:>5}  {r["근거"][:44]}')
            time.sleep(0.05)
        return out

    print("── 위험군 (상폐 사유 발생 종목)")
    case_res = run(cases, True)
    print("\n── 대조군 (정상 종목)")
    ctrl_res = run(controls, False)

    sens = sum(r["탐지"] for r in case_res) / len(case_res) * 100 if case_res else 0
    fpr = sum(r["탐지"] for r in ctrl_res) / len(ctrl_res) * 100 if ctrl_res else 0

    print(f"\n{'='*60}")
    print(f"  민감도 (위험군 탐지율)   {sens:>5.1f}%   {sum(r['탐지'] for r in case_res)}/{len(case_res)}")
    print(f"  오탐률 (정상군 오탐)     {fpr:>5.1f}%   {sum(r['탐지'] for r in ctrl_res)}/{len(ctrl_res)}")
    print(f"  변별력 (차이)           {sens - fpr:>5.1f}%p")
    print("=" * 60)

    if sens - fpr < 30:
        print("\n변별력이 낮다. CB·유증 남발은 부실 소형주의 일반적 특징이라")
        print("'망할 회사'와 '자금 사정이 안 좋은 회사'를 못 가르는 것일 수 있다.")
        print("다만 '이런 종목군은 피한다'는 필터로는 여전히 쓸모가 있다.")
    else:
        print("\n위험군과 정상군이 유의미하게 갈린다. 규칙에 예측력이 있다.")

    # 같은 이유로 config.write_csv 를 쓴다 — 결과가 0건일 때 옛 파일을
    # 지워 버리지 않는다.
    out = config.DATA_DIR / "verify_detector.csv"
    config.write_csv(out, [{"구분": "위험군", **r} for r in case_res]
                        + [{"구분": "대조군", **r} for r in ctrl_res])
    print(f"\n저장 → {out}")


if __name__ == "__main__":
    main()
