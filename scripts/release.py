"""Release a patch version when a dependency of RecoverPy was updated.

    python release.py run            # what auto-release.yml runs; needs `gh`
    python release.py run --dry-run  # tell what it would do
    python release.py notes 3.0.1    # the section of this version in CHANGELOG.md

Only `dependencies` in pyproject.toml counts: a new linter changes nothing for users.
Each run looks at where things stand and takes the next step, so a run that was
interrupted is taken up by the following one:

1. The last version is not published yet: wait, or run again what failed.
2. A dependency changed since that version: raise the version through a pull request, tag
   it, and start pypi-release.yml, which tests everything before it publishes.

Everything else belongs to the maintainer. A version raised by hand is never tagged, and
code waiting on the main branch is never released: one issue tells that it holds a release.
"""

from __future__ import annotations

import argparse
import json
import re
import subprocess
import sys
import tomllib
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, Protocol

PUBLISH_WORKFLOW = "pypi-release.yml"
MAINTAINER = "PabloLec"
ROBOT, DEPENDABOT = "github-actions[bot]", "dependabot[bot]"
# GitHub sometimes has no macOS machine for hours: with a run every six hours, two days.
PUBLISH_ATTEMPTS = 8
UPDATE_ATTEMPTS = 4

Version = tuple[int, int, int]


# --------------------------------------------------------------------- versions
def parse(version: str) -> Version | None:
    match = re.fullmatch(r"(\d+)\.(\d+)\.(\d+)", version)
    return (int(match[1]), int(match[2]), int(match[3])) if match else None


def next_patch(version: str) -> str:
    parsed = parse(version)
    assert parsed is not None, version
    return f"{parsed[0]}.{parsed[1]}.{parsed[2] + 1}"


def project(pyproject: str) -> dict[str, Any]:
    return tomllib.loads(pyproject)["project"]


def names(requirements: list[str]) -> set[str]:
    return {re.split(r"[^\w.-]", requirement, maxsplit=1)[0] for requirement in requirements}


def updates(before: list[str], after: list[str]) -> list[str]:
    """One line for each dependency that changed, for the changelog."""

    def by_name(requirements: list[str]) -> dict[str, str]:
        split = (re.fullmatch(r"([\w.-]+)\s*(.*)", line) for line in requirements)
        return {match[1]: match[2].removeprefix("==") for match in split if match}

    old, new = by_name(before), by_name(after)
    lines: list[str] = []
    for name in sorted(old.keys() | new.keys()):
        if name not in new:
            lines.append(f"- `{name}` is no longer needed.")
        elif name not in old:
            lines.append(f"- `{name}` {new[name]} is now needed.")
        elif old[name] != new[name]:
            lines.append(f"- `{name}` updated from {old[name]} to {new[name]}.")
    return lines


# ------------------------------------------------------------------------ files
def _replace_once(path: Path, pattern: str, replacement: str) -> None:
    text, count = re.subn(pattern, replacement, path.read_text("utf-8"), count=1, flags=re.MULTILINE)
    if count != 1:
        raise SystemExit(f"{path.name}: nothing matches {pattern!r}")
    path.write_text(text, "utf-8")


def write_version(root: Path, version: str, changes: list[str], date: str) -> None:
    _replace_once(root / "pyproject.toml", r'^version = "[^"]+"$', f'version = "{version}"')
    _replace_once(
        root / "uv.lock", r'^(name = "recoverpy"\nversion = )"[^"]+"$', rf'\g<1>"{version}"'
    )
    section = "\n".join([f"## {version} — {date}", "", "### Changed", "", *changes])
    _replace_once(root / "CHANGELOG.md", r"\A# Changelog\n", f"# Changelog\n\n{section}\n")


def notes(changelog: str, version: str) -> str:
    section = re.search(
        rf"^## {re.escape(version)}(?: [^\n]*)?\n(.*?)(?=^## |\Z)", changelog, flags=re.MULTILINE | re.DOTALL
    )
    if section is None:
        raise SystemExit(f"CHANGELOG.md says nothing about {version}")
    return section[1].strip()


