"""Static tripwire for the v3 package boundaries (reference §32, dev only).

    python architecture_guard_v3.py CHECKOUT

Parses every module of `CHECKOUT/recoverpy` without importing or running
it, and reports with file and line:

- a dependency between zones that `ALLOWED` does not list, or between
  platform adapter groups that `ADAPTER_DEPENDENCIES` does not list;
- a native library outside its adapter, a UI library outside presentation;
- command execution, dynamic imports and direct I/O outside their zones;
- code that depends on the operating system outside `platforms` and the
  composition root (`ci_scope.py` relies on it to choose the CI machines);
- legacy v2 modules, wildcard or missing local imports, import cycles.

It is a tripwire, not a security sandbox nor a semantic call graph.
"""

from __future__ import annotations

import argparse
import ast
import importlib.util
from pathlib import Path
from typing import NamedTuple

ROOT = "recoverpy"
LIB = "recoverpy.lib"

# ------------------------------------------------------------------- policy
SHELL_ZONES = ("bootstrap", "cli", "__main__", "ui", "log")  # recoverpy.<zone>
LIB_ZONES = ("storage", "search", "export", "application", "text", "platforms")

# Zone -> (zones it may import, modules of other zones it may import).
# Any zone may import the empty package initializers (the "shell" zone).
ALLOWED: dict[str, tuple[frozenset[str], tuple[str, ...]]] = {
    "__main__": (frozenset({"cli"}), ()),
    "cli": (frozenset({"bootstrap", "log"}), ()),
    "bootstrap": (frozenset({"bootstrap", "ui", "log", *LIB_ZONES}), ()),
    "ui": (frozenset({"ui", "text", "log"}), (
        "storage.models", "storage.errors", "search.models", "export.models",
        "application.controller", "application.models", "application.events",
    )),
    "log": (frozenset({"log"}), ()),
    "application": (frozenset({"application", "storage", "search", "export", "text", "log"}), ()),
    "search": (frozenset({"search", "log"}), (
        "storage.contracts", "storage.models", "storage.errors", "storage.geometry",
    )),
    "export": (frozenset({"export", "log", "text"}), (
        "storage.models", "storage.errors", "storage.topology",
    )),
    "platforms": (frozenset({"log"}), (  # between adapters: ADAPTER_DEPENDENCIES
        "storage.models", "storage.errors", "storage.contracts", "storage.geometry",
        "storage.topology", "export.models", "export.contracts",
    )),
    "storage": (frozenset({"storage", "log"}), ()),
    "text": (frozenset({"text"}), ()),
    "shell": (frozenset(), ()),
}

# Platform adapter groups (recoverpy.lib.platforms.<group>) and what each
# may use of the others.
OS_GROUPS = frozenset({"linux", "windows", "darwin"})
SHARED_ADAPTERS = frozenset({"image", "places", "regular", "terminal"})
ADAPTER_DEPENDENCIES: dict[str, frozenset[str]] = {
    "linux": SHARED_ADAPTERS | {"posix"},
    "darwin": SHARED_ADAPTERS | {"posix"},
    "windows": SHARED_ADAPTERS,
    "image": frozenset({"regular"}),
    "posix": frozenset({"regular", "terminal"}),
}
KNOWN_GROUPS = OS_GROUPS | SHARED_ADAPTERS | {"posix", ""}
# Inside an OS group, the export destination and the raw device side stay
# apart; the destination may still read the inventory.
DESTINATION = "destination"
DEVICE_SIDE = frozenset({"device", "backend"})
INVENTORY = "inventory"

