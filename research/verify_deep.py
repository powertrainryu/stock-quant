"""감지기 검증 심화판(10-30) — verify_wide.py(2021~ 90쌍)의 다음 단계.

  1 표본 늘리기   KIND 부실 사유 폐지를 2015~ 로 넓힌다. DART 이름이 안 맞던 회사(이름 바뀐 곳)는
                 폐지 직전 KRX 종목 이름 → 종목코드 → DART 전체 목록의 종목코드로 한 번 더 찾는다.
  2 신호별 성적표 각 신호(공시 키워드·재무)가 폐지 회사와 짝 생존 회사에 각각 몇 % 떴나 → 배율(LR).
                 '혼자서도 무서운 신호' 와 '작은 회사면 흔한 신호' 를 가른다.
  3 몇 달 전에    사유 첫 공시일 365·180·90일 전 세 시점에서 같은 판정 → 신호가 언제부터 보이나.

판정 규칙·미래 정보 차단은 verify_wide 와 같다(대조군도 같은 날짜에 판정, 그 날까지의 공시·사업보고서만).
공시 이력은 회사마다 한 번만 받고(가장 이른 시점-3년 ~ 사유일) 세 시점은 잘라서 쓴다. 재무는 (회사,연도) 캐시.

~/.side/app 에서:  ~/python-envs/venv/bin/python ~/dev/side/services/stock/research/verify_deep.py [--limit N]
결과: DATA_DIR/verify_deep.csv (한 줄 = 한 쌍 × 한 시점), verify_deep_kinds.csv (신호별 성적표)
"""
import collections
import csv
import io
import re
import sys
import time
import zipfile
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import verify_wide as vw          # 재시도판 requests·KIND 목록·시총·이름→코드
from verify_wide import vd, config, requests, NET_FAIL

vw.FROM = "2015-01-01"
LEADS = (365, 180, 90)
OUT = config.DATA_DIR / "verify_deep.csv"
OUT_K = config.DATA_DIR / "verify_deep_kinds.csv"

_fin: dict = {}

# KRX 는 로그인을 연달아 실패하면 막는다(10-30 밤에도 로그인 응답이 깨졌다). 한 번 받은 날의 시총은
# 디스크에 남겨 다시 돌릴 때 KRX 를 덜 부른다.
CAPS_DIR = config.DATA_DIR / "caps_cache"
_caps_mem = vw.caps_on


def caps_cached(day: str) -> dict:
    import json
    p = CAPS_DIR / f"{day}.json"
    if p.exists():
        return {k: tuple(v) for k, v in json.loads(p.read_text()).items()}
    out = _caps_mem(day)
    CAPS_DIR.mkdir(exist_ok=True)
    p.write_text(json.dumps(out))
    return out


vw.caps_on = caps_cached


def fin_cached(cc: str, cutoff: str):
    """financial_signal 은 cutoff 의 연도·월만 본다 → 같은 '보는 연도' 면 결과가 같다."""
    year = int(cutoff[:4]) - (1 if int(cutoff[4:6]) >= 4 else 2)
    k = (cc, year)
    if k not in _fin:
        NET_FAIL[0] = False
        r = vd.financial_signal(cc, cutoff)
        if NET_FAIL[0]:
            return None
        _fin[k] = r
    return _fin[k]


def kinds_at(items: list[dict], cc: str, cutoff: str):
    """그 시점의 신호 종류 목록. 공시 키워드 하나 = 한 종류, 재무 이유 하나 = 한 종류. 실패하면 None."""
    _, r1 = vd.score_before(items, cutoff)
    f = fin_cached(cc, cutoff)
    if f is None:
        return None
    _, r2 = f
    ks = [re.sub(r"x\d+$", "", r) for r in r1]
    ks += [("적자3년+" if r.startswith("적자") and r != "적자2년" else r) for r in r2]
    return sorted(set(ks))


def hist(cc: str, bgn: str, end: str):
    NET_FAIL[0] = False
    items = vd.history(cc, bgn, end)
    return None if NET_FAIL[0] else items


