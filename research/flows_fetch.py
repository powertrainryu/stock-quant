"""수급 — 기준일마다 최근 20일·60일 기관·외국인 누적 순매수(KRX).

종목별 전체 이력은 종목당 9초(2,600종목 = 6.7시간)라 못 쓴다. 기간 합계 호출은
한 번에 시장 전체를 주고 0.6초다. 기준일 × 창2 × 시장2 × 투자자2 = 약 700회.
KRX 세션은 1시간이면 만료되므로 40분마다 다시 로그인한다.
끊겨도 기준일 단위로 이어받는다.
"""
import json, sys, time, datetime as dt
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S

OUT = config.DATA_DIR / "flows_hist.csv"
DONE = config.DATA_DIR / "flows_hist_done.json"
WINDOWS = {"20": 30, "60": 90}          # 이름: 달력일수


def main():
    px = pd.read_csv(config.DATA_DIR / "sector_px" / "KS11.csv", index_col=0, dtype={0: str})
    days = [str(d) for d in px.index]
    forms = [d for d in S.month_ends(days) if d >= "20190101"]
    rows = config.read_csv(OUT) if OUT.exists() else []
    done = set(json.loads(DONE.read_text())) if DONE.exists() else set()
    todo = [d for d in forms if d not in done]
    print(f"기준일 {len(forms)}개 · 이미 {len(done)} · 받을 것 {len(todo)}", flush=True)
    config.setup_krx()
    from pykrx import stock
    last_login = time.time()
    for i, d0 in enumerate(todo, 1):
        if time.time() - last_login > 2400:          # 40분마다 재로그인(세션 1시간)
            config.setup_krx()
            last_login = time.time()
        d = dt.date(int(d0[:4]), int(d0[4:6]), int(d0[6:]))
        got = {}
        try:
            for wname, wdays in WINDOWS.items():
                bgn = (d - dt.timedelta(days=wdays)).strftime("%Y%m%d")
                for market in ("KOSPI", "KOSDAQ"):
                    for inv, key in (("기관합계", "기관"), ("외국인", "외인")):
                        df = stock.get_market_net_purchases_of_equities(bgn, d0, market, inv)
                        for code, r in df.iterrows():
                            g = got.setdefault(str(code), {"기준일": d0, "종목코드": str(code)})
                            g[f"{key}{wname}"] = float(r["순매수거래대금"])
                        time.sleep(0.1)
        except Exception as e:
            print(f"  {d0} 실패({type(e).__name__}) — 여기까지 저장하고 멈춥니다", flush=True)
            break
        rows += list(got.values())
        done.add(d0)
        if i % 10 == 0:
            config.write_csv(OUT, rows)
            DONE.write_text(json.dumps(sorted(done)))
            print(f"  {i}/{len(todo)} · {d0} · 누적 {len(rows):,}행", flush=True)
    config.write_csv(OUT, rows)
    DONE.write_text(json.dumps(sorted(done)))
    print(f"끝 — {len(rows):,}행 · 기준일 {len(done)}개", flush=True)


if __name__ == "__main__":
    main()
