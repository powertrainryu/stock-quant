"""2,625개 조합의 국면별 성과 행렬 저장 + PBO(CSCV) + DSR (12-17 형 리뷰).

rule_search.py 와 같은 판·같은 원자: 결산 2015~2024 10국면, 다음 해 8/18 사서 6개월(2/17), 그때 상장 전 종목(폐지 포함).
탐색이 '6개월 국면' 단위로 골랐으므로 행렬도 국면 단위다(월별이 아님 — 탐색 방식 그대로).
  값 = 그 국면 조건 통과 종목 같은 비중 평균수익 − 시장(전 종목) 평균수익(%p). 종목 10개 미만이면 빈칸.

PBO (Bailey·Borwein·López de Prado·Zhu 2015, CSCV)
  10국면을 5:5 로 나누는 252가지. 앞 5에서 평균 1등인 조합이 뒤 5에서 몇 등인지(상대순위 ω) → λ=ln(ω/(1−ω)).
  PBO = λ≤0(뒤에서 중간 아래) 비율. 시간 순서를 섞는 한계가 있어 '앞 5→뒤 5'(실제 탐색 방식) 한 번도 따로 적는다.
DSR (Bailey·López de Prado 2014)
  확정 규칙(PER<15+매출 +10%)의 국면 Sharpe 를, 시도 수 N 만큼 뽑았을 때 운으로 나올 최대 Sharpe(SR0)와 비교.
  N 은 2,625 그대로와 상관을 반영한 유효 N(평균 상관 ρ̄: N_eff = ρ̄ + (1−ρ̄)·N) 둘 다.
⚠ 관측이 10국면뿐이라 통계 힘이 약하다 — 숫자는 방향만 본다.
  python research/pbo.py → backtest/pbo.md · backtest/rule_search_matrix.csv · backtest/rule_search_picks.json.gz
"""
import csv
import gzip
import itertools
import json
import math
import statistics as St
import subprocess
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import config  # noqa: E402
import rule_search as RS  # noqa: E402
from statistics import NormalDist

N01 = NormalDist()
BT = Path(__file__).resolve().parent.parent / "backtest"
FINAL = ("PER<15", "매출 +10%")


