"""신호가 실제로 먹히는지 재는 백테스트.

"오늘 기관이 샀으니 내일 오른다" 같은 말은 검증 없이 쓰면 가장 위험하다.
맞는지 틀리는지가 아니라 '얼마나 자주, 얼마나' 맞는지를 숫자로 봐야 한다.

방식
  전 시장(KOSPI+KOSDAQ) 일별 패널을 만들고, 신호가 뜬 날의 종가에 샀다고
  가정해 D+1 / D+5 종가 수익률을 잰다. 같은 날 전 종목 평균을 기준선으로 두고
  차이(초과수익)를 본다. 기준선을 안 두면 그냥 시장이 오른 걸 신호 덕이라고
  착각하게 된다.

읽을 때 조심할 것
  · 종가 매수를 가정한다. 실제로는 그 가격에 못 산다(특히 상한가)
  · 수수료·세금·슬리피지 미반영. 왕복 0.4% 정도는 깎아서 봐야 한다
  · 표본 기간이 짧으면 그 기간의 장세를 재는 것이지 신호를 재는 게 아니다
  · 승률이 높아도 평균이 음수면 지는 전략이다(가끔 크게 잃는 것)
  · 초과수익은 '하루를 한 표본' 으로 센다. 종목×일자를 다 세면 종목이 많이
    걸린 날(폭락일)이 그 수만큼 반영돼 표가 뒤집힌다 — 급락 신호가 그랬다.
    종목 단위로 세면 D+1 +1.76% 였는데, 날짜 단위로는 -1.58% 다.
    폭락일 며칠이 8,251건 중 35%를 차지하고 있었다.
  · '상위5일' 은 표본이 상위 5일에 몰린 비율이다. 이 값이 크면 그 며칠을
    잰 것이지 신호를 잰 것이 아니다.

실행:  python edge.py                 # 최근 120 영업일
       python edge.py --days 250
       python edge.py --cached        # 이미 받아 둔 날짜만으로 평가
       python edge.py --fill 20       # 빠진 날짜를 20일치만 채운다(KRX 부하 회피)
       python edge.py --refresh       # 캐시 무시하고 다시 받기
"""

import csv
import statistics
import sys
import warnings
from collections import defaultdict
from datetime import date, timedelta

import config

warnings.filterwarnings("ignore")

PANEL = config.DATA_DIR / "panel"
DAYS = 120
MIN_TURNOVER = 5e8      # 거래대금 5억 미만은 실제로 못 사고 못 판다
HORIZONS = (1, 5)


def trading_days(n: int) -> list[str]:
    import os
    if os.environ.get("KRX_DOWN") == "1":
        # KRX 달력 대신 로컬 달력(휴장일 파일 + 실제 거래된 날). 오늘까지 포함하되
        # 공식 API 에 아직 없는 날은 fill 이 비어 있는 채로 넘어간다.
        import market
        out, d = [], date.today()
        while len(out) < n and d > date(2015, 1, 1):
            if market.is_trading_day(d):
                out.append(d.strftime("%Y%m%d"))
            d -= timedelta(days=1)
        return out[::-1]
    from pykrx import stock
    end = date.today()
    bgn = end - timedelta(days=int(n * 1.6) + 10)
    df = stock.get_index_ohlcv(bgn.strftime("%Y%m%d"), end.strftime("%Y%m%d"), "1001")
    return [d.strftime("%Y%m%d") for d in df.index][-n:]


CALL_GAP = 0.4        # KRX 는 몰아치면 로그인 단계부터 에러 페이지를 돌려준다
MAX_RETRY = 3


def _call(fn, *a, **kw):
    """KRX 호출 — 실패하면 간격을 늘려 가며 재시도한다.

    막히면 예외가 아니라 빈 결과가 오기도 해서, 조용히 넘기면
    '그날은 거래가 없었다'로 잘못 기록된다. 끝까지 실패하면 None 을 준다.
    """
    import time
    for attempt in range(MAX_RETRY):
        try:
            df = fn(*a, **kw)
            if df is not None and len(df):
                return df
        except Exception:
            pass
        time.sleep(CALL_GAP * (attempt + 1) * 4)
    return None


