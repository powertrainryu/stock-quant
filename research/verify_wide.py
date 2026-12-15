"""감지기 검증 확대판(10-29) — verify_detector.py 의 두 한계를 메운다.

  위험군  예전: 지금 위험 공시가 뜬 종목 40개 → 이번: KIND 상장폐지 현황에서 '부실 사유'로
          실제 폐지된 코스피·코스닥 회사 전부(2021~). 합병·스팩·이전상장·자진폐지·코넥스는 뺀다.
  대조군  예전: 내 관심 종목(대형주 섞임 → 오탐률이 실제보다 낮게 나옴) → 이번: 위험군 각 회사의
          **판정 시점에, 같은 시장·비슷한 시총(0.7~1.4배)이었고 지금도 상장돼 있는** 회사를 하나씩 짝지음.
          시총은 그날의 KRX 값(11-11 부터 KRX Open API — krx_open.py). '작은 회사라서 걸린 것' 과 '망할 회사라서 걸린 것' 을 가른다.
  판정    verify_detector 와 똑같이: 상폐 사유 첫 공시일 180일 전 시점까지의 공시(+재무)로 점수 > 0 이면 탐지.
          대조군도 짝지은 위험군과 **같은 날짜**에 판정한다(미래 정보 없음).

~/.side/app 에서:  python research/verify_wide.py [--limit N]
결과: DATA_DIR/verify_wide.csv (한 줄 = 위험군 1 + 짝 대조군 1), kind_delisted.csv(받은 목록)
"""
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path.home() / ".side/app"))
import requests

import config
import verify_detector as vd
import krx_open                 # KRX Open API(11-11 승인) — 시총·종목 이름

OUT = config.DATA_DIR / "verify_wide.csv"
KIND_CSV = config.DATA_DIR / "kind_delisted.csv"
FROM = "2021-01-01"
BAD = ("감사의견", "계속성", "투명성", "자본잠식", "매출액", "시가총액", "해산", "파산", "부도", "거래량",
       "사외이사", "불성실", "횡령", "배임", "상장적격성", "최종부도", "은행거래정지")
NOT_BAD = ("합병", "스팩", "이전상장", "완전자회사", "신청", "지정자문인", "상장예비심사", "존속기간",
           "유가증권시장 상장", "코스닥시장 상장", "지주회사")
PROXY = {"https": "http://127.0.0.1:8118", "http": "http://127.0.0.1:8118"}

# verify_detector 의 history·financial_signal 은 네트워크 오류를 삼키고 '공시 0건'·'재무 없음' 으로 넘긴다.
# 출구 터널이 깜빡이는 밤(10-29)에 그대로 돌리면 폐지 회사가 '놓침'·'사유일 못 찾음' 으로 잘못 세진다.
# → 그 모듈의 requests.get 을 재시도판으로 바꾸고, 끝내 실패하면 표시를 남겨 그 쌍을 '조회 실패' 로 뺀다.
NET_FAIL = [False]
_get = config.session().get        # 10-31: 연결을 다시 써서 출구 터널에 채널이 쌓이지 않게


def _retry_get(*a, **k):
    for n in range(5):
        try:
            return _get(*a, **k)
        except requests.RequestException:
            time.sleep(10 * (n + 1))
    NET_FAIL[0] = True
    raise requests.ConnectionError("5번 재시도 실패")


vd.requests.get = _retry_get


def kind_list() -> list[dict]:
    r = requests.post("https://kind.krx.co.kr/investwarn/delcompany.do", proxies=PROXY, timeout=60,
                      headers={"User-Agent": "Mozilla/5.0"},
                      data={"method": "searchDelCompanySub", "currentPageSize": "5000", "pageIndex": "1",
                            "orderMode": "1", "orderStat": "D", "fromDate": FROM,
                            "toDate": datetime.now().strftime("%Y-%m-%d")})
    r.raise_for_status()
    out = []
    for tr in re.findall(r"<tr[^>]*>(.*?)</tr>", r.text, re.S):
        tds = re.findall(r"<td[^>]*>(.*?)</td>", tr, re.S)
        if len(tds) < 4:
            continue
        mk = re.search(r"alt='(코스닥|유가증권|코넥스)'", tds[1])
        clean = lambda s: re.sub(r"<[^>]+>|\s+", " ", s).strip()
        out.append({"회사명": clean(tds[1]), "시장": mk.group(1) if mk else "", "폐지일": clean(tds[2]),
                    "사유": clean(tds[3])})
    if len(out) < 100:
        raise SystemExit(f"KIND 목록이 {len(out)}건뿐 — 페이지 형식이 바뀐 듯. 중단")
    config.write_csv(KIND_CSV, out)
    return out


