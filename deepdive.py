"""한 종목의 공시를 전수 조사한다.

키워드로 걸러서 보면 반드시 놓친다. 실제로 '투자판단·기술·임상·계약'만
필터링했다가 신규시설투자(공장 착공) 공시를 통째로 놓쳤다.
일부만 보고 내린 판단은 신뢰할 수 없으므로 여기서는 전부 받아서
정기·형식 공시만 제외하고 나머지는 본문까지 읽는다.

동작
  1. 기간 내 공시를 하나도 빠짐없이 받는다
  2. 형식적 공시(IR 개최·주주명부 폐쇄 등)만 제외 목록으로 분리한다
     — 제외한 것도 개수와 목록을 보여준다. 조용히 버리지 않는다
  3. 나머지는 본문을 받아 사건 성격과 핵심 수치를 뽑는다
  4. 시간순 타임라인으로 출력한다

실행:  python deepdive.py 펩트론 [년수]
"""

import sys
import time
from datetime import date, timedelta

import requests

import config
import disclosure
import universe

URL = "https://opendart.fss.or.kr/api/list.json"

# 내용이 없는 형식적 공시. 제외하되 목록은 남긴다.
ROUTINE = [
    "기업설명회(IR)개최", "주주명부폐쇄", "의결권대리행사권유", "주주총회소집공고",
    "주주총회소집결의", "정기주주총회결과", "임시주주총회결과", "사외이사의선임",
    "독립이사의선임", "주식등의대량보유상황보고", "임원ㆍ주요주주특정증권",
    "최대주주등소유주식변동신고서",
    "감사보고서제출", "연결감사보고서제출", "결산실적공시예고", "현금ㆍ현물배당",
    # 대기업집단이 공정거래법 때문에 내는 신고들. 분기마다 수십 건씩 쌓이는데
    # 투자 판단과는 상관이 없다. 이걸 '확인 필요'로 내보내니 진짜 볼 공시가
    # 그 사이에 묻혔다 — 686건 중 120건이 이 부류였다.
    "동일인등출자계열회사와의상품", "특수관계인과의내부거래", "특수관계인과의보험거래",
    "특수관계인에대한출자", "특수관계인에대한부동산임대", "특수관계인에대한자금",
    "대규모기업집단현황공시", "지급수단별", "주주총회집중일개최사유신고",
    "기업집단현황", "지속가능경영보고서",
]

# 본문까지 반드시 읽어야 하는 것들.
# 사업·반기·분기보고서는 오래도록 '내용 없는 형식 공시' 로 빼고 있었다.
# 정반대다 — 회사가 스스로 매출·이익·재무상태·연구개발비까지 다 적어 내는,
# 한 해 네 번뿐인 문서다. 알테오젠 26년 반기보고서가 화면에서 통째로
# 빠져 있던 이유가 이것이었다.
MATERIAL_HINTS = [
    "사업보고서", "반기보고서", "분기보고서",
    "투자판단", "단일판매", "공급계약", "신규시설투자", "타법인주식", "유상증자",
    "전환사채", "무상증자", "특허권", "소송", "횡령", "배임", "영업정지",
    "실적", "손익구조", "합병", "분할", "자산양수도", "주요사항보고서",
    "기술", "임상", "허가", "계약", "생산", "공장", "설비", "증설", "인수",
    # 아래는 본문에 표가 있어 뽑을 게 있는데도 '유형 미인식' 으로 나가던 것들
    "자기주식", "주식매수선택권", "발행결과", "발행실적", "해명", "조회공시",
]


def fetch_all(corp_code: str, bgn: str, end: str) -> list[dict]:
    out, page = [], 1
    while True:
        try:
            body = config.session().get(URL, timeout=30, params={
                "crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code,
                "bgn_de": bgn, "end_de": end, "page_no": page, "page_count": 100,
            }).json()
        except Exception as e:
            print(f"  페이지 {page} 실패 ({type(e).__name__})")
            return out
        if body.get("status") != "000":
            return out
        out.extend(body.get("list", []))
        if page >= body.get("total_page", 1):
            return out
        page += 1
        time.sleep(0.05)


