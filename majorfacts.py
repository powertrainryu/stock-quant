"""주요사항보고서의 실제 숫자를 공시 목록에 붙인다.

왜 이렇게 하나
  '주요사항보고서(유상증자결정)' 은 제목만으로는 300억을 모으는지 3,000억을
  모으는지, 공장을 짓는지 빚을 갚는지 알 수 없다. 같은 이름의 공시라도
  시설자금이면 설비 투자이고 운영자금·채무상환이면 연명이라 뜻이 정반대다.

  본문 텍스트를 정규식으로 긁을 수도 있지만 회사·연도마다 표 모양이 달라
  깨지기 쉽다. 다행히 DART 는 이 공시들을 정형 데이터로도 준다. 응답에
  접수번호(rcept_no)가 들어 있어서 공시 목록의 링크와 그대로 이어붙는다.
  같은 사실을 훨씬 안전하게 얻는 길이다.

무엇을 붙이나
  수치  이번 건의 규모·용도·희석률 (deepdive CSV 의 '수치' 칸)
  톤    숫자를 보고 정한 호재/악재/주의 (deepdive CSV 의 '톤' 칸)

  제목만 보고 만드는 일반 설명(explain.py)은 그대로 두고 그 아래 한 줄을
  더한다. '무엇인지'와 '이번 건은 얼마인지'는 다른 정보다.

실행:  python majorfacts.py                # 보유·관심 종목 전부 채우기
       python majorfacts.py --show 펩트론   # 붙는 내용만 보기
"""

import csv
import sys
import time

import requests

import config
import universe

BASE = "https://opendart.fss.or.kr/api"

GOOD, BAD, WARN, INFO = "호재", "악재", "주의", "참고"

# 자금 용도. 시설·타법인취득은 성장, 운영·채무상환은 버티는 돈이다.
PURPOSE = [("fdpp_fclt", "시설", False), ("fdpp_bsninh", "영업양수", False),
           ("fdpp_ocsa", "타법인취득", False), ("fdpp_op", "운영", True),
           ("fdpp_dtrp", "채무상환", True), ("fdpp_etc", "기타", False)]


def num(v) -> float:
    s = str(v or "").replace(",", "").strip()
    if not s or s == "-":
        return 0.0
    try:
        return float(s)
    except ValueError:
        return 0.0


def eok(v: float) -> str:
    return f"{v / 1e8:,.0f}억"


def call(endpoint: str, corp_code: str, bgn: str, end: str) -> list[dict]:
    try:
        body = config.session().get(f"{BASE}/{endpoint}.json", timeout=25, params={
            "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
            "bgn_de": bgn, "end_de": end}).json()
    except Exception:
        return []
    return body.get("list", []) if body.get("status") == "000" else []


def purposes(it: dict) -> tuple[str, float, float]:
    """(용도 문구, 총액, 연명성 금액)"""
    parts, total, surv = [], 0.0, 0.0
    for field, label, is_surv in PURPOSE:
        v = num(it.get(field))
        if not v:
            continue
        parts.append(f"{label} {eok(v)}")
        total += v
        if is_surv:
            surv += v
    return " · ".join(parts), total, surv


# ── 유형별 요약 ────────────────────────────────────────────

def rights_offering(it: dict) -> tuple[str, str]:
    """유상증자. 규모·희석률·용도·배정방식."""
    new = num(it.get("nstk_ostk_cnt"))
    before = num(it.get("bfic_tisstk_ostk"))
    use, total, surv = purposes(it)
    dil = new / before * 100 if before else 0

    bits = []
    if total:
        bits.append(f"{eok(total)} 조달")
    if dil:
        bits.append(f"신주 {new:,.0f}주 = 기존 대비 {dil:.1f}%")
    if use:
        bits.append(use)
    mthn = str(it.get("ic_mthn") or "").strip()
    if mthn:
        bits.append(mthn)

    # 연명성 자금이 대부분이고 희석까지 크면 나쁘게 본다.
    surv_rate = surv / total * 100 if total else 0
    if surv_rate >= 70 and dil >= 10:
        tone = BAD
    elif surv_rate <= 30 and total:
        tone = WARN if dil >= 20 else INFO
    else:
        tone = WARN
    return " · ".join(bits), tone


def bonus_issue(it: dict) -> tuple[str, str]:
    """무상증자. 1주당 몇 주."""
    per = num(it.get("nstk_ascnt_ps_ostk"))
    new = num(it.get("nstk_ostk_cnt"))
    bits = []
    if per:
        bits.append(f"1주당 {per:g}주 배정")
    if new:
        bits.append(f"신주 {new:,.0f}주")
    return " · ".join(bits), INFO


