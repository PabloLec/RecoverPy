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
docker run --rm --network none --tmpfs /sys/class/block:ro recoverpy-demo >"$new"
cat "$new" >"$output"
echo "$output: $(($(wc -c <"$output") / 1024)) KiB"
