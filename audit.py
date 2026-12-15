"""감사보고서 3대 지표 — 상폐 예측에서 가장 강한 신호.

감사보고서 제출 공시에는 구조화된 표가 들어 있다.

    - 감사의견                          적정 / 한정 / 부적정 / 의견거절
    - 계속기업 존속불확실성 사유 해당여부    해당 / 미해당
    - 내부회계관리제도 비적정 등 여부        해당 / 미해당

가운데 것이 핵심이다. 회계법인이 '이 회사가 계속 갈 수 있을지 의문'이라고
공식 표명하는 것이라, 부실이 재무제표 숫자로 완전히 드러나기 전에 뜬다.
감사의견이 '적정'이어도 이게 '해당'이면 위험 신호다 — 둘은 별개 항목이다.

한계 — 연 1~2회(사업보고서·반기)만 나온다. 그 사이의 변화는 못 본다.
      감사보고서가 아예 늦게 제출되는 것 자체도 신호지만 여기서는 안 본다.

실행:  python audit.py            # universe 종목
       python audit.py --risky    # risk_scan 상위 종목까지
"""

import csv
import sys
import time
from datetime import date, timedelta

import requests

import config
import disclosure
import risk_scan as rs
import universe

LIST_API = "https://opendart.fss.or.kr/api/list.json"

OPINIONS = ("적정", "한정", "부적정", "의견거절")
BAD_OPINIONS = ("한정", "부적정", "의견거절")


def _list(corp_code: str, bgn, end, ty: str | None) -> list[dict]:
    params = {"crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
              "bgn_de": bgn.strftime("%Y%m%d"), "end_de": end.strftime("%Y%m%d"),
              "page_count": 100}
    if ty:
        params["pblntf_ty"] = ty
    try:
        body = config.session().get(LIST_API, timeout=25, params=params).json()
    except Exception:
        return []
    if body.get("status") != "000":
        return []
    return body.get("list", [])


def latest_audit(corp_code: str, years: int = 2) -> dict | None:
    """가장 최근 감사보고서 공시.

    공시유형 'I'(거래소공시)로 좁혀서 부른다. 좁히지 않으면 한 페이지(100건)에
    최근 공시만 담기는데, 대형주는 2년치가 수천 건이라 감사보고서가 그 안에
    영영 안 들어온다 — 삼성전자는 3,706건 중 3,470건이 지분공시였고,
    감사보고서 3건은 전부 뒤 페이지에 있어 '감사보고서 없음'으로 나왔다.
    (그 탓에 상주 프로세스가 5분마다 삼성전자를 다시 수집했다.)

    'I' 로 안 잡히는 회사가 있을 수 있어, 비면 필터 없이 한 번 더 본다.
    """
    end = date.today()
    bgn = end - timedelta(days=365 * years)

    def pick(items):
        return [d for d in items
                if "감사보고서" in (d.get("report_nm") or "")
                and not rs.is_amendment(d.get("report_nm", ""))]

    auds = pick(_list(corp_code, bgn, end, "I"))
    if not auds:
        auds = pick(_list(corp_code, bgn, end, None))
    if not auds:
        return None
    # 페이지 순서를 믿지 않고 공시일로 고른다
    auds.sort(key=lambda d: d.get("rcept_dt") or "", reverse=True)
    return auds[0]


def parse(text: str) -> dict:
    """공시 본문에서 세 항목을 뽑는다.

    표가 줄 단위로 펼쳐져 오므로 라벨 다음 몇 줄에서 값을 찾는다.
    당기/전기가 나란히 오는데 앞의 것이 당기다.
    """
    lines = [l.strip() for l in text.splitlines() if l.strip()]

    def value_after(label: str, allowed: tuple, within: int = 4) -> str | None:
        for i, l in enumerate(lines):
            if label in l:
                for j in range(i + 1, min(i + 1 + within, len(lines))):
                    v = lines[j]
                    for a in allowed:
                        if v == a or v.startswith(a):
                            return a
        return None

    out = {}
    op = value_after("감사의견", OPINIONS)
    if op:
        out["감사의견"] = op
    gc = value_after("계속기업", ("해당", "미해당"))
    if gc:
        out["계속기업불확실성"] = gc
    ic = value_after("내부회계", ("해당", "미해당"))
    if ic:
        out["내부회계비적정"] = ic
    return out


def risk_of(facts: dict) -> tuple[int, list[str]]:
    """감사 지표만으로 매기는 점수. 높을수록 위험."""
    score, why = 0, []
    op = facts.get("감사의견")
    if op in BAD_OPINIONS:
        score += 60
        why.append(f"감사의견 {op}")
    if facts.get("계속기업불확실성") == "해당":
        score += 45
        why.append("계속기업 존속불확실성")
    if facts.get("내부회계비적정") == "해당":
        score += 20
        why.append("내부회계 비적정")
    return score, why


