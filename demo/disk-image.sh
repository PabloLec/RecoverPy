#!/bin/sh
# Creates the hard disk of the demo: a file with an ext4 filesystem on which the
# speech was written, then deleted. Needs no mount, no root and no real disk. The
# file is sparse: 1.8 TiB for its readers, less than 100 MiB on the disk.
#
# Usage: disk-image.sh FILES_DIRECTORY IMAGE
set -eu

files=$1
image=$2

# Fixed identifiers and dates: the same files always give the same image.
export E2FSPROGS_FAKE_TIME=1767225600
id=5eec0de5-0000-4000-8000-000000000003
mke2fs -q -t ext4 -L DATA -J size=64 -U "$id" -E "hash_seed=$id" -d "$files" "$image" 1863G
debugfs -w -R "rm /wedding-speech.txt" "$image" 2>/dev/null

if debugfs -R "ls -p /" "$image" 2>/dev/null | grep -q wedding-speech; then
    echo "The speech is still on the disk image." >&2
    exit 1
fi
