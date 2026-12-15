"""부실(상장폐지) 탐지기 — 학습·검증용 자료 한 장으로 모으기.

누가 들어가나 (한 줄 = 회사 × 판정일)
  pos    verify_deep 의 부실 폐지 174곳 — 사유일(첫 상폐 사유 공시) 365/180/90일 전
  match  짝지은 '같은 시장·비슷한 시총·지금도 상장' 회사 — 같은 날 (가장 어려운 비교 상대)
  rand   그날 상장돼 있던 아무 회사 2곳(크기 무관, 이후 3년 안에 부실 폐지된 회사는 뺌) — 현실의 헛경보율

무엇을 재나 (전부 판정일 '전에' 공개돼 있던 것만)
  공시   DART 공시 목록 3년치 — 제목을 정규화해서 종류별 건수(최근 1년 / 3년). 키워드를 미리 정하지 않는다
         → 어떤 공시가 가르는지는 detector_fit 이 고른다
  재무   DART 다중회사 주요계정 — 판정일에 나와 있던 최근 사업보고서(4월부터 전년도) + 그 전 2년
  시세   거래소 Open API 일별 — 수익률·낙폭·변동성·동전주 일수·거래 없는 날·상장주식수 변화·시총·거래대금

캐시: DATA_DIR/detector/ (공시 목록 회사별, 재무 연도별). 다시 돌리면 캐시만 쓴다.
결과: DATA_DIR/detector_rows.csv

  python research/detector_data.py
"""
import collections
import json
import math
import random
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config     # noqa: E402
import krx_open   # noqa: E402
import risk_scan as rs  # noqa: E402

DIR = config.DATA_DIR / "detector"
OUT = config.DATA_DIR / "detector_rows.csv"
SESSION = config.session()
LIST_URL = "https://opendart.fss.or.kr/api/list.json"
MULTI_URL = "https://opendart.fss.or.kr/api/fnlttMultiAcnt.json"
BAD = ("감사의견", "계속성", "투명성", "자본잠식", "매출액", "시가총액", "해산", "파산", "부도", "거래량",
       "사외이사", "불성실", "횡령", "배임", "상장적격성", "최종부도", "은행거래정지")
NOT_BAD = ("합병", "스팩", "이전상장", "완전자회사", "신청", "지정자문인", "상장예비심사", "존속기간",
           "유가증권시장 상장", "코스닥시장 상장", "지주회사")
N_RAND = 2
NET = {"fail": 0}


def dart(url, params, tries=3):
    for i in range(tries):
        try:
            body = SESSION.get(url, timeout=40, params={"crtfc_key": config.get("DART_API_KEY"), **params}).json()
            return body
        except Exception:
            time.sleep(4 * (i + 1))
    NET["fail"] += 1
    return None


# ── 공시 ─────────────────────────────────────────────────────────
def history(cc: str) -> list | None:
    """회사 공시 목록 2012-01-01~ (제목·접수일만). 회사당 한 번만 받는다."""
    p = DIR / "hist" / f"{cc}.json"
    if p.exists():
        return json.loads(p.read_text())
    out, page = [], 1
    while True:
        b = dart(LIST_URL, {"corp_code": cc, "bgn_de": "20120101", "end_de": "20261110",
                            "page_no": page, "page_count": 100})
        if b is None:
            return None
        if b.get("status") == "013":          # 조회 결과 없음
            break
        if b.get("status") != "000":
            return None
        out += [[it.get("rcept_dt", ""), (it.get("report_nm") or "").strip()] for it in b.get("list", [])]
        if page >= b.get("total_page", 1):
            break
        page += 1
        time.sleep(0.05)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(out, ensure_ascii=False))
    return out


def norm_title(t: str) -> str | None:
    """'[기재정정]주요사항보고서(유상증자결정)' → '유상증자결정'. 정정·첨부는 None."""
    if rs.is_amendment(t) or "첨부" in t:
        return None
    t = re.sub(r"\[[^\]]*\]", "", t).strip()
    m = re.match(r"(주요사항보고서|증권신고서|투자설명서|기타)\((.+)\)$", t)
    if m:
        t = m.group(2)
    t = re.sub(r"\(.*?\)", "", t)
    t = re.sub(r"\s+", "", t)
    t = re.sub(r"\d{4}\.\d{2}", "", t)          # '사업보고서 (2024.12)' 의 날짜
    return t[:30] or None