def convertible(it: dict, kind: str) -> tuple[str, str]:
    """전환사채·교환사채·신주인수권부사채."""
    fta = num(it.get("bd_fta"))
    use, total, surv = purposes(it)
    if kind == "교환사채":
        prc, vs = it.get("ex_prc"), it.get("extg_tisstk_vs")
    else:
        prc, vs = it.get("cv_prc"), it.get("cvisstk_tisstk_vs")

    bits = [f"권면 {eok(fta)}"] if fta else []
    if num(prc):
        bits.append(f'{"교환가" if kind == "교환사채" else "전환가"} {num(prc):,.0f}원')
    if num(vs):
        bits.append(f"주식으로 바뀌면 발행주식 대비 {num(vs):.1f}%")
    mthn = str(it.get("bdis_mthn") or "").strip()
    if mthn:
        bits.append(mthn)
    if use:
        bits.append(use)
    low = num(it.get("act_mktprcfl_cvprc_lwtrsprc"))
    if low and num(prc):
        bits.append(f"리픽싱 하한 {low:,.0f}원")

    # 교환사채는 이미 있는 자기주식과 바꾸는 것이라 신주가 안 나온다 — 희석이 없다.
    if kind == "교환사채":
        tone = INFO if num(vs) < 3 else WARN
    else:
        # 기준은 희석률이다. 처음엔 '리픽싱 + 연명성 자금'만으로도 악재로 뒀는데,
        # 그러면 희석 1.0% 짜리 200억이 악재가 되고 희석 4.7% 짜리 750억이
        # 주의가 되어 앞뒤가 안 맞았다. 규모를 먼저 보고 성격을 더한다.
        surv_rate = surv / total * 100 if total else 0
        tone = BAD if (num(vs) >= 10 or (num(vs) >= 3 and surv_rate >= 70)) else WARN
    return " · ".join(bits), tone


def stake_buy(it: dict) -> tuple[str, str]:
    """타법인 주식 양수 — 어느 회사를 얼마에."""
    name = " ".join(str(it.get("iscmp_cmpnm") or "").split())[:32]
    prc = num(it.get("inhdtl_inhprc"))
    eq = num(it.get("atinh_eqrt"))
    ecpt_vs = num(it.get("inhdtl_ecpt_vs"))
    biz = " ".join(str(it.get("iscmp_mbsn") or "").split())[:20]
    nt = str(it.get("iscmp_nt") or "").strip()

    bits = []
    if name:
        bits.append(f"{name}{f'({nt})' if nt and nt != '대한민국' else ''} 지분 인수")
    if prc:
        bits.append(eok(prc))
    if eq:
        bits.append(f"취득 후 {eq:g}%")
    if ecpt_vs:
        bits.append(f"자기자본 대비 {ecpt_vs:.1f}%")
    if biz:
        bits.append(biz)
    return " · ".join(bits), (WARN if ecpt_vs >= 30 else INFO)


def stake_sell(it: dict) -> tuple[str, str]:
    name = " ".join(str(it.get("iscmp_cmpnm") or "").split())[:32]
    prc = num(it.get("trfdtl_trfprc"))
    ecpt_vs = num(it.get("trfdtl_ecpt_vs"))
    pp = " ".join(str(it.get("trf_pp") or "").split())[:40]
    bits = [f"{name} 지분 매각"] if name else []
    if prc:
        bits.append(eok(prc))
    if ecpt_vs:
        bits.append(f"자기자본 대비 {ecpt_vs:.1f}%")
    if pp:
        bits.append(pp)
    return " · ".join(bits), INFO


def buyback(it: dict) -> tuple[str, str]:
    cnt = num(it.get("aqpln_stk_ostk"))
    prc = num(it.get("aqpln_prc_ostk"))
    pp = " ".join(str(it.get("aq_pp") or "").split())[:30]
    bits = []
    if prc:
        bits.append(f"{eok(prc)} 매입")
    if cnt:
        bits.append(f"{cnt:,.0f}주")
    if pp:
        bits.append(pp)
    return " · ".join(bits), GOOD


def buyback_sell(it: dict) -> tuple[str, str]:
    cnt = num(it.get("aq_wtn_div_ostk"))
    rt = num(it.get("aq_wtn_div_ostk_rt"))
    bits = []
    if cnt:
        bits.append(f"자기주식 {cnt:,.0f}주 처분")
    if rt:
        bits.append(f"발행주식 대비 {rt:.2f}%")
    return " · ".join(bits), WARN


