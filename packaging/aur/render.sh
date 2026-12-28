#!/usr/bin/env bash
# Write the PKGBUILD of a source archive: render.sh recoverpy-3.0.0.tar.gz FOLDER
# The archive is copied next to it, so that makepkg can build it before it is
# on PyPI.
set -euo pipefail

archive=$1
folder=$2
version=$(basename "$archive" .tar.gz)
version=${version#recoverpy-}
checksum=$(sha256sum "$archive" | cut -d' ' -f1)

mkdir -p "$folder"
sed -e "s/@VERSION@/$version/" -e "s/@SHA256@/$checksum/" \
    "$(dirname "$0")/PKGBUILD" > "$folder/PKGBUILD"
cp "$archive" "$folder/"
