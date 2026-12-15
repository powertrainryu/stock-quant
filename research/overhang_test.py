"""[14차] 물량 달력 검증 — 전환 청구가 '열리는 날' 이 미리 알 수 있는 악재인가.

overhang.py(10-30)는 "청구가 열려 있고 주가 ≥ 전환가면 물량이 나올 수 있다" 고 경보를 단다.
전환청구 '공시' 뒤가 -6.5%p 인 건 이미 확인했지만(warn_oos), 그건 물량이 나온 뒤다.
청구 시작일은 사채를 찍는 날 정해지므로 **미리 안다** — 그날 전후로 주가가 눌리는지를 잰다.

결과 보기 전에 고정(2026-10-30)
  사건   DART 주요사항 '전환사채권발행결정'·'신주인수권부사채권발행결정'(정정 제외, 2019-01~2026-06)
         → 상세 API 로 청구(행사) 시작일·전환(행사)가·주식수 비율
  진입   청구 시작일 바로 전 거래일 종가(미리 아는 날이라 따라 할 수 있다)
  잼     21·63 거래일 뒤, 시장(전 종목 단순평균, 종목별 -60~+100% 로 자름) 대비
  묶음   O1 전부 · O2 진입일 주가 ≥ 전환가(돈이 되는 전환) · O3 주가 < 전환가(대조)
         · O4 O2 이면서 주식수 5% 이상
  위약   같은 종목, 시작일 ±60 거래일 중 무작위(앞뒤 10일 제외) 10번
  통과   O2 의 63일 시장 대비가 음수 · 연도 75% 이상 음수 · 위약보다 나쁨 8/10 이상
         → 통과하면 경보 유지·근거 숫자를 화면에, 실패하면 경보 문구를 '참고' 로 내린다.
가격  sector_px(상장) + delisted_px(폐지 637) 네이버 수정주가. 전환가는 명목가라 액면분할·병합 종목은
      틀릴 수 있다 — 진입일 전후 하루 ±40% 이상 뛴 종목은 뺀다.

~/.side/app 에서:  ~/python-envs/venv/bin/python ~/dev/side/services/stock/research/overhang_test.py
결과: DATA_DIR/overhang_events.csv(사건 캐시), 화면 출력
"""
import bisect
import random
import re
import statistics as st
import sys
import time
from collections import defaultdict
from datetime import date, datetime, timedelta
from pathlib import Path

import numpy as np
import pandas as pd

sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S

EV = config.DATA_DIR / "overhang_events.csv"
FROM, TO = date(2019, 1, 1), date(2026, 6, 30)
LIST = "https://opendart.fss.or.kr/api/list.json"
DETAIL = {"전환사채권발행결정": ("cvbdIsDecsn", "CB"), "신주인수권부사채권발행결정": ("bdwtIsDecsn", "BW")}


def dart(url, **p):
    p["crtfc_key"] = config.get("DART_API_KEY")
    for n in range(4):
        try:
            return config.fetch_json(url, p, timeout=30)
        except config.FetchFailed:
            time.sleep(15 * (n + 1))
    raise SystemExit("DART 4번 실패 — 멈춤(이어서 돌리면 캐시부터 이어 받는다)")


def ymd(s):
    d = re.findall(r"\d+", s or "")
    return f"{d[0]}{int(d[1]):02d}{int(d[2]):02d}" if len(d) >= 3 and len(d[0]) == 4 else ""


def num(v):
    try:
        return float(str(v).replace(",", ""))
    except ValueError:
        return 0.0


def collect():
    done = {r["접수번호"] for r in config.read_csv(EV)} if EV.exists() else set()
    rows = config.read_csv(EV) if EV.exists() else []
    d = FROM
    # 받은 데까지는 다시 훑지 않는다(목록 다시 받기만으로도 출구 터널이 흔들렸다, 10-31). 분기 단위로 저장하니 마지막 결정일 다음 날부터
    if rows:
        last = max(r["결정일"] for r in rows)
        d = max(FROM, datetime.strptime(last, "%Y%m%d").date() + timedelta(days=1))
    while d <= TO:
        e = min(d + timedelta(days=88), TO)
        page = 1
        while True:
            b = dart(LIST, bgn_de=d.strftime("%Y%m%d"), end_de=e.strftime("%Y%m%d"),
                     pblntf_detail_ty="B001", page_no=page, page_count=100)
            if b.get("status") != "000":
                break
            for it in b.get("list", []):
                nm = it.get("report_nm", "")
                kind = next((k for k in DETAIL if k in nm.replace(" ", "")), None)
                if not kind or "정정" in nm or it["rcept_no"] in done or not it.get("stock_code"):
                    continue
                ep, tag = DETAIL[kind]
                det = dart(f"https://opendart.fss.or.kr/api/{ep}.json", corp_code=it["corp_code"],
                           bgn_de=it["rcept_dt"], end_de=it["rcept_dt"])
                for x in det.get("list", []) if det.get("status") == "000" else []:
                    if x.get("rcept_no") != it["rcept_no"]:
                        continue
                    start = ymd(next((v for k, v in x.items() if re.search(r"(rqpd|expd)_bgd$", k)), ""))
                    prc = num(x.get("cv_prc") or x.get("ex_prc"))
                    vs = num(next((v for k, v in x.items() if k.endswith("tisstk_vs")), 0))
                    if start and prc:
                        rows.append({"접수번호": it["rcept_no"], "결정일": it["rcept_dt"], "종목코드": it["stock_code"],
                                     "종목명": it["corp_name"], "종류": tag, "청구시작": start, "전환가": prc,
                                     "주식수비율": vs, "리픽싱하한": num(x.get("act_mktprcfl_cvprc_lwtrsprc"))})
                done.add(it["rcept_no"])
                time.sleep(0.4)   # 10-30: 몰아치면 iMac ssh 터널의 이름 풀이가 굳어 Claude 연결까지 끊겼다 — 천천히
            if page >= b.get("total_page", 1):
                break
            page += 1
            time.sleep(0.4)   # 10-30: 몰아치면 iMac ssh 터널의 이름 풀이가 굳어 Claude 연결까지 끊겼다 — 천천히
        config.write_csv(EV, rows)
        print(f"  {d}~{e}: 누적 {len(rows)}건", flush=True)
        d = e + timedelta(days=1)
    return rows


