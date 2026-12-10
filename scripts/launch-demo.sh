#!/bin/sh
# Start a disposable, keyless preview using an existing Python environment.
set -eu
umask 077

repo=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
python=$(command -v "${DEMO_PYTHON:-python3}")
case "$python" in /*) ;; *) echo "DEMO_PYTHON must resolve to an absolute executable." >&2; exit 2;; esac
port=${1:-8014}
case "$port" in ''|*[!0-9]*) echo "Use a numeric port from 1024 to 65535." >&2; exit 2;; esac
[ "$port" -ge 1024 ] && [ "$port" -le 65535 ] || { echo "Use a port from 1024 to 65535." >&2; exit 2; }
[ -f "$repo/frontend/static/dist/index.html" ] || { echo "Build the frontend before launching the demo." >&2; exit 1; }

scratch=$(mktemp -d /tmp/study-lms-demo.XXXXXX)
pid=
cleanup() {
  if [ -n "$pid" ]; then kill "$pid" 2>/dev/null || true; wait "$pid" 2>/dev/null || true; fi
  rm -rf -- "$scratch"
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
mkdir "$scratch/home" "$scratch/tmp" "$scratch/data"
cd "$repo"
/usr/bin/env -i PATH=/usr/bin:/bin HOME="$scratch/home" TMPDIR="$scratch/tmp" \
  PYTHONPATH="$repo" PYTHONDONTWRITEBYTECODE=1 STUDY_LMS_SKIP_ENV_FILE=1 \
  AUTH_MODE=local ACTIVE_LLM_PROVIDER=auto DATA_DIR="$scratch/data" STUDY_DEMO_ROOT="$scratch" \
  "$python" -B "$repo/scripts/demo_server.py" "$port" &
pid=$!
printf 'Starting synthetic Study LMS at http://127.0.0.1:%s/ . Ctrl-C discards the demo data.\n' "$port"
wait "$pid"