NATIVE_LIBRARIES = frozenset({"fcntl", "ctypes", "winreg", "msvcrt", "termios", "resource"})
NATIVE_BY_GROUP: dict[str, frozenset[str]] = {
    "windows": frozenset({"ctypes", "winreg", "msvcrt"}),
    "linux": frozenset({"ctypes", "fcntl", "termios", "resource"}),
    "darwin": frozenset({"ctypes", "fcntl", "termios", "resource"}),
    "posix": frozenset({"ctypes", "fcntl", "termios", "resource"}),
}
UI_LIBRARIES = frozenset({"textual", "rich"})
COMMANDS = frozenset({"os.system", "os.popen"})  # and any subprocess.*
DYNAMIC_IMPORTS = frozenset({"importlib.import_module", "__import__", "builtins.__import__"})
DIRECT_IO = frozenset({
    "os.open", "os.read", "os.pread", "os.preadv", "os.write", "os.pwrite",
    "os.lseek", "os.fstat", "os.stat", "os.lstat", "os.close", "os.fsync",
    "os.geteuid", "os.getuid", "os.scandir", "os.listdir",
    "builtins.open", "open", "io.open",
    "Path.open", "Path.read_bytes", "Path.write_bytes", "Path.stat", "Path.lstat",
    "pathlib.Path.open", "pathlib.Path.read_bytes", "pathlib.Path.write_bytes",
    "pathlib.Path.stat", "pathlib.Path.lstat",
})
# Zones that may ask which system runs, and how the others could.
SYSTEM_ZONES = frozenset({"platforms", "bootstrap"})
SYSTEM_NAMES = frozenset({"sys.platform", "os.name"})
SYSTEM_MODULES = frozenset({"os", "sys"})  # getattr(os, "listdrives", None)
LEGACY = (
    "recoverpy.models", "recoverpy.lib.env_check", "recoverpy.lib.saver",
    "recoverpy.lib.storage.backends", "recoverpy.lib.storage.block_device_inventory",
    "recoverpy.lib.storage.block_device_metadata", "recoverpy.lib.storage.byte_range_reader",
)


def under(name: str, prefix: str) -> bool:
    return name == prefix or name.startswith(prefix + ".")


def zone(module: str) -> str:
    for name in SHELL_ZONES:
        if under(module, f"{ROOT}.{name}"):
            return name
    for name in LIB_ZONES:
        if under(module, f"{LIB}.{name}"):
            return name
    return "shell" if module in (ROOT, LIB) else "unknown"


def platform_group(module: str) -> str:
    """`linux` for `recoverpy.lib.platforms.linux.device`, '' for the package."""
    prefix = f"{LIB}.platforms."
    return module[len(prefix):].partition(".")[0] if module.startswith(prefix) else ""


def systems_using(module: str) -> frozenset[str]:
    """The systems on which `module` can behave differently: none for code
    that does not depend on the system, all of them if it is not classified."""
    where = zone(module)
    group = platform_group(module)
    if where == "unknown" or group not in KNOWN_GROUPS:
        return OS_GROUPS
    if where not in SYSTEM_ZONES:
        return frozenset()
    if where == "bootstrap" or group in SHARED_ADAPTERS | {""}:
        return OS_GROUPS
    return frozenset(
        system for system in OS_GROUPS
        if group == system or group in ADAPTER_DEPENDENCIES[system]
    )


def adapter_part(module: str, group: str) -> str:
    """`device` for `recoverpy.lib.platforms.linux.device` in group `linux`."""
    prefix = f"{LIB}.platforms.{group}."
    return module[len(prefix):].partition(".")[0] if module.startswith(prefix) else ""


def adapter_dependency_allowed(source: str, target: str) -> bool:
    origin, destination = platform_group(source), platform_group(target)
    if not destination:
        return True  # the empty package initializer, checked on its own
    if origin != destination:
        return destination in ADAPTER_DEPENDENCIES.get(origin, frozenset())
    if origin in OS_GROUPS:
        part, used = adapter_part(source, origin), adapter_part(target, origin)
        if part == DESTINATION and used in DEVICE_SIDE:
            return False
        if part in DEVICE_SIDE | {INVENTORY} and used == DESTINATION:
            return False
    return True


def permitted(source: str, target: str) -> bool:
    """May module `source` import module `target`?"""
    origin, destination = zone(source), zone(target)
    if "unknown" in (origin, destination):
        return False
    if destination == "shell":
        return True
    if origin == destination == "platforms":
        return adapter_dependency_allowed(source, target)
    zones, modules = ALLOWED[origin]
    return destination in zones or any(under(target, f"{LIB}.{module}") for module in modules)


