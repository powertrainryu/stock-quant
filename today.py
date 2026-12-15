"""오늘 크게 움직인 종목 — 진짜와 위험한 것을 가려낸다.

'핫이슈 따라가기'가 아니다. 공시가 뜨고 주가가 오른 뒤에 보는 것이므로
매수 타이밍으로는 이미 늦었다. 이 화면의 쓸모는 다른 데 있다.

  1. 급등 종목 중 재무가 이미 무너진 것을 걸러낸다
     — 남들이 달려들 때 피할 수 있다. 셀리버리도 상폐 직전에 급등이 있었다
  2. 관심 종목 후보를 찾는다
  3. 오늘 시장에 무슨 일이 있었는지 파악한다

각 종목에 대해 세 가지를 붙인다.
  공시   오늘 공시가 있었나, 무슨 내용인가 (본문에서 사실 추출)
  위험   risk_scan 에 걸린 종목인가
  재무   market_scan 의 적자·부채·PBR

급등 이유가 공시가 아닌 경우가 더 많다(테마·수급·소문).
그때는 '공시 없음'으로 나오며, 그것도 하나의 정보다.

실행:  python today.py
"""

import csv
import time
from collections import defaultdict
from datetime import date, timedelta

import requests

import config
import disclosure
import news
import quotes
import risk_scan as rs

DART_LIST = "https://opendart.fss.or.kr/api/list.json"
RANK_PATH = "/uapi/domestic-stock/v1/ranking/fluctuation"
TOP_N = 25
DEEP_N = 15        # 이유 분석(뉴스·공시 본문)까지 하는 상위 종목 수.
                   # 전 종목에 하면 갱신 주기(5분) 안에 안 끝난다.


def num(v, cast=float):
    try:
        return cast(str(v).replace(",", "")) if v not in ("", None, "-") else None
    except (TypeError, ValueError):
        return None


def movers(tok: str, direction: str = "up") -> list[dict]:
    """등락률 상위/하위. 한 번의 호출로 30건이 온다."""
    key, secret = config.get("KIS_APP_KEY"), config.get("KIS_APP_SECRET")
    try:
        r = config.session().get(
            quotes.base_url() + RANK_PATH, timeout=20,
            headers={"authorization": f"Bearer {tok}", "appkey": key,
                     "appsecret": secret, "tr_id": "FHPST01700000", "custtype": "P"},
            params={
                "fid_cond_mrkt_div_code": "J",
                "fid_cond_scr_div_code": "20170",
                "fid_input_iscd": "0000",                      # 전체
                "fid_rank_sort_cls_code": "0" if direction == "up" else "1",
                "fid_input_cnt_1": "0", "fid_prc_cls_code": "0",
                "fid_input_price_1": "", "fid_input_price_2": "",
                "fid_vol_cnt": "", "fid_trgt_cls_code": "0",
                "fid_trgt_exls_cls_code": "0", "fid_div_cls_code": "0",
                "fid_rsfl_rate1": "", "fid_rsfl_rate2": "",
            })
        rows = (r.json() or {}).get("output") or []
    except Exception as e:
        print(f"  순위 조회 실패({direction}): {type(e).__name__}")
        return []

    out = []
    for x in rows:
        code = (x.get("stck_shrn_iscd") or "").strip()
        if not code:
            continue
        out.append({
            "종목코드": code,
            "종목명": (x.get("hts_kor_isnm") or "").strip(),
            "현재가": num(x.get("stck_prpr"), int),
            "등락률": num(x.get("prdy_ctrt")),
            "거래량": num(x.get("acml_vol"), int),
            "방향": direction,
        })
    return out