def collect(targets: list[tuple[str, str, str]]) -> list[dict]:
    """targets: [(종목명, 종목코드, corp_code)]"""
    rows, failed = [], []
    for i, (name, code, cc) in enumerate(targets, 1):
        aud = latest_audit(cc)
        if not aud:
            print(f'  [{i:3}/{len(targets)}] {name:<16} 감사보고서 없음')
            time.sleep(0.08)
            continue
        try:
            facts = parse(disclosure.fetch_text(aud["rcept_no"]))
        except Exception as e:
            # 못 읽은 것과 '감사보고서가 없는 것' 은 다르다. 못 읽었으면
            # 지난 감사 결과를 지우지 않는다 — 감사의견은 이 도구가 보는
            # 위험 신호 중 가장 무거운 축이라 빈칸으로 두면 안 된다.
            print(f'  [{i:3}/{len(targets)}] {name:<16} 본문 조회 실패 ({type(e).__name__})')
            failed.append(name)
            time.sleep(0.08)
            continue

        sc, why = risk_of(facts)
        rows.append({
            "종목명": name, "종목코드": code,
            "공시일": aud.get("rcept_dt", ""),
            "감사의견": facts.get("감사의견", ""),
            "계속기업불확실성": facts.get("계속기업불확실성", ""),
            "내부회계비적정": facts.get("내부회계비적정", ""),
            "감사위험점수": sc,
            "근거": " · ".join(why),
            "링크": f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={aud.get("rcept_no","")}',
        })
        mark = f'  ⚠ {" · ".join(why)}' if why else ""
        print(f'  [{i:3}/{len(targets)}] {name:<16} {facts.get("감사의견","?"):<5}'
              f'{facts.get("계속기업불확실성","?"):<5}{mark}')
        time.sleep(0.15)
    return rows, failed


def main() -> None:
    matched, _, _ = universe.resolve()
    targets = [(c["corp_name"], c["stock_code"], c["corp_code"]) for c in matched]

    if "--risky" in sys.argv:
        # risk_scan 에 걸린 종목도 확인 — 감사 지표가 가장 늦게 뜨는 축이라
        # 다른 신호가 있는 종목일수록 확인 가치가 크다
        path = config.DATA_DIR / "risk_scan.csv"
        cmap = {}
        with (config.DATA_DIR / "corp_codes.csv").open(encoding="utf-8-sig") as f:
            for r in csv.DictReader(f):
                cmap[r["corp_name"]] = (r["stock_code"], r["corp_code"])
        if path.exists():
            with path.open(encoding="utf-8-sig") as f:
                scanned = list(csv.DictReader(f))
            # 파일 순서대로 앞 40개를 집으면 안 된다. risk_scan.csv 는 점수순으로
            # 저장되지 않아서, 그렇게 하면 정작 점수가 제일 높은 종목들이 통째로
            # 빠진다(점수 1080·970·950 을 건너뛰고 300 부터 보고 있었다).
            def score_of(r):
                try:
                    return float(r.get("점수") or 0)
                except ValueError:
                    return 0.0
            scanned.sort(key=score_of, reverse=True)
            have = {t[0] for t in targets}
            for r in scanned[:40]:
                nm = r["종목명"]
                if nm in have or nm not in cmap:
                    continue
                targets.append((nm, *cmap[nm]))

    print(f"감사보고서 확인 {len(targets)}종목\n")
    rows, failed = collect(targets)
    if not rows:
        print("수집된 감사보고서가 없습니다.")
        return

    out = config.DATA_DIR / "audit.csv"
    config.write_csv_keeping(out, rows, "종목명", failed)

    flagged = [r for r in rows if r["감사위험점수"] > 0]
    flagged.sort(key=lambda r: -r["감사위험점수"])
    print(f"\n{'='*80}")
    print(f"  감사 위험 {len(flagged)}건 / 확인 {len(rows)}종목")
    print(f"{'='*80}")
    if flagged:
        print(f'{"종목명":<18}{"공시일":<11}{"점수":>5}  근거')
        print("─" * 80)
        for r in flagged:
            print(f'{r["종목명"][:16]:<18}{r["공시일"]:<11}{r["감사위험점수"]:>5}  {r["근거"]}')
    else:
        print("  확인한 종목 중 감사 지표 이상 없음")

    print(f"\n저장 → {out}")
    print("\n감사의견이 '적정'이어도 계속기업 불확실성이 '해당'이면 위험이다.")
    print("둘은 별개 항목이며, 후자는 부실이 숫자로 드러나기 전에 먼저 뜬다.")


if __name__ == "__main__":
    main()
