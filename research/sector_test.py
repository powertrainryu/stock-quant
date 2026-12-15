"""섹터 전략 검증 — '추천주라고 해도 되는가'.

통과 기준(결과 보기 전에 고정)
  1. 비용 뺀 뒤 시장보다 한 달 +1%p 이상 (분기 +3%p)
  2. 해마다 같은 방향 — 연도의 75% 이상, 전체 달의 60% 이상에서 앞섬
  3. 무작위로 고른 같은 수의 섹터보다 확실히 나음 (위약 백분위 95 이상)

가격  DATA_DIR/sector_px (네이버 수정주가, 2018~). 현재 상장 종목만이라
      상장폐지 종목이 빠져 있다 — 소형주 많은 업종이 실제보다 좋게 나온다.
분류  KRX 업종(시장×업종, 10종목 이상) / 네이버 업종(5종목 이상). 둘 다
      '지금' 구성을 과거에 그대로 쓴다.
수익  업종 = 소속 종목 단순평균(종목별 -60%~+100% 로 자름). 시장 = 전 종목 같은 방식.
      비용은 바뀐 업종 비율 × 왕복 0.4%p.
"""
import random, statistics as st, sys
from collections import defaultdict
from pathlib import Path
import numpy as np
import pandas as pd
sys.path.insert(0, str(Path.home() / ".side/app"))
import config

PX = config.DATA_DIR / "sector_px"
COST = 0.4
K = 3


def load():
    close, vol = {}, {}
    for f in PX.glob("*.csv"):
        if f.stem in ("KS11", "KQ11"):
            continue
        df = pd.read_csv(f, index_col=0, dtype={0: str})
        df.index = df.index.astype(str)
        close[f.stem] = df["Close"]
        if "Volume" in df:
            vol[f.stem] = df["Volume"]
    C = pd.DataFrame(close).sort_index()
    V = pd.DataFrame(vol).reindex(C.index)
    ks = pd.read_csv(PX / "KS11.csv", index_col=0, dtype={0: str})
    ks.index = ks.index.astype(str)
    C = C.reindex(ks.index)
    V = V.reindex(ks.index)
    return C, V, ks["Close"]


def groups():
    out = {}
    krx = defaultdict(list)
    for r in config.read_csv(config.DATA_DIR / "sectors.csv"):
        krx[f'{r["시장"][:3]}·{r["업종명"]}'].append(r["종목코드"])
    out["KRX"] = {k: v for k, v in krx.items() if len(v) >= 10}
    nv = defaultdict(list)
    f = config.DATA_DIR / "naver_upjong.csv"
    if f.exists():
        for r in config.read_csv(f):
            nv[r["업종"]].append(r["종목코드"])
    out["네이버"] = {k: v for k, v in nv.items() if len(v) >= 5}
    # 표준산업분류 앞 세 자리. 이름은 없으니 코드와 대표 종목으로 부른다.
    f2 = config.DATA_DIR / "induty.csv"
    if f2.exists():
        ks = defaultdict(list)
        for r in config.read_csv(f2):
            code = (r.get("업종코드") or "").strip()
            if len(code) >= 3:
                ks[code[:3]].append((r["종목코드"], r.get("종목명", "")))
        out["표준산업"] = {f'{k} {"·".join(n for _, n in v[:2])}': [c for c, _ in v]
                           for k, v in ks.items() if len(v) >= 5}
    return out


def month_ends(idx):
    s = pd.Series(idx, index=idx)
    return list(s.groupby(s.str[:6]).last().values)


def rets(C, V, d0, d1):
    """d0→d1 종목 수익률(%), 양 끝 거래량 0 이면 뺌, -60~+100 으로 자름."""
    a, b = C.loc[d0], C.loc[d1]
    r = (b / a - 1) * 100
    ok = a.notna() & b.notna() & (V.loc[d0].fillna(1) > 0) & (V.loc[d1].fillna(1) > 0)
    return r[ok].clip(-60, 100)


def sec_ret(r, grp):
    out = {}
    for s, codes in grp.items():
        v = r.reindex(codes).dropna()
        if len(v) >= 3:
            out[s] = v.mean()
    return out