def is_bad(r: dict) -> bool:
    s = r["사유"]
    if "해산" in s and "파산" not in s:      # 해산 사유 = 대개 흡수합병(한일현대시멘트). 파산만 부실로 본다
        return False
    return r["시장"] in ("코스닥", "유가증권") and any(w in s for w in BAD) and not any(w in s for w in NOT_BAD)


_caps: dict[str, dict] = {}


def caps_on(day: str) -> dict:
    """그날(가까운 영업일)의 {종목코드: (시장, 시총)}.
    11-11 부터 KRX Open API(공식 창구, krx_open) — pykrx 의 KDM 자동 로그인은 10-31 이용 제한으로 끊었다."""
    if day not in _caps:
        _caps[day] = krx_open.caps_on(day)
    return _caps[day]


_names: dict[str, dict] = {}


def _ticker_by_name(name: str, day: str) -> str:
    """DART 에 종목코드가 지워진 폐지 회사 — 그날 KRX 종목 이름으로 코드를 찾는다(krx_open)."""
    if day not in _names:
        _names[day] = krx_open.names_on(day)
    return _names[day].get(name.replace(" ", ""), "")


def judge(name: str, cc: str, cutoff: str) -> dict | None:
    """cutoff 시점까지 알 수 있던 공시+재무로 점수. 조회가 끝내 실패하면 None."""
    NET_FAIL[0] = False
    end = datetime.strptime(cutoff, "%Y%m%d")
    items = vd.history(cc, (end - timedelta(days=365 * vd.HISTORY_YEARS)).strftime("%Y%m%d"), cutoff)
    if not items:
        return None
    s1, r1 = vd.score_before(items, cutoff)
    s2, r2 = vd.financial_signal(cc, cutoff)
    if NET_FAIL[0]:
        return None
    return {"공시점수": s1, "재무점수": s2, "공시탐지": s1 > 0, "탐지": s1 + s2 > 0,
            "근거": " · ".join((r1 + r2)[:6])}


