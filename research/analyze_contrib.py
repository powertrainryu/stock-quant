"""기간별 업종·시장 기여 분석(12-16 형 리뷰: '2017~20 -10.4% vs 2020~ +24.3% 는 무엇이 만들었나').

실전 규칙 Y8-keep+SL20, 체결 모델 D, 8칸, 자리 5벌 평균. 매달 칸마다 '칸 값 × (수익-1) / 계좌' 를 기여로 쌓는다.
  기여(연 %p)  = 그 기간 월 기여 합 ÷ 햇수 (단순합 — 복리 아님, 합치면 대략 연 산술수익)
  비중(%)      = 보유 칸 값 / 계좌, 그 기간 평균
업종 = DART 표준산업분류 앞 2자리(중분류). 시장 = KRX 시세의 KOSPI/KOSDAQ.
  python research/analyze_contrib.py   → backtest/contrib.md
"""
import sys
from collections import defaultdict
from pathlib import Path
sys.argv = [sys.argv[0], "--exec=D"]
import timing_manage as T
import config

KSIC2 = {"10": "식료품", "11": "음료", "13": "섬유", "14": "의복", "15": "가죽·신발", "16": "목재", "17": "펄프·종이",
         "18": "인쇄", "19": "석유정제", "20": "화학", "21": "의약품", "22": "고무·플라스틱", "23": "비금속광물",
         "24": "1차금속", "25": "금속가공", "26": "전자부품·반도체", "27": "의료·정밀기기", "28": "전기장비", "29": "기계",
         "30": "자동차", "31": "조선·기타운송", "32": "가구", "33": "기타제조", "35": "전기·가스", "41": "건설(종합)",
         "42": "건설(전문)", "45": "자동차판매", "46": "도매", "47": "소매", "49": "육상운송", "50": "해운", "51": "항공",
         "52": "창고·운송서비스", "55": "숙박", "56": "음식점", "58": "출판·SW", "59": "영상·음반", "60": "방송",
         "61": "통신", "62": "IT서비스", "63": "정보서비스", "64": "금융(은행·지주)", "65": "보험", "66": "금융(증권 등)",
         "68": "부동산", "70": "연구개발", "71": "전문서비스", "72": "건축·엔지니어링", "73": "기타전문", "74": "사업시설",
         "75": "사업지원", "85": "교육", "86": "보건", "90": "예술", "91": "스포츠·오락"}
ind = {r["종목코드"].zfill(6): (r.get("업종코드") or "")[:2] for r in config.read_csv(config.DATA_DIR / "induty.csv")}
SPLIT = "20200401"


def setup():
    corp = {str(r["stock_code"]).zfill(6): r["corp_code"]
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
    dates = T.months()
    need = {}
    for d in dates[:-1]:
        cc = {corp[c] for c, v in T.R.day(d).items() if c in corp and c[-1] == "0"
              and v["cap"] >= T.MS.MIN_MARKET_CAP and v["val"] >= T.MS.MIN_TURNOVER}
        for y in (T.fy_of(d), T.fy_of(d) - 1):
            need.setdefault(y, set()).update(cc)
    cache = {}

    def finc(y):
        if y not in cache:
            cache[y] = T.R.fin(y, sorted(need.get(y, ())))
        return cache[y]
    return dates, {d: T.Snap(d, corp, finc) for d in dates[:-1]}


def main():
    T.EXEC = "D"
    dates, snaps = setup()
    per = lambda d: "앞(2017-04~2020-03)" if d < SPLIT else "뒤(2020-04~)"
    yrs = {"앞(2017-04~2020-03)": sum(d < SPLIT for d in dates[:-1]) / 12, "뒤(2020-04~)": sum(d >= SPLIT for d in dates[:-1]) / 12}
    con = defaultdict(float); wt = defaultdict(float); mcnt = defaultdict(int)
    stock = defaultdict(float); sl = defaultdict(int); sells = defaultdict(int); held = defaultdict(set)
    n_off = len(T.OFFSETS)
    for off in T.OFFSETS:
        log = []
        T.simulate(snaps, dates, "Y8", "keep", "SL20", off, log=log)
        months_seen = set()
        for e in log:
            d, c = e[0], e[1]
            P = per(d)
            if e[2] == "SELL":
                sells[P] += 1; sl[P] += bool(e[4]); continue
            v, r, nav = e[2], e[3], e[4]
            row = T.R.day(d).get(c, {})
            sec = KSIC2.get(ind.get(c, ""), ind.get(c, "") or "?")
            mk = row.get("mk", "?")
            name = row.get("name", c)
            cval = v * (r - 1) / nav * 100
            for key in (("업종", sec), ("시장", mk)):
                con[(P,) + key] += cval / n_off
                wt[(P,) + key] += v / nav * 100 / n_off
            stock[(P, name, sec)] += cval / n_off
            held[P].add(c)
            if (off, d) not in months_seen:
                months_seen.add((off, d)); mcnt[P] += 1
    out = ["# 기간별 업종·시장 기여 (실전 규칙 Y8-keep+SL20 · 체결 D · 8칸 · 자리 5벌 평균)", "",
           "기여 = 월마다 칸 값×(수익−1)÷계좌 를 더해 햇수로 나눈 **연 %p(산술)**. 비중 = 그 기간 평균 보유 비중.", ""]
    for P in yrs:
        m = mcnt[P] / n_off
        tot = sum(v for k, v in con.items() if k[0] == P and k[1] == "업종")
        out += [f"## {P} — {yrs[P]:.1f}년 · 기여 합 연 {tot / yrs[P]:+.1f}%p · 거래 {sells[P] / n_off:.0f}건(그중 손절 {sl[P] / n_off:.0f}) · 거쳐 간 종목 {len(held[P])}", ""]
        out += ["| 시장 | 기여(연 %p) | 평균 비중 |", "|---|---|---|"]
        for (p, k, name), v in sorted(((k, v) for k, v in con.items() if k[0] == P and k[1] == "시장"), key=lambda x: -x[1]):
            out.append(f"| {name} | {v / yrs[P]:+.1f} | {wt[(p, k, name)] / m:.0f}% |")
        out += ["", "| 업종(중분류) | 기여(연 %p) | 평균 비중 |", "|---|---|---|"]
        rows = sorted(((k, v) for k, v in con.items() if k[0] == P and k[1] == "업종"), key=lambda x: -x[1])
        for (p, k, name), v in rows[:6] + [(("", "", "…"), None)] + rows[-4:]:
            out.append("| … | | |" if v is None else f"| {name} | {v / yrs[P]:+.1f} | {wt[(p, k, name)] / m:.0f}% |")
        out += ["", "| 종목 TOP5 / BOTTOM3 | 업종 | 기여(그 기간 합 %p) |", "|---|---|---|"]
        st = sorted(((k, v) for k, v in stock.items() if k[0] == P), key=lambda x: -x[1])
        for (p, n, s), v in st[:5] + st[-3:]:
            out.append(f"| {n} | {s} | {v:+.1f} |")
        out.append("")
    txt = "\n".join(out)
    Path(__file__).resolve().parent.parent.joinpath("backtest", "contrib.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
