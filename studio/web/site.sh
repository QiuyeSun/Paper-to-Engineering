#!/usr/bin/env bash
# AI4R Studio: start / stop the website.
#
#   studio/web/site.sh start | stop | restart | status
#
# http://127.0.0.1:8780/  the site (/ opens /v2/). The pre-2026-11-17 view was removed on 2026-11-21.
#
# Overrides: PY (python), STUDIO_ROOT (batch root), NEW_PORT, STUDIO_HOST, STUDIO_PYLIB.
set -u
WEB="$(cd "$(dirname "$0")" && pwd)"
REPO="$(cd "$WEB/../.." && pwd)"
PY="${PY:-python3}"
ROOT="${STUDIO_ROOT:-$REPO/../batch_runs}"
HOST="${STUDIO_HOST:-127.0.0.1}"
# extra pure-Python packages of the service (latex2mathml: formulas in reports), when they live outside the environment
PYLIB="${STUDIO_PYLIB:-}"
[ -d "$PYLIB" ] && export PYTHONPATH="$PYLIB${PYTHONPATH:+:$PYTHONPATH}"
RUN="$WEB/run"
mkdir -p "$RUN"

port_of() { echo "${NEW_PORT:-8780}"; }
pid_of() { local f="$RUN/$1.pid"; [ -f "$f" ] && cat "$f"; }
alive() { local p; p="$(pid_of "$1")"; [ -n "$p" ] && kill -0 "$p" 2>/dev/null; }

start_one() {
  local site="$1" port; port="$(port_of "$site")"
  if alive "$site"; then echo "$site: already running (pid $(pid_of "$site")) http://$HOST:$port/"; return 0; fi
  if lsof -tiTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
    echo "$site: port $port is already in use by pid $(lsof -tiTCP:"$port" -sTCP:LISTEN | head -1); stop that process first" >&2; return 1
  fi
  local cfg=()
  [ -f "$WEB/config.json" ] && cfg=(--config "$WEB/config.json")
  (cd "$REPO" && nohup "$PY" -m studio.web.server --root "$ROOT" --host "$HOST" --port "$port" "${cfg[@]}" \
      >>"$RUN/$site.log" 2>&1 & echo $! >"$RUN/$site.pid")
  for _ in $(seq 1 30); do
    local lp; lp="$(lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null | head -1)"
    if [ -n "$lp" ]; then echo "$lp" >"$RUN/$site.pid"; echo "$site: started (pid $lp) http://$HOST:$port/"; return 0; fi
    alive "$site" || break
    sleep 0.3
  done
  echo "$site: failed to start; last log lines:" >&2; tail -n 5 "$RUN/$site.log" >&2; return 1
}

stop_one() {
  local site="$1" port lp; port="$(port_of "$site")"
  # also catch a studio server on this port whose pid file is stale (e.g. started before this script)
  lp="$(lsof -tiTCP:"$port" -sTCP:LISTEN 2>/dev/null | head -1)"
  if [ -n "$lp" ] && ps -o command= -p "$lp" | grep -q "studio.web.server"; then echo "$lp" >"$RUN/$site.pid"; fi
  if alive "$site"; then
    local p; p="$(pid_of "$site")"; kill "$p"
    for _ in $(seq 1 20); do kill -0 "$p" 2>/dev/null || break; sleep 0.2; done
    kill -0 "$p" 2>/dev/null && kill -9 "$p"
    echo "$site: stopped"
  else
    echo "$site: not running"
  fi
  rm -f "$RUN/$site.pid"
}

status_one() {
  local site="$1" port; port="$(port_of "$site")"
  if alive "$site"; then echo "$site: running (pid $(pid_of "$site")) http://$HOST:$port/"; else echo "$site: stopped"; fi
}

cmd="${1:-status}"; sites=(new)
case "$cmd" in
  start)   for s in "${sites[@]}"; do start_one "$s"; done ;;
  stop)    for s in "${sites[@]}"; do stop_one "$s"; done ;;
  restart) for s in "${sites[@]}"; do stop_one "$s"; start_one "$s"; done ;;
  status)  status_one new ;;
  *) echo "usage: $0 start|stop|restart|status" >&2; exit 2 ;;
esac
