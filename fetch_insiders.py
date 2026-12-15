"""임원·주요주주 지분 변동을 받아 저장한다.

두 종류를 함께 본다.
  임원매매   임원·주요주주 특정증권등 소유상황보고 (elestock)
  대량보유   5% 이상 보유자의 지분 변동     (majorstock)

이 데이터가 다른 지표와 다른 점은 '회사를 가장 잘 아는 사람이 자기 돈으로
무엇을 했는지'가 찍힌다는 것이다. 매수는 신호로 읽을 여지가 있으나,
매도는 세금·상속·자금 사정 등 이유가 다양해 그대로 해석하면 안 된다.

두 API 모두 기간 필터가 없어 전체 이력이 오므로 받아서 잘라 쓴다.

실행:  python fetch_insiders.py [일수]
       python fetch_insiders.py 365

※ 더는 쓰지 않는다. insiders.py 가 같은 insiders.csv 에 훨씬 많은 칸을 쓴다
  (변동일·방법·단가·주가위치%·고점권매도·저점권매수). 이쪽을 나중에 돌리면
  그 칸들이 사라지고, 화면의 '고점권 내부자 매도' 경고가 조용히 없어진다.
  손으로 원자료만 훑고 싶을 때만 쓰고, 자동 실행에는 절대 넣지 말 것.
"""

import sys
import time
from datetime import date, timedelta

import requests

import config
import universe

BASE = "https://opendart.fss.or.kr/api"


def to_int(text: str) -> int | None:
    text = (text or "").replace(",", "").strip()
    if not text or text == "-":
        return None
    try:
        return int(text)
    except ValueError:
        return None


def call(endpoint: str, corp_code: str) -> list[dict]:
    res = config.session().get(f"{BASE}/{endpoint}.json", timeout=20,
                       params={"crtfc_key": config.get("DART_API_KEY"), "corp_code": corp_code})
    res.raise_for_status()
    body = res.json()
    if body.get("status") == "013":  # 조회 결과 없음
        return []
    if body.get("status") != "000":
        raise RuntimeError(f"DART 오류({endpoint}): {body.get('message')}")
    return body.get("list", [])


def main() -> None:
    days = int(sys.argv[1]) if len(sys.argv) > 1 else 365
    cutoff = (date.today() - timedelta(days=days)).isoformat()

    matched, _, _ = universe.resolve()
    rows = []

    print(f"{cutoff} 이후 지분 변동 수집 ({len(matched)}종목)")
    for i, corp in enumerate(matched, 1):
        name, code = corp["corp_name"], corp["stock_code"]
        found = 0

        for item in call("elestock", corp["corp_code"]):
            if item.get("rcept_dt", "") < cutoff:
                continue
            change = to_int(item.get("sp_stock_lmp_irds_cnt"))
            if not change:  # 변동 없는 단순 보고는 제외
                continue
            rows.append({
                "보고일": item["rcept_dt"], "종목코드": code, "종목명": name,
                "구분": "임원매매",
                "보고자": item.get("repror", ""),
                "직위": item.get("isu_exctv_ofcps", "") or item.get("isu_main_shrholdr", ""),
                "등기여부": item.get("isu_exctv_rgist_at", ""),
                "방향": "매수" if change > 0 else "매도",
                "변동주식수": change,
                "보유주식수": to_int(item.get("sp_stock_lmp_cnt")),
                "보유비율%": item.get("sp_stock_lmp_rate", ""),
                "사유": "",
            })
            found += 1

        for item in call("majorstock", corp["corp_code"]):
            if item.get("rcept_dt", "") < cutoff:
                continue
            change = to_int(item.get("stkqy_irds"))
            if not change:
                continue
            rows.append({
                "보고일": item["rcept_dt"], "종목코드": code, "종목명": name,
                "구분": "대량보유",
                "보고자": item.get("repror", ""),
                "직위": item.get("report_tp", ""),
                "등기여부": "",
                "방향": "매수" if change > 0 else "매도",
                "변동주식수": change,
                "보유주식수": to_int(item.get("stkqy")),
                "보유비율%": item.get("stkrt", ""),
                "사유": (item.get("report_resn") or "").strip(),
            })
            found += 1

        print(f"  [{i:2}/{len(matched)}] {name:<16} {found:>3}건")
        time.sleep(0.1)

    if not rows:
        sys.exit("기간 내 지분 변동이 없습니다.")

    rows.sort(key=lambda r: r["보고일"], reverse=True)

    out = config.DATA_DIR / "insiders.csv"
    config.write_csv(out, rows)

    buys = [r for r in rows if r["방향"] == "매수"]
    print(f"\n총 {len(rows)}건 (매수 {len(buys)} / 매도 {len(rows) - len(buys)}) → {out}")

    print("\n최근 임원 매수 10건")
    print(f'{"보고일":<12}{"종목명":<16}{"보고자":<12}{"직위":<10}{"변동주식수":>12}')
    print("─" * 64)
    for r in [r for r in buys if r["구분"] == "임원매매"][:10]:
        print(f'{r["보고일"]:<12}{r["종목명"]:<16}{r["보고자"][:10]:<12}{r["직위"][:8]:<10}{r["변동주식수"]:>12,}')


if __name__ == "__main__":
    main()
