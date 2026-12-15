"""자금조달 압박 — 이 회사가 곧 돈을 또 끌어와야 하는가.

왜 필요한가
  지금은 세 가지가 따로 놀았다.
    런웨이 12.3개월      재무 탭
    유상증자 112억       공시 탭
    누적 희석 22.6%      또 다른 곳
  읽는 사람이 머릿속에서 이어 붙여야 "돈 떨어져서 증자했구나" 가 된다.
  이어 붙이는 일을 대신 한다.

  이게 값어치 있는 이유는 손실을 막는 쪽이기 때문이다. 급락한 뒤에 이유를
  아는 것보다, 증자가 임박했다는 걸 미리 아는 편이 훨씬 낫다. 증권사 앱은
  공시 본문을 안 읽으므로 이걸 못 한다.

무엇을 보나
  런웨이      영업으로 현금이 나가는 회사만 값이 있다(흑자면 개념이 없다)
  조달 이력    최근 1년 유상증자·전환사채. 정정본은 한 건으로 묶는다
  누적 희석    이미 얼마나 묽어졌나
  주용도      운영자금·채무상환이면 버티는 데 쓴 돈이다(연명성)

판정은 보수적으로 한다. 자료가 없으면 조용히 넘어간다 — 모르는 것을
'문제 없음' 으로 적는 것이 이 도구에서 가장 자주 낸 사고였다.

실행:  python funding.py 이뮨온시아
"""

import sys

import config
import verdict

# 런웨이가 이 아래면 1년 안에 조달이 필요하다고 본다.
RUNWAY_TIGHT = 18.0
RUNWAY_URGENT = 12.0


def _num(v):
    try:
        return float(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def _row(path: str, name: str) -> dict:
    f = config.DATA_DIR / path
    if not f.exists():
        return {}
    return next((r for r in config.read_csv(f) if r.get("종목명") == name), {})


def history(name: str) -> list[dict]:
    """최근 1년 자금조달을 시간순으로. [{일자, 종류, 금액억, 용도}]

    공시가 낱개로 흩어져 있으면 '계속 끌어오고 있다' 는 흐름이 안 보인다.
    로보티즈는 1,000억 → 1,441억 → 2,099억 으로 키워 잡았는데 화면에서는
    별개 세 줄이었다.
    """
    out = []
    f = config.DATA_DIR / f"deepdive_{name}.csv"
    if not f.exists():
        return out
    # 제목만으로 맞추면 안 된다. 2024년 유상증자가 '최근 1년' 목록에 딸려
    # 왔다 — 제목이 같아서다. 날짜도 같이 본다.
    from datetime import date, timedelta
    cut = (date.today() - timedelta(days=verdict.WITHIN_DAYS)).strftime("%Y%m%d")
    keep = {core for _d, core in verdict.recent_raises(name)}
    seen = set()
    for r in config.read_csv(f):
        title = (r.get("제목") or "")
        core = title.split("]")[-1].strip()
        if core not in keep or core in seen or (r.get("일자") or "") < cut:
            continue
        seen.add(core)
        fact = r.get("사건") or ""
        amt = None
        import re
        m = re.search(r"([\d,]+)억", fact)
        if m:
            amt = float(m.group(1).replace(",", ""))
        use = ""
        m2 = re.search(r"주용도\s*([^\s·]+)", fact)
        if m2:
            use = m2.group(1)
        out.append({"일자": r.get("일자", ""), "종류": core[:24],
                    "금액억": amt, "용도": use})
    return sorted(out, key=lambda x: x["일자"])


def pressure(name: str) -> tuple[str, str]:
    """(등급, 한 줄). 판단할 자료가 없으면 ('', '').

    등급은 화면 색과 이어진다 — 주의/경고.
    """
    rep = _row("report.csv", name)
    dil = _row("dilution.csv", name)
    runway = _num(rep.get("런웨이"))
    cf = _num(rep.get("영업CF억"))
    raises = history(name)
    dilute = _num(dil.get("누적희석%"))
    lifeline = _num(dil.get("연명성비중%"))

    bits = []
    if runway is not None:
        bits.append(f"현금 {runway:.0f}개월치")
    elif cf is not None and cf > 0:
        bits.append("영업으로 현금이 들어옴")

    if raises:
        amt = sum(x["금액억"] or 0 for x in raises)
        bits.append(f"1년간 조달 {len(raises)}건"
                    + (f" {amt:,.0f}억" if amt else ""))
    if dilute:
        bits.append(f"누적 희석 {dilute:.1f}%")
    if not bits:
        return "", ""

    line = " · ".join(bits)

    # 판정 — 현금이 마르는데 이미 여러 번 끌어왔으면 또 할 가능성이 높다.
    if runway is not None and runway <= RUNWAY_URGENT:
        return "경고", f"{line} → 1년 안에 추가 조달이 필요해 보입니다"
    if runway is not None and runway <= RUNWAY_TIGHT:
        return "주의", f"{line} → 조달 압박이 있습니다"
    # 연명성이 높아도 영업으로 현금이 들어오는 회사면 압박이 아니다.
    # 처음에는 그것만 보고 로보티즈·코렌텍 같은 흑자 회사에 '주의' 를 붙였다.
    burning = runway is not None or (cf is not None and cf < 0)
    if burning and raises and lifeline is not None and lifeline >= 70:
        return "주의", f"{line} → 끌어온 돈의 {lifeline:.0f}%가 버티는 데 쓰였습니다"
    return "", line


def main() -> None:
    names = sys.argv[1:] or [r["종목명"] for r in config.read_csv(
        config.DATA_DIR / "report.csv")]
    for n in names:
        tone, line = pressure(n)
        if not line:
            continue
        print(f"{'[' + tone + ']' if tone else '     ':<6} {n:<14} {line}")
        for h in history(n):
            amt = f"{h['금액억']:,.0f}억" if h["금액억"] else "-"
            print(f"         {h['일자']}  {h['종류'][:26]:<28}{amt:>10}"
                  + (f"  {h['용도']}" if h["용도"] else ""))


if __name__ == "__main__":
    main()
