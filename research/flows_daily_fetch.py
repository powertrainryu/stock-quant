"""날짜별 수급(기관·외국인 순매수 금액) 전 종목 2019~ — KRX 하루치 시장 전체 호출.

'평소의 N배' 같은 스파이크 신호는 날짜별 자료가 있어야 잰다. 종목별 이력은
종목당 9초라 못 받고, 하루치 시장 전체는 0.6초에 온다: 거래일 × 4회.
DATA_DIR/flows_daily/YYYYMMDD.csv 로 하루 한 파일. 끊겨도 있는 날은 건너뛴다.
세션 1시간 → 40분마다 재로그인. 연속 실패 3회면 멈춘다(차단 방지).
"""
import sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

OUT = config.DATA_DIR / "flows_daily"
OUT.mkdir(exist_ok=True)


def main():
    px = pd.read_csv(config.DATA_DIR / "sector_px" / "KS11.csv", index_col=0, dtype={0: str})
    days = [str(d) for d in px.index if str(d) >= "20190102"]
    todo = [d for d in days if not (OUT / f"{d}.csv").exists()]
    print(f"거래일 {len(days)} · 이미 {len(days) - len(todo)} · 받을 것 {len(todo)}", flush=True)
    print("KRX 가 식도록 15분 기다립니다…", flush=True)
    time.sleep(900)
    config.setup_krx()
    from pykrx import stock
    last_login, streak, t0 = time.time(), 0, time.time()
    for i, d in enumerate(todo, 1):
        if time.time() - last_login > 2400:
            config.setup_krx()
            last_login = time.time()
        got, failed = {}, False
        try:
            for market in ("KOSPI", "KOSDAQ"):
                for inv, key in (("기관합계", "기관"), ("외국인", "외인")):
                    df = stock.get_market_net_purchases_of_equities(d, d, market, inv)
                    # pykrx 는 오류를 삼키고 빈 표를 준다 — 빈 표도 실패다.
                    # 2026-09-26 에 이걸 못 잡아 실패 호출을 7,400번 보냈다.
                    if df is None or len(df) == 0:
                        failed = True
                        break
                    for code, r in df.iterrows():
                        got.setdefault(str(code), {"종목코드": str(code)})[key] = float(r["순매수거래대금"])
                    time.sleep(0.5)
                if failed:
                    break
        except Exception as e:
            failed = True
            print(f"  {d} 예외({type(e).__name__}: {str(e)[:60]})", flush=True)
        if failed:
            streak += 1
            print(f"  {d} 실패 {streak}회째", flush=True)
            if streak >= 3:
                print("  연속 3회 실패 — 멈춥니다(차단 방지)", flush=True)
                break
            time.sleep(60)
            config.setup_krx()                      # 한 번 다시 로그인해 본다
            last_login = time.time()
            continue
        streak = 0
        if got:
            config.write_csv(OUT / f"{d}.csv", list(got.values()))
        if i % 50 == 0:
            time.sleep(10)                          # 50일마다 숨 고르기
        if i % 100 == 0:
            el = time.time() - t0
            print(f"  {i}/{len(todo)} · {d} · 경과 {el/60:.0f}분 · 남은 예상 {el/i*(len(todo)-i)/60:.0f}분", flush=True)
    print(f"끝 — 파일 {len(list(OUT.glob('*.csv')))}개", flush=True)


if __name__ == "__main__":
    main()