def disc_counts(items, cutoff: str) -> tuple[dict, dict]:
    c1 = (datetime.strptime(cutoff, "%Y%m%d") - timedelta(days=365)).strftime("%Y%m%d")
    c3 = (datetime.strptime(cutoff, "%Y%m%d") - timedelta(days=365 * 3)).strftime("%Y%m%d")
    y1, y3 = collections.Counter(), collections.Counter()
    for d, t in items:
        if not (c3 <= d < cutoff):
            continue
        k = norm_title(t)
        if not k:
            continue
        y3[k] += 1
        if d >= c1:
            y1[k] += 1
        for tier, _, kw in rs.classify(t):     # 기존 키워드 분류도 함께(제목 정규화와 다른 이름일 수 있다)
            if tier == "CRITICAL":
                continue
            y3["kw:" + kw] += 1
            if d >= c1:
                y1["kw:" + kw] += 1
    return y1, y3


# ── 재무 ─────────────────────────────────────────────────────────
_fin_mem: dict = {}


def fin_year(year: int, ccs: list[str]) -> dict:
    """{corp_code: {계정: 값}} — 연결 우선, 없으면 별도."""
    p = DIR / "fin" / f"{year}.json"
    have = json.loads(p.read_text()) if p.exists() else {}
    tried = set(have.get("_tried", []))
    todo = [c for c in ccs if c not in tried]
    for i in range(0, len(todo), 100):
        chunk = todo[i:i + 100]
        b = dart(MULTI_URL, {"corp_code": ",".join(chunk), "bsns_year": str(year), "reprt_code": "11011"})
        if b is None:
            continue
        if b.get("status") in ("000", "013"):
            got = collections.defaultdict(dict)
            for it in b.get("list", []) or []:
                cc, nm, fs = it.get("corp_code"), (it.get("account_nm") or "").strip(), it.get("fs_div")
                try:
                    v = float((it.get("thstrm_amount") or "").replace(",", ""))
                except ValueError:
                    continue
                key = f"{fs}:{nm}"
                got[cc][key] = v
            for cc in chunk:
                have[cc] = got.get(cc, {})
            tried |= set(chunk)
        time.sleep(0.1)
    have["_tried"] = sorted(tried)
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(have, ensure_ascii=False))
    _fin_mem[year] = have
    return have


def acct(f: dict, *names):
    for fs in ("CFS", "OFS"):
        for n in names:
            v = f.get(f"{fs}:{n}")
            if v is not None:
                return v
    return None


def fin_feats(cc: str, cutoff: str) -> dict:
    y = int(cutoff[:4]) - (1 if int(cutoff[4:6]) >= 4 else 2)
    yrs = [_fin_mem.get(k, {}).get(cc, {}) for k in (y, y - 1, y - 2)]
    f0 = yrs[0]
    out = {"재무있음": int(bool(f0))}
    if not f0:
        return out
    rev, op, net = acct(f0, "매출액", "수익(매출액)", "영업수익"), acct(f0, "영업이익", "영업이익(손실)"), \
        acct(f0, "당기순이익", "당기순이익(손실)", "당기순손익")
    eq, cap, debt, assets = acct(f0, "자본총계"), acct(f0, "자본금"), acct(f0, "부채총계"), acct(f0, "자산총계")
    streak_op = 0
    for f in yrs:
        v = acct(f, "영업이익", "영업이익(손실)")
        if v is None or v >= 0:
            break
        streak_op += 1
    streak_net = 0
    for f in yrs:
        v = acct(f, "당기순이익", "당기순이익(손실)", "당기순손익")
        if v is None or v >= 0:
            break
        streak_net += 1
    rev1 = acct(yrs[1], "매출액", "수익(매출액)", "영업수익") if yrs[1] else None
    out.update({
        "영업적자연속": streak_op, "순손실연속": streak_net,
        "자본잠식률": round((cap - eq) / cap, 3) if cap and eq is not None and cap > 0 else "",
        "완전자본잠식": int(eq is not None and eq <= 0),
        "부채비율": round(debt / eq, 2) if debt is not None and eq and eq > 0 else "",
        "매출억": round(rev / 1e8, 1) if rev is not None else "",
        "매출증감": round(rev / rev1 - 1, 3) if rev and rev1 and rev1 > 0 else "",
        "순이익률": round(net / rev, 3) if net is not None and rev and rev > 0 else "",
        "순손실_자본비": round(-net / eq, 3) if net is not None and net < 0 and eq and eq > 0 else 0,
        "자산억": round(assets / 1e8) if assets else "",
    })
    return out


