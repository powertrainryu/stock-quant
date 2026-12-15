"""[18차] 밸류업 '회사' 효과 — 날짜가 아니라 그런 회사를 들고 있으면 비슷한 회사보다 나았나.

왜: 17차에서 밸류업 공시는 '같은 종목 아무 날' 을 못 이겼다(날짜 효과 없음). 남은 질문은
'밸류업을 내는 회사' 가 같은 업종·비슷한 크기·비슷한 직전 흐름의 회사보다 6~12개월 나았나다.

결과 보기 전에 고정(2026-10-31)
  처치   회사별 첫 '기업가치제고계획' 공시(정정 제외). 진입 = 다음 거래일 종가. 60일 평균 거래대금 5억+.
  대조   같은 KRX 업종(sectors.csv), 진입일에 가격 있고 거래대금 5억+, 그리고
         A안: 진입 뒤 250거래일 안에 밸류업을 안 낸 회사 / B안: 시험 끝까지 안 낸 회사(더 엄격)
         가까운 5곳 = |log10 거래대금 차| + |직전 250일 수익률 차|/50 가 작은 순
  잼     126·250 거래일 수익률(-60~+100% 자름, 폐지 -60) 차이 = 처치 - 대조 5곳 평균
         비교용으로 진입 전 250일(이미 올라 있었나)도 같이 잰다
  통과   250일 차이 평균이 비용 0.4%p 빼고 +3%p 이상 · 중앙값 > 0 ·
         공시 연도 2024·2025 둘 다 플러스 · A안·B안 둘 다 플러스
한계   업종은 지금 구성. 시가총액 대신 거래대금으로 크기를 맞췄다(KRX 막힘).

결과(2026-10-31) — 통과(단, 국면 하나뿐)
  A안 136건 250일 +15.4%p(중앙 +9.9·이긴 60%) · B안 132건 +17.2%p(중앙 +14.4·63%) · 126일은 +6~7(중앙 0 근처)
  공시 연도 2024 +11.0~13.5 · 2025 +22.6~23.2 · 위아래 5% 자른 평균 +16.1
  위약(안 낸 회사를 처치인 척 같은 방법으로) 10번 평균 -6.9~+7.3 → 실제가 10/10 이김 = 짝짓기 방법 탓 아님
  금융 24건 +37.0 · 금융 빼고 108건 +12.8(중앙 +10.3) — 금융만의 일은 아님. IT서비스·일반서비스는 마이너스
  진입 전 250일도 +2.9~5.6 앞서 있었다(짝짓기가 직전 흐름을 다 못 맞춤)
  → '밸류업을 낸 회사' 는 1년 단위로 비슷한 회사보다 나았다. 효과는 6개월보다 1년에서 크다.
  ⚠ 2024-05 정책 시작 뒤 한 국면뿐이다. 저PBR·고배당(시가총액 못 받아 못 맞춤)이 진짜 원인일 수 있다.
    화면에는 '사실' 로만 붙이고(검증된 신호 점검표), 사라는 신호로 쓰지 않는다.
"""
import bisect
import datetime as dt
import statistics as st
import sys
from collections import defaultdict
from pathlib import Path

import numpy as np

sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config
import overhang_test as O

WORD = "기업가치제고계획"
NOT = ("정정", "자회사", "종속회사", "취소", "철회")


def main():
    C, V = O.load_px()
    days = list(C.index)
    R, Vv = C.values, V.fillna(0).values
    col = {c: j for j, c in enumerate(C.columns)}
    sec = {r["종목코드"]: r["업종명"] for r in config.read_csv(config.DATA_DIR / "sectors.csv")}
    bysec = defaultdict(list)
    for c, s in sec.items():
        if c in col:
            bysec[s].append(col[c])

    rows = []
    for f in ("titles_I_2022.csv", "titles_B_2022.csv", "titles_raw.csv"):
        rows += config.read_csv(config.DATA_DIR / f)
    first = {}
    for r in sorted(rows, key=lambda r: r["일자"]):
        t = r["제목"].replace(" ", "")
        if WORD in t and not any(n in t for n in NOT) and r["종목코드"] in col:
            first.setdefault(r["종목코드"], r["일자"])
    ann = {col[c]: bisect.bisect_right(days, d) for c, d in first.items()}   # 열 → 진입 인덱스

    def ret(j, a, b):
        x, y = R[a, j], R[b, j]
        if not x > 0:
            return None
        return float(np.clip((y / x - 1) * 100, -60, 100)) if y > 0 else -60.0

    res = {"A": defaultdict(list), "B": defaultdict(list)}
    for c, d in first.items():
        j, a = col[c], ann[col[c]]
        if c not in sec or a < 260 or a + 250 >= len(days):
            continue
        turn = np.nanmean(R[a - 60:a] * Vv[a - 60:a], axis=0)
        if not turn[j] >= 5e8:
            continue
        pre = ret(j, a - 250, a)
        if pre is None:
            continue
        for plan in ("A", "B"):
            cand = []
            for k in bysec[sec[c]]:
                if k == j or not turn[k] >= 5e8:
                    continue
                ak = ann.get(k)
                if ak is not None and (plan == "B" or ak <= a + 250):
                    continue
                pk = ret(k, a - 250, a)
                if pk is None:
                    continue
                cand.append((abs(np.log10(turn[k]) - np.log10(turn[j])) + abs(pk - pre) / 50, k))
            if len(cand) < 5:
                continue
            ctl = [k for _, k in sorted(cand)[:5]]
            out = {}
            for h in (126, 250):
                rc = [ret(k, a, a + h) for k in ctl]
                out[h] = ret(j, a, a + h) - st.mean(x for x in rc if x is not None)
            out["pre"] = pre - st.mean(ret(k, a - 250, a) for k in ctl)
            res[plan][d[:4]].append(out)

    for plan, by in res.items():
        L = [x for v in by.values() for x in v]
        if not L:
            continue
        print(f"\n{plan}안 ({'250일 안에 안 낸 회사' if plan == 'A' else '끝까지 안 낸 회사'}와 비교) · {len(L)}건")
        for h in (126, 250, "pre"):
            v = [x[h] for x in L]
            lab = "진입 전 250일" if h == "pre" else f"{h}일"
            print(f"   {lab:<12} 평균 {st.mean(v):+6.1f}%p · 중앙 {st.median(v):+6.1f} · 이긴 비율 {sum(1 for x in v if x > 0) / len(v) * 100:3.0f}%")
        print("   공시 연도별 250일: " + " · ".join(f"{y} {st.mean(x[250] for x in v):+.1f}({len(v)})" for y, v in sorted(by.items())))


if __name__ == "__main__":
    main()
