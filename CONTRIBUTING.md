# Contributing to RecoverPy

Thank you for taking the time! Questions, bugs and ideas all go to
[the issues](https://github.com/PabloLec/RecoverPy/issues); have a look at the existing ones
first. A security problem is reported [privately](SECURITY.md).

By contributing, you agree that your work is yours to give and is published under the
license of the project, the GNU GPL v3.

## Report a bug

Tell what you did, what you expected and what happened, with your system, your terminal and
`recoverpy --version`. `recoverpy --debug` prints a technical log when it ends: it holds no
path, no searched text and no recovered data, so it can be shared.

**Never attach a disk image or a recovered file**: they hold more than you think.

## Work on the code

You need [uv](https://docs.astral.sh/uv/). On Linux or macOS:

```bash
uv sync
uv run recoverpy --source some.img
scripts/check.sh                    # everything the CI checks on your system
```

On Windows, run the commands of `scripts/check.sh` one by one: `uv run pytest`,
`uv run ruff check recoverpy scripts tests demo`, and so on.

[docs/ARCHITECTURE.md](docs/ARCHITECTURE.md) explains how the parts fit together and why. Some
rules come first:

- **The source is only ever opened to be read.** No option, no exception.
- **Never develop or test on a real disk.** The tests use files they create; the raw reads of
  devices are qualified in CI, on disks the job makes itself.
- No path, searched text or recovered byte in an error, a log or a traceback.
- What depends on the system lives in `recoverpy/lib/platforms/`. The architecture guard
  checks it.
- A fix comes with a test that fails without it.

For a large change, open an issue first. Documentation follows the code in the same pull
request, and `CHANGELOG.md` says what users will notice.

## Useful scripts

| | |
|---|---|
| `scripts/ui_preview.py` | Images of every screen, on fake disks |
| `demo/record.sh` | Records the demo of the README again (Docker only) |
| `scripts/qualification/perf_bench.py` | Measures the search |
| `uv run --group mutation mutmut run` | Looks for mistakes no test notices |