FORMS = [
    ("piicDecsn", "유상증자", lambda it: rights_offering(it)),
    ("fricDecsn", "무상증자", lambda it: bonus_issue(it)),
    ("cvbdIsDecsn", "전환사채", lambda it: convertible(it, "전환사채")),
    ("exbdIsDecsn", "교환사채", lambda it: convertible(it, "교환사채")),
    ("bdwtIsDecsn", "신주인수권부사채", lambda it: convertible(it, "신주인수권부사채")),
    ("otcprStkInvscrInhDecsn", "타법인주식 양수", lambda it: stake_buy(it)),
    ("otcprStkInvscrTrfDecsn", "타법인주식 양도", lambda it: stake_sell(it)),
    ("tsstkAqDecsn", "자기주식 취득", lambda it: buyback(it)),
    ("tsstkDpDecsn", "자기주식 처분", lambda it: buyback_sell(it)),
]


def collect(corp_code: str, bgn: str, end: str) -> dict[str, dict]:
    """{접수번호: {유형, 수치, 톤}}"""
    out = {}
    for endpoint, label, fn in FORMS:
        for it in call(endpoint, corp_code, bgn, end):
            rc = str(it.get("rcept_no") or "").strip()
            if not rc:
                continue
            try:
                text, tone = fn(it)
            except Exception:
                continue
            if text:
                out[rc] = {"유형": label, "수치": text, "톤": tone}
            time.sleep(0.02)
        time.sleep(0.1)
    return out



# ── 본문에서 읽는 것 ───────────────────────────────────────
# 공급계약·시설투자는 DART 가 정형 데이터로 안 준다. 다행히 본문 표가
# '라벨 다음 줄에 값' 으로 아주 규칙적이라 그대로 읽을 수 있다.

def after(lines: list[str], label: str, within: int = 3) -> str:
    """라벨이 있는 줄 다음 몇 줄 안의 첫 값. 못 찾으면 빈 문자열."""
    for i, l in enumerate(lines):
        if l.strip() == label or l.strip().lstrip("- ").strip() == label:
            for j in range(i + 1, min(i + 1 + within, len(lines))):
                v = lines[j].strip()
                if v and v != "-" and not v.endswith(")"):
                    return v
    return ""


def money(v: str) -> str:
    """원 단위 숫자를 사람이 읽는 규모로. 조 단위가 나오는 공시가 있다."""
    n = num(v)
    if not n:
        return ""
    if n >= 1e12:
        return f"{n / 1e12:,.1f}조원"
    return eok(n)


def supply_contract(lines: list[str]) -> tuple[str, str]:
    """단일판매·공급계약. 핵심은 '작년 매출의 몇 %인가' 다."""
    nm = after(lines, "체결계약명") or after(lines, "- 체결계약명")
    amt = money(after(lines, "계약금액(원)"))
    ratio = num(after(lines, "매출액대비(%)"))
    who = after(lines, "계약상대")
    bgn, end = after(lines, "시작일"), after(lines, "종료일")

    bits = []
    if nm:
        bits.append(nm[:34])
    if amt:
        bits.append(amt)
    if ratio:
        bits.append(f"작년 매출 대비 {ratio:.1f}%")
    if who and who != "-":
        bits.append(who[:20])
    if bgn and end:
        bits.append(f"{bgn}~{end}")
    if not bits:
        return "", ""
    # 규모로 톤을 가른다. 매출의 1% 짜리 계약을 호재라고 부르면 신뢰를 잃는다.
    tone = GOOD if (ratio or 0) >= 5 else INFO
    return " · ".join(bits), tone


def facility_investment(lines: list[str]) -> tuple[str, str]:
    """신규시설투자. 규모와 자기자본 대비 비중을 본다."""
    what = after(lines, "투자대상") or after(lines, "- 투자대상")
    amt = money(after(lines, "투자금액(원)"))
    ratio = num(after(lines, "자기자본대비(%)"))
    why = after(lines, "투자목적")
    bgn, end = after(lines, "시작일"), after(lines, "종료일")

    bits = []
    if what:
        bits.append(what[:34])
    if amt:
        bits.append(amt)
    if ratio:
        bits.append(f"자기자본 대비 {ratio:.1f}%")
    if why:
        bits.append(why[:28])
    if bgn and end:
        bits.append(f"{bgn}~{end}")
    if not bits:
        return "", ""
    # 자기자본을 넘는 투자는 돈을 어디서 구하는지가 관건이라 그냥 호재가 아니다.
    tone = WARN if (ratio or 0) >= 50 else INFO
    return " · ".join(bits), tone


