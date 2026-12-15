"""부실 탐지기 고르기 — detector_rows.csv 로 조건·조합·점수표를 전부 시험한다.

  1) 조건 하나씩: 공시 종류(건수 1·2·3+)·재무·시세 문턱값 → 폐지 회사에서 뜬 비율 vs 짝(같은 크기)·무작위
  2) 모델: L1 로지스틱(골라 쓰기) · 부스팅(상한선 확인용)
  3) 점수표: 조건을 앞에서부터 하나씩 더해 가며(전진 선택) 정수 점수로 — 사람이 읽을 수 있는 탐지기
  4) 두 조건 AND 조합 전부
  검증은 시간으로 나눈다: 사유일 2021 전 = 학습, 2021 부터 = 시험. 고르는 건 학습에서만.

  python research/detector_fit.py            # 결과 요약 출력, DATA_DIR/detector_fit.json 저장
"""
import itertools
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingClassifier
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

SPLIT = "20210101"
OUT = config.DATA_DIR / "detector_fit.json"
NUM = ["공시수1년", "영업적자연속", "순손실연속", "자본잠식률", "부채비율", "매출억", "매출증감", "순이익률",
       "순손실_자본비", "자산억", "시총억", "종가", "수익1년", "수익6개월", "최대낙폭1년", "변동성",
       "동전주일수60", "거래없는날1년", "거래대금60억", "주식수1년", "주식수6개월"]


def load():
    df = pd.read_csv(config.DATA_DIR / "detector_rows.csv", dtype={"판정일": str, "사유일": str, "종목코드": str})
    n0 = len(df)
    df = df[(df.get("매칭실패").fillna(0) != 1) & (df["시세있음"] == 1)].copy()
    print(f"줄 {n0} → 시세·매칭 된 {len(df)} (pos {sum(df.group == 'pos')} · match {sum(df.group == 'match')}"
          f" · rand {sum(df.group == 'rand')})")
    dcols = [c for c in df.columns if c.startswith(("d1:", "d3:"))]
    df[dcols] = df[dcols].fillna(0)
    for c in NUM:
        df[c] = pd.to_numeric(df[c], errors="coerce")
    df["y"] = (df.group == "pos").astype(int)
    df["train"] = df["사유일"] < SPLIT
    return df, dcols


def conditions(df, dcols):
    """(이름, 불리언 Series). 문턱값은 학습 자료의 분위수에서만 뽑는다."""
    tr = df[df.train]
    out = []
    for c in dcols:
        for k in (1, 2, 3, 5):
            m = df[c] >= k
            if m[df.train].sum() >= 10:
                out.append((f"{c}≥{k}", m))
    for c in NUM:
        s = tr[c].dropna()
        if s.nunique() < 3:
            continue
        for q in (0.1, 0.2, 0.3, 0.7, 0.8, 0.9):
            t = float(s.quantile(q))
            m = df[c] >= t if q > 0.5 else df[c] <= t
            nm = f"{c}{'≥' if q > 0.5 else '≤'}{t:.3g}"
            if m[df.train].sum() >= 10 and nm not in {o[0] for o in out}:
                out.append((nm, m.fillna(False)))
    for c, k in (("영업적자연속", 2), ("영업적자연속", 3), ("순손실연속", 2), ("순손실연속", 3),
                 ("완전자본잠식", 1), ("동전주일수60", 30)):
        out.append((f"{c}≥{k}", (pd.to_numeric(df[c], errors="coerce") >= k).fillna(False)))
    out.append(("자본잠식50%+", (df["자본잠식률"] >= 0.5).fillna(False)))
    return out


def rates(m, df, mask):
    d = df[mask]
    mm = m[mask]
    p = mm[d.group == "pos"].mean() * 100
    a = mm[d.group == "match"].mean() * 100
    r = mm[d.group == "rand"].mean() * 100
    return p, a, r


def tier_eval(score, df, mask, cuts):
    d = df[mask]
    s = score[mask]
    res = {}
    for nm, t in cuts.items():
        hit = s >= t
        res[nm] = tuple(round(hit[d.group == g].mean() * 100, 1) for g in ("pos", "match", "rand"))
    return res


