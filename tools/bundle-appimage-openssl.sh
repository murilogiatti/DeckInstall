#!/usr/bin/env bash
# Build the pinned OpenSSL LTS on Jammy, then replace only the AppDir's private TLS libraries.
set -Eeuo pipefail
appdir=$(realpath -- "${1:?AppDir path required}")
test -f "$appdir/libssl.so.3" && test -f "$appdir/libcrypto.so.3"
test -f "$appdir/home2play"
version=3.5.10
digest=809c73022dfbda5dc7c6c6908cb838d59cbbace61c02f4e6b5cbf0b3c456ca03
[[ $(getconf GNU_LIBC_VERSION) = 'glibc 2.35' ]]
scratch=$(mktemp -d "${TMPDIR:-/tmp}/home2play-openssl.XXXXXXXX")
trap 'rm -rf -- "$scratch"' EXIT
cd -- "$scratch"
archive="openssl-${version}.tar.gz"
if [[ -n ${HOME2PLAY_OPENSSL_ARCHIVE:-} ]]; then
  cp -- "$HOME2PLAY_OPENSSL_ARCHIVE" "$archive"
else
  curl --fail --location --retry 3 --max-time 120 --proto '=https' \
    "https://www.openssl.org/source/$archive" -o "$archive"
fi
printf '%s  %s\n' "$digest" "$archive" | sha256sum -c -
tar -xzf "$archive"
cd "openssl-$version"
# ccache (when present, as in CI) turns the ~2 min compile into seconds once its cache is warm.
if command -v ccache >/dev/null 2>&1; then export CC="ccache ${CC:-gcc}"; fi
perl Configure linux-x86_64 shared no-tests --prefix=/opt/home2play-openssl --openssldir=/etc/ssl --libdir=lib
make -j "${HOME2PLAY_BUILD_JOBS:-$(nproc)}" build_sw
make DESTDIR="$scratch/stage" install_sw
libdir="$scratch/stage/opt/home2play-openssl/lib"
for name in libssl.so.3 libcrypto.so.3; do
  max_glibc=$(readelf --version-info "$libdir/$name" | grep -Eo 'GLIBC_[0-9.]+' | sort -Vu | tail -n1)
  printf '%s max ABI requirement: %s\n' "$name" "$max_glibc"
  [[ -n "$max_glibc" && $(printf '%s\n' "$max_glibc" GLIBC_2.35 | sort -Vu | tail -n1) = GLIBC_2.35 ]]
  install -m 755 -T -- "$libdir/$name" "$appdir/$name"
done
install -Dm 644 LICENSE.txt "$appdir/licenses/OpenSSL-3.5.10.txt"