def today_disclosures(days: int = 1) -> dict[str, list[dict]]:
    """오늘(또는 최근 N일) 공시를 종목코드로 묶는다.

    이름으로 묶으면 안 된다 — DART 등록명과 시세 표시명이 달라서
    ('NAVER' vs '네이버', 'THE E&M' 등) 대부분 매칭에 실패한다.
    DART 응답에 stock_code 가 있으므로 그걸 쓴다."""
    end = date.today()
    bgn = end - timedelta(days=days)
    out = defaultdict(list)
    for cls in ("Y", "K"):
        page = 1
        while True:
            try:
                body = config.session().get(DART_LIST, timeout=30, params={
                    "crtfc_key": config.get("DART_API_KEY"),
                    "bgn_de": bgn.strftime("%Y%m%d"), "end_de": end.strftime("%Y%m%d"),
                    "corp_cls": cls, "page_no": page, "page_count": 100,
                }).json()
            except Exception:
                break
            if body.get("status") != "000":
                break
            for it in body.get("list", []):
                code = (it.get("stock_code") or "").strip()
                if code:
                    out[code].append(it)
            if page >= body.get("total_page", 1):
                break
            page += 1
            time.sleep(0.05)
    return out


def load_csv(name: str, key: str) -> dict[str, dict]:
    path = config.DATA_DIR / name
    if not path.exists():
        return {}
    with path.open(encoding="utf-8-sig") as f:
        return {r[key]: r for r in csv.DictReader(f) if r.get(key)}


def explain(row: dict) -> dict:
    """왜 움직였나 — 공시 본문과 뉴스에서 근거를 찾는다.

    급등 이유가 공시인 경우는 오히려 적다. 대부분 테마·수급·소문이고
    그건 뉴스에만 남는다. 둘 다 없으면 '이유 불명'으로 두고 추측하지 않는다.
    """
    out = {"이유": [], "출처": ""}

    # 1) 공시가 있으면 본문에서 사실을 뽑는다
    for d in (row.get("공시") or [])[:2]:
        rc, title = d.get("접수번호", ""), d.get("제목", "")
        if not rc:
            continue
        try:
            facts = disclosure.facts(disclosure.fetch_text(rc), title)
        except Exception:
            facts = {}
        bits = []
        if facts.get("사건"):
            bits.append(facts["사건"])
        # 정기보고서면 좋은지 나쁜지까지 붙인다. 보유·관심 탭에서는 붙는데
        # 여기서만 숫자만 나오면, 같은 공시가 화면마다 다르게 보인다.
        if facts.get("정기보고서"):
            import deepdive as _dd
            note, _tone, verdict = _dd.periodic_view(
                row.get("종목코드", ""), title, facts["정기보고서"])
            if note:
                bits.append(note)
            if verdict:
                bits.append(f"→ {verdict}")
        for m in (facts.get("금액문장") or [])[:1]:
            bits.append(f'[{m["성격"]}] {" / ".join(m["금액"][:2])}')
        if facts.get("자본잠식률%") is not None:
            bits.append(f'자본잠식률 {facts["자본잠식률%"]}%')
        # 반환 조건이 붙은 계약이면 그 조항을 그대로 보여 준다.
        # ('확인 필요' 라고만 적으면 읽는 사람이 원문을 열어야 한다)
        ret = str(facts.get("반환의무") or "")
        if ret.startswith("조건 있음"):
            bits.append(ret[:60])
        out["이유"].append({
            "종류": "공시", "제목": title[:70],
            # 날짜를 담아 둔다. 없으면 화면에서 공시·뉴스를 최신순으로 못 섞는다.
            "일자": (d.get("일자") or "").strip(),
            "설명": " · ".join(bits)[:120],
            "링크": f"https://dart.fss.or.kr/dsaf001/main.do?rcpNo={rc}",
        })

    # 2) 뉴스 — 오늘 왜 움직였는지는 대개 여기 있다
    # 이름이 짧으면 다른 단어에 섞인다('알트' → '알트코인').
    # 검색어에 '주가'를 붙여 종목 기사로 좁힌다.
    nm = row["종목명"]
    query = f"{nm} 주가" if len(nm) <= 3 else nm
    try:
        arts = news.search(query, days=3)[:3]
        arts = [a for a in arts if nm in a["제목"]] or arts[:2]
    except Exception:
        arts = []
    for a in arts:
        out["이유"].append({
            "종류": "뉴스", "제목": a["제목"][:70],
            "일자": (a.get("일자") or "").replace("-", ""),
            "설명": f'{a["언론사"]} · {a["일자"]}' + (f' · {a["단서"]}' if a.get("단서") else ""),
            "링크": a.get("링크", ""),
        })

    # 공시·뉴스를 섞어 최신순으로. 종류별로 묶으면 오래된 공시가 오늘 뉴스보다
    # 위에 오게 된다.
    out["이유"].sort(key=lambda x: x.get("일자") or "", reverse=True)

    if not out["이유"]:
        out["출처"] = "이유 불명 — 공시·뉴스 모두 없음"
    return out