# ------------------------------------------------------------------ checks
class Problem(NamedTuple):
    file: str
    line: int
    reason: str


def module_name(path: str) -> str:
    parts = list(Path(path).with_suffix("").parts)
    if parts[-1] == "__init__":
        parts.pop()
    return ".".join(parts)


class ModuleInspector:
    """Checks one module against the policy and records its local imports."""

    def __init__(self, module: str, file: str, index: dict[str, str]) -> None:
        self.module = module
        self.file = file
        self.index = index  # every module name -> its file
        self.zone = zone(module)
        self.is_init = Path(file).name == "__init__.py"
        self.package = module if self.is_init else module.rpartition(".")[0]
        self.group = platform_group(module) if self.zone == "platforms" else ""
        self.aliases: dict[str, str] = {}
        self.edges: set[str] = set()
        self.problems: set[Problem] = set()

    def report(self, node: ast.AST, reason: str) -> None:
        self.problems.add(Problem(self.file, getattr(node, "lineno", 1), reason))

    def inspect(self, source: str) -> None:
        tree = ast.parse(source, filename=self.file)
        self.check_module(tree)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                self.check_import(node)
            elif isinstance(node, ast.ImportFrom):
                self.check_import_from(node)
        for node in ast.walk(tree):  # once every alias is known
            if isinstance(node, ast.Call):
                self.check_call(node)
            elif isinstance(node, (ast.Name, ast.Attribute)) and self.zone not in SYSTEM_ZONES:
                name = self.resolve(node)
                if name in SYSTEM_NAMES:
                    self.report(node, "system-dependent code outside platforms: " + name)

    def check_module(self, tree: ast.Module) -> None:
        if self.zone == "unknown":
            self.report(tree, "unclassified module")
        if self.zone == "platforms" and self.group not in KNOWN_GROUPS:
            self.report(tree, "unknown platform adapter group")
        if any(under(self.module, legacy) for legacy in LEGACY):
            self.report(tree, "legacy module remains")

    # ------------------------------------------------------------- imports
    def check_import(self, node: ast.Import) -> None:
        for alias in node.names:
            self.check_imported(node, alias.name, names_a_module=True)
            top = alias.name.partition(".")[0]
            self.aliases[alias.asname or top] = alias.name if alias.asname else top

    def check_import_from(self, node: ast.ImportFrom) -> None:
        if node.level:
            relative = "." * node.level + (node.module or "")
            try:
                base = importlib.util.resolve_name(relative, self.package)
            except (ImportError, ValueError):
                self.report(node, "invalid relative import")
                return
        else:
            base = node.module or ""
        children = [f"{base}.{alias.name}" for alias in node.names]
        if not all(child in self.index for child in children):
            # Symbols are imported: the base module is the dependency, even
            # if it is a package initializer.
            self.check_imported(node, base, names_a_module=True)
            if base in self.index and not permitted(self.module, base):
                self.report(node, "forbidden dependency: " + base)
        elif base not in self.index and under(base, ROOT):
            self.report(node, "missing local import: " + base)
        # "from package import submodule" gives the package no edge of its own.
        for alias, child in zip(node.names, children, strict=True):
            self.check_imported(node, child, names_a_module=False)
            self.aliases[alias.asname or alias.name] = child
            if alias.name == "*" and under(base, ROOT):
                self.report(node, "wildcard local import")

    def check_imported(self, node: ast.AST, name: str, *, names_a_module: bool) -> None:
        top = name.partition(".")[0]
        if top == "subprocess":
            self.report(node, "runtime subprocess")
        if top in NATIVE_LIBRARIES and (
            self.is_init or top not in NATIVE_BY_GROUP.get(self.group, frozenset())
        ):
            self.report(node, "native import outside matching adapter: " + name)
        if top in UI_LIBRARIES and self.zone not in ("ui", "bootstrap"):
            self.report(node, "UI import outside presentation: " + name)
        if under(name, ROOT):
            self.check_local(node, name, names_a_module=names_a_module)

    def check_local(self, node: ast.AST, name: str, *, names_a_module: bool) -> None:
        if any(under(name, legacy) for legacy in LEGACY):
            self.report(node, "legacy import: " + name)
        if name not in self.index:
            if names_a_module:
                self.report(node, "missing local import: " + name)
            return
        if name == self.module:
            return  # a relative import from the module's own package
        self.edges.add(name)
        # A from-import of a submodule also names its empty package; the
        # concrete submodule is judged instead.
        initializer = names_a_module and self.index[name].endswith("__init__.py")
        if not permitted(self.module, name) and not initializer:
            self.report(node, "forbidden dependency: " + name)
        if self.is_init:
            self.report(node, "local import in package initializer: " + name)

    # --------------------------------------------------------------- calls
    def resolve(self, node: ast.expr) -> str:
        """The dotted name a call target refers to, through import aliases."""
        if isinstance(node, ast.Name):
            return self.aliases.get(node.id, node.id)
        if isinstance(node, ast.Attribute):
            parent = self.resolve(node.value)
            return f"{parent}.{node.attr}" if parent else ""
        return ""

    def check_call(self, node: ast.Call) -> None:
        name = self.resolve(node.func)
        if name in COMMANDS or name.startswith("subprocess."):
            self.report(node, "runtime command execution: " + name)
        if name in DYNAMIC_IMPORTS and self.zone != "bootstrap":
            self.report(node, "dynamic import outside composition: " + name)
        if self.zone not in SYSTEM_ZONES and (
            name.startswith("platform.")
            or (name == "getattr" and node.args and self.resolve(node.args[0]) in SYSTEM_MODULES)
        ):
            self.report(node, "system-dependent code outside platforms: " + name)
        if name in DIRECT_IO and self.zone != "platforms":
            self.report(node, "direct I/O outside adapters: " + name)


