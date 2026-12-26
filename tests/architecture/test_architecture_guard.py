"""Architecture guard (reference §32.6): strict, no accepted debt.

The guard must accept a minimal graph that follows every rule, reject each
single-line mutation that breaks one, and find no issue in the checkout.
"""

from __future__ import annotations

import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
GUARD = ROOT / "scripts" / "qualification" / "architecture_guard_v3.py"
sys.path.insert(0, str(GUARD.parent))

from architecture_guard_v3 import collect, inspect, systems_using

# Real package namespaces and allowed dependencies only: neither a copy of
# the product nor a proof of runtime behaviour.
ALLOWED_GRAPH = {
    "recoverpy/__init__.py": "",
    "recoverpy/__main__.py": "from .cli import main",
    "recoverpy/cli.py": "def main():\n from .bootstrap import launch",
    "recoverpy/bootstrap.py": (
        "from .lib.application import controller\n"
        "def launch():\n from .lib.platforms.linux import backend\n from .ui import app"
    ),
    "recoverpy/lib/__init__.py": "",
    "recoverpy/lib/storage/models.py": "class Source: pass",
    "recoverpy/lib/storage/contracts.py": "from .models import Source",
    "recoverpy/lib/storage/geometry.py": "",
    "recoverpy/lib/storage/topology.py": "from .models import Source",
    "recoverpy/lib/storage/errors.py": "",
    "recoverpy/lib/storage/service.py": "from .contracts import Source",
    "recoverpy/lib/storage/session.py": "from .contracts import Source",
    "recoverpy/lib/search/models.py": "",
    "recoverpy/lib/search/binary_scanner.py": "from ..storage.contracts import Source",
    "recoverpy/lib/search/search_engine.py": "from .binary_scanner import Source",
    "recoverpy/lib/export/models.py": "",
    "recoverpy/lib/export/contracts.py": "class Output: pass",
    "recoverpy/lib/export/service.py": (
        "from ..storage.topology import Source\nfrom ..text import text_processing"
    ),
    "recoverpy/lib/application/workers.py": "",
    "recoverpy/lib/application/controller.py": (
        "from ..search import search_engine\nfrom ..storage import service\n"
        "from ..export import service as save"
    ),
    "recoverpy/lib/text/text_processing.py": "",
    "recoverpy/lib/platforms/regular.py": "import os",
    "recoverpy/lib/platforms/image.py": "from .regular import os",
    "recoverpy/lib/platforms/posix.py": "import fcntl",
    "recoverpy/lib/platforms/linux/backend.py": (
        "from ..posix import fcntl\nfrom ...storage.contracts import Source"
    ),
    "recoverpy/lib/platforms/linux/destination.py": "from ...export.contracts import Output",
    "recoverpy/lib/platforms/windows/bindings.py": "import ctypes",
    "recoverpy/lib/platforms/windows/backend.py": "from .bindings import ctypes",
    "recoverpy/lib/platforms/darwin/backend.py": "from ..posix import fcntl",
    "recoverpy/ui/app.py": "from ..lib.application import controller",
    "recoverpy/ui/widgets/results.py": "from ...lib.search import models",
    "recoverpy/log/logger.py": "import logging",
}
for _file in tuple(ALLOWED_GRAPH):
    for _parent in Path(_file).parents[:-1]:
        ALLOWED_GRAPH.setdefault((_parent / "__init__.py").as_posix(), "")

