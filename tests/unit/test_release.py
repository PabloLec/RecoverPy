"""A dependency update is released alone; nothing else ever is."""

import subprocess
import sys
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
sys.path.insert(0, str(ROOT / "scripts"))

from release import (
    PUBLISH_ATTEMPTS,
    UPDATE_ATTEMPTS,
    GitHub,
    Releaser,
    Run,
    notes,
    updates,
    write_version,
)

PYPROJECT = """[project]
name = "recoverpy"
version = "{version}"
dependencies = [
    "textual=={textual}",
]

[dependency-groups]
dev = ["ruff=={ruff}"]
"""
LOCK = """[[package]]
name = "pygments"
version = "3.0.0"

[[package]]
name = "recoverpy"
version = "3.0.0"
source = { editable = "." }
"""


class FakeGitHub:
    """Merges into the repository of the test, as GitHub would."""

    def __init__(self, root):
        self.root = root
        self.releases = {"3.0.0"}
        self.runs = {"3.0.0": Run(1, "completed", "success", 1)}
        self.dependabot = []
        self.merged = {}
        self.published, self.again, self.told = [], [], []
        self.crash_after_merge = False

    def merged_release(self, version):
        return self.merged.get(version)

    def merge_release(self, version, commit, body):
        assert commit == git(self.root, "rev-parse", f"origin/release/{version}")
        git(self.root, "checkout", "-q", "main")
        git(self.root, "merge", "-q", "--no-ff", "-m", "merge", f"origin/release/{version}")
        self.merged[version] = git(self.root, "rev-parse", "HEAD")
        if self.crash_after_merge:
            raise SystemExit("network")
        return self.merged[version]

    def tag(self, version, commit):
        git(self.root, "tag", version, commit)

    def is_released(self, version):
        return version in self.releases

    def publication(self, version):
        return self.runs.get(version)

    def publish(self, version):
        self.published.append(version)

    def run_again(self, run):
        self.again.append(run.id)

    def update_runs(self):
        return self.dependabot

    def tell(self, title, body):
        self.told.append(title)


def git(root, *args):
    done = subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.org", *args],
        cwd=root, check=True, capture_output=True, text=True, encoding="utf-8",
    )  # fmt: skip
    return done.stdout.strip()


class Project:
    def __init__(self, folder):
        self.root = folder / "checkout"
        subprocess.run(["git", "init", "-q", "--bare", folder / "origin.git"], check=True)
        subprocess.run(["git", "init", "-q", "-b", "main", self.root], check=True)
        for name, value in (("user.name", "t"), ("user.email", "t@example.org")):
            git(self.root, "config", name, value)
        git(self.root, "remote", "add", "origin", str(folder / "origin.git"))
        (self.root / "recoverpy").mkdir()
        (self.root / "recoverpy" / "cli.py").write_text("", "utf-8")
        (self.root / "uv.lock").write_text(LOCK, "utf-8")
        (self.root / "CHANGELOG.md").write_text("# Changelog\n\n## 3.0.0 — 2027-01-01\n\nNew.\n", "utf-8")
        self.commit()
        git(self.root, "tag", "3.0.0")
        self.github = FakeGitHub(self.root)

    def commit(self, version="3.0.0", textual="8.2.8", ruff="0.17.8"):
        (self.root / "pyproject.toml").write_text(
            PYPROJECT.format(version=version, textual=textual, ruff=ruff), "utf-8"
        )
        git(self.root, "add", "-A")
        git(self.root, "commit", "-q", "--allow-empty", "-m", "change")

    def run(self, **options):
        return Releaser(self.root, self.github, **options).run()

    @property
    def tags(self):
        return git(self.root, "tag").split()

    @property
    def version(self):
        return tomllib.loads((self.root / "pyproject.toml").read_text("utf-8"))["project"]["version"]


@pytest.fixture
def repo(tmp_path):
    return Project(tmp_path)


def test_a_dependency_update_becomes_a_patch_version(repo):
    repo.commit(textual="8.2.9")
    repo.run()
    assert repo.tags == ["3.0.0", "3.0.1"]
    assert repo.github.published == ["3.0.1"]
    released = git(repo.root, "show", "3.0.1:pyproject.toml")
    assert tomllib.loads(released)["project"]["version"] == "3.0.1"
    assert git(repo.root, "rev-parse", "3.0.1^{commit}") == git(repo.root, "rev-parse", "main")
    log = git(repo.root, "show", "3.0.1:CHANGELOG.md")
    assert "- `textual` updated from 8.2.8 to 8.2.9." in notes(log, "3.0.1")
    assert notes(log, "3.0.0") == "New."


def test_what_users_do_not_install_releases_nothing(repo):
    repo.commit(ruff="0.18.0")
    assert "Nothing to release" in repo.run()
    assert repo.tags == ["3.0.0"]
    assert not repo.github.published


@pytest.mark.parametrize("textual", ["8.2.8", "9.0.0"])
def test_a_version_raised_by_hand_is_left_alone(repo, textual):
    repo.commit(version="4.0.0", textual=textual)
    assert "by hand" in repo.run()
    assert repo.tags == ["3.0.0"]
    assert not repo.github.published


def test_code_that_waits_is_never_released(repo):
    (repo.root / "recoverpy" / "cli.py").write_text("new = True\n", "utf-8")
    repo.commit(textual="8.2.9")
    repo.run()
    assert repo.github.told == ["A release is waiting for you after 3.0.0"]
    assert repo.tags == ["3.0.0"]
    assert repo.version == "3.0.0"