def summary(label, rows, h):
    """rows: [(형성일, 초과%, 비용%)] — h 개월 보유. 겹치지 않게 h 칸마다 하나씩."""
    if not rows:
        return
    nonov = rows[::h]
    ex = [x - c for _, x, c in nonov]
    per_m = st.mean(ex) / h
    by_y = defaultdict(list)
    for (d, x, c) in nonov:
        by_y[d[:4]].append(x - c)
    yw = sum(1 for v in by_y.values() if st.mean(v) > 0)
    pos = sum(1 for v in ex if v > 0) / len(ex) * 100
    sd = st.pstdev(ex) or 1
    t = st.mean(ex) / (sd / len(ex) ** .5)
    ok = per_m >= 1 and yw / len(by_y) >= .75 and pos >= 60
    years = " ".join(f"{y[2:]}:{st.mean(v):+.1f}" for y, v in sorted(by_y.items()))
    print(f"  {label:<28} {len(ex):>3}회 월평균 {per_m:+5.2f}%p 앞선비율 {pos:3.0f}% "
          f"연도 {yw}/{len(by_y)} t={t:+.1f} {'★통과' if ok else ''}")
    print(f"  {'':<28} 연도별(비용 뺌): {years}")


def test_momentum(C, V, grp, name):
    me = [d for d in month_ends(list(C.index)) if d >= "20180201"]
    rng = random.Random(7)
    print(f"\n━━ A. 섹터 모멘텀 [{name} {len(grp)}개 업종] ━━  위 {K}개 업종을 사서 보유")
    for L in (1, 3, 6, 12):
        for H in (1, 3):
            top, bot, pl_pct, prev = [], [], [], set()
            for i in range(L, len(me) - H):
                d0, d1, d2 = me[i - L], me[i], me[i + H]
                past = sec_ret(rets(C, V, d0, d1), grp)
                if len(past) < 2 * K:
                    continue
                fwd_r = rets(C, V, d1, d2)
                fwd = sec_ret(fwd_r, grp)
                mkt = fwd_r.mean()
                rank = sorted(past, key=past.get, reverse=True)
                tk = [s for s in rank[:K] if s in fwd]
                bk = [s for s in rank[-K:] if s in fwd]
                if len(tk) < K:
                    continue
                turn = len(set(tk) - prev) / K
                prev = set(tk)
                top.append((d1, st.mean(fwd[s] for s in tk) - mkt, turn * COST))
                bot.append((d1, st.mean(fwd[s] for s in bk) - mkt, turn * COST))
                act = st.mean(fwd[s] for s in tk)
                pool = list(fwd)
                sims = [st.mean(fwd[s] for s in rng.sample(pool, K)) for _ in range(200)]
                pl_pct.append(sum(1 for v in sims if act > v) / len(sims) * 100)
            summary(f"과거{L}개월 강한 {K}업종→{H}개월", top, H)
            summary(f"과거{L}개월 약한 {K}업종→{H}개월", bot, H)
            if pl_pct:
                print(f"  {'':<28} 무작위 {K}업종 대비 백분위 평균 {st.mean(pl_pct):.0f}")


def test_week(C, V, grp, name):
    days = [d for d in C.index if d >= "20180201"]
    fri = [d for i, d in enumerate(days[:-1]) if pd.Timestamp(days[i + 1]).weekday() < pd.Timestamp(d).weekday()]
    print(f"\n━━ A′. 지난주 급등 업종 [{name}] ━━")
    for H in (5, 20):
        top, bot = [], []
        pos = {d: i for i, d in enumerate(days)}
        for j in range(1, len(fri)):
            d0, d1 = fri[j - 1], fri[j]
            if pos[d1] + H >= len(days):
                break
            d2 = days[pos[d1] + H]
            past = sec_ret(rets(C, V, d0, d1), grp)
            fr = rets(C, V, d1, d2)
            fwd = sec_ret(fr, grp)
            rank = sorted(past, key=past.get, reverse=True)
            tk = [s for s in rank[:K] if s in fwd]
            bk = [s for s in rank[-K:] if s in fwd]
            if len(tk) == K:
                top.append((d1, st.mean(fwd[s] for s in tk) - fr.mean(), COST))
                bot.append((d1, st.mean(fwd[s] for s in bk) - fr.mean(), COST))
        hm = 1 if H == 20 else 0.25
        step = 1 if H == 5 else 4
        for lab, rows in ((f"급등 {K}업종→{H}일", top), (f"급락 {K}업종→{H}일", bot)):
            nonov = rows[::step]
            ex = [x - c for _, x, c in nonov]
            by_y = defaultdict(list)
            for d, x, c in nonov:
                by_y[d[:4]].append(x - c)
            print(f"  {lab:<20} {len(ex):>3}회 회당 {st.mean(ex):+5.2f}%p (비용 뺌) "
                  f"앞선비율 {sum(1 for v in ex if v > 0) / len(ex) * 100:3.0f}% "
                  f"연도 {sum(1 for v in by_y.values() if st.mean(v) > 0)}/{len(by_y)}")