def fetch_day(day: str) -> list[dict]:
    """하루치 전 시장 — 시세 + 기관·외국인 순매수."""
    import os, time
    # 매일 작업이 저녁에 KRX 로그인을 한 번 시험하고 막혀 있으면 이 표시를 준다.
    # 그러면 날마다 재시도하며 KRX 를 두드리지 않고 바로 공식 API 로 간다.
    if os.environ.get("KRX_DOWN") == "1":
        return []
    from pykrx import stock
    rows = {}
    for market in ("KOSPI", "KOSDAQ"):
        df = _call(stock.get_market_ohlcv, day, market=market)
        time.sleep(CALL_GAP)
        if df is None:
            return []          # 반쪽짜리 하루를 저장하면 영구히 잘못된 캐시가 남는다
        for code, r in df.iterrows():
            rows[str(code)] = {
                "일자": day, "종목코드": str(code), "시장": market,
                "종가": float(r["종가"]), "등락률": float(r["등락률"]),
                "거래량": float(r["거래량"]), "거래대금": float(r["거래대금"]),
                "시총": float(r["시가총액"]),
                "기관순매수": 0.0, "외인순매수": 0.0, "종목명": "",
            }
        for investor, key in (("기관합계", "기관순매수"), ("외국인", "외인순매수")):
            nd = _call(stock.get_market_net_purchases_of_equities,
                       day, day, market, investor)
            time.sleep(CALL_GAP)
            if nd is None:
                return []
            for code, r in nd.iterrows():
                tgt = rows.get(str(code))
                if tgt:
                    tgt[key] = float(r["순매수거래대금"])
                    tgt["종목명"] = str(r["종목명"])
    return list(rows.values())


def fetch_day_official(day: str) -> list[dict]:
    """KRX 가 막혔을 때 — 금융위 공식 API 로 시세만 채운다(기관·외인 순매수는 0).

    KRX 는 며칠씩 로그인을 거부할 때가 있다(2026-09-10·09-26·09-30). 그때 패널이
    멈추면 후보 성적표까지 멈춘다. 공식 API 는 시세·시총·거래대금·거래량을 다 주고
    수급만 없다. 수급은 '모르는 것' 이지만 0 으로 두는 이유는, 이 칸을 쓰는 곳이
    그날의 순매수 상위 목록뿐이라 비어 보이는 쪽이 멈추는 쪽보다 낫기 때문이다.
    공식 API 는 다음 영업일 오후에 올라오므로 오늘 치는 없을 수 있다.
    """
    import prices
    try:
        got = prices.market_day(day)
    except Exception:
        return []
    rows = []
    for code, r in got.items():
        if r.get("시장") not in ("KOSPI", "KOSDAQ") or not r.get("종가"):
            continue
        rows.append({"일자": day, "종목코드": code, "시장": r["시장"],
                     "종가": float(r["종가"]), "등락률": float(r.get("등락률") or 0),
                     "거래량": float(r.get("거래량") or 0), "거래대금": float(r.get("거래대금") or 0),
                     "시총": float(r.get("시총") or 0),
                     "기관순매수": 0.0, "외인순매수": 0.0, "종목명": r.get("종목명", "")})
    return rows


def load_day(day: str, refresh: bool = False) -> list[dict]:
    PANEL.mkdir(parents=True, exist_ok=True)
    path = PANEL / f"{day}.csv"
    if path.exists() and not refresh:
        with path.open(encoding="utf-8-sig") as f:
            return [{**r, **{k: float(r[k]) for k in
                             ("종가", "등락률", "거래량", "거래대금", "시총",
                              "기관순매수", "외인순매수")}}
                    for r in csv.DictReader(f)]
    rows = fetch_day(day)
    if not rows:
        rows = fetch_day_official(day)
        if rows:
            print(f"  {day} KRX 대신 공식 API 로 채움(수급 없음)")
    if rows:
        config.write_csv(path, rows)
    return rows


