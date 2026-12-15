"""자사주 매입 결정 — 표본 외 검증(2022-01~2025-07) + 최근 구간 같은 방식 재측정.

패널(미수정주가·정지종목 동결) 대신 FinanceDataReader 네이버 수정주가를 쓴다.
벤치마크 = 시장 지수(유가 KOSPI, 코스닥 KOSDAQ). 위약 = 같은 종목 무작위 날짜.
진입 = 공시 후 7일 이내 첫 거래일 종가. 같은 회사 90일 안 반복은 첫 건만.
"""
import bisect, random, statistics as st, sys, time, zlib
from collections import defaultdict
from pathlib import Path
import pandas as pd
import FinanceDataReader as fdr
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config, explain as ex
from tone_test import rule_of, d2

# 948종목 CSV — OneDrive 안에 두면 동기화 부담이 크다. 데이터 폴더에 둔다.
CACHE = config.DATA_DIR / "oos_px"
CACHE.mkdir(exist_ok=True)
START, END = "2021-12-01", "2026-09-10"
H = (5, 21, 63, 126)


def series(sym):
    f = CACHE / f"{sym}.csv"
    if f.exists():
        df = pd.read_csv(f, index_col=0, dtype={0: str})
    else:
        df = fdr.DataReader(sym, START, END)
        keep = [c for c in ("Close", "Volume") if c in df.columns]
        df = df[keep]
        df.index = df.index.strftime("%Y%m%d")
        df.to_csv(f)
        time.sleep(0.15)
    close = {str(k): float(v) for k, v in df["Close"].items() if v and v > 0}
    vol = ({str(k): float(v) for k, v in df["Volume"].items()}
           if "Volume" in df.columns else {})
    return close, vol


def bbk(t):
    t = t.replace(" ", "")
    if "처분" in t or "해지" in t or "결과보고서" in t:
        return None
    return "신탁" if "신탁" in t else ("직접" if "취득결정" in t else None)


def load_cases(path, tag):
    rows = [r for r in config.read_csv(path)
            if ex.explain(r["제목"])["톤"] == ex.GOOD
            and rule_of(r["제목"]) == "자기주식취득" and bbk(r["제목"])]
    rows.sort(key=lambda r: r["일자"])
    last, out = {}, []
    for r in rows:
        p = last.get(r["종목코드"])
        if p and (d2(r["일자"]) - d2(p)).days < 90:
            continue
        last[r["종목코드"]] = r["일자"]
        per = tag or (r["일자"][:4] if r["일자"] < "20250701" else "2025-1H")
        if not tag and r["일자"][:4] == "2025":
            per = "2025-1H"
        out.append({"code": r["종목코드"], "day": r["일자"], "mk": r["시장"],
                    "kind": bbk(r["제목"]), "per": per, "mon": r["일자"][:6]})
    return out


def main():
    idx_px = {"유가": series("KS11")[0], "코스닥": series("KQ11")[0]}
    cal = {m: sorted(v) for m, v in idx_px.items()}
    cases = (load_cases(config.DATA_DIR / "titles_B_2022.csv", None)
             + load_cases(config.DATA_DIR / "titles_raw.csv", "최근(25.07~)"))
    codes = sorted({c["code"] for c in cases})
    print(f"자사주 결정(회사당 90일 1건) {len(cases):,}건 · 종목 {len(codes):,}개 시세 받는 중", flush=True)
    px, fail = {}, 0
    for i, c in enumerate(codes, 1):
        try:
            px[c] = series(c)
        except Exception:
            fail += 1
        if i % 100 == 0:
            print(f"  {i}/{len(codes)} (실패 {fail})", flush=True)
    print(f"시세 확보 {len(px):,}/{len(codes):,} · 실패 {fail}\n", flush=True)

    def excess(code, mk, e, x):
        s, v = px.get(code, ({}, {}))
        a, b = s.get(e), s.get(x)
        if not a or not b or v.get(e, 1) <= 0 or v.get(x, 1) <= 0:
            return None
        I = idx_px[mk]
        return (b / a - 1) - (I[x] / I[e] - 1)

    def measure(label, cs, h):
        # 위약 날짜를 전 기간에서 뽑으면 2022 공시가 2026 대형주 랠리 구간과
        # 비교된다(지수 대비라 소형주가 크게 진다). 공시일 근처(±W 거래일,
        # 앞뒤 10일 제외)에서만 뽑아 시기 효과를 지운다.
        real, months, src = [], defaultdict(list), []
        for c in cs:
            if c["code"] not in px or c["mk"] not in cal:
                continue
            days = cal[c["mk"]]
            i = bisect.bisect_right(days, c["day"])
            if i + h >= len(days) or (d2(days[i]) - d2(c["day"])).days > 7:
                continue
            v = excess(c["code"], c["mk"], days[i], days[i + h])
            if v is None:
                continue
            real.append(v); months[c["mon"]].append(v); src.append((c, i))
        if len(real) < 30:
            return f"  {label:<16} {h:>3}일 표본 {len(real)}건 (부족)"
        a = st.median(real) * 100
        out = []
        for W in (60, 120):
            rng = random.Random(zlib.crc32(f"{label}{h}{W}".encode()))
            plac = []
            for _ in range(10):
                vv = []
                for c, i in src:
                    days = cal[c["mk"]]
                    lo, hi = max(0, i - W), min(len(days) - h - 1, i + W)
                    pool = [j for j in (rng.randint(lo, hi) for _t in range(8)) if abs(j - i) > 10]
                    if not pool:
                        continue
                    j = pool[0]
                    v = excess(c["code"], c["mk"], days[j], days[j + h])
                    if v is not None:
                        vv.append(v)
                if len(vv) >= 30:
                    plac.append(st.median(vv) * 100)
            pm = st.median(plac)
            out.append((W, pm, sum(1 for q in plac if a > q)))
        mw = sum(1 for v in months.values() if len(v) >= 5 and st.median(v) > 0)
        mt = sum(1 for v in months.values() if len(v) >= 5)
        eff = a - out[1][1]
        return (f"  {label:<16} {h:>3}일 {len(real):>5}건 실제{a:+5.1f} │ "
                f"위약±60 {out[0][1]:+5.1f}({out[0][2]:>2}/10) 위약±120 {out[1][1]:+5.1f}({out[1][2]:>2}/10)"
                f" │ 효과 {eff:+4.1f}%p")

    oos = [c for c in cases if c["per"] != "최근(25.07~)"]
    groups = [("표본외 전체", oos),
              ("  └ 신탁", [c for c in oos if c["kind"] == "신탁"]),
              ("  └ 직접", [c for c in oos if c["kind"] == "직접"]),
              ("  └ 유가", [c for c in oos if c["mk"] == "유가"]),
              ("  └ 코스닥", [c for c in oos if c["mk"] == "코스닥"])]
    for per in ("2022", "2023", "2024", "2025-1H", "최근(25.07~)"):
        groups.append((f"[{per}]", [c for c in cases if c["per"] == per]))
    for lbl, cs in groups:
        for h in H:
            print(measure(lbl, cs, h), flush=True)
        print(flush=True)


if __name__ == "__main__":
    main()
