"""Read-only sysfs observations: block inventory and backing graph (§7.1, §15.3, §29.6).

Every node is reached through the kernel's real symlinks and verified twice:
its `subsystem` is the block class and `/sys/dev/block/<major>:<minor>`
points back to it. Relations follow the partition parent and `slaves`
(backing), never `holders` (users of the device), and never a name suffix.

Terminal policy (P0, conservative): a whole disk is a distinct endpoint only
when it is outside `devices/virtual`, exposes an incarnation (`diskseq`) and
an empty `slaves` directory. Loop, device-mapper, md and anything virtual is
never terminal; their mappings stay incomplete unless a shared node is found.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from recoverpy.lib.platforms.linux.mountinfo import (
    MountProofLost,
    parse_device,
    parse_uint,
    read_bounded,
)
from recoverpy.lib.storage.topology import Graph, Node

MAX_LINKS = 256
MAX_DEVICES = 4096
MAX_EDGES = 16384
SECTOR_UNIT = 512  # sysfs `size` is always in 512-byte units
_ATTR_CAP = 4096

_FAILURES = (OSError, ValueError, RuntimeError)


@dataclass(frozen=True, slots=True)
class Evidence:
    dev: tuple[int, int]
    target: str
    seq: int | None
    partition: bool
    virtual: bool
    slaves_known: bool
    parents: tuple[tuple[int, int], ...]
    reasons: tuple[str, ...]

    @property
    def key(self) -> str:
        return f"linux-block:{self.dev[0]}:{self.dev[1]}@{self.seq}:{self.target}"


@dataclass(frozen=True, slots=True)
class BlockEntry:
    """One block device as listed by sysfs (no device node opened)."""

    dev: tuple[int, int]
    name: str
    devname: str
    label: str
    partition: bool
    virtual: bool
    size_bytes: int | None
    read_only: bool
    removable: bool
    seq: int | None


class Sysfs:
    def __init__(self, root: Path = Path("/sys")) -> None:
        self.root = Path(root).resolve(strict=True)
        self.devices = (self.root / "devices").resolve(strict=True)
        if self.devices != self.root / "devices":
            raise MountProofLost("unexpected sysfs devices root")
        self._block_class = (self.root / "class" / "block").resolve(strict=True)

    # ------------------------------------------------------------ identities
    def _attr(self, path: Path) -> bytes:
        return read_bounded(path, _ATTR_CAP).strip()

    def verify(self, path: Path, expected: tuple[int, int] | None = None) -> tuple[Path, tuple[int, int]]:
        path = path.resolve(strict=True)
        if not path.is_relative_to(self.devices) or path == self.devices or not path.is_dir():
            raise MountProofLost("not a sysfs device directory")
        if (path / "subsystem").resolve(strict=True) != self._block_class:
            raise MountProofLost("not a block device")
        found = parse_device(self._attr(path / "dev"))
        if expected is not None and expected != found:
            raise MountProofLost("sysfs device mismatch")
        index = (self.root / "dev" / "block" / f"{found[0]}:{found[1]}").resolve(strict=True)
        if index != path:
            raise MountProofLost("sysfs index disagrees")
        return path, found

    def path_of(self, dev: tuple[int, int]) -> Path:
        path, _ = self.verify(self.root / "dev" / "block" / f"{dev[0]}:{dev[1]}", dev)
        return path

    def _seq(self, path: Path) -> int | None:
        try:
            return parse_uint(self._attr(path / "diskseq"), positive=True)
        except FileNotFoundError:
            return None

    # ------------------------------------------------------------- evidence
    def snapshot(self, dev: tuple[int, int]) -> Evidence:
        path = self.path_of(dev)
        reasons: set[str] = set()
        parents: set[tuple[int, int]] = set()
        partition = False
        parent: Path | None = None
        try:
            parse_uint(self._attr(path / "partition"), positive=True)
            partition = True
        except FileNotFoundError:
            pass
        except _FAILURES:
            reasons.add("partition_unverified")
        if partition:
            try:
                parent, parent_dev = self.verify(path.parent)
                parents.add(parent_dev)
            except _FAILURES:
                reasons.add("partition_parent_unverified")
        seq: int | None = None
        try:
            base = parent if partition else path
            if base is not None:
                seq = self._seq(base)
            if seq is None:
                reasons.add("diskseq_unverified")
        except _FAILURES:
            reasons.add("diskseq_unverified")
        slaves_known = False
        try:
            with os.scandir(path / "slaves") as entries:
                slaves_known = True
                for index, entry in enumerate(entries):
                    if index >= MAX_LINKS:
                        reasons.add("slave_budget")
                        break
                    try:
                        if not entry.is_symlink():
                            raise MountProofLost("slave not a link")
                        _, slave = self.verify(Path(entry.path))
                        parents.add(slave)
                        if partition:
                            reasons.add("partition_has_slaves")
                    except _FAILURES:
                        reasons.add("slave_unverified")
        except FileNotFoundError:
            if not partition:
                reasons.add("slaves_unknown")
        except OSError:
            reasons.add("slaves_unknown")
        if self.path_of(dev) != path:
            raise MountProofLost("sysfs node changed")
        target = path.relative_to(self.devices).as_posix()
        return Evidence(
            dev,
            target,
            seq,
            partition,
            target.startswith("virtual/"),
            slaves_known,
            tuple(sorted(parents)),
            tuple(sorted(reasons)),
        )

    def collect(self, roots: list[tuple[int, int]]) -> tuple[Graph, dict[tuple[int, int], str]]:
        """Backing graph of `roots` in one observation, each node read twice."""
        records: dict[tuple[int, int], Evidence | None] = {}
        todo = list(roots)
        edges = 0
        budget_lost = False
        while todo:
            dev = todo.pop()
            if dev in records:
                continue
            if len(records) >= MAX_DEVICES:
                budget_lost = True
                break
            try:
                first, second = self.snapshot(dev), self.snapshot(dev)
            except _FAILURES:
                records[dev] = None
                continue
            if first != second:
                records[dev] = None
                continue
            edges += len(first.parents)
            if edges > MAX_EDGES:
                budget_lost = True
                records[dev] = None
                break
            records[dev] = first
            todo.extend(first.parents)
        for dev, seen in tuple(records.items()):
            if seen is None:
                continue
            try:
                if self.snapshot(dev) != seen:
                    records[dev] = None
            except _FAILURES:
                records[dev] = None
        nodes: list[Node] = []
        for seen in records.values():
            if seen is None:
                continue
            reasons = set(seen.reasons)
            if budget_lost:
                reasons.add("collection_budget")
            parent_keys: list[str] = []
            for parent in seen.parents:
                found = records.get(parent)
                if found is None:
                    reasons.add("parent_unverified")
                else:
                    parent_keys.append(found.key)
            terminal = False
            if seen.partition:
                if len(seen.parents) != 1:
                    reasons.add("partition_parent_incomplete")
            elif seen.parents:
                reasons.add("mapping_completeness_unverified")
            elif seen.slaves_known and seen.seq is not None and not seen.virtual:
                terminal = True
            else:
                reasons.add("terminal_unverified")
            nodes.append(
                Node(seen.key, tuple(parent_keys), not reasons, terminal, True, tuple(sorted(reasons)))
            )
        keys = {dev: seen.key for dev, seen in records.items() if seen is not None}
        return Graph(nodes), keys

    # ------------------------------------------------------------ inventory
    def entries(self) -> tuple[list[BlockEntry], int]:
        """Every listed block device, plus the number of unreadable entries."""
        found: list[BlockEntry] = []
        failures = 0
        with os.scandir(self.root / "class" / "block") as listing:
            names = sorted(entry.name for entry in listing)
        for name in names[:MAX_DEVICES]:
            try:
                found.append(self._entry(name))
            except _FAILURES:
                failures += 1
        return found, failures

    def _entry(self, name: str) -> BlockEntry:
        path, dev = self.verify(self.root / "class" / "block" / name)
        uevent: dict[bytes, bytes] = {}
        for line in self._attr(path / "uevent").split(b"\n"):
            key, _, value = line.partition(b"=")
            uevent[key] = value
        devname = uevent.get(b"DEVNAME", b"").decode("utf-8", "surrogateescape")
        if not devname or devname.startswith("/") or ".." in devname.split("/"):
            raise MountProofLost("invalid device name")
        partition = (path / "partition").exists()
        try:
            size: int | None = parse_uint(self._attr(path / "size")) * SECTOR_UNIT
        except _FAILURES:
            size = None

        def flag(attr: str) -> bool:
            try:
                return self._attr(path / attr) == b"1"
            except _FAILURES:
                return False

        base = path.parent if partition else path
        try:
            seq = self._seq(base)
        except _FAILURES:
            seq = None
        label = devname
        try:
            mapped = self._attr(path / "dm" / "name").decode("utf-8", "surrogateescape")
            if mapped and "/" not in mapped:
                label = f"mapper/{mapped}"
        except _FAILURES:
            pass
        return BlockEntry(
            dev=dev,
            name=name,
            devname=devname,
            label=label,
            partition=partition,
            virtual=path.relative_to(self.devices).as_posix().startswith("virtual/"),
            size_bytes=size,
            read_only=flag("ro"),
            removable=flag("removable") if not partition else False,
            seq=seq,
        )
