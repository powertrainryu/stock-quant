#!/bin/bash
# 대시보드 서버 기동 래퍼.
# launchd 에서 python 바이너리를 직접 지정하면 실행되지 않아(로그조차 안 남는다)
# bash 를 거쳐 호출한다. bash 는 launchd 에서 정상 동작한다.
set -u
HERE="$(cd "$(dirname "$0")" && pwd)"
PY="$HOME/python-envs/venv/bin/python"
[ -x "$PY" ] || PY="$(command -v python3)"
exec "$PY" -u "$HERE/serve.py" "${1:-8899}"