# ── 시세 ─────────────────────────────────────────────────────────
def trading_days_before(cutoff: str, n: int) -> list[tuple[str, dict]]:
    out, d = [], datetime.strptime(cutoff, "%Y%m%d") - timedelta(days=1)
    stop = d - timedelta(days=int(n * 1.6) + 20)
    while len(out) < n and d > stop:
        if d.weekday() < 5:
            k = d.strftime("%Y%m%d")
            p = krx_open.CACHE / f"{k}.json"
            rows = krx_open.day_rows(k) if p.exists() or k >= "20150102" else {}
            if rows:
                out.append((k, rows))
        d -= timedelta(days=1)
    return out[::-1]


_days_cache: dict = {}


def px_feats(code: str, cutoff: str) -> dict:
    if cutoff not in _days_cache:
        _days_cache.clear()          # 판정일마다 250일을 들고 있으면 메모리가 커진다 — 하나만
        _days_cache[cutoff] = trading_days_before(cutoff, 250)
    days = _days_cache[cutoff]
    ser = [(k, r.get(code)) for k, r in days]
    have = [(k, r) for k, r in ser if r]
    if len(have) < 60:
        return {"시세있음": 0}
    last = have[-1][1]
    closes = [r["close"] for _, r in have if r["close"] > 0]
    rets = [math.log(b / a) for a, b in zip(closes, closes[1:]) if a > 0 and b > 0]
    peak, mdd = 0, 0
    for c in closes:
        peak = max(peak, c)
        mdd = min(mdd, c / peak - 1)
    l60 = have[-60:]
    sh0 = have[0][1]["shares"]
    sh_mid = have[len(have) // 2][1]["shares"]
    tail = rets[-120:]
    vol = (sum((x - sum(tail) / len(tail)) ** 2 for x in tail) / len(tail)) ** 0.5 * math.sqrt(250) if tail else ""
    return {
        "시세있음": 1, "시장": last["mk"], "시총억": round(last["cap"] / 1e8),
        "종가": last["close"],
        "수익1년": round(closes[-1] / closes[0] - 1, 3) if closes and closes[0] > 0 else "",
        "수익6개월": round(closes[-1] / closes[-min(125, len(closes))] - 1, 3) if closes else "",
        "최대낙폭1년": round(mdd, 3),
        "변동성": round(vol, 3) if vol != "" else "",
        "동전주일수60": sum(1 for _, r in l60 if 0 < r["close"] < 1000),
        "거래없는날1년": sum(1 for _, r in ser if r is None or r["val"] <= 0),     # 거래정지·미상장 포함
        "거래대금60억": round(sum(r["val"] for _, r in l60) / len(l60) / 1e8, 2),
        "주식수1년": round(last["shares"] / sh0 - 1, 3) if sh0 > 0 else "",
        "주식수6개월": round(last["shares"] / sh_mid - 1, 3) if sh_mid > 0 else "",
    }


# ── 표본 ─────────────────────────────────────────────────────────
def main() -> None:
    random.seed(1111)
    pairs = list(config.read_csv(config.DATA_DIR / "verify_deep.csv"))
    corp = config.read_csv(config.DATA_DIR / "corp_codes.csv")
    by_stock = {str(r["stock_code"]).zfill(6): r["corp_code"] for r in corp if r.get("stock_code")}
    by_name = {}
    for r in corp:
        by_name.setdefault(r["corp_name"].replace(" ", ""), (r["corp_code"], str(r["stock_code"]).zfill(6)))

    kind = config.read_csv(config.DATA_DIR / "kind_delisted.csv")
    bad_names = {}
    for r in kind:
        why = r.get("사유", "")
        if r.get("시장") in ("코스피", "유가증권", "코스닥") and any(w in why for w in BAD) \
                and not any(w in why for w in NOT_BAD):
            bad_names[r["회사명"].replace(" ", "")] = r["폐지일"].replace("-", "")

    def resolve(name: str, day: str):
        _, rows = krx_open.nearest(day)
        nm = name.replace(" ", "")
        code = next((c for c, v in rows.items() if v["name"].replace(" ", "") == nm), None)
        if code and code in by_stock:
            return by_stock[code], code
        if nm in by_name:
            return by_name[nm]
        return None, code

    samples = []      # (pair, group, name, cc, code, lead, cutoff, 사유일)
    for i, r in enumerate(pairs):
        cut = r["판정일"]
        if cut < "20160301":
            continue                       # 1년 시세가 2015 전으로 넘어간다
        pid = f'{r["폐지회사"]}|{r["사유일"]}'
        for grp, nm in (("pos", r["폐지회사"]), ("match", r["대조회사"])):
            cc, code = resolve(nm, cut)
            samples.append((pid, grp, nm, cc, code, r["시점"], cut, r["사유일"]))
        if r["시점"] == "180":
            # 크기 무관 무작위 2곳 — 같은 회사를 세 시점 모두에 쓴다
            _, rows = krx_open.nearest(cut)
            pool = [c for c, v in rows.items() if c[-1] == "0" and "스팩" not in v["name"] and c in by_stock]
            picks = []
            while len(picks) < N_RAND and pool:
                c = random.choice(pool)
                nm = rows[c]["name"].replace(" ", "")
                d = bad_names.get(nm)
                if d and d >= cut:          # 나중에 부실 폐지된 회사는 '음성' 이 아니다
                    continue
                if c not in picks:
                    picks.append(c)
            for k, c in enumerate(picks):
                for lead in ("365", "180", "90"):
                    c2 = next(x for x in pairs if x["폐지회사"] == r["폐지회사"] and x["사유일"] == r["사유일"]
                              and x["시점"] == lead)["판정일"]
                    samples.append((f"{pid}#r{k}", "rand", rows[c]["name"], by_stock[c], c, lead, c2, r["사유일"]))
    print(f"표본 {len(samples)}줄 (pos {sum(s[1]=='pos' for s in samples)} · match {sum(s[1]=='match' for s in samples)}"
          f" · rand {sum(s[1]=='rand' for s in samples)})", flush=True)

    ccs = sorted({s[3] for s in samples if s[3]})
    print(f"회사 {len(ccs)}곳 · 공시 목록 받기", flush=True)
    for i, cc in enumerate(ccs, 1):
        history(cc)
        if i % 100 == 0:
            print(f"  공시 {i}/{len(ccs)} (네트워크 실패 {NET['fail']})", flush=True)
    years = sorted({int(s[6][:4]) - k for s in samples for k in (1, 2, 3, 4)})
    print(f"재무 {years[0]}~{years[-1]} 받기", flush=True)
    for y in years:
        if y >= 2015:
            fin_year(y, ccs)

    out, vocab = [], collections.Counter()
    samples.sort(key=lambda s: s[6])       # 판정일 순 — 시세 캐시를 날짜 하나씩 쓴다
    for pid, grp, nm, cc, code, lead, cut, trig in samples:
        row = {"pair": pid, "group": grp, "회사": nm, "corp_code": cc or "", "종목코드": code or "",
               "lead": lead, "판정일": cut, "사유일": trig}
        if not cc or not code:
            row["매칭실패"] = 1
            out.append(row)
            continue
        items = history(cc) or []
        y1, y3 = disc_counts(items, cut)
        row["공시수1년"] = sum(v for k, v in y1.items() if not k.startswith("kw:"))
        for k, v in y1.items():
            row["d1:" + k] = v
        for k, v in y3.items():
            row["d3:" + k] = v
        vocab.update(y3.keys())
        row.update(fin_feats(cc, cut))
        row.update(px_feats(code, cut))
        out.append(row)
    # 드문 공시 종류는 버린다(전체 표본 중 8곳 미만 회사에서만 나온 제목)
    seen = collections.Counter()
    for r in out:
        for k in r:
            if k.startswith(("d1:", "d3:")):
                seen[k] += 1
    keep_cols = [k for k, n in seen.items() if n >= 8]
    base = ["pair", "group", "회사", "corp_code", "종목코드", "lead", "판정일", "사유일", "매칭실패", "공시수1년",
            "재무있음", "영업적자연속", "순손실연속", "자본잠식률", "완전자본잠식", "부채비율", "매출억", "매출증감",
            "순이익률", "순손실_자본비", "자산억", "시세있음", "시장", "시총억", "종가", "수익1년", "수익6개월",
            "최대낙폭1년", "변동성", "동전주일수60", "거래없는날1년", "거래대금60억", "주식수1년", "주식수6개월"]
    cols = base + sorted(keep_cols)
    config.write_csv(OUT, [{c: r.get(c, "") for c in cols} for r in out], fields=cols)
    print(f"→ {OUT}  ({len(out)}줄 × {len(cols)}칸, 공시 종류 {len(keep_cols)}개) · 네트워크 실패 {NET['fail']}")


if __name__ == "__main__":
    main()
