#!/usr/bin/env bash
# Build, install and start the Arch package of a source archive, as root in a
# disposable Arch container: check.sh recoverpy-3.0.0.tar.gz
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
folder=$(mktemp -d)
"$here/render.sh" "$1" "$folder"

pacman -Syu --noconfirm --needed base-devel >/dev/null
useradd --system builder  # makepkg refuses to run as root
echo "builder ALL=(ALL) NOPASSWD: ALL" > /etc/sudoers.d/builder
chown -R builder "$folder"

cd "$folder"
sudo -u builder makepkg --syncdeps --noconfirm
sudo -u builder makepkg --printsrcinfo
pacman -U --noconfirm python-recoverpy-*.pkg.tar.zst
cd /
recoverpy --version
python -I "$here/../../scripts/qualification/terminal_smoke.py"
