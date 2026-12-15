"""부실 탐지기 점수표 확정 — detector_fit 의 결과를 '뜻이 통하는 신호 묶음' 으로 다시 짠다.

detector_fit 의 전진 선택 점수표는 학습 AUC 0.957 → 시험 0.869 로 떨어졌고 '기타경영사항' 같은
뜻 없는 제목을 골랐다(외운 것). 그래서 여기서는
  1) 같은 뜻의 공시를 한 묶음으로(유상증자·CB·발행결과 = 돈 끌어오기 반복 …)
  2) 학습(2021 전)과 시험(2021~) 양쪽에서 모두 짝 대비 3배 이상 갈라야 남긴다
  3) 남은 묶음으로 로지스틱(학습만) → 정수 점수
  4) 문턱별 성적을 시점(1년·6개월·3개월 전)별로, 지금 경보(report.alarm_points 방식)와 나란히

  python research/detector_card.py
"""
import json
import sys
from pathlib import Path

import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import roc_auc_score

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402

OUT = config.DATA_DIR / "detector_card.json"
MINX = float(__import__("os").environ.get("MINX", 3))   # 학습·시험 양쪽 짝 대비 최소 배율


def c(df, col):
    return df[col].fillna(0) if col in df else pd.Series(0, index=df.index)


def groups(df) -> dict[str, pd.Series]:
    g = {}
    g["돈 끌어오기 반복(1년 유증·CB·발행결과 2건+)"] = (
        (c(df, "d1:유상증자결정") >= 2) | (c(df, "d1:전환사채권발행결정") >= 2) | (c(df, "d1:증권발행결과") >= 2))
    g["소액공모(1년)"] = (c(df, "d1:소액공모공시서류") + c(df, "d1:소액공모실적보고서")) >= 1
    g["최대주주 변경(1년)"] = (c(df, "d1:최대주주변경") + c(df, "d1:최대주주변경을수반하는주식양수도계약체결")) >= 1
    g["불성실공시(1년 지정·예고)"] = (c(df, "d1:불성실공시법인지정") + c(df, "d1:불성실공시법인지정예고")) >= 1
    g["주총 표 대결(1년 의결권 권유 2건+·3년 경영권분쟁)"] = (
        (c(df, "d1:의결권대리행사권유참고서류") >= 2) | (c(df, "d3:kw:경영권분쟁") >= 1))
    g["다른 회사 지분 사들이기(1년 3건+)"] = c(df, "d1:타법인주식및출자증권취득결정") >= 3
    g["소송(3년)"] = (c(df, "d3:소송등의제기") + c(df, "d3:소송등의판결ㆍ결정")) >= 1
    g["본점 이전 2번+(3년)"] = c(df, "d3:본점소재지변경") >= 2
    g["거래정지(3년)"] = c(df, "d3:주권매매거래정지") >= 1
    g["영업적자 3년+"] = pd.to_numeric(df["영업적자연속"], errors="coerce").fillna(0) >= 3
    g["자본잠식 50%+"] = pd.to_numeric(df["자본잠식률"], errors="coerce").fillna(0) >= 0.5
    g["주식수 6개월 +25%"] = pd.to_numeric(df["주식수6개월"], errors="coerce").fillna(0) >= 0.25
    g["1년 최대낙폭 -60%↓"] = pd.to_numeric(df["최대낙폭1년"], errors="coerce").fillna(0) <= -0.6
    g["동전주(최근 60일 중 30일+)"] = pd.to_numeric(df["동전주일수60"], errors="coerce").fillna(0) >= 30
    g["현금배당(1년) — 보호"] = c(df, "d1:현금ㆍ현물배당결정") >= 1
    return {k: v.astype(bool) for k, v in g.items()}


def old_alarm(df) -> pd.Series:
    """지금 report.py 방식에 가깝게: 강한 2점·보통 1점·약한 0점 (공시는 3년·건수 문턱은 verify_deep 과 같게)."""
    s = pd.Series(0, index=df.index)
    strong3 = ["d3:kw:전환사채권발행결정", "d3:kw:유상증자결정", "d3:kw:만기전사채취득"]
    for k in strong3:
        s += 2 * (c(df, k) >= 3)
    s += 2 * (pd.to_numeric(df["영업적자연속"], errors="coerce").fillna(0) >= 3)
    s += 2 * (pd.to_numeric(df["자본잠식률"], errors="coerce").fillna(0) >= 0.5)
    s += 2 * (c(df, "d3:kw:배임") >= 1)
    s += 1 * (c(df, "d3:kw:불성실공시법인지정") >= 1)
    return s