def fill(days: list[str], limit: int) -> int:
    """빠진 날짜를 조금씩만 채운다.

    한 번에 몰아 받으면 KRX 가 로그인 단계부터 막아버려 그날 수집이 통째로
    날아간다. 매일 조금씩 받아 쌓는 편이 결과적으로 빠르다.
    """
    missing = [d for d in days if not (PANEL / f"{d}.csv").exists()]
    got, fails = 0, 0
    for d in missing[:limit]:
        rows = load_day(d)
        print(f"  {d} · {len(rows):,}종목" + ("" if rows else "  ← 실패"))
        if not rows:
            # 예전엔 첫 실패에 멈췄다(KRX 는 한 번 막히면 그 뒤 다 막히니까). 공식 API 로
            # 갈 때는 휴장일·아직 안 올라온 날이 섞여 있어 연속 3번 실패까지는 넘어간다.
            fails += 1
            if fails >= 3:
                break
            continue
        fails = 0
        got += 1
    print(f"패널 {len(days) - len(missing) + got}/{len(days)}일 확보")
    return got


def build(days: list[str], refresh: bool) -> dict[str, list[dict]]:
    panel = {}
    for i, d in enumerate(days, 1):
        rows = load_day(d, refresh)
        panel[d] = rows
        if i % 20 == 0 or i == len(days):
            print(f"  패널 {i}/{len(days)}일 · {d} · {len(rows):,}종목")
    return panel


# ── 신호 ────────────────────────────────────────────────
# 각 함수는 그날의 전 종목을 받아 '신호가 뜬 종목코드' 집합을 돌려준다.

def sig_limit_up(rows):
    return {r["종목코드"] for r in rows if r["등락률"] >= 29.0}


def sig_surge(rows):
    return {r["종목코드"] for r in rows if 10.0 <= r["등락률"] < 29.0}


def sig_plunge(rows):
    return {r["종목코드"] for r in rows if r["등락률"] <= -10.0}


def _top_by(rows, key, n=30):
    ranked = sorted(rows, key=lambda r: -r[key])[:n]
    return {r["종목코드"] for r in ranked if r[key] > 0}


def sig_inst_buy(rows):
    return _top_by(rows, "기관순매수")


def sig_frgn_buy(rows):
    return _top_by(rows, "외인순매수")


def sig_both_buy(rows):
    """기관·외국인이 같은 날 같은 방향 — 흔히 '쌍끌이'라고 부르는 것."""
    return {r["종목코드"] for r in rows
            if r["기관순매수"] > 0 and r["외인순매수"] > 0
            and (r["기관순매수"] + r["외인순매수"]) > r["거래대금"] * 0.10}


def sig_inst_ratio(rows):
    """금액이 아니라 그날 거래대금 대비 비중으로 본다.
    금액 상위는 대형주만 뽑히므로 신호라기보다 시총 순위에 가깝다."""
    cand = [r for r in rows if r["거래대금"] >= MIN_TURNOVER]
    ranked = sorted(cand, key=lambda r: -(r["기관순매수"] / r["거래대금"]))[:30]
    return {r["종목코드"] for r in ranked if r["기관순매수"] > 0}


SIGNALS = {
    "상한가": sig_limit_up,
    "급등 +10~29%": sig_surge,
    "급락 -10% 이하": sig_plunge,
    "기관 순매수 상위30(금액)": sig_inst_buy,
    "기관 순매수 상위30(비중)": sig_inst_ratio,
    "외인 순매수 상위30(금액)": sig_frgn_buy,
    "기관+외인 쌍끌이": sig_both_buy,
}