def periodic_view(stock_code: str, report_nm: str, pr: dict | None = None):
    """정기보고서 한 건을 (전년 대비 한 줄, 톤, 판단 한마디) 로 돌려준다.

    숫자만 적어 두면 읽는 사람이 좋은지 나쁜지를 또 따져야 한다. 그 판단을
    해 주는 게 이 도구가 하는 일이다.

    비교 기준
      보고서 본문의 요약재무정보는 칸마다 기간이 다르다 — 반기보고서라면
      첫 칸이 올해 6개월이고 그 옆은 작년 열두 달이다. 그대로 견주면 늘어난
      실적이 줄어든 것처럼 보인다. 그렇다고 우리 표의 매출YoY% 를 가져다
      붙일 수도 없다. 그 값은 '그 분기 3개월치' 를 견준 것인데 보고서 숫자는
      연초부터의 누적이라 서로 다른 것을 비교하게 된다.
      그래서 언제나 누적 대 누적으로만 견준다.

    판단 기준
      이익이 방향을 정하고 매출이 거든다. 적자 회사는 '줄었다/늘었다' 가
      아니라 '적자가 커졌나 작아졌나' 로 봐야 뜻이 통한다.
    """
    per = disclosure.period_of(report_nm)
    if not per or not pr:
        return "", "", ""

    # 자본이 0 이하면 다른 걸 볼 것도 없다.
    if (pr.get("자본총계") or 0) <= 0 and "자본총계" in pr:
        return "", "악재", "완전자본잠식 — 자본총계가 0 이하"

    base = None
    if stock_code:
        yy = int("20" + per[:2]) - 1
        if "연간" in per:
            path, cols = config.DATA_DIR / f"financials_{yy}.csv", ("매출액", "영업이익")
        elif "상반기" in per:
            path, cols = config.DATA_DIR / f"financials_{yy}_반기.csv", ("매출_누적", "영익_누적")
        else:
            path = config.DATA_DIR / f"financials_{yy}_{per.split()[1][0]}Q.csv"
            cols = ("매출_누적", "영익_누적")
        if path.exists():
            base = next((r for r in config.read_csv(path)
                         if str(r.get("종목코드", "")).zfill(6) == str(stock_code).zfill(6)), None)

    def was(col):
        try:
            return float((base or {}).get(col) or "")
        except ValueError:
            return None

    now_s, now_o = pr.get("매출액"), pr.get("영업이익")
    old_s, old_o = (was(cols[0]), was(cols[1])) if base else (None, None)

    bits, moves = [], {}
    for label, now, old in (("매출", now_s, old_s), ("영업이익", now_o, old_o)):
        if now is None or old is None or old == 0:
            continue
        if old < 0 <= now:
            bits.append(f"{label} 흑자 전환"); moves[label] = +2
        elif now < 0 <= old:
            bits.append(f"{label} 적자 전환"); moves[label] = -2
        elif now < 0 and old < 0:
            grew = abs(now) > abs(old)
            bits.append(f"{label} 적자 {'확대' if grew else '축소'} "
                        f"{abs(now) / 1e8:,.0f}억")
            moves[label] = -1 if grew else +1
        else:
            bits.append(f"{label} {(now - old) / abs(old) * 100:+.0f}%")
            moves[label] = 1 if now > old else -1
    note = ("전년 같은 기간 대비 " + " · ".join(bits)) if bits else ""

    # 비교할 자료가 없으면 지금 상태만으로 말한다.
    o = moves.get("영업이익")
    if o is None:
        if now_o is None:
            return note, "", ""
        return note, ("주의" if now_o < 0 else "참고"), ("영업적자" if now_o < 0 else "")

    sgn = moves.get("매출", 0)
    if o >= 2:
        return note, "호재", "흑자 전환"
    if o <= -2:
        return note, "악재", "적자 전환"
    if o > 0 and sgn >= 0:
        return note, "호재", "적자 축소" if (now_o or 0) < 0 else "매출·이익 함께 개선"
    if o < 0 and sgn <= 0:
        return note, "악재", "적자 확대" if (now_o or 0) < 0 else "매출·이익 함께 악화"
    # 적자 회사에 '이익이 줄었다' 고 쓰면 뜻이 안 통한다. 적자가 커진 것이다.
    if o < 0:
        return note, "주의", ("매출은 늘었지만 적자가 커짐" if (now_o or 0) < 0
                             else "매출은 늘었지만 이익이 줄어듦")
    return note, "주의", ("매출은 줄었지만 적자가 작아짐" if (now_o or 0) < 0
                         else "이익은 늘었지만 매출이 줄어듦")


