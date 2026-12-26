#!/bin/sh
# Runs inside the container: records the demo and writes the GIF on stdout.
set -eu

if [ -n "$(ls -A /sys/class/block)" ]; then
    echo "The disks of this computer would be visible: use record.sh." >&2
    exit 1
fi
mkdir -p "$HOME/recovered" /data
cp -r /demo/files/shop /data/shop
exec 3>&1 >&2 # only the GIF goes to stdout
/demo/disk-image.sh /demo/files /tmp/hard-disk.img
# Read the programs once: the recording does not show a cold start.
/app/.venv/bin/python -c "import sys; sys.path.append('/demo'); import computer, recoverpy.ui.app"
/opt/mouse/bin/python -c "import pyte"
PATH=/demo/mouse/bin:$PATH vhs /demo/demo.tape

# What the demo shows must be true: the file was deleted from the disk, and the
# saved bytes are this file.
if debugfs -R "ls -p /shop" /tmp/hard-disk.img 2>/dev/null | grep -q '/\.env/'; then
    echo "The file is still on the hard disk." >&2
    exit 1
fi
tr -d '\000' <"$(ls "$HOME"/recovered/*)" | cmp - /demo/files/shop/.env
cat /tmp/demo.gif >&3