def test_another_package_is_never_released_alone(repo):
    repo.commit(textual='8.2.9",\n    "textuaI==1.0.0')
    repo.run()
    assert repo.github.told == ["A release is waiting for you after 3.0.0"]
    assert repo.tags == ["3.0.0"]


def _pull(number, login, repository, merged="2027-01-01"):
    return {
        "number": number, "user": {"login": login}, "merged_at": merged,
        "merge_commit_sha": f"commit-{number}",
        "head": {"repo": repository and {"id": repository}, "sha": f"head-{number}"},
        "base": {"repo": {"id": 1}},
    }  # fmt: skip


def test_a_pull_request_of_someone_else_is_never_taken_for_ours(monkeypatch):
    calls = []
    pulls = [
        _pull(1, "attacker", 2),
        _pull(2, "github-actions[bot]", 2),  # the robot of a fork
        _pull(3, "github-actions[bot]", None),  # a deleted fork
        _pull(4, "attacker", 1),
    ]

    def api(_self, path, *options):
        calls.append((path, options))
        if path.startswith("pulls?"):
            return pulls
        return {"number": 9} if path == "pulls" else {"sha": "merged"}

    monkeypatch.setattr(GitHub, "_api", api)
    assert GitHub().merged_release("3.0.1") is None
    assert GitHub().merge_release("3.0.1", "abc", "") == "merged"
    path, options = calls[-1]
    assert path == "pulls/9/merge"
    assert "sha=abc" in options
    pulls.append(_pull(5, "github-actions[bot]", 1))
    assert GitHub().merged_release("3.0.1") == "commit-5"


def test_a_release_interrupted_after_its_merge_is_taken_up(repo):
    repo.commit(textual="8.2.9")
    repo.github.crash_after_merge = True
    with pytest.raises(SystemExit):
        repo.run()
    assert repo.tags == ["3.0.0"]
    repo.run()
    assert repo.tags == ["3.0.0", "3.0.1"]
    assert repo.github.published == ["3.0.1"]


def test_a_tag_whose_publication_never_started_is_taken_up(repo):
    repo.commit(version="3.0.1", textual="8.2.9")
    git(repo.root, "tag", "3.0.1")
    repo.run()
    assert repo.github.published == ["3.0.1"]


def test_an_old_release_whose_runs_are_forgotten_is_not_published_again(repo):
    repo.github.runs.clear()
    assert "Nothing to release" in repo.run()
    assert not repo.github.published


@pytest.mark.parametrize(
    ("status", "conclusion", "attempt", "again", "told"),
    [
        ("in_progress", None, 1, False, False),
        ("completed", "failure", 1, True, False),
        ("completed", "failure", PUBLISH_ATTEMPTS, False, True),
        ("completed", "cancelled", 1, False, False),  # someone stopped it
    ],
)
def test_the_last_version_is_settled_before_another(repo, status, conclusion, attempt, again, told):
    repo.commit(textual="8.2.9")
    repo.github.runs["3.0.0"] = Run(7, status, conclusion, attempt)
    repo.run()
    assert repo.github.again == ([7] if again else [])
    assert bool(repo.github.told) == told
    assert repo.tags == ["3.0.0"]


def test_updates_left_without_a_machine_are_run_again(repo):
    repo.github.dependabot = [
        Run(1, "completed", "failure", 1),
        Run(2, "completed", "failure", UPDATE_ATTEMPTS),
        Run(3, "completed", "success", 1),
        Run(4, "in_progress", None, 1),
    ]
    repo.run()
    assert repo.github.again == [1]


def test_a_dry_run_changes_nothing(repo):
    repo.commit(textual="8.2.9")
    repo.github.dependabot = [Run(1, "completed", "failure", 1)]
    head = git(repo.root, "rev-parse", "HEAD")
    assert "Would release 3.0.1" in repo.run(dry_run=True)
    assert git(repo.root, "rev-parse", "HEAD") == head
    assert not git(repo.root, "status", "--porcelain")
    assert repo.tags == ["3.0.0"]
    assert not repo.github.again


def test_versions_are_compared_as_numbers(repo):
    repo.commit(version="3.0.10")
    for tag in ("3.0.9", "3.0.10", "v9.0.0"):
        git(repo.root, "tag", tag)
    repo.github.releases.add("3.0.10")
    assert "those of 3.0.10" in repo.run()


def test_the_changes_are_named():
    assert updates(["a==1", "b>=2", "c==3"], ["a==1", "b>=3", "d==4"]) == [
        "- `b` updated from >=2 to >=3.",
        "- `c` is no longer needed.",
        "- `d` 4 is now needed.",
    ]


def test_the_real_files_can_be_written(tmp_path):
    for name in ("pyproject.toml", "uv.lock", "CHANGELOG.md"):
        (tmp_path / name).write_bytes((ROOT / name).read_bytes())
    write_version(tmp_path, "99.0.1", ["- `textual` updated."], "2099-01-01")
    lock = tomllib.loads((tmp_path / "uv.lock").read_text("utf-8"))
    assert [p["version"] for p in lock["package"] if p["name"] == "recoverpy"] == ["99.0.1"]
    assert tomllib.loads((tmp_path / "pyproject.toml").read_text("utf-8"))["project"]["version"] == "99.0.1"
    log = (tmp_path / "CHANGELOG.md").read_text("utf-8")
    assert notes(log, "99.0.1") == "### Changed\n\n- `textual` updated."
    assert notes(log, "3.0.0")
