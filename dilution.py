"""자금조달의 '규모'와 '성격'을 본다.

risk_scan 은 공시 제목만 세므로 시총 5조 회사의 300억 조달과
시총 300억 회사의 300억 조달을 구분하지 못한다. 여기서 그걸 메운다.

보는 것
  희석률    신주(또는 전환시 발행주식)가 기존 주식수의 몇 %인가.
            5% 와 50% 는 완전히 다른 이야기다.
  자금 용도  DART 가 용도를 나눠서 준다. 이게 가장 강한 구분점이다.
              시설자금·타법인증권취득  → 설비·인수. 성장
              운영자금·채무상환자금    → 버티는 돈. 연명
  발행방식   사모 반복은 공모보다 나쁘게 본다. 시장에서 못 받아준다는 뜻이라서.
  리픽싱     전환가 하향조정 조항이 있으면 주가가 빠질수록 희석이 커진다.

실행:  python dilution.py [개월수]
"""

import sys
import time
from collections import defaultdict
from datetime import date, timedelta


import config
import universe

BASE = "https://opendart.fss.or.kr/api"

# DART 자금용도 필드 → (표시명, 연명성인가)
PURPOSES = {
    "fdpp_fclt": ("시설자금", False),
    "fdpp_bsninh": ("영업양수", False),
    "fdpp_ocsa": ("타법인취득", False),
    "fdpp_op": ("운영자금", True),
    "fdpp_dtrp": ("채무상환", True),
    "fdpp_etc": ("기타", False),
}


def num(v) -> float:
    v = str(v or "").replace(",", "").strip()
    if not v or v == "-":
        return 0.0
    try:
        return float(v)
    except ValueError:
        return 0.0


def call(endpoint: str, corp_code: str, bgn: str, end: str) -> list[dict]:
    """조달 공시 목록. 통신이 끝내 안 되면 config.FetchFailed 가 올라간다.

    예전에는 실패해도 빈 목록을 돌려줬다. 그러면 유상증자·전환사채를 여러 번
    한 회사가 통신 오류 한 번에 '조달 이력 없음' 인 깨끗한 회사로 보인다 —
    이 화면에서 제일 위험한 종류의 거짓말이다.
    """
    body = config.fetch_json(f"{BASE}/{endpoint}.json", {
        "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
        "bgn_de": bgn, "end_de": end,
    }, timeout=20)
    # status 013 은 '조회된 자료가 없음' — 이건 진짜로 없는 것이다.
    return body.get("list", []) if body.get("status") == "000" else []


def purposes_of(item: dict) -> tuple[dict[str, float], float, float]:
    """(용도별 금액, 총액, 연명성 금액)"""
    amounts, total, survival = {}, 0.0, 0.0
    for field, (label, is_survival) in PURPOSES.items():
        v = num(item.get(field))
        if not v:
            continue
        amounts[label] = amounts.get(label, 0) + v
        total += v
        if is_survival:
            survival += v
    return amounts, total, survival