# (file, line appended to it): each breaks exactly one rule.
MUTATIONS = [
    ("recoverpy/lib/storage/models.py", "import textual"),
    ("recoverpy/lib/storage/models.py", "import ctypes"),
    ("recoverpy/lib/storage/service.py", "from ..platforms.linux import backend"),
    ("recoverpy/lib/storage/service.py", "from ..search import search_engine"),
    ("recoverpy/lib/search/binary_scanner.py", "from ..storage import session"),
    ("recoverpy/lib/search/binary_scanner.py", "from os import pread as r\nr(0,1,0)"),
    ("recoverpy/lib/search/binary_scanner.py", "from ..export import service"),
    ("recoverpy/lib/search/models.py", "from ..application import controller"),
    ("recoverpy/lib/export/service.py", "from ..storage import session"),
    ("recoverpy/lib/export/service.py", "from ..storage import service"),
    ("recoverpy/lib/export/service.py", "from ..search import search_engine"),
    ("recoverpy/lib/export/service.py", 'import os\nos.open("x",0)'),
    ("recoverpy/lib/application/controller.py", "from ..platforms import regular"),
    ("recoverpy/lib/application/controller.py", "from ...ui import app"),
    ("recoverpy/lib/platforms/windows/backend.py", "from ..linux import backend"),
    ("recoverpy/lib/platforms/windows/backend.py", "from ..posix import fcntl"),
    ("recoverpy/lib/platforms/darwin/backend.py", "from ..windows.bindings import ctypes"),
    ("recoverpy/lib/platforms/image.py", "from .posix import fcntl"),
    ("recoverpy/lib/platforms/regular.py", "import ctypes"),
    ("recoverpy/lib/platforms/windows/backend.py", "import fcntl"),
    ("recoverpy/lib/platforms/darwin/backend.py", "import winreg"),
    ("recoverpy/lib/platforms/windows/__init__.py", "import ctypes"),
    ("recoverpy/lib/platforms/other.py", ""),
    ("recoverpy/lib/platforms/linux/backend.py", "from ...application import controller"),
    ("recoverpy/lib/platforms/linux/destination.py", "from ...export import service"),
    ("recoverpy/lib/platforms/linux/destination.py", "from . import backend"),
    ("recoverpy/lib/platforms/linux/backend.py", "from . import destination"),
    ("recoverpy/lib/platforms/linux/backend.py", "import subprocess as s\ns.run([])"),
    ("recoverpy/lib/platforms/regular.py", 'import os as o\no.system("x")'),
    ("recoverpy/lib/platforms/linux/__init__.py", "from . import backend"),
    ("recoverpy/__init__.py", "from .cli import main"),
    ("recoverpy/ui/app.py", "from ..lib.storage import service"),
    ("recoverpy/ui/app.py", "from ..lib.application import workers"),
    ("recoverpy/ui/widgets/results.py", "from ...lib.export import service"),
    ("recoverpy/ui/app.py", "from ..lib.platforms import regular"),
    ("recoverpy/ui/app.py", 'from importlib import import_module as i\ni("x")'),
    ("recoverpy/ui/app.py", 'from os import open as o\no("x",0)'),
    ("recoverpy/ui/app.py", 'import sys\nif sys.platform == "win32": pass'),
    ("recoverpy/ui/app.py", "from sys import platform as p\nx = p"),
    ("recoverpy/lib/search/models.py", "import os\nx = os.name"),
    ("recoverpy/lib/search/models.py", "import platform\nplatform.system()"),
    ("recoverpy/lib/storage/models.py", 'import os\ngetattr(os, "listdrives", None)'),
    ("recoverpy/cli.py", "from .ui import app"),
    ("recoverpy/cli.py", "import recoverpy.models.partition"),
    ("recoverpy/lib/search/models.py", "import recoverpy.lib.storage.nonexistent"),
    ("recoverpy/lib/search/models.py", "from ..storage.models import *"),
    ("recoverpy/lib/storage/models.py", "from .contracts import Source"),
    ("recoverpy/lib/random_utils.py", ""),
    ("recoverpy/lib/saver.py", ""),
]


def test_the_allowed_graph_has_no_problem():
    problems, _ = inspect(ALLOWED_GRAPH)
    assert problems == []


def test_collecting_from_disk_gives_the_same_result(tmp_path):
    for name, source in ALLOWED_GRAPH.items():
        path = tmp_path / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(source)
    assert collect(tmp_path) == ALLOWED_GRAPH
    assert inspect(collect(tmp_path)) == inspect(ALLOWED_GRAPH)


@pytest.mark.parametrize(("file", "line"), MUTATIONS)
def test_a_mutation_breaking_a_rule_is_reported_in_its_file(file, line):
    mutated = {**ALLOWED_GRAPH, file: ALLOWED_GRAPH.get(file, "") + "\n" + line}
    problems, _ = inspect(mutated)
    assert problems
    assert any(problem.file == file or "import cycle:" in problem.reason for problem in problems)


def test_checkout_has_no_architecture_violation():
    result = subprocess.run(
        [sys.executable, "-I", str(GUARD), str(ROOT)],
        capture_output=True, text=True, timeout=120, check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.rstrip().endswith(" 0 issues"), result.stdout


@pytest.mark.parametrize(
    ("module", "systems"),
    [
        ("recoverpy.lib.search.engine", set()),
        ("recoverpy.ui.app", set()),
        ("recoverpy.cli", set()),
        ("recoverpy.lib.platforms.windows.wire", {"windows"}),
        ("recoverpy.lib.platforms.posix", {"linux", "darwin"}),
        ("recoverpy.lib.platforms.regular", {"linux", "darwin", "windows"}),
        ("recoverpy.bootstrap", {"linux", "darwin", "windows"}),
    ],
)
def test_systems_that_use_a_module(module, systems):
    assert systems_using(module) == systems
