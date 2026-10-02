#!/usr/bin/env bash
# Run the Temporal dev server and the Cockpit together; stop both when either stops.
set -euo pipefail

UI_PORT="${TEMPORAL_UI_PORT:-8233}"
READY_TIMEOUT="${TEMPORAL_READY_TIMEOUT:-60}"
temporal_pid=""
cockpit_pid=""

# The Cockpit (and its Worker) first, so the Worker never sees Temporal vanish.
stop_all() {
  for pid in "$cockpit_pid" "$temporal_pid"; do
    if [[ -n "$pid" ]]; then
      kill -TERM "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
}

on_signal() {
  echo "entrypoint: stopping the Cockpit and Temporal"
  trap - TERM INT
  stop_all
  exit 0
}
trap on_signal TERM INT

echo "entrypoint: starting the Temporal dev server (Web UI on port ${UI_PORT})"
temporal server start-dev --ip 0.0.0.0 --ui-port "$UI_PORT" --log-level "${TEMPORAL_LOG_LEVEL:-error}" &
temporal_pid=$!

deadline=$((SECONDS + READY_TIMEOUT))
until temporal operator cluster health --address 127.0.0.1:7233 >/dev/null 2>&1; do
  if ! kill -0 "$temporal_pid" 2>/dev/null; then
    echo "entrypoint: the Temporal dev server exited before it was ready" >&2
    exit 1
  fi
  if (( SECONDS >= deadline )); then
    echo "entrypoint: Temporal was not ready after ${READY_TIMEOUT}s" >&2
    stop_all
    exit 1
  fi
  sleep 0.5
done
echo "entrypoint: Temporal is ready"

cockpit &
cockpit_pid=$!

# Whichever exits first on its own takes the other down with it.
set +e
wait -n "$temporal_pid" "$cockpit_pid"
status=$?
set -e
echo "entrypoint: a process exited on its own (status ${status}); stopping the other" >&2
trap - TERM INT
stop_all
exit $(( status == 0 ? 1 : status ))
