"""사업보고서 본문 '수주상황' 표에서 수주잔고 합계를 뽑는다 (A1 검증용 파서).

DART 정기보고서 서식: 'II. 사업의 내용 → 4. 매출 및 수주상황 → 수주상황' 에
(단위 : …) 뒤에 품목·수주일자·납기·수주총액·기납품액·수주잔고 열이 오고 끝에 '합계' 행.
본문이 줄 단위로 풀려 있어(셀 하나가 한 줄) '수주잔고' 머리 뒤 첫 '합계' 행의
**마지막 숫자**를 수주잔고 금액으로 본다(수량·금액 쌍이면 금액이 뒤에 온다).
못 읽으면 None — 빈 값을 0 으로 쓰지 않는다.
"""
import re, sys
from pathlib import Path
sys.path.insert(0, str(Path.home() / ".side/app"))
import config, disclosure

UNIT = {"원": 1, "천원": 1e3, "백만원": 1e6, "억원": 1e8, "십억원": 1e9, "조원": 1e12,
        "천달러": 1e3 * 1400, "백만달러": 1e6 * 1400, "달러": 1400, "USD": 1400}
NUM = re.compile(r"^\(?[-△▲]?[\d,]+(?:\.\d+)?\)?$")


def _num(s):
    s = s.strip()
    neg = s.startswith("(") or s.startswith("△") or s.startswith("-") or s.startswith("▲")
    v = re.sub(r"[^\d.]", "", s)
    if not v:
        return None
    try:
        return -float(v) if neg else float(v)
    except ValueError:
        return None


def _unit(line):
    m = re.search(r"단위\s*[:：]\s*([^)]+)", line)
    if not m:
        return None
    u = m.group(1).split(",")[0].replace(" ", "")          # "백만 달러, %" → "백만달러"
    for k, v in sorted(UNIT.items(), key=lambda kv: -len(kv[0])):
        if u.startswith(k):
            return v
    return None


def backlog(text):
    """(금액 원, 종류, 근거) — 종류는 '잔고'(수주잔고 열) 또는 '총액'(잔고 열이 없어 수주총액). 못 읽으면 (None, None, 이유)."""
    # 옛 서식(FY2020 이전)은 "6. 수주상황&cr;" 처럼 숫자 번호와 줄바꿈 잔재가 붙는다.
    lines = [l.replace("&cr;", "").strip() for l in text.splitlines()]
    flat = [l.replace(" ", "") for l in lines]
    heads = [i for i, f in enumerate(flat) if re.match(r"^(\d+\.|[가-힣]\.)?(주요)?수주상[황항]$", f)]
    if not heads:                                                   # 하위 제목이 없으면 상위 항목 아래를 본다
        heads = [i for i, f in enumerate(flat) if re.match(r"^4\.매출및수주상[황항]$", f)]
    if not heads:
        return None, None, "수주상황 항목 없음"
    for h in heads:
        unit, has_bal, has_hdr = None, False, False
        for i in range(h + 1, min(h + 500, len(lines))):
            l, f = lines[i], flat[i]
            if not f:
                continue
            u = _unit(l)
            if u:
                unit = u
            # 표의 머리 셀은 짧다. 긴 줄은 "수주총액은 영업비밀이라…" 같은 문장이다.
            if len(f) <= 20 and ("수주잔고" in f or "수주잔액" in f):
                has_bal = has_hdr = True
            elif len(f) <= 20 and ("수주총액" in f or "수주금액" in f or "신규수주" in f):
                has_hdr = True                              # 수주 표의 머리. 매출실적 표에는 없다
            if i > h + 1 and (re.match(r"^\d+\.[가-힣]", f) or re.match(r"^[IVX]+\.", f)):   # 다음 항목
                break
            if has_hdr and f in ("합계", "총계", "계", "합계(원)", "누계"):
                nums = []
                for j in range(i + 1, min(i + 14, len(lines))):
                    g = flat[j]
                    if not g:
                        continue
                    if NUM.match(g):
                        nums.append(g)
                    elif g in ("-", "–", "—"):
                        nums.append("0")
                    elif nums:
                        break
                if nums:
                    v = _num(nums[-1])
                    if v is None:
                        continue
                    if not unit:
                        return None, None, f"단위 못 찾음 ({nums[-1]})"
                    return v * unit, ("잔고" if has_bal else "총액"), f"{lines[i]} … {nums[-1]} ×{unit:g}"
    return None, None, ("합계 행 없음" if has_hdr else "수주 표 없음(매출 표만)")


if __name__ == "__main__":
    for rc in sys.argv[1:]:
        v, kind, why = backlog(disclosure.fetch_text(rc))
        print(rc, f"{v/1e8:,.0f}억({kind})" if v is not None else "None", "·", why)
