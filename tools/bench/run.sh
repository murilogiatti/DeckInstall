#!/usr/bin/env bash
# Scale benchmarks before a release: Library with 1,500 and 3,000 games, saves of 100 / 1,900 / 2,200 MiB
# through a shared folder and LAN loopback. Everything happens in a throwaway HOME under DATA_ROOT, deleted at the end.
#
# usage: tools/bench/run.sh PYTHON SRC_DIR DATA_ROOT LABEL
#   PYTHON    interpreter with PySide6, vdf and requests (e.g. .venv/bin/python)
#   SRC_DIR   folder that contains the deckinstall package (e.g. src)
#   DATA_ROOT on a real disk, not a RAM /tmp: needs ~10 GB free. Its path must contain "di-bench".
#   LABEL     name in the results (e.g. laptop, deck)
#
# On the Steam Deck over SSH, run it as a user unit so it survives the SSH session:
#   systemd-run --user --unit=di-bench --collect --working-directory=$PWD /bin/bash -c 'tools/bench/run.sh ... > out 2>&1'
set -euo pipefail
PY=$1; SRC=$(realpath "$2"); DATA=$3; LABEL=$4
HERE=$(cd "$(dirname "$0")" && pwd)
case "$DATA" in *di-bench*) ;; *) echo "DATA_ROOT must contain 'di-bench'" >&2; exit 2 ;; esac
mkdir -p "$DATA"
run() {
  local h=$1; shift
  mkdir -p "$h/run" && chmod 700 "$h/run"
  env -i PATH=/usr/bin:/bin HOME="$h" XDG_CONFIG_HOME="$h/.config" XDG_DATA_HOME="$h/.local/share" \
    XDG_CACHE_HOME="$h/.cache" XDG_STATE_HOME="$h/.local/state" XDG_RUNTIME_DIR="$h/run" \
    QT_QPA_PLATFORM=offscreen PYTHONPATH="$SRC" PYTHONDONTWRITEBYTECODE=1 "$@"
}
for n in 1500 3000; do
  h=$DATA/lib$n; rm -rf "$h"; mkdir -p "$h"
  run "$h" timeout 1800 "$PY" "$HERE/gen_library.py" "$n" 2>&1 | tail -1
  run "$h" timeout 900 "$PY" "$HERE/bench_library.py" "$n" "$LABEL-$n" 2>/dev/null | tail -1
  rm -rf "$h"
done
h=$DATA/saves
for size in 100 1900 2200; do
  rm -rf "$h"; mkdir -p "$h"
  for phase in make push pull lan; do
    run "$h" timeout 1800 "$PY" "$HERE/bench_saves.py" "$h" "$size" "$phase" 2>&1 | tail -1
  done
  rm -rf "$h"
done
rmdir "$DATA" 2>/dev/null || true
