#!/usr/bin/env bash
# Runs no network traffic and uses a disposable local test certificate.
set -Eeuo pipefail
appdir=$(realpath -- "${1:?AppDir path required}")
tools=$(cd -- "$(dirname -- "$0")" && pwd)
scratch=$(mktemp -d "${TMPDIR:-/tmp}/deckinstall-tls.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
openssl req -x509 -newkey ec -pkeyopt ec_paramgen_curve:prime256v1 -nodes -days 1 \
  -subj /CN=localhost -keyout "$scratch/key.pem" -out "$scratch/cert.pem" > /dev/null 2>&1
for group in X25519MLKEM768 X25519; do
  python3 "$tools/probe-appimage-tls.py" "$appdir" "$group" "$scratch/cert.pem" "$scratch/key.pem"
done
timeout 45s env -u LD_PRELOAD -u LD_LIBRARY_PATH QT_QPA_PLATFORM=offscreen LD_DEBUG=libs "$appdir/AppRun" --smoke-test > "$scratch/version" 2> "$scratch/loader"
for lib in libssl.so.3 libcrypto.so.3; do
  grep -F "calling init: $appdir/$lib" "$scratch/loader"
done