def add_insider_signal() -> None:
    """임원 장내매수가 공시된 날을 신호로 본다.

    변동일이 아니라 '보고일' 을 쓴다. 시장이 그 사실을 아는 시점이 보고일이고,
    변동일 기준으로 재면 아직 아무도 모르는 날의 수익률을 세게 된다.
    """
    path = config.DATA_DIR / "insiders_market.csv"
    if not path.exists():
        return
    flagged = defaultdict(set)
    for r in csv.DictReader(path.open(encoding="utf-8-sig")):
        if r.get("유형") != "임원" or r.get("방법") not in ("장내매수", "장외매수"):
            continue
        code = (r.get("종목코드") or "").strip()
        day = (r.get("보고일") or "").replace("-", "")
        if code and len(day) == 8:
            flagged[day].add(code)
    if not flagged:
        return
    SIGNALS["임원 장내매수 공시일"] = lambda rows, _f=flagged: _f.get(rows[0]["일자"], set())
    print(f"  임원 매수 신호 {sum(len(v) for v in flagged.values())}건 "
          f"({min(flagged)}~{max(flagged)}) — 이 기간만 표본이 된다")


def add_volume_signal(panel: dict, days: list[str]) -> None:
    """거래량 급증은 과거 20일이 필요해 패널이 다 만들어진 뒤에 붙인다."""
    hist = defaultdict(list)
    flagged = {}
    for d in days:
        today_set = set()
        for r in panel[d]:
            h = hist[r["종목코드"]]
            if len(h) >= 20 and r["거래대금"] >= MIN_TURNOVER:
                avg = sum(h[-20:]) / 20
                if avg > 0 and r["거래량"] >= avg * 5:
                    today_set.add(r["종목코드"])
            h.append(r["거래량"])
        flagged[d] = today_set
    SIGNALS["거래량 20일평균 5배"] = lambda rows, _f=flagged: _f[rows[0]["일자"]]


MAX_GAP_DAYS = 12      # 영업일 h 칸 뒤가 달력으로 이 이상 떨어져 있으면 구멍이다


def forward_returns(panel: dict, days: list[str]) -> dict:
    """(일자, 종목코드) → {1: 익일수익률%, 5: 5일수익률%}

    수집이 끊겨 날짜가 띄엄띄엄하면 '다음 칸'이 실제로는 몇 달 뒤일 수 있다.
    그걸 익일 수익률로 세면 표 전체가 조용히 망가지므로 달력 간격을 확인한다.
    """
    close = {d: {r["종목코드"]: r["종가"] for r in panel[d]} for d in days}
    ds = [date(int(d[:4]), int(d[4:6]), int(d[6:])) for d in days]
    out = {}
    skipped = 0
    for i, d in enumerate(days):
        for h in HORIZONS:
            j = i + h
            if j >= len(days):
                continue
            if (ds[j] - ds[i]).days > MAX_GAP_DAYS * h:
                skipped += 1
                continue
            for code, px in close[d].items():
                if not px:
                    continue
                nxt = close[days[j]].get(code)
                if nxt:
                    out.setdefault((d, code), {})[h] = (nxt / px - 1) * 100
    if skipped:
        print(f"  ※ 날짜가 끊긴 구간 {skipped}곳은 전방수익률에서 제외")
    return out


