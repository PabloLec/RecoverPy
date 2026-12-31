#!/usr/bin/env bash
# Send the package of a source archive to the AUR, as root in a disposable Arch
# container, with the SSH key in AUR_SSH_PRIVATE_KEY:
#   publish.sh recoverpy-3.0.0.tar.gz [--dry-run]
# --dry-run does it all, the connection with the key included, but sends nothing.
set -euo pipefail

here=$(cd "$(dirname "$0")" && pwd)
archive=$(realpath "$1")
dry_run=${2:-}
[[ -z $dry_run || $dry_run == --dry-run ]] || { echo "unknown option" >&2; exit 2; }
remote=${AUR_REMOTE:-ssh://aur@aur.archlinux.org/python-recoverpy.git}
work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

pacman -Syu --noconfirm --needed git openssh >/dev/null

if [[ -n ${AUR_SSH_PRIVATE_KEY:-} ]]; then
    (umask 077 && printf '%s\n' "$AUR_SSH_PRIVATE_KEY" > "$work/key")
    unset AUR_SSH_PRIVATE_KEY
    export GIT_SSH_COMMAND="ssh -i $work/key -o IdentitiesOnly=yes -o BatchMode=yes -o StrictHostKeyChecking=yes -o UserKnownHostsFile=$here/known_hosts"
fi

git clone --quiet "$remote" "$work/package"
"$here/render.sh" "$archive" "$work/rendered"
useradd --system builder  # makepkg refuses to run as root
chmod 755 "$work"
chown -R builder "$work/rendered"

cd "$work/package"
cp "$work/rendered/PKGBUILD" .
(cd "$work/rendered" && runuser -u builder -- makepkg --printsrcinfo) > .SRCINFO
git add PKGBUILD .SRCINFO
git diff --cached --stat
if git diff --cached --quiet; then
    echo "The AUR already has this version."
    exit 0
fi
version=$(sed -n 's/^pkgver=//p' PKGBUILD)
git -c user.name=PabloLec -c user.email=pablolec@pm.me commit --quiet -m "Update to $version"
git push $dry_run origin HEAD:master
echo "${dry_run:+rehearsal, nothing sent: }$version"