TEXT_FORMS = [
    (("단일판매", "공급계약"), "공급계약", supply_contract),
    (("신규시설투자", "유형자산취득"), "시설투자", facility_investment),
]


def from_body(title: str, rcept_no: str) -> dict | None:
    """제목이 맞으면 본문을 읽어 수치를 뽑는다. 캐시가 있어 두 번째부터는 빠르다."""
    t = (title or "").replace(" ", "")
    for keys, label, fn in TEXT_FORMS:
        if not any(k in t for k in keys):
            continue
        try:
            import disclosure
            lines = disclosure.fetch_text(rcept_no).splitlines()
            # [기재정정] 은 앞머리에 '정정 전/후' 표를 싣고 뒤에 고쳐진 본문을
            # 다시 싣는다. 앞에서부터 찾으면 정정 전 값을 집는다 —
            # 에이비엘바이오 시설투자가 144억으로 늘었는데 100억으로 읽혔다.
            lines = lines[disclosure._body_start(lines):]
        except Exception:
            return None
        text, tone = fn(lines)
        return {"유형": label, "수치": text, "톤": tone} if text else None
    return None


COLUMNS = ["일자", "제목", "사건", "요약", "반환의무", "링크", "수치", "톤"]


def rcept_of(row: dict) -> str:
    link = row.get("링크") or ""
    return link.split("rcpNo=")[-1].strip() if "rcpNo=" in link else ""


def main() -> None:
    show = None
    if "--show" in sys.argv:
        i = sys.argv.index("--show")
        show = sys.argv[i + 1] if len(sys.argv) > i + 1 else None

    matched, _, _ = universe.resolve()
    targets = [c for c in matched if c["group"] in ("보유", "관심")]
    if show:
        targets = [c for c in targets if c["corp_name"] == show]
        if not targets:
            sys.exit(f"{show} 을(를) 보유·관심 목록에서 찾지 못했습니다.")

    total = 0
    for corp in targets:
        name = corp["corp_name"]
        path = config.DATA_DIR / f"deepdive_{name}.csv"
        if not path.exists():
            print(f"  {name:<14} 공시 파일 없음 — 건너뜀")
            continue
        with path.open(encoding="utf-8-sig") as f:
            rows = list(csv.DictReader(f))
        if not rows:
            continue

        days = sorted(r["일자"] for r in rows if r.get("일자"))
        facts = collect(corp["corp_code"], days[0], days[-1])

        hit = 0
        for r in rows:
            rc = rcept_of(r)
            f = facts.get(rc)
            if not f and rc:
                # 정형 데이터가 없는 유형(공급계약·시설투자)은 본문에서 읽는다
                f = from_body(r.get("제목", ""), rc)
            r.setdefault("수치", "")
            r.setdefault("톤", "")
            if not f:
                continue
            r["수치"], r["톤"] = f["수치"], f["톤"]

            # 본문 요약과 금액이 어긋나면 한 줄에 서로 다른 숫자가 나란히 나간다
            # (SK하이닉스 유상증자가 431,408억 / 400,231억 두 값으로 찍혔다).
            # 이쪽은 공시 유형을 알고 뽑은 값이고, 본문 요약은 표에서 아무
            # 숫자나 집을 수 있다 — 어긋나면 이쪽을 쓰고 그쪽은 지운다.
            # 다만 정정 공시는 본문 쪽이 고쳐진 값을 들고 있으므로
            # '무엇이 얼마로 바뀌었나' 는 그대로 남긴다.
            import re as _re
            ev = r.get("사건") or ""
            a = _re.search(r"([\d,]+)억", ev)
            b = _re.search(r"([\d,]+)억", f["수치"] or "")
            if a and b and a.group(1) != b.group(1):
                r["사건"] = ev if ev.startswith("정정 —") else ""
            hit += 1
            if show:
                print(f'  {r["일자"]}  [{f["톤"]}] {f["유형"]}')
                print(f'      {f["수치"]}')
        total += hit
        print(f"  {name:<14} {hit}건에 수치 연결 (공시 {len(rows)}건)")

        # 칸을 통일해 둔다. 뒤에 다른 곳에서 이어 쓸 때 칸이 들쭉날쭉하면
        # 헤더와 데이터가 어긋난다 — watch_log.csv 가 그렇게 깨졌었다.
        for r in rows:
            for k in COLUMNS:
                r.setdefault(k, "")
        config.write_csv(path, [{k: r.get(k, "") for k in COLUMNS} for r in rows])

    print(f"\n합계 {total}건")


if __name__ == "__main__":
    main()