def test_inside(C, V, grp, name, L=6, H=3):
    """강한 업종 안에서 누구를 사나 — 대장주 / 많이 오른 종목 / 덜 오른 종목."""
    me = [d for d in month_ends(list(C.index)) if d >= "20180201"]
    res = defaultdict(list)
    print(f"\n━━ B. 강한 업종 안에서 고르기 [{name}] 과거{L}개월 위 {K}업종 → {H}개월 ━━")
    for i in range(L, len(me) - H, H):
        d0, d1, d2 = me[i - L], me[i], me[i + H]
        pr = rets(C, V, d0, d1)
        past = sec_ret(pr, grp)
        fr = rets(C, V, d1, d2)
        mkt = fr.mean()
        lo = max(0, C.index.get_loc(d1) - 60)
        amt = (C.iloc[lo:C.index.get_loc(d1) + 1] * V.iloc[lo:C.index.get_loc(d1) + 1]).mean()
        for s in sorted(past, key=past.get, reverse=True)[:K]:
            codes = [c for c in grp[s] if c in pr.index and c in fr.index]
            if len(codes) < 6:
                continue
            lead = sorted(codes, key=lambda c: -(amt.get(c) or 0))[:3]
            byr = sorted(codes, key=lambda c: pr[c])
            n3 = max(1, len(byr) // 3)
            for lab, cs in (("대장주(거래대금 상위3)", lead), ("많이 오른 1/3", byr[-n3:]),
                            ("덜 오른 1/3", byr[:n3]), ("업종 전체", codes)):
                res[lab].append((d1, fr.reindex(cs).dropna().mean() - mkt, COST))
    for lab, rows in res.items():
        summary(lab, rows, 1)


def test_reversal(C, V, grp, name):
    me = [d for d in month_ends(list(C.index)) if d >= "20180201"]
    print(f"\n━━ C. 오래 소외된 업종 반등 [{name}] ━━  (겹치지 않는 표본이 적다)")
    for L, H in ((12, 6), (24, 6), (24, 12)):
        bot, top = [], []
        for i in range(L, len(me) - H, H):
            d0, d1, d2 = me[i - L], me[i], me[i + H]
            past = sec_ret(rets(C, V, d0, d1), grp)
            fr = rets(C, V, d1, d2)
            fwd = sec_ret(fr, grp)
            rank = sorted(past, key=past.get)
            bk = [s for s in rank[:K] if s in fwd]
            tk = [s for s in rank[-K:] if s in fwd]
            if len(bk) == K:
                bot.append((d1, st.mean(fwd[s] for s in bk) - fr.mean(), COST))
                top.append((d1, st.mean(fwd[s] for s in tk) - fr.mean(), COST))
        summary(f"과거{L}개월 최약 {K}업종→{H}개월", bot, 1)
        summary(f"과거{L}개월 최강 {K}업종→{H}개월", top, 1)


def main():
    C, V, ks = load()
    print(f"종목 {C.shape[1]:,} · 거래일 {C.shape[0]:,} ({C.index[0]}~{C.index[-1]})")
    for name, grp in groups().items():
        if not grp:
            continue
        test_momentum(C, V, grp, name)
        test_week(C, V, grp, name)
        test_inside(C, V, grp, name)
        test_reversal(C, V, grp, name)


if __name__ == "__main__":
    main()