def analyze() -> list[dict]:
    tok = quotes.token()
    if not tok:
        print("KIS 토큰을 못 받았습니다.")
        return []

    ups = [m for m in movers(tok, "up") if (m["등락률"] or 0) > 0][:TOP_N]
    time.sleep(1.0)
    downs = [m for m in movers(tok, "down") if (m["등락률"] or 0) < 0][:TOP_N]
    disc = today_disclosures()
    risk = load_csv("risk_scan.csv", "종목명")
    # 연도를 박아 두면 해가 바뀐 뒤 옛 재무만 본다.
    _ms = config.latest_yearly("market_scan")
    fin = load_csv(_ms.name, "종목코드") if _ms else {}

    # market_scan 은 '발굴' 도구라 시총 500억·거래대금 5억 미만을 걸러낸다.
    # 그런데 오늘 급등한 종목은 대부분 그 아래 소형주다 — 41종목 중 27건이
    # 재무 없이 나왔다. 이 화면의 목적은 '급등주 중 재무가 무너진 것 걸러내기'
    # 인데, 정작 그 대상이 빈칸인 셈이었다.
    # DART 다중회사 조회는 100종목이 한 번이라 부족한 것만 따로 받아도 싸다.
    missing = [m["종목코드"] for m in ups + downs if m["종목코드"] not in fin]
    if missing:
        try:
            import market_scan as ms
            code2corp = {r["stock_code"]: r["corp_code"]
                         for r in config.read_csv(config.DATA_DIR / "corp_codes.csv")
                         if r.get("stock_code")}
            want = {code2corp[c]: c for c in missing if c in code2corp}
            if want:
                got = ms.financials(list(want), config.last_fiscal_year())
                for cc, f in got.items():
                    eq = f.get("자본총계")
                    op = f.get("영업이익")
                    debt = f.get("부채총계")
                    fin[want[cc]] = {
                        "적자": str(bool(op is not None and op < 0)),
                        "자본잠식": str(bool(eq is not None and eq <= 0)),
                        "부채비율%": (round(debt / eq * 100, 1)
                                   if (debt and eq and eq > 0) else ""),
                        "PBR": "", "시총억": "",
                    }
                print(f"  급등락 종목 {len(got)}건 재무 추가 조회")
        except Exception as e:
            print(f"  급등락 재무 추가 조회 실패 — {type(e).__name__}")

    rows = []
    for m in ups + downs:
        name, code = m["종목명"], m["종목코드"]
        # 공시 — 위험 신호가 있는 것만 골라낸다
        mine = disc.get(code, [])
        titles, flagged = [], []
        for d in mine:
            t = (d.get("report_nm") or "").strip()
            if rs.is_amendment(t):
                continue
            titles.append({"제목": t, "접수번호": d.get("rcept_no", ""),
                           "일자": d.get("rcept_dt", "")})
            if rs.classify(t):
                flagged.append(t)

        rk = risk.get(name, {})
        f = fin.get(code, {})
        warn = []
        if rk:
            warn.append(f'공시위험 {rk.get("등급","")}')
        if str(f.get("자본잠식", "")).strip() == "True":
            warn.append("자본잠식")          # 가장 무거운 신호
        if f.get("적자") == "True":
            warn.append("적자")
        deb = num(f.get("부채비율%"))
        if deb and deb > 200:
            warn.append(f"부채 {deb:.0f}%")
        if not f:
            # 재무를 못 붙였으면 '깨끗하다'가 아니라 '모른다'다. 빈칸으로 두면
            # 위험한 종목이 안전해 보인다 — 급등 41종목 중 28건이 빈칸이었다.
            warn.append("재무 자료 없음 — 확인 안 됨")
        pbr = num(f.get("PBR"))

        rows.append({
            "종목코드": code, "종목명": name,
            "현재가": m["현재가"], "등락률": m["등락률"], "방향": m["방향"],
            "거래량": m["거래량"],
            "공시수": len(titles),
            "공시": titles[:4],
            "위험공시": flagged[:2],
            "경고": " · ".join(warn),
            "PBR": pbr,
            "시총억": num(f.get("시총억")),
        })

    # 상위 종목만 이유를 파고든다 (전체에 하면 갱신 주기를 넘긴다)
    deep = ([r for r in rows if r["방향"] == "up"][:DEEP_N]
            + [r for r in rows if r["방향"] == "down"][:8])
    for i, r in enumerate(deep, 1):
        r.update(explain(r))
        print(f'  이유 분석 [{i}/{len(deep)}] {r["종목명"]}')
        time.sleep(0.3)
    return rows


