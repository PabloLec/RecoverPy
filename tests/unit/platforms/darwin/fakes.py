"""A synthetic IOKit registry and mount table for the Darwin adapters.

The topology mirrors a usual Mac: an internal NVMe disk carrying an APFS
container (synthesized whole disk3 and its volumes), a FAT USB stick, an
exFAT USB disk and an attached disk image. Registry ids follow no rule the
code could rely on.
"""

from __future__ import annotations

from dataclasses import dataclass, field, replace

from recoverpy.lib.platforms.darwin.api import Ancestry, Entry, Media
from recoverpy.lib.platforms.darwin.wire import Collection, Mount

MIB = 1 << 20


def _media(rid, bsd, size, *, whole, content=None):
    return Media(rid, bsd, size, 512, whole, not whole, True, False, content)


ROOT = Entry(1, "IOPlatformExpertDevice", False, None, (), True)


def registry() -> tuple[dict[int, Entry], dict[int, Media]]:
    entries = [
        ROOT,
        # Internal NVMe disk0 -> GPT -> disk0s2 -> APFS container disk3 -> disk3s5
        Entry(10, "IONVMeController", False, None, (1,), True),
        Entry(11, "IOBlockStorageDriver", False, None, (10,), True),
        Entry(100, "IOMedia", True, True, (11,), True),
        Entry(12, "IOGUIDPartitionScheme", False, None, (100,), True),
        Entry(101, "IOMedia", True, False, (12,), True),
        Entry(13, "AppleAPFSContainerScheme", False, None, (101,), True),
        Entry(102, "AppleAPFSMedia", True, True, (13,), True),
        Entry(14, "AppleAPFSContainer", False, None, (102,), True),
        Entry(103, "AppleAPFSVolume", True, False, (14,), True),
        # FAT USB stick disk4 -> MBR -> disk4s1
        Entry(20, "IOUSBHostDevice", False, None, (1,), True),
        Entry(21, "IOBlockStorageDriver", False, None, (20,), True),
        Entry(200, "IOMedia", True, True, (21,), True),
        Entry(22, "IOFDiskPartitionScheme", False, None, (200,), True),
        Entry(201, "IOMedia", True, False, (22,), True),
        # Attached disk image disk5
        Entry(30, "AppleDiskImageDevice", False, None, (1,), True),
        Entry(31, "IOBlockStorageDriver", False, None, (30,), True),
        Entry(300, "IOMedia", True, True, (31,), True),
        # exFAT USB disk disk6 -> GPT -> disk6s1
        Entry(40, "IOUSBHostDevice", False, None, (1,), True),
        Entry(41, "IOBlockStorageDriver", False, None, (40,), True),
        Entry(400, "IOMedia", True, True, (41,), True),
        Entry(42, "IOGUIDPartitionScheme", False, None, (400,), True),
        Entry(401, "IOMedia", True, False, (42,), True),
    ]
    media = [
        _media(100, "disk0", 64 * MIB, whole=True, content="GUID_partition_scheme"),
        _media(101, "disk0s2", 60 * MIB, whole=False, content="7C3457EF-0000-11AA-AA11-00306543ECAC"),
        _media(102, "disk3", 60 * MIB, whole=True, content="EF57347C-0000-11AA-AA11-00306543ECAC"),
        _media(103, "disk3s5", 40 * MIB, whole=False, content="41504653-0000-11AA-AA11-00306543ECAC"),
        _media(200, "disk4", 8 * MIB, whole=True, content="FDisk_partition_scheme"),
        _media(201, "disk4s1", 8 * MIB, whole=False, content="DOS_FAT_32"),
        _media(300, "disk5", 2 * MIB, whole=True),
        _media(400, "disk6", 16 * MIB, whole=True, content="GUID_partition_scheme"),
        _media(401, "disk6s1", 16 * MIB, whole=False),
    ]
    return {e.registry_id: e for e in entries}, {m.registry_id: m for m in media}


MOUNTS = (
    Mount(b"/dev/disk3s5", b"/System/Volumes/Data", b"apfs", (16777232, 26)),
    Mount(b"/dev/disk4s1", b"/Volumes/STICK", b"msdos", (16777240, 28)),
    Mount(b"/dev/disk6s1", b"/Volumes/OTHER", b"exfat", (16777241, 30)),
    Mount(b"devfs", b"/dev", b"devfs", (1, 1)),
    Mount(b"//user@nas/share", b"/Volumes/share", b"smbfs", (2, 2)),
)


@dataclass
class FakeNative:
    entries: dict[int, Entry] = field(default_factory=dict)
    published: dict[int, Media] = field(default_factory=dict)
    mount_table: tuple[Mount, ...] = MOUNTS
    directories: dict[int, Mount] = field(default_factory=dict)  # fd -> mount
    stable: bool = True
    fail: set[str] = field(default_factory=set)
    budget: int = 256
    calls: list[str] = field(default_factory=list)

    @classmethod
    def mac(cls) -> FakeNative:
        entries, media = registry()
        return cls(entries, media)

    def _check(self, name: str) -> None:
        self.calls.append(name)
        if name in self.fail:
            raise OSError(5, name)

    def media(self) -> Collection[Media]:
        self._check("media")
        rows = tuple(self.published.values())
        return Collection(rows, self.stable, self.stable, () if self.stable else ("invalidated",))

    def lookup(self, bsd: str) -> Media | None:
        self._check("lookup")
        return next((m for m in self.published.values() if m.bsd == bsd), None)

    def ancestry(self, roots: tuple[int, ...]) -> Ancestry:
        self._check("ancestry")
        found: dict[int, Entry] = {}
        complete = True
        stack = []
        for root in roots:
            if root in self.entries:
                stack.append(root)
            else:
                complete = False
        while stack:
            rid = stack.pop()
            if rid in found:
                continue
            if len(found) >= self.budget:
                complete = False
                break
            entry = self.entries[rid]
            found[rid] = entry
            stack.extend(entry.parents)
        return Ancestry(found, complete)

    def mounts(self) -> tuple[Mount, ...]:
        self._check("mounts")
        return self.mount_table

    def fstatfs(self, fd: int) -> Mount:
        self._check("fstatfs")
        return self.directories[fd]

    def replug(self, bsd: str, registry_id: int) -> None:
        """The same BSD name now names another IOMedia object."""
        old = next(m for m in self.published.values() if m.bsd == bsd)
        del self.published[old.registry_id]
        self.published[registry_id] = replace(old, registry_id=registry_id)