def evaluate(panel, days, fwd) -> list[dict]:
    results = []
    for label, fn in SIGNALS.items():
        buckets = {h: [] for h in HORIZONS}
        base = {h: [] for h in HORIZONS}
        day_ex, day_n = {}, {}      # 날짜별 초과수익 · 날짜별 걸린 종목 수
        day_hit, day_base = {}, {}  # 날짜별 신호 평균 · 기준선
        n_days = 0
        errs = 0
        for d in days:
            rows = panel[d]
            if not rows:
                continue
            try:
                hit = fn(rows)
            except Exception:
                # 신호 계산이 터진 날을 말없이 빼면 표본만 줄고, 그 통계를
                # '이 신호는 이만큼 먹혔다' 로 읽게 된다. 몇 번 터졌는지 적는다.
                errs += 1
                continue
            # 기준선 — 같은 날 살 수 있었던 전 종목. 시장이 오른 걸
            # 신호 덕으로 착각하지 않으려면 반드시 같은 날끼리 비교해야 한다.
            tradable = [r["종목코드"] for r in rows if r["거래대금"] >= MIN_TURNOVER]
            if not hit:
                continue
            n_days += 1
            for h in HORIZONS:
                hv, bv = [], []
                for c in hit:
                    v = fwd.get((d, c), {}).get(h)
                    if v is not None:
                        buckets[h].append(v); hv.append(v)
                for c in tradable:
                    v = fwd.get((d, c), {}).get(h)
                    if v is not None:
                        base[h].append(v); bv.append(v)
                # 그날 하루의 초과수익 한 개. 종목이 몇 개 걸렸든 하루는 하루다.
                if hv and bv:
                    day_hit.setdefault(h, []).append(statistics.fmean(hv))
                    day_base.setdefault(h, []).append(statistics.fmean(bv))
                    day_ex.setdefault(h, []).append(
                        statistics.fmean(hv) - statistics.fmean(bv))
                    day_n.setdefault(h, []).append(len(hv))

        if errs:
            print(f"  ⚠ {label}: 계산이 {errs}일 터져 표본에서 빠졌습니다 "
                  f"(평가일 {len(days)}일 중)")
        row = {"신호": label, "발생일수": n_days, "표본": len(buckets[1]),
               "계산실패일": errs}
        for h in HORIZONS:
            b, bs = buckets[h], base[h]
            if not b:
                row[f"D+{h}평균"] = row[f"D+{h}기준선"] = row[f"D+{h}초과"] = None
                row[f"D+{h}승률"] = None
                continue
            # 평균·기준선도 날짜 기준으로 낸다. 초과만 날짜 기준으로 두면
            # 표에서 '평균 − 기준선 ≠ 초과' 가 되어 읽는 사람이 셈을 못 맞춘다.
            per_h, per_b = day_hit.get(h, []), day_base.get(h, [])
            m = statistics.fmean(per_h) if per_h else statistics.fmean(b)
            bm = statistics.fmean(per_b) if per_b else (
                statistics.fmean(bs) if bs else 0.0)
            row[f"D+{h}평균"] = round(m, 2)
            row[f"D+{h}중앙"] = round(statistics.median(b), 2)
            row[f"D+{h}기준선"] = round(bm, 2)
            row[f"D+{h}승률"] = round(sum(1 for x in b if x > 0) / len(b) * 100, 1)

            # ── 초과수익을 '날짜당 한 번' 으로 센다 ─────────────────
            # 종목×일자를 전부 한 표본으로 묶으면, 종목이 많이 걸린 날이
            # 그 수만큼 표에 반영된다. 급락 신호가 그랬다 — 8,251건 중 35%가
            # 상위 5일(폭락일)에서 나왔고, 그 며칠이 전체 평균을 +1.76% 로
            # 끌어올렸다. 평범한 날만 보면 -1.93% 다.
            #
            # 사람은 '어느 날 하루' 를 살아간다. 하루를 한 표본으로 세는 것이
            # 실제로 겪는 값에 가깝다. 종목 단위 평균은 참고로만 남긴다.
            per = day_ex.get(h, [])
            if per:
                dm = statistics.fmean(per)
                row[f"D+{h}초과"] = round(dm, 2)
                row[f"D+{h}종목평균초과"] = round(m - bm, 2)
                # 같은 날 종목들은 함께 움직이므로 서로 독립이 아니다.
                # 표준오차도 '날짜 수' 로 잡아야 한다.
                sd = statistics.pstdev(per) if len(per) > 1 else 0.0
                se = sd / (len(per) ** 0.5) if per else 0.0
                row[f"D+{h}유의"] = "O" if se and abs(dm) > 2 * se else "-"
                row[f"D+{h}날짜수"] = len(per)
                # 표본이 며칠에 몰려 있으면 그 며칠을 재는 것이지 신호를
                # 재는 게 아니다. 상위 5일 비중을 같이 적는다.
                cnt = sorted(day_n.get(h, []), reverse=True)
                row[f"D+{h}상위5일비중"] = (round(sum(cnt[:5]) / sum(cnt) * 100)
                                        if sum(cnt) else 0)
            else:
                row[f"D+{h}초과"] = round(m - bm, 2)
                row[f"D+{h}유의"] = "-"
        results.append(row)
    return results