def main() -> None:
    df, dcols = load()
    conds = conditions(df, dcols)
    print(f"조건 후보 {len(conds)}개 · 학습 {int(df.train.sum())}줄 / 시험 {int((~df.train).sum())}줄\n")

    # 1) 조건 하나씩 — 학습에서 배율 순
    uni = []
    for nm, m in conds:
        p, a, r = rates(m, df, df.train)
        pt, at, rt = rates(m, df, ~df.train)
        uni.append({"조건": nm, "학습_폐지%": round(p, 1), "학습_짝%": round(a, 1), "학습_무작위%": round(r, 1),
                    "시험_폐지%": round(pt, 1), "시험_짝%": round(at, 1), "시험_무작위%": round(rt, 1),
                    "배율_짝": round((p + 0.5) / (a + 0.5), 2), "배율_무작위": round((p + 0.5) / (r + 0.5), 2)})
    U = pd.DataFrame(uni)
    U["차이"] = U["학습_폐지%"] - U["학습_짝%"]
    top = U[U["학습_폐지%"] >= 8].sort_values("배율_짝", ascending=False)
    pd.set_option("display.width", 220, "display.max_columns", 20, "display.max_colwidth", 38)
    print("■ 조건 하나씩 (학습에서 짝 대비 배율 상위 · 폐지 회사 8% 이상에서 뜬 것)")
    print(top.head(40).to_string(index=False))
    print()

    # 2) 모델 — 상한선
    X = pd.DataFrame({nm: m.astype(int) for nm, m in conds}, index=df.index)
    Xn = df[NUM + dcols].fillna(df[NUM + dcols].median())
    y, tr = df.y.values, df.train.values
    w = np.where(df.group == "pos", 1.0, np.where(df.group == "match", 1.0, 0.5))
    gb = HistGradientBoostingClassifier(max_depth=3, max_iter=200, learning_rate=0.05, random_state=0)
    gb.fit(Xn[tr], y[tr], sample_weight=w[tr])
    auc_gb = roc_auc_score(y[~tr], gb.predict_proba(Xn[~tr])[:, 1])
    vm = (~tr) & (df.group != "rand").values
    auc_gb_m = roc_auc_score(y[vm], gb.predict_proba(Xn[vm])[:, 1])
    lr = LogisticRegression(penalty="l1", C=0.05, solver="liblinear", class_weight="balanced", max_iter=2000)
    lr.fit(X[tr], y[tr])
    auc_lr = roc_auc_score(y[~tr], lr.decision_function(X[~tr]))
    auc_lr_m = roc_auc_score(y[vm], lr.decision_function(X[vm]))
    print(f"■ 모델 시험 AUC(2021~) — 부스팅 {auc_gb:.3f}(짝만 {auc_gb_m:.3f}) · L1 로지스틱 {auc_lr:.3f}(짝만 {auc_lr_m:.3f})")
    co = sorted(((c, n) for c, n in zip(lr.coef_[0], X.columns) if abs(c) > 1e-6), key=lambda t: -abs(t[0]))
    print("  L1 이 남긴 조건:", " · ".join(f"{n}({c:+.2f})" for c, n in co[:25]))
    print()

    # 3) 점수표 — 전진 선택(학습 AUC, 짝 포함 전체), 조건은 서로 다른 변수에서
    names = list(X.columns)
    chosen, best_auc = [], 0.5
    base_var = lambda n: n.split("≥")[0].split("≤")[0]
    for step in range(10):
        cand = None
        for n in names:
            if n in chosen or base_var(n) in {base_var(c) for c in chosen}:
                continue
            cols = chosen + [n]
            m = LogisticRegression(C=1.0, class_weight="balanced", max_iter=1000).fit(X.loc[tr, cols], y[tr])
            a = roc_auc_score(y[tr], m.decision_function(X.loc[tr, cols]))
            if cand is None or a > cand[1]:
                cand = (n, a)
        if not cand or cand[1] - best_auc < 0.005:
            break
        chosen.append(cand[0])
        best_auc = cand[1]
    m = LogisticRegression(C=1.0, class_weight="balanced", max_iter=1000).fit(X.loc[tr, chosen], y[tr])
    unit = min(abs(c) for c in m.coef_[0] if c > 0) if any(c > 0 for c in m.coef_[0]) else 1
    pts = {n: int(round(c / unit)) for n, c in zip(chosen, m.coef_[0])}
    score = sum(X[n] * p for n, p in pts.items())
    auc_sc = roc_auc_score(y[~tr], score[~tr])
    auc_sc_m = roc_auc_score(y[vm], score[vm])
    print(f"■ 점수표(전진 선택 {len(chosen)}개 조건, 학습 AUC {best_auc:.3f} · 시험 AUC {auc_sc:.3f} · 짝만 {auc_sc_m:.3f})")
    for n, p in pts.items():
        print(f"   {p:+d}점  {n}")
    mx = int(sum(p for p in pts.values() if p > 0))
    print("  문턱별 (폐지 잡음% / 짝 헛경보% / 무작위 헛경보%) — 학습 | 시험")
    for t in range(1, mx + 1):
        a = tier_eval(score, df, df.train, {"x": t})["x"]
        b = tier_eval(score, df, ~df.train, {"x": t})["x"]
        print(f"   {t:>2}점+  {a[0]:5.1f} / {a[1]:5.1f} / {a[2]:5.1f}   |   {b[0]:5.1f} / {b[1]:5.1f} / {b[2]:5.1f}")
    print()
    by_lead = {}
    for L in ("365", "180", "90"):
        mk = (df.lead.astype(str) == L)
        by_lead[L] = {t: tier_eval(score, df, mk, {"x": t})["x"] for t in range(1, mx + 1)}

    # 4) 두 조건 AND — 학습 상위 25개 조건끼리
    pool = top.head(25)["조건"].tolist()
    cm = dict(conds)
    combos = []
    for a, b in itertools.combinations(pool, 2):
        if base_var(a) == base_var(b):
            continue
        mm = cm[a] & cm[b]
        p, q, r = rates(mm, df, df.train)
        if p < 10:
            continue
        pt, qt, rt = rates(mm, df, ~df.train)
        combos.append((a, b, round(p, 1), round(q, 1), round(r, 1), round(pt, 1), round(qt, 1), round(rt, 1),
                       round((p + .5) / (q + .5), 1)))
    combos.sort(key=lambda t: -t[8])
    print("■ 두 조건 AND (학습 짝 대비 배율 상위 15) — 학습 폐지/짝/무작위 | 시험 폐지/짝/무작위")
    for c in combos[:15]:
        print(f"   {c[0]} & {c[1]}  {c[2]}/{c[3]}/{c[4]} | {c[5]}/{c[6]}/{c[7]}  ×{c[8]}")

    json.dump({"points": pts, "auc": {"gb": auc_gb, "gb_match": auc_gb_m, "l1": auc_lr, "l1_match": auc_lr_m,
                                      "score": auc_sc, "score_match": auc_sc_m, "score_train": best_auc},
               "by_lead": by_lead, "univariate_top": top.head(60).to_dict("records"),
               "combos": combos[:40]},
              open(OUT, "w"), ensure_ascii=False, indent=1, default=float)
    print(f"\n→ {OUT}")


if __name__ == "__main__":
    main()
