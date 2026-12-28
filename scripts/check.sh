#!/usr/bin/env bash
# Every check to pass before a commit, several at a time: static analysis, the
# rules of the architecture, the tests, and the command in a real terminal.
# The output of a check is shown only if it fails.
set -u
cd "$(dirname "$0")/.."
logs=$(mktemp -d)
trap 'rm -rf "$logs"' EXIT

check() { # name, command...
    local name=$1
    shift
    if "$@" >"$logs/$name" 2>&1; then
        echo "ok    $name   $(tail -n 1 "$logs/$name" | cut -c 1-100)"
    else
        touch "$logs/failed"
        { echo "FAIL  $name"; tail -n 60 "$logs/$name"; } >&2
    fi
}

pyright_windows() { # without what only exists on POSIX
    git ls-files --cached --others --exclude-standard 'recoverpy/*.py' 'scripts/*.py' \
        | grep -v -e /platforms/linux/ -e /platforms/darwin/ -e /platforms/posix.py -e /posix_pty.py \
        | xargs uv run --no-sync pyright --pythonplatform Windows
}

uv sync --quiet --locked || exit 1
pytest=(uv run --no-sync pytest -q -p no:cacheprovider)

check ruff uv run --no-sync ruff check recoverpy scripts tests demo &
check architecture uv run --no-sync python scripts/qualification/architecture_guard_v3.py . &
check tests "${pytest[@]}" tests/unit tests/contract tests/architecture &
for file in tests/ui/test_*.py; do
    name=$(basename "$file" .py)
    check "ui-${name#test_}" "${pytest[@]}" "$file" &
done
check terminal uv run --no-sync python scripts/qualification/terminal_smoke.py &
check types-linux uv run --no-sync pyright --pythonplatform Linux &
check types-macos uv run --no-sync pyright --pythonplatform Darwin &
check types-windows pyright_windows &
wait
[ ! -e "$logs/failed" ]
