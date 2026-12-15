"""대표 종목 — 크게 오르기 직전 열흘에 무슨 일이 있었나 (가설 찾기용, 검증용 아님).

섹터별 대표 2개씩. 각 종목에서 20거래일 상승률이 큰 구간(겹치지 않게)을 상위 N개 뽑고,
시작일 직전 10거래일의 사건을 늘어놓는다:
  수급 스파이크(그날 기관+외인 ÷ 60일 평균 절대값) · 5일 연속 순매수 · 공시(주요사항·거래소, 톤)
  · 실적 보고서 제출 · 직전 20일 수익률(시장 대비)
마지막에 "급등 직전 열흘" 과 "아무 날이나 열흘" 에서 각 사건이 나타난 빈도를 비교한다 —
자주 앞서 나타난 것이 가설이다. **여기서 찾은 규칙을 이 종목들로 검증하면 안 된다.**
"""
import bisect, random, statistics as st, sys
from collections import defaultdict, Counter
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path.home() / ".side/app"))
sys.path.insert(0, str(Path(__file__).parent))
import config, explain as ex
import sector_test as S

REPS = [("바이오", "알테오젠"), ("바이오", "셀트리온"), ("반도체", "삼성전자"), ("반도체", "SK하이닉스"),
        ("반도체장비", "한미반도체"), ("반도체장비", "이오테크닉스"), ("자동차", "현대자동차"), ("자동차", "기아"),
        ("로봇", "로보티즈"), ("로봇", "레인보우로보틱스"), ("2차전지", "LG에너지솔루션"), ("2차전지", "에코프로"),
        ("조선방산", "HD현대중공업"), ("조선방산", "한화에어로스페이스")]
TOP, LOOK, JUMP = 6, 10, 25.0          # 종목당 급등 구간 수 · 직전 관찰일 · 20일 상승 기준(%)