def main() -> None:
    # 기본 24개월. 12개월만 보면 직전 자금조달을 놓친다 — 실제로 인자 없이
    # 부르는 곳이 생기면서 펩트론·알테오젠이 통째로 빠지고, 지투지바이오
    # 희석률이 30.9% 대신 10.6% 로 화면에 떠 있었다.
    months = int(sys.argv[1]) if len(sys.argv) > 1 else 24
    end = date.today()
    bgn = end - timedelta(days=30 * months)
    bgn_s, end_s = bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d")

    matched, _, _ = universe.resolve()
    rows = []

    print(f"{bgn} ~ {end} · {len(matched)}종목 자금조달 점검\n")
    failed = []
    for i, corp in enumerate(matched, 1):
        cc, name = corp["corp_code"], corp["corp_name"]

        dilution, raised, survival_amt = 0.0, 0.0, 0.0
        purpose_sum = defaultdict(float)
        events, private, refix = 0, 0, 0

        try:
            _probe = call("piicDecsn", cc, bgn_s, end_s)
        except config.FetchFailed as e:
            # 못 읽은 종목을 '조달 없음' 으로 넘기면 위험 신호가 통째로 사라진다.
            print(f'  [{i:2}/{len(matched)}] {name:<16} 조회 실패 — 지난 자료 유지 ({e})')
            failed.append(name)
            continue

        # 유상증자
        for it in _probe:
            new = num(it.get("nstk_ostk_cnt")) + num(it.get("nstk_estk_cnt"))
            before = num(it.get("bfic_tisstk_ostk"))
            if before:
                dilution += new / before * 100
            amounts, total, surv = purposes_of(it)
            for k, v in amounts.items():
                purpose_sum[k] += v
            raised += total
            survival_amt += surv
            events += 1
            if "제3자배정" in str(it.get("ic_mthn", "")):
                private += 1

        # 사채류 세 가지. 전환사채만 보다가 펩트론의 교환사채 241억을
        # 통째로 놓쳤다 — 종류를 빠뜨리면 자금조달을 못 본 것이 된다.
        #   cvbdIsDecsn  전환사채(CB)      전환 시 신주 발행 → 희석
        #   exbdIsDecsn  교환사채(EB)      자기주식과 교환 → 희석 작음
        #   bdwtIsDecsn  신주인수권부사채(BW) 행사 시 신주 발행 → 희석
        BONDS = [("cvbdIsDecsn", "cvisstk_tisstk_vs"),
                 ("exbdIsDecsn", "extg_tisstk_vs"),
                 ("bdwtIsDecsn", "expc_tisstk_vs")]
        try:
            bond_items = [(f, it) for endpoint, f in BONDS
                          for it in call(endpoint, cc, bgn_s, end_s)]
        except config.FetchFailed as e:
            print(f'  [{i:2}/{len(matched)}] {name:<16} 사채 조회 실패 — 지난 자료 유지 ({e})')
            failed.append(name)
            continue
        for dil_field, it in bond_items:
            if True:
                dilution += num(it.get(dil_field))
                amounts, total, surv = purposes_of(it)
                for k, v in amounts.items():
                    purpose_sum[k] += v
                raised += num(it.get("bd_fta")) or total
                survival_amt += surv
                events += 1
                if "사모" in str(it.get("bdis_mthn", "")):
                    private += 1
                if num(it.get("act_mktprcfl_cvprc_lwtrsprc")):
                    refix += 1

        if not events:
            print(f'  [{i:2}/{len(matched)}] {name}')
            time.sleep(0.05)
            continue

        surv_ratio = survival_amt / raised * 100 if raised else 0
        top_purpose = max(purpose_sum, key=purpose_sum.get) if purpose_sum else "-"

        flags = []
        if dilution >= 20:
            flags.append(f"희석{dilution:.0f}%")
        if surv_ratio >= 70 and raised:
            flags.append(f"연명성자금{surv_ratio:.0f}%")
        if private >= 3:
            flags.append(f"사모x{private}")
        if refix >= 2:
            flags.append(f"리픽싱x{refix}")

        rows.append({
            "종목명": name, "그룹": corp["group"], "건수": events,
            "조달액억": round(raised / 1e8),
            "누적희석%": round(dilution, 1),
            "주용도": top_purpose,
            "연명성비중%": round(surv_ratio),
            "사모": private, "리픽싱": refix,
            "경보": " · ".join(flags),
        })
        mark = f'  ⚠ {" · ".join(flags)}' if flags else ""
        print(f'  [{i:2}/{len(matched)}] {name}  조달 {raised/1e8:,.0f}억 · 희석 {dilution:.1f}% · {top_purpose}{mark}')
        time.sleep(0.05)

    if not rows:
        print("\n기간 내 자금조달 공시가 없습니다.")
        return

    out = config.DATA_DIR / "dilution.csv"
    config.write_csv_keeping(out, rows, "종목명", failed)

    rows.sort(key=lambda r: -r["누적희석%"])
    print(f"\n자금조달 있었던 {len(rows)}종목 · 희석률 순\n")
    print(f'{"종목명":<16}{"건수":>4}{"조달액":>9}{"누적희석%":>9}{"주용도":<12}{"연명성%":>7}  경보')
    print("─" * 92)
    for r in rows:
        print(f'{r["종목명"]:<16}{r["건수"]:>4}{r["조달액억"]:>8,}억{r["누적희석%"]:>9}'
              f'{r["주용도"]:<12}{r["연명성비중%"]:>7}  {r["경보"]}')

    print(f"\n{len(rows)}건 저장 → {out}")
    print("\n같은 금액이라도 시설자금이면 설비투자, 운영자금·채무상환이면 연명이다.")
    print("횟수만 세는 것보다 이 구분이 훨씬 정확하다.")


if __name__ == "__main__":
    main()