def main() -> None:
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10 ** 6
    allrows = kind_list()
    bad = [r for r in allrows if r["폐지일"] >= FROM and is_bad(r)][:limit]
    print(f"KIND 폐지 {len(allrows)}건 중 부실 사유 코스피·코스닥 {len(bad)}건 ({FROM}~)")
    cc_by_name, cc_by_code = {}, {}
    for r in config.read_csv(config.DATA_DIR / "corp_codes.csv"):
        cc_by_name.setdefault(r["corp_name"].replace(" ", ""), r)
        cc_by_code[r["stock_code"]] = r
    # 폐지된 회사는 DART 대조표에서 종목코드가 지워져 상장사 목록(corp_codes.csv)에 없다 → 전체 회사 목록에서 이름으로.
    # 같은 이름이 여럿이면 쓰지 않는다(남의 회사를 붙이느니 빼는 쪽).
    import io, zipfile, collections
    import xml.etree.ElementTree as ET
    z = requests.get("https://opendart.fss.or.kr/api/corpCode.xml", params={"crtfc_key": config.get("DART_API_KEY")}, timeout=60)
    allc = collections.defaultdict(list)
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        for el in ET.fromstring(zf.read(zf.namelist()[0])).iter("list"):
            allc[(el.findtext("corp_name") or "").strip().replace(" ", "")].append(
                {"corp_code": el.findtext("corp_code").strip(), "corp_name": el.findtext("corp_name").strip(),
                 "stock_code": (el.findtext("stock_code") or "").strip()})
    for nm, lst in allc.items():
        if nm not in cc_by_name and len(lst) == 1:
            cc_by_name[nm] = lst[0]
    listed_now = krx_open.listed_now()
    case_codes = set()
    for r in bad:
        c = cc_by_name.get(r["회사명"].replace(" ", ""))
        if c:
            case_codes.add(c["stock_code"])
    used, out, skip = set(), [], {"DART 이름 없음": 0, "사유일 못 찾음": 0, "그날 시총 없음": 0, "짝 없음": 0}
    for i, r in enumerate(bad, 1):
        c = cc_by_name.get(r["회사명"].replace(" ", ""))
        if not c:
            skip["DART 이름 없음"] += 1; print(f"  · DART 이름 없음: {r['회사명']} ({r['폐지일']})")
            continue
        end = datetime.strptime(r["폐지일"], "%Y-%m-%d")
        NET_FAIL[0] = False
        items = vd.history(c["corp_code"], (end - timedelta(days=365 * vd.HISTORY_YEARS)).strftime("%Y%m%d"),
                           end.strftime("%Y%m%d"))
        trig = vd.trigger_date(items) if items else None
        if NET_FAIL[0]:
            skip["조회 실패"] = skip.get("조회 실패", 0) + 1; print(f"  · 조회 실패(네트워크): {r['회사명']}")
            continue
        if not trig:
            skip["사유일 못 찾음"] += 1; print(f"  · 사유일 못 찾음: {r['회사명']} ({r['폐지일']}, 공시 {len(items or [])}건) {r['사유'][:30]}")
            continue
        cutoff = (datetime.strptime(trig, "%Y%m%d") - timedelta(days=vd.LEAD_DAYS)).strftime("%Y%m%d")
        caps = caps_on(cutoff)
        code_c = c["stock_code"] or _ticker_by_name(r["회사명"], cutoff)
        me = caps.get(code_c)
        if not me:
            skip["그날 시총 없음"] += 1
            continue
        mk, cap = me
        pool = [(abs(v[1] / cap - 1), code) for code, v in caps.items()
                if v[0] == mk and 0.7 <= v[1] / cap <= 1.43 and code in listed_now and code not in case_codes
                and code not in used and code in cc_by_code and not re.search(r"스팩|리츠|SPAC", cc_by_code[code]["corp_name"])]
        if not pool:
            skip["짝 없음"] += 1
            continue
        a = judge(r["회사명"], c["corp_code"], cutoff)
        ctrl = None
        for _, code in sorted(pool)[:5]:            # 가까운 순으로 공시가 있는 회사를 찾는다
            ctrl = judge(cc_by_code[code]["corp_name"], cc_by_code[code]["corp_code"], cutoff)
            if ctrl:
                used.add(code)
                break
        if not a or not ctrl:
            skip["짝 없음"] += 1
            continue
        out.append({"폐지회사": r["회사명"], "시장": mk, "폐지일": r["폐지일"], "사유": r["사유"][:40],
                    "판정일": cutoff, "시총억": round(cap / 1e8), "폐지_탐지": a["탐지"], "폐지_공시탐지": a["공시탐지"],
                    "폐지_근거": a["근거"], "대조회사": cc_by_code[code]["corp_name"],
                    "대조시총억": round(caps[code][1] / 1e8), "대조_탐지": ctrl["탐지"],
                    "대조_공시탐지": ctrl["공시탐지"], "대조_근거": ctrl["근거"]})
        print(f"  [{i}/{len(bad)}] {r['회사명'][:10]:<12} {'탐지' if a['탐지'] else '놓침'}  "
              f"| 대조 {cc_by_code[code]['corp_name'][:10]:<12} {'오탐' if ctrl['탐지'] else '통과'}", flush=True)
        if len(out) % 20 == 0:
            config.write_csv(OUT, out)
    config.write_csv(OUT, out)
    n = len(out)
    if not n:
        raise SystemExit(f"짝지은 표본 0건 · 건너뜀 {skip}")
    pct = lambda k: sum(1 for x in out if x[k]) / n * 100
    print(f"\n{'=' * 64}\n  짝 {n}쌍 (건너뜀 {skip})")
    for label, a, b in (("공시 단독", "폐지_공시탐지", "대조_공시탐지"), ("공시+재무", "폐지_탐지", "대조_탐지")):
        print(f"  {label:<8} 민감도 {pct(a):5.1f}%  오탐률 {pct(b):5.1f}%  변별력 {pct(a) - pct(b):5.1f}%p")
    print(f"{'=' * 64}\n저장 → {OUT}")


if __name__ == "__main__":
    main()