def import_cycles(edges: dict[str, set[str]], index: dict[str, str]) -> set[Problem]:
    """Actual module cycles (not two modules of a zone using each other's zone)."""
    problems: set[Problem] = set()
    visiting: set[str] = set()
    done: set[str] = set()

    def visit(module: str, trail: list[str]) -> None:
        if module in visiting:
            cycle = [*trail[trail.index(module):], module]
            problems.add(Problem(index[module], 1, "import cycle: " + " -> ".join(cycle)))
            return
        if module in done:
            return
        visiting.add(module)
        for imported in sorted(edges[module]):
            visit(imported, [*trail, module])
        visiting.remove(module)
        done.add(module)

    for module in sorted(index):
        visit(module, [])
    return problems


def inspect(sources: dict[str, str]) -> tuple[list[Problem], dict[str, set[str]]]:
    """Check `sources` (relative file name -> Python source); return the
    sorted problems and the local import graph."""
    index = {module_name(file): file for file in sources}
    if len(index) != len(sources):
        raise ValueError("duplicate module names")
    problems: set[Problem] = set()
    edges: dict[str, set[str]] = {}
    for module, file in index.items():
        inspector = ModuleInspector(module, file, index)
        inspector.inspect(sources[file])
        problems |= inspector.problems
        edges[module] = inspector.edges
    problems |= import_cycles(edges, index)
    return sorted(problems), edges


def collect(checkout: Path) -> dict[str, str]:
    """Every module of `checkout/recoverpy`, by POSIX relative path."""
    package = checkout / ROOT
    if not (package / "__init__.py").is_file():
        raise ValueError("expected flat recoverpy package in checkout")
    files = sorted(package.rglob("*.py"))
    if not files:
        raise ValueError("no product Python files")
    return {file.relative_to(checkout).as_posix(): file.read_text(encoding="utf-8") for file in files}


def main() -> int:
    parser = argparse.ArgumentParser(description="Static v3 architecture tripwire.")
    parser.add_argument("checkout", type=Path)
    problems, graph = inspect(collect(parser.parse_args().checkout))
    for problem in problems:
        print(f"{problem.file}:{problem.line}: {problem.reason}")
    edges = sum(len(imported) for imported in graph.values())
    print(f"{len(graph)} modules, {edges} local edges, {len(problems)} issues")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