def main() -> None:
    limit = int(sys.argv[sys.argv.index("--limit") + 1]) if "--limit" in sys.argv else 10 ** 6
    allrows = vw.kind_list()
    bad = [r for r in allrows if r["폐지일"] >= vw.FROM and vw.is_bad(r)][:limit]
    print(f"KIND 폐지 {len(allrows)}건 중 부실 사유 코스피·코스닥 {len(bad)}건 ({vw.FROM}~)", flush=True)

    cc_by_name, cc_by_code = {}, {}
    for r in config.read_csv(config.DATA_DIR / "corp_codes.csv"):
        cc_by_name.setdefault(r["corp_name"].replace(" ", ""), r)
        cc_by_code[r["stock_code"]] = r
    z = requests.get("https://opendart.fss.or.kr/api/corpCode.xml", params={"crtfc_key": config.get("DART_API_KEY")}, timeout=60)
    allc, by_stock = collections.defaultdict(list), {}
    with zipfile.ZipFile(io.BytesIO(z.content)) as zf:
        for el in ET.fromstring(zf.read(zf.namelist()[0])).iter("list"):
            d = {"corp_code": el.findtext("corp_code").strip(), "corp_name": el.findtext("corp_name").strip(),
                 "stock_code": (el.findtext("stock_code") or "").strip()}
            allc[d["corp_name"].replace(" ", "")].append(d)
            if d["stock_code"]:
                by_stock.setdefault(d["stock_code"], d)
    for nm, lst in allc.items():
        if nm not in cc_by_name and len(lst) == 1:
            cc_by_name[nm] = lst[0]

    listed_now = vw.krx_open.listed_now()      # 11-11 부터 KRX Open API(공식 창구)

    def find_corp(r):
        """이름 → (DART 항목, 종목코드). 이름이 안 맞으면 폐지 한 달 전 KRX 이름으로 종목코드를 찾아 DART 에 붙인다."""
        c = cc_by_name.get(r["회사명"].replace(" ", ""))
        if c:
            return c, c["stock_code"]
        day = (datetime.strptime(r["폐지일"], "%Y-%m-%d") - timedelta(days=30)).strftime("%Y%m%d")
        try:
            code = vw._ticker_by_name(r["회사명"], day)
        except Exception:
            code = ""
        if code and code in by_stock:
            return by_stock[code], code
        return None, code

    case_codes = set()
    for r in bad:
        c, code = find_corp(r)
        if code:
            case_codes.add(code)

    used, out, skip, krx_fail = set(), [], collections.Counter(), 0
    for i, r in enumerate(bad, 1):
        c, code_c = find_corp(r)
        if not c:
            skip["DART 못 찾음"] += 1
            continue
        end = datetime.strptime(r["폐지일"], "%Y-%m-%d")
        items = hist(c["corp_code"], (end - timedelta(days=365 * (vd.HISTORY_YEARS + 2))).strftime("%Y%m%d"),
                     end.strftime("%Y%m%d"))
        if items is None:
            skip["조회 실패"] += 1
            continue
        trig = vd.trigger_date(items) if items else None
        if not trig:
            skip["사유일 못 찾음"] += 1
            continue
        t0 = datetime.strptime(trig, "%Y%m%d")
        cut = {L: (t0 - timedelta(days=L)).strftime("%Y%m%d") for L in LEADS}
        # 짝은 180일 시점의 시총으로 한 번 정하고 세 시점 모두 같은 짝으로 잰다(시점마다 짝이 바뀌면 비교가 흔들린다)
        try:
            caps = vw.caps_on(cut[180])
            code_c = code_c or vw._ticker_by_name(r["회사명"], cut[180])
            krx_fail = 0
        except Exception as e:      # KRX 응답이 비거나 깨짐(출구 터널 깜빡임) — 그 쌍만 빼고, 연달아 막히면 멈춘다(재시도 몰아치기 금지)
            skip["시총 조회 실패"] += 1; krx_fail += 1
            print(f"  · KRX 시총 조회 실패: {r['회사명']} ({type(e).__name__})", flush=True)
            if krx_fail >= 5:
                print("  KRX 가 연달아 5번 실패 — 여기서 멈춘다(막혔을 수 있음)", flush=True)
                break
            time.sleep(30)
            continue
        me = caps.get(code_c)
        if not me:
            skip["그날 시총 없음"] += 1
            continue
        mk, cap = me
        pool = sorted((abs(v[1] / cap - 1), code) for code, v in caps.items()
                      if v[0] == mk and 0.7 <= v[1] / cap <= 1.43 and code in listed_now and code not in case_codes
                      and code not in used and code in cc_by_code
                      and not re.search(r"스팩|리츠|SPAC", cc_by_code[code]["corp_name"]))
        a = {L: kinds_at(items, c["corp_code"], cut[L]) for L in LEADS}
        if any(v is None for v in a.values()):
            skip["조회 실패"] += 1
            continue
        ctrl, b = None, None
        for _, code in pool[:5]:
            cc = cc_by_code[code]
            it2 = hist(cc["corp_code"], (t0 - timedelta(days=365 * (vd.HISTORY_YEARS + 1) + 365)).strftime("%Y%m%d"), cut[90])
            if not it2:
                continue
            b = {L: kinds_at(it2, cc["corp_code"], cut[L]) for L in LEADS}
            if any(v is None for v in b.values()):
                continue
            ctrl = cc; used.add(code)
            break
        if not ctrl:
            skip["짝 없음"] += 1
            continue
        for L in LEADS:
            out.append({"폐지회사": r["회사명"], "시장": mk, "폐지일": r["폐지일"], "사유": r["사유"][:40],
                        "사유일": trig, "시점": L, "판정일": cut[L], "시총억": round(cap / 1e8),
                        "폐지_종류": "|".join(a[L]), "폐지_종류수": len(a[L]),
                        "대조회사": ctrl["corp_name"], "대조_종류": "|".join(b[L]), "대조_종류수": len(b[L])})
        print(f"  [{i}/{len(bad)}] {r['회사명'][:10]:<12} 180일전 {len(a[180])}종류 | 대조 {ctrl['corp_name'][:10]:<12} {len(b[180])}종류", flush=True)
        if len(out) % 60 == 0:
            config.write_csv(OUT, out)
    config.write_csv(OUT, out)
    report(out, skip)