def main():
    corp = {str(r["stock_code"]).zfill(6): (r["corp_code"], r["corp_name"])
            for r in config.read_csv(config.DATA_DIR / "corp_codes.csv") if r.get("stock_code")}
    data = {}
    for fy in RS.YEARS:
        rows = RS.year_rows(fy, corp)
        rets = [r["ret"] for r in rows]
        data[fy] = (rows, sum(rets) / len(rets))
    names = list(RS.ATOMS)
    combos = [c for k in (1, 2, 3) for c in itertools.combinations(names, k)]
    years = list(RS.YEARS)
    M, picks = {}, {}
    for cmb in combos:
        fs = [RS.ATOMS[n] for n in cmb]
        row = []
        for fy in years:
            rows, bmean = data[fy]
            if fy == 2015 and any(n in ("전년 영업적자→흑자", "매출 증가", "매출 +10%", "영업이익 증가") for n in cmb):
                row.append(None); continue
            sel = [r for r in rows if all(f(r) for f in fs)]
            if len(sel) < 10:
                row.append(None); continue
            row.append(sum(r["ret"] for r in sel) / len(sel) - bmean)
            picks.setdefault(" + ".join(cmb), {})[fy] = [r["code"] for r in sel]
        M[" + ".join(cmb)] = row
    # 저장 — 행렬·종목·설정·커밋
    with open(BT / "rule_search_matrix.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f); w.writerow(["조합"] + [f"{y}결산" for y in years])
        for k, row in M.items():
            w.writerow([k] + ["" if v is None else f"{v:.3f}" for v in row])
    with gzip.open(BT / "rule_search_picks.json.gz", "wt", encoding="utf-8") as f:
        json.dump(picks, f, ensure_ascii=False)
    commit = subprocess.run(["git", "-C", str(BT), "rev-parse", "--short", "HEAD"], capture_output=True, text=True).stdout.strip()
    (BT / "rule_search_meta.json").write_text(json.dumps({
        "조합수": len(combos), "원자": names, "국면": "결산 fy → fy+1 08/18 매수 → fy+2 02/17 매도(6개월)",
        "값": "조건 통과 같은 비중 평균 − 전 종목 평균(%p), 10종목 미만 빈칸", "만든날": str(date.today()), "코드커밋": commit},
        ensure_ascii=False, indent=1))

    # 10국면 모두 있는 조합만(2015 빠지는 전년 조건은 9국면 — 그 경우 2015 는 그 조합만 빼고 평균)
    keys = [k for k, r in M.items() if sum(v is not None for v in r) >= 9]
    mean_over = lambda k, idx: St.mean([M[k][i] for i in idx if M[k][i] is not None] or [float("-inf")])
    lams, oos_ranks = [], []
    for tr in itertools.combinations(range(10), 5):
        te = [i for i in range(10) if i not in tr]
        best = max(keys, key=lambda k: mean_over(k, tr))
        oos = sorted(keys, key=lambda k: mean_over(k, te))
        w = (oos.index(best) + 1) / (len(oos) + 1)
        lams.append(math.log(w / (1 - w))); oos_ranks.append(w)
    pbo = sum(l <= 0 for l in lams) / len(lams)
    tr, te = list(range(5)), list(range(5, 10))
    best_fw = max(keys, key=lambda k: mean_over(k, tr))
    oos = sorted(keys, key=lambda k: mean_over(k, te))
    w_fw = (oos.index(best_fw) + 1) / (len(oos) + 1)
    fin = " + ".join(FINAL)
    w_fin = (oos.index(fin) + 1) / (len(oos) + 1) if fin in oos else None

    # DSR — 국면 Sharpe(평균/표준편차), 국면 수 T
    def sr_stats(xs):
        m, s = St.mean(xs), St.pstdev(xs)
        sk = sum((x - m) ** 3 for x in xs) / len(xs) / s ** 3 if s else 0
        ku = sum((x - m) ** 4 for x in xs) / len(xs) / s ** 4 if s else 3
        return m / s if s else 0, sk, ku
    full = [k for k in keys if all(v is not None for v in M[k])]
    srs = [sr_stats(M[k])[0] for k in full]
    var_sr = St.pvariance(srs)
    # 평균 상관(무작위 400개 표본으로)
    import random
    random.seed(1)
    smp = random.sample(full, min(400, len(full)))
    def corr(a, b):
        ma, mb = St.mean(a), St.mean(b); sa, sb = St.pstdev(a), St.pstdev(b)
        return sum((x - ma) * (y - mb) for x, y in zip(a, b)) / len(a) / sa / sb if sa and sb else 0
    cs = [corr(M[a], M[b]) for a, b in itertools.combinations(smp[:120], 2)]
    rho = St.mean(cs)
    g = 0.5772156649
    def sr0(n):
        return math.sqrt(var_sr) * ((1 - g) * N01.inv_cdf(1 - 1 / n) + g * N01.inv_cdf(1 - 1 / (n * math.e)))
    xs = [v for v in M[fin] if v is not None]
    sr, sk, ku = sr_stats(xs)
    T = len(xs)
    def dsr(n):
        z = (sr - sr0(n)) * math.sqrt(T - 1) / math.sqrt(max(1e-9, 1 - sk * sr + (ku - 1) / 4 * sr ** 2))
        return N01.cdf(z)
    n_eff = rho + (1 - rho) * len(full)
    out = ["# PBO · DSR — 2,625개 조합 탐색의 과최적화 점검", "",
           f"자료: {len(combos):,}개 조합 × 10국면(결산 2015~2024, 8/18 매수·6개월). 9국면 이상 있는 조합 {len(keys):,}개로 계산.",
           "행렬: `backtest/rule_search_matrix.csv` · 국면별 통과 종목: `rule_search_picks.json.gz` · 설정: `rule_search_meta.json`", "",
           "## PBO (CSCV, 10국면 5:5 = 252가지)", "",
           f"- **PBO = {pbo:.0%}** — 앞 절반에서 1등 한 조합이 뒤 절반에서 중간 아래로 떨어진 비율",
           f"- 뒤 절반 상대순위 ω 중앙값 {St.median(oos_ranks):.2f} (1 = 1등, 0.5 = 중간)",
           f"- 실제 탐색처럼 앞 5(2015~19)→뒤 5(2020~24) 한 번: 앞 1등 「{best_fw}」 → 뒤 상대순위 {w_fw:.2f}",
           f"- 확정 규칙 「{fin}」 의 뒤 5 상대순위: {w_fin:.2f}" if w_fin else "- 확정 규칙이 9국면 미만이라 제외",
           "", "## DSR (확정 규칙의 국면 Sharpe 가 운을 넘나)", "",
           f"- 확정 규칙 국면 Sharpe {sr:.2f} (국면 {T}개, 평균 {St.mean(xs):+.1f}%p, 왜도 {sk:.2f}, 첨도 {ku:.2f})",
           f"- 조합 Sharpe 분산 {var_sr:.3f} · 조합 간 평균 상관 ρ̄ {rho:.2f} → 유효 시도 수 {n_eff:,.0f}",
           f"- 운으로 나올 최대 Sharpe SR0: N=2,625 → {sr0(len(full)):.2f} · N_eff → {sr0(max(2, n_eff)):.2f}",
           f"- **DSR(N=2,625) = {dsr(len(full)):.2f} · DSR(N_eff) = {dsr(max(2, n_eff)):.2f}** (0.95 넘어야 '운이 아님' 이라 말할 만함)",
           "", "⚠ 국면이 10개뿐이라 PBO·DSR 모두 통계 힘이 약하다. 방향을 보는 숫자로만 쓴다."]
    txt = "\n".join(out)
    (BT / "pbo.md").write_text(txt)
    print(txt)


if __name__ == "__main__":
    main()