def save(rows: list[dict]) -> None:
    if not rows:
        return
    path = config.DATA_DIR / "today.csv"
    flat = [{**{k: v for k, v in r.items() if k != "이유"},
             "공시": " | ".join(t["제목"] for t in r["공시"]),
             "위험공시": " | ".join(r["위험공시"]),
             "이유": " | ".join(x["제목"] for x in (r.get("이유") or []))} for r in rows]
    config.write_csv(path, flat)
    # 대시보드가 공시 링크를 쓸 수 있게 원본도 남긴다
    import json
    (config.DATA_DIR / "today.json").write_text(
        json.dumps(rows, ensure_ascii=False), encoding="utf-8")
    print(f"{len(rows)}종목 저장 → {path}")


def main() -> None:
    rows = analyze()
    if not rows:
        print("데이터를 받지 못했습니다.")
        return
    save(rows)

    ups = [r for r in rows if r["방향"] == "up"]
    print(f'\n오늘 급등 상위 {len(ups)}종목\n')
    print(f'{"종목명":<16}{"등락%":>8}{"현재가":>10}{"공시":>5}  경고 / 공시내용')
    print("─" * 96)
    for r in ups[:20]:
        head = r["경고"] or ""
        if r["위험공시"]:
            head = (head + " · " if head else "") + r["위험공시"][0][:26]
        elif r["공시"]:
            head = (head + " · " if head else "") + r["공시"][0]["제목"][:26]
        elif not head:
            head = "공시 없음 (테마·수급으로 추정)"
        mark = "⚠ " if r["경고"] else "  "
        print(f'{mark}{r["종목명"][:13]:<14}{r["등락률"]:>8.2f}{r["현재가"]:>10,}'
              f'{r["공시수"]:>5}  {head[:44]}')

    risky = [r for r in ups if r["경고"]]
    print(f'\n급등 {len(ups)}종목 중 경고 있는 것 {len(risky)}건')
    if risky:
        print("  " + ", ".join(r["종목명"] for r in risky[:10]))
    print("\n급등 이유가 공시가 아닌 경우가 더 많다. 이미 오른 뒤이므로")
    print("매수 타이밍이 아니라 '피할 것 거르기·관심종목 발굴'로 쓸 것.")


if __name__ == "__main__":
    main()