def report(out, skip=None) -> None:
    pairs = len(out) // len(LEADS)
    print(f"\n{'=' * 70}\n  짝 {pairs}쌍" + (f" · 건너뜀 {dict(skip)}" if skip else ""))
    for L in LEADS:
        rows = [x for x in out if int(x["시점"]) == L]
        n = len(rows)
        line = [f"  사유 {L:>3}일 전"]
        for k in (1, 2, 3):
            s = sum(int(x["폐지_종류수"]) >= k for x in rows) / n * 100
            f = sum(int(x["대조_종류수"]) >= k for x in rows) / n * 100
            line.append(f"{k}종류+ {s:4.1f}%/{f:4.1f}%")
        print(" · ".join(line))
    # 신호별 성적표(180일 전)
    rows = [x for x in out if int(x["시점"]) == 180]
    n = len(rows)
    ca, co = collections.Counter(), collections.Counter()
    for x in rows:
        ca.update(k for k in x["폐지_종류"].split("|") if k)
        co.update(k for k in x["대조_종류"].split("|") if k)
    ks = []
    for k in set(ca) | set(co):
        a, b = ca[k] / n, co[k] / n
        ks.append({"신호": k, "폐지회사%": round(a * 100, 1), "생존회사%": round(b * 100, 1),
                   "차이%p": round((a - b) * 100, 1), "배율": round((ca[k] + 0.5) / (co[k] + 0.5), 1),
                   "폐지건수": ca[k], "생존건수": co[k]})
    ks.sort(key=lambda d: -d["차이%p"])
    config.write_csv(OUT_K, ks)
    print(f"\n  신호별(180일 전, {n}쌍) — 배율 = 폐지 회사에서 뜬 수 / 생존 회사에서 뜬 수")
    for d in ks[:25]:
        print(f"    {d['신호'][:16]:<16} 폐지 {d['폐지회사%']:5.1f}%  생존 {d['생존회사%']:5.1f}%  배율 {d['배율']:5.1f}")
    print(f"{'=' * 70}\n저장 → {OUT} · {OUT_K}")


if __name__ == "__main__":
    if "--report" in sys.argv:
        report(config.read_csv(OUT))
    else:
        main()