# --------------------------------------------------------------- git and GitHub
def _run(*command: str, cwd: Path | None = None) -> str:
    done = subprocess.run(command, check=False, cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    if done.returncode:
        raise SystemExit(f"{' '.join(command[:4])}: {done.stderr.strip()}")
    return done.stdout.strip()


@dataclass(frozen=True)
class Run:
    id: int
    status: str
    conclusion: str | None
    attempt: int

    @property
    def failed(self) -> bool:
        """A run without a machine fails too; one stopped by someone is `cancelled`."""
        return self.status == "completed" and self.conclusion in ("failure", "timed_out")


class Forge(Protocol):
    """What the releases ask of GitHub."""

    def merged_release(self, version: str) -> str | None: ...
    def merge_release(self, version: str, commit: str, body: str) -> str: ...
    def tag(self, version: str, commit: str) -> None: ...
    def is_released(self, version: str) -> bool: ...
    def publication(self, version: str) -> Run | None: ...
    def publish(self, version: str) -> None: ...
    def run_again(self, run: Run) -> None: ...
    def update_runs(self) -> list[Run]: ...
    def tell(self, title: str, body: str) -> None: ...


def branch_of(version: str) -> str:
    return f"release/{version}"


class GitHub:
    """GitHub through `gh`, on the repository named by GH_REPO or by the checkout."""

    def _api(self, path: str, *options: str) -> Any:
        return json.loads(_run("gh", "api", f"repos/{{owner}}/{{repo}}/{path}", *options) or "null")

    def _runs(self, path: str) -> list[Run]:
        return [
            Run(run["id"], run["status"], run["conclusion"], run["run_attempt"])
            for run in self._api(path)["workflow_runs"]
        ]

    def _pull_requests(self, author: str, query: str) -> list[dict[str, Any]]:
        """Those that `author` opened from this repository. Anyone can open one from a fork,
        with the name of our next branch."""
        return [
            pull
            for pull in self._api(f"pulls?per_page=100&{query}")
            if pull["user"]["login"] == author
            and pull["head"]["repo"] is not None
            and pull["head"]["repo"]["id"] == pull["base"]["repo"]["id"]
        ]

    def _releases_of(self, version: str, state: str) -> list[dict[str, Any]]:
        head = f"{{owner}}:{branch_of(version)}"
        return self._pull_requests(ROBOT, f"base=main&head={head}&state={state}")

    def merged_release(self, version: str) -> str | None:
        """The commit that raised the version, if this script did it."""
        merged = [pull for pull in self._releases_of(version, "closed") if pull["merged_at"]]
        return merged[0]["merge_commit_sha"] if merged else None

    def merge_release(self, version: str, commit: str, body: str) -> str:
        opened = self._releases_of(version, "open")
        pull = opened[0] if opened else self._api(
            "pulls", "-f", "base=main", "-f", f"head={branch_of(version)}",
            "-f", f"title=Release {version}", "-f", f"body={body}",
        )  # fmt: skip
        # Refused if the branch no longer is what was pushed.
        merged = self._api(
            f"pulls/{pull['number']}/merge", "--method", "PUT",
            "-f", "merge_method=merge", "-f", f"sha={commit}",
        )  # fmt: skip
        return merged["sha"]

    def tag(self, version: str, commit: str) -> None:
        self._api("git/refs", "-f", f"ref=refs/tags/{version}", "-f", f"sha={commit}")

    def is_released(self, version: str) -> bool:
        releases = self._api("releases?per_page=100")
        return any(release["tag_name"] == version for release in releases)

    def publication(self, version: str) -> Run | None:
        runs = self._runs(f"actions/workflows/{PUBLISH_WORKFLOW}/runs?branch={version}&per_page=1")
        return runs[0] if runs else None

    def publish(self, version: str) -> None:
        _run("gh", "workflow", "run", PUBLISH_WORKFLOW, "--ref", version)

    def run_again(self, run: Run) -> None:
        self._api(f"actions/runs/{run.id}/rerun-failed-jobs", "--method", "POST")

    def update_runs(self) -> list[Run]:
        """The CI runs of the pull requests that Dependabot has open."""
        pulls = self._pull_requests(DEPENDABOT, "state=open")
        return [
            run
            for pull in pulls
            for run in self._runs(f"actions/runs?event=pull_request&head_sha={pull['head']['sha']}")
        ]

    def tell(self, title: str, body: str) -> None:
        """Open an issue, once: closing it is an answer."""
        known = self._api("issues?state=all&creator=github-actions%5Bbot%5D&per_page=100")
        if all(issue["title"] != title for issue in known):
            _run("gh", "issue", "create", "--title", title, "--body", body, "--assignee", MAINTAINER)


# --------------------------------------------------------------------- the steps
class Releaser:
    def __init__(self, root: Path, forge: Forge, *, dry_run: bool = False) -> None:
        self._root = root
        self._forge = forge
        self._dry_run = dry_run

    def _git(self, *args: str) -> str:
        return _run("git", *args, cwd=self._root)

    def run(self) -> str:
        """Take the next step, and tell what was done."""
        for run in self._forge.update_runs():
            if run.failed and run.attempt < UPDATE_ATTEMPTS and not self._dry_run:
                self._forge.run_again(run)

        current = str(project((self._root / "pyproject.toml").read_text("utf-8"))["version"])
        released = self._last_tag()
        if released is None:
            return "No version was ever released: the first one is made by hand."
        if current == released:
            return self._pending(current) or self._patch(current)
        commit = self._forge.merged_release(current)
        if commit is None:
            return f"{current} is prepared by hand: it is released by hand too."
        return self._start(current, commit)

    def _last_tag(self) -> str | None:
        versions = [tag for tag in self._git("tag", "--merged", "HEAD").split() if parse(tag)]
        return max(versions, key=lambda tag: parse(tag) or (0, 0, 0), default=None)

    def _pending(self, version: str) -> str | None:
        """What remains to be done for a tagged version; None once it is published."""
        run = self._forge.publication(version)
        if run is None:
            if self._forge.is_released(version):
                return None
            return self._start(version)
        if run.conclusion == "success":
            return None
        if run.status != "completed":
            return f"{version} is being published."
        if not run.failed:
            return f"The publication of {version} was stopped: nothing is released until it is run again."
        if run.attempt < PUBLISH_ATTEMPTS:
            if not self._dry_run:
                self._forge.run_again(run)
            return f"The publication of {version} failed (attempt {run.attempt}): running again what failed."
        return self._tell(
            f"{version} could not be published",
            f"The publication failed {run.attempt} times: see the runs of `{PUBLISH_WORKFLOW}`. "
            "No other version is released until it succeeds.",
        )

    def _patch(self, released: str) -> str:
        before = project(self._git("show", f"{released}:pyproject.toml"))
        after = project((self._root / "pyproject.toml").read_text("utf-8"))
        changes = updates(before["dependencies"], after["dependencies"])
        if not changes:
            return f"Nothing to release: the dependencies are those of {released}."
        listing = "\n".join(changes)
        version = next_patch(released)
        if names(before["dependencies"]) != names(after["dependencies"]):
            return self._tell(
                f"A release is waiting for you after {released}",
                f"RecoverPy does not depend on the same packages any more:\n\n{listing}\n\n"
                "Only new versions of the same packages are released automatically.",
            )
        if self._git("diff", "--name-only", released, "HEAD", "--", "recoverpy"):
            return self._tell(
                f"A release is waiting for you after {released}",
                f"Dependencies were updated:\n\n{listing}\n\nThe code changed too since {released}, "
                "so nothing is released automatically: only you know if it is ready, and which "
                "version it deserves.",
            )
        if self._dry_run:
            return f"Would release {version}:\n\n{listing}"

        write_version(self._root, version, changes, f"{datetime.now(UTC):%Y-%m-%d}")
        branch = branch_of(version)
        self._git("checkout", "--quiet", "-B", branch)
        self._git("commit", "--quiet", "--all", "--message", f"chore: release {version}")
        self._git("push", "--quiet", "--force", "origin", branch)
        commit = self._git("rev-parse", "HEAD")
        return self._start(version, self._forge.merge_release(version, commit, listing))

    def _start(self, version: str, commit: str | None = None) -> str:
        if not self._dry_run:
            if commit is not None:
                self._forge.tag(version, commit)
            self._forge.publish(version)
        return f"{version} is tagged, its publication starts."

    def _tell(self, title: str, body: str) -> str:
        if not self._dry_run:
            self._forge.tell(title, body)
        return f"{title}.\n\n{body}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Release the updates of the dependencies.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("run").add_argument("--dry-run", action="store_true")
    commands.add_parser("notes").add_argument("version")
    args = parser.parse_args(argv)
    root = Path(__file__).parents[1]
    if args.command == "notes":
        print(notes((root / "CHANGELOG.md").read_text("utf-8"), args.version))
    else:
        print(Releaser(root, GitHub(), dry_run=args.dry_run).run())
    return 0


if __name__ == "__main__":
    sys.exit(main())