def main():
    cc = {r["corp_name"]: str(r["stock_code"]).strip()
          for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if str(r.get("stock_code", "")).strip()}
    C, V, _ = S.load()
    days = list(C.index)
    pos = {d: i for i, d in enumerate(days)}
    R = C.values
    col = {c: j for j, c in enumerate(C.columns)}
    mkt = np.nanmean(np.where(R > 0, R, np.nan) / np.roll(np.where(R > 0, R, np.nan), 20, axis=0) - 1, axis=1) * 100

    F = np.full(R.shape, np.nan)
    # 수급: KRX 날짜별 파일(금액)이 있으면 그걸, 없으면 네이버 종목별 파일(수량×종가 ≈ 금액)
    fdir = config.DATA_DIR / "flows_daily"
    for f in sorted(fdir.glob("*.csv")):
        i = pos.get(f.stem)
        if i is None:
            continue
        for r in config.read_csv(f):
            j = col.get(r["종목코드"])
            if j is not None:
                F[i, j] = float(r.get("기관") or 0) + float(r.get("외인") or 0)
    ndir = config.DATA_DIR / "naver_flows"
    for f in sorted(ndir.glob("*.csv")):
        j = col.get(f.stem)
        if j is None:
            continue
        for r in config.read_csv(f):
            i = pos.get(r["일자"])
            if i is not None and np.isnan(F[i, j]):
                F[i, j] = (float(r["기관수량"] or 0) + float(r["외인수량"] or 0)) * float(r["종가"] or 0)
    has_flow = np.isfinite(F).any()
    usual = pd.DataFrame(np.abs(np.nan_to_num(F))).rolling(60, min_periods=30).mean().shift(1).values

    titles = defaultdict(list)
    for f in ("titles_B_2019.csv", "titles_I_2019.csv", "titles_B_2022.csv", "titles_I_2022.csv", "titles_raw.csv"):
        p = config.DATA_DIR / f
        if p.exists():
            for r in config.read_csv(p):
                titles[r["종목코드"]].append((r["일자"], r["제목"]))
    for c in titles:
        titles[c].sort()
    qdates = defaultdict(list)
    for r in config.read_csv(config.DATA_DIR / "qfin.csv"):
        qdates[r["종목코드"]].append(r["접수일"])
    for c in qdates:
        qdates[c].sort()

    def events_before(c, j, i):
        """i 직전 LOOK 거래일의 사건 요약 → (표시문자열, 태그집합)."""
        lo, hi = days[max(0, i - LOOK)], days[i]
        tags, bits = set(), []
        if has_flow:
            seg = F[max(0, i - LOOK):i + 1, j]; us = usual[max(0, i - LOOK):i + 1, j]
            with np.errstate(all="ignore"):
                ratio = np.where(us > 0, seg / us, np.nan)
            if np.isfinite(ratio).any():
                mx = np.nanmax(ratio)
                if mx >= 5:
                    tags.add("수급5배"); bits.append(f"수급 {mx:.0f}배")
                elif mx >= 3:
                    tags.add("수급3배"); bits.append(f"수급 {mx:.0f}배")
                if (np.nan_to_num(seg[-5:]) > 0).all() and len(seg) >= 5:
                    tags.add("5일연속매수"); bits.append("5일연속매수")
        for d, t in titles.get(c, ()):
            if lo <= d <= hi:
                tone = ex.explain(t)["톤"] or "참고"
                tags.add(f"공시:{tone}"); bits.append(f"{d[4:]}{tone}·{t[:14]}")
        if any(lo <= d <= hi for d in qdates.get(c, ())):
            tags.add("실적발표"); bits.append("실적발표")
        r20 = (R[i, j] / R[i - 20, j] - 1) * 100 if i >= 20 and R[i - 20, j] > 0 else None
        if r20 is not None:
            if r20 <= mkt[i]:
                tags.add("아직안오름")
            bits.append(f"직전20일 {r20:+.0f}%(시장 {mkt[i]:+.0f}%)")
        return " · ".join(bits) or "-", tags

    all_tags, base_tags, n_ev, n_base = Counter(), Counter(), 0, 0
    rng = random.Random(3)
    for sector, name in REPS:
        c = cc.get(name)
        j = col.get(c)
        if j is None:
            print(f"■ {sector} {name}: 자료 없음\n"); continue
        fwd = np.full(R.shape[0], np.nan)
        for i in range(61, R.shape[0] - 20):
            if R[i, j] > 0 and R[i + 20, j] > 0:
                fwd[i] = (R[i + 20, j] / R[i, j] - 1) * 100
        order = [i for i in np.argsort(-np.nan_to_num(fwd, nan=-1e9)) if fwd[i] >= JUMP]
        picked = []
        for i in order:
            if all(abs(i - k) > 30 for k in picked):
                picked.append(int(i))
            if len(picked) >= TOP:
                break
        print(f"■ {sector} · {name} — 20일 +{JUMP:.0f}% 넘는 급등 {len(picked)}구간 (직전 {LOOK}일 사건)")
        for i in sorted(picked):
            desc, tags = events_before(c, j, i)
            all_tags.update(tags); n_ev += 1
            print(f"  {days[i]} → +{fwd[i]:.0f}%  │ {desc[:110]}")
        for _ in range(30):                                   # 같은 종목 아무 날이나 — 기저율
            i = rng.randint(61, R.shape[0] - 21)
            if R[i, j] > 0:
                _, tags = events_before(c, j, i); base_tags.update(tags); n_base += 1
        print()

    print("━━ 사건별 빈도: 급등 직전 vs 아무 날 (몇 배 자주 나타나나) ━━")
    for t in sorted(set(all_tags) | set(base_tags), key=lambda t: -(all_tags[t] / max(1, n_ev))):
        a, b = all_tags[t] / max(1, n_ev) * 100, base_tags[t] / max(1, n_base) * 100
        print(f"  {t:<12} 급등 직전 {a:5.1f}%  아무 날 {b:5.1f}%  → {a / b if b else float('inf'):4.1f}배")
    print(f"\n급등 {n_ev}건 · 기저 {n_base}건 · 수급 자료 {'있음' if has_flow else '없음(수급 태그 생략)'}")


if __name__ == "__main__":
    main()