def main() -> None:
    argv = sys.argv[1:]
    n = DAYS
    if "--days" in argv:
        n = int(argv[argv.index("--days") + 1])
    refresh = "--refresh" in argv

    import os
    if os.environ.get("KRX_DOWN") != "1" and not config.setup_krx():
        raise SystemExit("KRX 계정이 필요합니다 (secrets.env 의 KRX_ID/KRX_PW).")

    if "--fill" in argv:
        limit = int(argv[argv.index("--fill") + 1])
        fill(trading_days(n), limit)
        return

    if "--cached" in argv:
        # 이미 받아 둔 날짜만으로 평가한다. KRX 가 막혀 있을 때 쓴다.
        days = sorted(p.stem for p in PANEL.glob("*.csv"))
        panel = {d: load_day(d) for d in days}
        print(f"캐시 {len(days)}일만 사용 ({days[0]} ~ {days[-1]})")
    else:
        days = trading_days(n)
        print(f"{days[0]} ~ {days[-1]} · {len(days)}영업일 패널 구성")
        panel = build(days, refresh)

    want = len(days)
    days = [d for d in days if panel.get(d)]
    if len(days) < want:
        print(f"  ※ {want}일 중 {len(days)}일만 수집됨 — 나머지는 KRX 가 막았다")
    if len(days) < 40:
        print(f"\n⚠ 영업일 {len(days)}일은 신호를 재기에 짧다. 이 기간의 장세를 잰 것에\n"
              f"  가깝다는 점을 감안하고, 나중에 다시 채워서 재실행할 것.\n")
    add_volume_signal(panel, days)
    add_insider_signal()

    fwd = forward_returns(panel, days)
    print(f"\n전방수익률 {len(fwd):,}건 산출 · 신호 {len(SIGNALS)}종 평가\n")
    results = evaluate(panel, days, fwd)

    out = config.DATA_DIR / "edge.csv"
    config.write_csv(out, results)

    print(f'{"신호":<26}{"표본":>7}{"D+1평균":>9}{"기준선":>8}{"초과":>8}{"승률":>7}'
          f'{"유의":>5}{"상위5일":>7}{"D+5초과":>9}')
    print("─" * 82)
    for r in sorted(results, key=lambda x: -(x.get("D+1초과") or -99)):
        f_ = lambda v, s="": f"{v:+.2f}{s}" if v is not None else "-"
        print(f'{r["신호"]:<26}{r["표본"]:>7,}{f_(r.get("D+1평균")):>9}'
              f'{f_(r.get("D+1기준선")):>8}{f_(r.get("D+1초과")):>8}'
              f'{(str(r.get("D+1승률")) + "%") if r.get("D+1승률") else "-":>7}'
              f'{r.get("D+1유의","-"):>5}{str(r.get("D+1상위5일비중","-"))+"%":>7}'
              f'{f_(r.get("D+5초과")):>9}')

    print(f"\n저장 → {out}")
    print("\n초과 = 신호 종목 평균 − 같은 날 전 종목 평균. 이게 0 근처면 신호가 아니라")
    print("그냥 그날 시장이 움직인 것이다. 왕복 비용 0.4%p 는 초과에서 더 빼고 봐야 한다.")


if __name__ == "__main__":
    main()
