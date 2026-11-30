#!/bin/bash
set -euo pipefail

cd "$(dirname "$0")"
mkdir -p .runtime
stage="$(mktemp -d "$PWD/.runtime/install.XXXXXXXX")"
trap 'rm -rf "$stage"' EXIT

curl -fLsS --retry 2 \
    https://github.com/beeware/Python-Apple-support/releases/download/3.13-b18/Python-3.13-iOS-support.b18.tar.gz \
    -o "$stage/python.tar.gz"
curl -fLsS --retry 2 https://curl.se/ca/cacert-2026-11-05.pem -o "$stage/cacert.pem"
(
    cd "$stage"
    shasum -a 256 -c <<'CHECKSUMS'
d06acf2a9c7964a8689566353a0e707402eff822037de5e29ba0e16040f7047d  python.tar.gz
427c064216761a1e72a8b30f0d954d08cb6e4435a82091fb865afd20c8497285  cacert.pem
CHECKSUMS
    tar -xzf python.tar.gz
)
if [[ ! -d .runtime/Python.xcframework ]]; then
    mv "$stage/Python.xcframework" .runtime/
fi
mv "$stage/cacert.pem" .runtime/