def is_routine(title: str) -> bool:
    return any(r in title for r in ROUTINE)


def is_material(title: str) -> bool:
    return any(h in title for h in MATERIAL_HINTS)


def main() -> None:
    if len(sys.argv) < 2:
        sys.exit(__doc__)
    run(sys.argv[1], int(sys.argv[2]) if len(sys.argv) > 2 else 3)


def run(name: str, years: int = 3) -> None:
    """한 종목의 공시를 전수조사한다.

    다른 스크립트에서도 부를 수 있게 main() 에서 떼어 놨다 — 새로 담은 종목은
    자동으로 한 번 돌려 줘야 그 뒤로 증분 갱신이 가능하다.
    """
    matched, _, _ = universe.resolve()
    corp = next((c for c in matched if c["corp_name"] == name), None)
    if not corp:
        raise SystemExit(f"{name} 을(를) universe.txt 에서 찾지 못했습니다.")

    end = date.today()
    bgn = end - timedelta(days=365 * years)
    items = fetch_all(corp["corp_code"], bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d"))
    items.sort(key=lambda d: d.get("rcept_dt", ""))

    routine = [d for d in items if is_routine(d["report_nm"])]
    rest = [d for d in items if not is_routine(d["report_nm"])]
    material = [d for d in rest if is_material(d["report_nm"])]
    other = [d for d in rest if not is_material(d["report_nm"])]

    print(f"\n{'='*74}\n  {name} · {bgn} ~ {end}\n{'='*74}")
    print(f"  전체 {len(items)}건 = 본문분석 {len(material)} + 기타 {len(other)} + 형식 {len(routine)}\n")

    rows = []
    print(f"── 본문까지 읽은 공시 {len(material)}건 (시간순)\n")
    for i, d in enumerate(material, 1):
        title = d["report_nm"].strip()
        print(f'[{d["rcept_dt"]}] {title[:66]}')
        try:
            text = disclosure.fetch_text(d["rcept_no"])
            f = disclosure.facts(text, title)
        except Exception as e:
            print(f'    (원문 조회 실패: {type(e).__name__})\n')
            rows.append({"일자": d["rcept_dt"], "제목": title, "사건": "",
                         "요약": "본문 아직 없음 — 다음 수집 때 다시 시도", "톤": ""})
            continue

        real_title = f.get("제목", "")
        if real_title and real_title[:20] not in title:
            print(f'    ※ 공시 내 제목: {real_title}')
        if f.get("사건"):
            print(f'    ▶ {f["사건"]}')
        for m in f.get("금액문장", [])[:2]:
            print(f'    [{m["성격"]}] {" / ".join(m["금액"])}')
            print(f'        {m["문장"][:150]}')
        if f.get("반환의무"):
            print(f'    반환의무: {f["반환의무"][:90]}')
        if f.get("자본잠식률%") is not None:
            print(f'    자본잠식률 {f["자본잠식률%"]}%  (감사의견 {f.get("감사의견","-")})')
        if not any(k in f for k in ("사건", "금액문장", "자본잠식률%")):
            print(f'    (자동 추출 없음 — 원문 확인 필요)')
        print(f'    https://dart.fss.or.kr/dsaf001/main.do?rcpNo={d["rcept_no"]}\n')

        # 정기보고서는 본문 표가 기간이 뒤섞여 있어 그 자리에서 비교가 안 된다.
        # 같은 기간끼리 견준 값을 옆에 적어 준다.
        extra, tone, verdict = "", "", ""
        if f.get("정기보고서"):
            extra, tone, verdict = periodic_view(
                corp.get("stock_code", ""), title, f.get("정기보고서"))
            if extra or verdict:
                print(f'    {extra}{"  →  " + verdict if verdict else ""}')
        rows.append({
            "일자": d["rcept_dt"], "제목": real_title or title,
            "사건": f.get("사건", ""),
            "요약": (f.get("정정내용", "")
                    or (" · ".join(x for x in (f.get("요약", ""), extra,
                                               f"→ {verdict}" if verdict else "") if x))
                    or " | ".join(" ".join(m["금액"]) for m in f.get("금액문장", [])[:2])),
            "톤": tone,
            "반환의무": str(f.get("반환의무", ""))[:60],
            "링크": f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={d["rcept_no"]}',
        })
        time.sleep(0.1)

    if other:
        # 유형이 안 잡힌 것도 CSV 에 넣는다. 터미널에만 찍고 빼면 대시보드에서
        # 통째로 사라지는데, 하필 여기에 중요한 게 섞인다
        # (알테오젠 '유가증권시장 이전상장 추진 잠정 유보'가 이 칸에 있었다).
        print(f"── 본문 미분석 {len(other)}건 (유형이 안 잡힌 것 — 눈으로 확인 필요)\n")
        for d in other:
            title = d["report_nm"].strip()
            print(f'  {d["rcept_dt"]}  {title[:64]}')
            # 제목만으로 뜻이 잡히는 공시까지 '유형 미인식' 을 덧씌우고 있었다.
            # 화면에는 설명이 멀쩡히 나오는데 그 옆에 '원문 확인 필요' 가
            # 같이 붙어, 볼 필요 없는 것까지 봐야 할 것처럼 보였다.
            # 여기까지 온 공시도 본문은 읽어 본다. 제목만으로 뜻을 아는 것과
            # '무슨 일이 얼마짜리로 일어났는지' 아는 것은 다르다. 원문을 보라고
            # 떠넘기는 대신, 표에서 누가·얼마·무엇을 뽑아 적는다.
            import explain as _ex
            fact = ""
            try:
                fact = (disclosure.facts(disclosure.fetch_text(d["rcept_no"]),
                                         title) or {}).get("사건", "")
            except Exception:
                fact = ""
            known = bool(fact) or bool((_ex.explain(title) or {}).get("뜻"))
            if fact:
                print(f'  {d["rcept_dt"]}  ▸ {fact[:70]}')
            rows.append({
                "일자": d["rcept_dt"], "제목": title, "사건": fact,
                "요약": "" if known else "본문에서 수치를 찾지 못했습니다",
                "톤": "",
                "반환의무": "",
                "링크": f'https://dart.fss.or.kr/dsaf001/main.do?rcpNo={d["rcept_no"]}',
            })
            time.sleep(0.05)
        print()
        rows.sort(key=lambda r: r["일자"])

    if routine:
        print(f"── 형식 공시 {len(routine)}건 (내용 없음, 제외)")
        seen = {}
        for d in routine:
            key = next((r for r in ROUTINE if r in d["report_nm"]), "기타")
            seen[key] = seen.get(key, 0) + 1
        print("  " + " · ".join(f"{k} {v}" for k, v in sorted(seen.items(), key=lambda x: -x[1])))

    if rows:
        out = config.DATA_DIR / f"deepdive_{name}.csv"
        config.write_csv(out, rows)
        print(f"\n저장 → {out}")


if __name__ == "__main__":
    main()
