# 공시 → 수익률 검증 (2026-09)

앱에 연결되지 않은 연구용 스크립트. `~/.side/app` 에서 venv 로 실행.

1. `collect_titles.py` / `collect_b2022.py` — DART 공시 제목 수집 → `data/titles_raw.csv`, `titles_B_2022.csv`
2. `tone_test.py` — 대시보드 판정(explain) 별 보유기간 수익률 + 위약
3. `clean.py` — 거래정지·감자/병합/분할 구간 제외 재측정 (**`data/panel` 은 미수정주가, 정지종목 가격 동결**)
4. `oos_buyback.py` — 자사주 매입 결정 표본 외 검증(네이버 수정주가, 지수 벤치마크, 시기 맞춘 위약)

나머지(`sweep_local`, `placebo`, `sizematch`, `followup`, `survivor`)는 계약공시·생존편향 점검용.