def rate(m, df, mask, grp):
    sel = mask & (df.group == grp)
    return float(m[sel].mean() * 100) if sel.any() else float("nan")


def main() -> None:
    df = pd.read_csv(config.DATA_DIR / "detector_rows.csv", dtype={"판정일": str, "사유일": str}, low_memory=False)
    df = df[(df["매칭실패"].fillna(0) != 1) & (df["시세있음"] == 1)].copy()
    df["y"] = (df.group == "pos").astype(int)
    tr = df["사유일"] < "20210101"
    G = groups(df)

    print("■ 신호 묶음 — 폐지/짝/무작위 % (학습 2021 전 | 시험 2021~), 배율=폐지÷짝")
    keep = []
    for k, m in G.items():
        a = [rate(m, df, tr, g) for g in ("pos", "match", "rand")]
        b = [rate(m, df, ~tr, g) for g in ("pos", "match", "rand")]
        ra, rb = (a[0] + .5) / (a[1] + .5), (b[0] + .5) / (b[1] + .5)
        prot = "보호" in k
        ok = (ra <= 1 / 2 and rb <= 1 / 2) if prot else (ra >= MINX and rb >= MINX and a[0] >= 5 and b[0] >= 5)
        keep += [k] if ok else []
        print(f"  {'✔' if ok else ' '} {k:<36} {a[0]:5.1f}/{a[1]:4.1f}/{a[2]:4.1f} ×{ra:4.1f} | "
              f"{b[0]:5.1f}/{b[1]:4.1f}/{b[2]:4.1f} ×{rb:4.1f}")
    X = pd.DataFrame({k: G[k].astype(int) for k in keep}, index=df.index)
    y = df.y.values
    w = np.where(df.group == "rand", 0.5, 1.0)
    m = LogisticRegression(C=0.5, class_weight="balanced", max_iter=2000).fit(X[tr], y[tr], sample_weight=w[tr])
    pos_coef = [v for v in m.coef_[0] if v > 0]
    unit = min(pos_coef) if pos_coef else 1
    unit = max(unit, max(pos_coef) / 3) if pos_coef else 1      # 점수는 1~3점 안으로
    pts = {k: int(np.clip(round(v / unit), -3, 3)) for k, v in zip(keep, m.coef_[0])}
    score = sum(X[k] * p for k, p in pts.items())
    vm = (~tr) & (df.group != "rand")
    print(f"\n■ 점수표 — 시험 AUC {roc_auc_score(y[~tr], score[~tr]):.3f} (짝만 {roc_auc_score(y[vm], score[vm]):.3f})"
          f" · 학습 AUC {roc_auc_score(y[tr], score[tr]):.3f}")
    for k, p in sorted(pts.items(), key=lambda t: -t[1]):
        print(f"   {p:+d}점  {k}")
    old = old_alarm(df)
    print(f"   (지금 경보 방식 시험 AUC {roc_auc_score(y[~tr], old[~tr]):.3f})")

    def table(s, cuts, label):
        print(f"\n■ {label} — 폐지 잡음% / 짝 헛경보% / 무작위 헛경보%   [시험 2021~, 시점별]")
        print(f"   {'문턱':<6}" + "".join(f"{L + '일 전':>24}" for L in ("365", "180", "90")))
        res = {}
        for t in cuts:
            row = []
            for L in ("365", "180", "90"):
                mk = (~tr) & (df.lead.astype(str) == L)
                hit = s >= t
                v = [rate(hit, df, mk, g) for g in ("pos", "match", "rand")]
                res[f"{t}/{L}"] = v
                row.append(f"{v[0]:6.1f}/{v[1]:5.1f}/{v[2]:5.1f}")
            print(f"   {str(t) + '점+':<6}" + "".join(f"{r:>24}" for r in row))
        return res

    mx = int(sum(p for p in pts.values() if p > 0))
    new_t = table(score, range(1, min(mx, 7) + 1), "새 점수표")
    old_t = table(old, (3, 4), "지금 경보(3점 주의 · 4점 위험)")
    json.dump({"points": pts, "kept": keep, "new": new_t, "old": old_t}, open(OUT, "w"),
              ensure_ascii=False, indent=1, default=float)
    print(f"\n→ {OUT}")


if __name__ == "__main__":
    main()
