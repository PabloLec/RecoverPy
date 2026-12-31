#!/bin/sh
# Records the demo of the README: docs/assets/demo.gif.
#
# Needs Docker only. The container has no network, and an empty directory hides
# the disks of this computer, which it would otherwise list.
set -eu

cd "$(dirname "$0")/.."
output=docs/assets/demo.gif
new=$(mktemp)
trap 'rm -f "$new"' EXIT

docker build --file demo/Dockerfile --tag recoverpy-demo .
# Priority over the other programs: without enough processor time, the images are
# not all recorded and the animations stutter.
# The files stay in memory: saving waits for the disk, which may be busy.
docker run --rm --network none --cpu-shares 8192 --tmpfs /sys/class/block:ro \
    --tmpfs /tmp --tmpfs /home/sam recoverpy-demo >"$new"
cat "$new" >"$output"
echo "$output: $(($(wc -c <"$output") / 1024)) KiB"
