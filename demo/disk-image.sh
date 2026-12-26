#!/bin/sh
# Creates the disk of the demo: a file with an ext4 filesystem that holds the
# project, whose files are far from each other as on a disk in use. Needs no
# mount, no root and no real disk. The file is sparse: 3 GiB for its readers,
# less than 100 MiB on the disk.
#
# Usage: disk-image.sh PROJECT_DIRECTORY IMAGE
set -eu

project=$1
image=$2
blocks=786432 # of 4 KiB

# Fixed identifiers and dates: the same files always give the same image.
export E2FSPROGS_FAKE_TIME=1767225600
id=5eec0de5-0000-4000-8000-000000000003
mke2fs -q -t ext4 -b 4096 -L DATA -J size=64 -U "$id" -E "hash_seed=$id" "$image" "$blocks"

# A file goes to the first free block: those before its place are marked as used
# meanwhile, then e2fsck frees them.
put() { # FILE PERCENT
    echo "setb 1 $((blocks * $2 / 100))"
    echo "write $project/$1 $1"
}
{
    echo "mkdir shop"
    echo "cd shop"
    put app.py 5
    put docker-compose.yml 18
    put .env.example 37
    put .env 62
    put README.md 84
} | debugfs -w -f - "$image" >/dev/null 2>&1
e2fsck -fy "$image" >/dev/null 2>&1 || [ $? -eq 1 ] # 1: corrected, as expected
e2fsck -fn "$image" >/dev/null 2>&1
