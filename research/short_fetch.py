"""공매도 잔고 — 기준일(월말)마다 시장 전체 스냅샷(KRX). 기준일 93 × 시장 2 ≈ 190회.

빈 표는 실패다(pykrx 는 오류를 삼킨다). 연속 3회면 멈춘다. 호출 간격 0.7초.
DATA_DIR/short_hist.csv: 기준일·종목코드·공매도잔고·상장주식수·공매도금액·시가총액·비중
"""
import json, sys, time
from pathlib import Path
import pandas as pd
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import sector_test as S

OUT = config.DATA_DIR / "short_hist.csv"
DONE = config.DATA_DIR / "short_hist_done.json"


def main():
    px = pd.read_csv(config.DATA_DIR / "sector_px" / "KS11.csv", index_col=0, dtype={0: str})
    forms = [d for d in S.month_ends([str(d) for d in px.index]) if d >= "20190101"]
    rows = config.read_csv(OUT) if OUT.exists() else []
    done = set(json.loads(DONE.read_text())) if DONE.exists() else set()
    todo = [d for d in forms if d not in done]
    print(f"기준일 {len(forms)} · 이미 {len(done)} · 받을 것 {len(todo)}", flush=True)
    config.setup_krx()
    from pykrx import stock
    streak = 0
    for i, d in enumerate(todo, 1):
        got, failed = [], False
        for market in ("KOSPI", "KOSDAQ"):
            try:
                df = stock.get_shorting_balance_by_ticker(d, market)
            except Exception:
                df = None
            if df is None or len(df) == 0:
                failed = True
                break
            for code, r in df.iterrows():
                got.append({"기준일": d, "종목코드": str(code), "공매도잔고": float(r["공매도잔고"]),
                            "상장주식수": float(r["상장주식수"]), "공매도금액": float(r["공매도금액"]),
                            "시가총액": float(r["시가총액"]), "비중": float(r["비중"])})
            time.sleep(0.7)
        if failed:
            streak += 1
            print(f"  {d} 실패 {streak}회째", flush=True)
            if streak >= 3:
                print("  연속 3회 실패 — 멈춥니다", flush=True)
                break
            time.sleep(30)
            continue
        streak = 0
        rows += got
        done.add(d)
        if i % 10 == 0:
            config.write_csv(OUT, rows)
            DONE.write_text(json.dumps(sorted(done)))
            print(f"  {i}/{len(todo)} · {d} · 누적 {len(rows):,}행", flush=True)
    config.write_csv(OUT, rows)
    DONE.write_text(json.dumps(sorted(done)))
    print(f"끝 — {len(rows):,}행 · 기준일 {len(done)}개", flush=True)


if __name__ == "__main__":
    main()
