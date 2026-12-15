#!/bin/bash
# 매일 자동 실행 — 새 위험 신호가 있을 때만 알린다.
#
# launchd 등록 (맥):
#   cp com.side.stock.daily.plist ~/Library/LaunchAgents/
#   launchctl load ~/Library/LaunchAgents/com.side.stock.daily.plist
#
# 수동 실행:
#   ./daily.sh
#
# 로그는 data/daily.log 에 쌓이고, 새 신호가 있으면 macOS 알림이 뜬다.

set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="$HOME/python-envs/venv/bin/python"
LOG="$HERE/data/daily.log"

[ -x "$PY" ] || PY="$(command -v python3)"

{
  echo ""
  echo "════════ $(date '+%Y-%m-%d %H:%M') ════════"

  # 1) 시장 전체 최근 3일 위험 공시 — 관심 종목은 ★ 로 위에 뜬다
  "$PY" "$HERE/watch.py" 3 --notify 2>&1

  # 2) 관심 종목 시세·수급 갱신 (가벼운 것만)
  "$PY" "$HERE/fetch_prices.py" 1 >/dev/null 2>&1
  "$PY" "$HERE/flows.py" 30 >/dev/null 2>&1

  # 3) 통합 리포트 갱신
  "$PY" "$HERE/report.py" 2>&1 | tail -20

  # 4) 대시보드 HTML 다시 만들기 (폰·회사PC에서 보는 화면)
  "$PY" "$HERE/dashboard.py" 2>&1

} >> "$LOG" 2>&1

# 로그가 너무 커지면 최근 5000줄만 유지
if [ "$(wc -l < "$LOG")" -gt 5000 ]; then
  tail -5000 "$LOG" > "$LOG.tmp" && mv "$LOG.tmp" "$LOG"
fi