def load_px():
    C, V, _ = S.load()
    dl = {}
    for f in (config.DATA_DIR / "delisted_px").glob("*.csv"):
        if f.stem in C.columns:
            continue
        df = pd.read_csv(f, index_col=0, dtype={0: str})
        df.index = df.index.astype(str)
        dl[f.stem] = df
    if dl:
        C = pd.concat([C, pd.DataFrame({k: v["Close"] for k, v in dl.items()}).reindex(C.index)], axis=1)
        V = pd.concat([V, pd.DataFrame({k: v.get("Volume", v["Close"] * 0 + 1) for k, v in dl.items()}).reindex(C.index)], axis=1)
    return C, V


def main():
    ev = collect() if "--no-fetch" not in sys.argv else config.read_csv(EV)
    C, V = load_px()
    days = list(C.index)
    R, Vv = C.values, V.fillna(1).values
    col = {c: j for j, c in enumerate(C.columns)}
    mk = {}

    def market(a, b):
        if (a, b) not in mk:
            x, y = R[a], R[b]
            ok = (x > 0) & (y > 0) & (Vv[a] > 0) & (Vv[b] > 0)
            mk[(a, b)] = float(np.clip((y[ok] / x[ok] - 1) * 100, -60, 100).mean())
        return mk[(a, b)]

    def ex(j, a, h):
        b = a + h
        if b >= len(days):
            return None
        x, y = R[a, j], R[b, j]
        if not (x > 0 and y > 0) or Vv[a, j] <= 0:
            return None
        return float(np.clip((y / x - 1) * 100, -60, 100)) - market(a, b)

    rng = random.Random(14)
    seen, G = set(), defaultdict(list)       # 묶음 → [(연도, 21일, 63일, 위약63 목록)]
    skipped = defaultdict(int)
    for r in sorted(ev, key=lambda r: r["청구시작"]):
        c, s = r["종목코드"], r["청구시작"]
        if c not in col or (c, s) in seen:
            skipped["가격 없음·중복"] += 1
            continue
        seen.add((c, s))
        j = col[c]
        a = bisect.bisect_left(days, s) - 1
        if a < 70 or a + 63 >= len(days):
            skipped["기간 밖"] += 1
            continue
        px = R[a, j]
        if not px > 0:
            skipped["가격 없음·중복"] += 1
            continue
        # 액면분할·병합 의심 — 전환가와 비교가 틀어진다
        win = R[a - 5:a + 6, j]
        if np.any(np.abs(np.diff(win[win > 0])) / win[win > 0][:-1] > 0.4):
            skipped["분할·병합 의심"] += 1
            continue
        r21, r63 = ex(j, a, 21), ex(j, a, 63)
        if r63 is None:
            skipped["거래 없음"] += 1
            continue
        pl = []
        for _ in range(10):
            for _try in range(20):
                k = a + rng.choice([d for d in range(-60, 61) if abs(d) > 10])
                if 0 <= k and k + 63 < len(days):
                    v = ex(j, k, 63)
                    if v is not None:
                        pl.append(v); break
        itm = px >= float(r["전환가"])
        big = float(r["주식수비율"] or 0) >= 5
        rec = (s[:4], r21, r63, pl)
        G["O1 전부"].append(rec)
        G["O2 주가≥전환가" if itm else "O3 주가<전환가"].append(rec)
        if itm and big:
            G["O4 O2+주식5%↑"].append(rec)
    print(f"\n건너뜀 {dict(skipped)}")
    print(f"{'묶음':<16}{'건수':>6}{'21일':>8}{'63일':>8}{'중앙63':>8}{'음수해':>8}{'위약보다나쁨':>10}")
    for g in ("O1 전부", "O2 주가≥전환가", "O3 주가<전환가", "O4 O2+주식5%↑"):
        L = G.get(g, [])
        if not L:
            continue
        m21 = st.mean(x[1] for x in L if x[1] is not None)
        m63 = st.mean(x[2] for x in L)
        md63 = st.median(x[2] for x in L)
        yrs = defaultdict(list)
        for x in L:
            yrs[x[0]].append(x[2])
        neg = sum(1 for v in yrs.values() if len(v) >= 10 and st.mean(v) < 0)
        tot = sum(1 for v in yrs.values() if len(v) >= 10)
        worse = 0
        for t in range(10):
            pv = [x[3][t] for x in L if len(x[3]) > t]
            if pv and m63 < st.mean(pv):
                worse += 1
        print(f"{g:<16}{len(L):>6}{m21:>8.1f}{m63:>8.1f}{md63:>8.1f}{f'{neg}/{tot}':>8}{f'{worse}/10':>10}")
        print("      연도별 63일: " + " · ".join(f"{y} {st.mean(v):+.1f}({len(v)})" for y, v in sorted(yrs.items()) if len(v) >= 10))


if __name__ == "__main__":
    main()
