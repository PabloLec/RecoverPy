"""Windows source/destination storage proof (reference §8.6, §14.6, §15.2, §15.4).

The destination is a handle the destination adapter pinned (the directory,
then the created file itself). Its volume comes from the final path of that
handle in the GUID namespace (never a drive letter or a string compare);
the volume's disk extents give the disks under it. A disk is a terminal
endpoint only when its bus is a direct one (SATA, NVMe, USB...): virtual,
file-backed, Storage Spaces, RAID or iSCSI disks stay incomplete, so a
raw source then needs a consent unless a shared disk is found. Disk
numbers are re-read on query-only handles at every proof.
"""

from __future__ import annotations

from recoverpy.lib.platforms.windows import inventory, wire
from recoverpy.lib.platforms.windows.api import (
    VOLUME_NAME_GUID,
    Api,
    ConfigError,
    NativeError,
)
from recoverpy.lib.platforms.windows.device import extents_of
from recoverpy.lib.storage.topology import (
    Graph,
    Node,
    Proof,
    TopologyError,
    closure,
    digest,
    relation,
    unknown_proof,
)

_FAILURES = (NativeError, ConfigError, wire.Malformed, TopologyError, ValueError)
MAX_DISKS = 64


def volume_of(api: Api, opened: int) -> str:
    """Volume GUID holding the object of `opened` (directory or file)."""
    capacity = 512
    for _ in range(6):
        raw, written = api.final_path(opened, capacity, VOLUME_NAME_GUID)
        if written >= capacity:
            capacity = max(capacity * 2, written + 1)
            wire.need(capacity <= wire.MAX_WCHARS, "final path budget")
            continue
        return wire.volume_guid(wire.final_path(raw, written))
    raise wire.Malformed("unstable final path")


def disk_node(api: Api, number: int) -> Node:
    key = f"win-disk:{number}"
    try:
        with inventory.handle(api, inventory.physical_drive(number)) as opened:
            reply = api.ioctl(opened, inventory.IOCTL_STORAGE_GET_DEVICE_NUMBER, b"", 12)
            found = wire.device_number(reply, len(reply))
            wire.need(found.number == number, "disk renumbered")
            device = inventory.device_descriptor(api, opened)
    except _FAILURES:
        return Node(key, (), False, False, True, ("disk_unverified",))
    if device.bus not in wire.DIRECT_BUSES:
        return Node(key, (), False, False, True, (f"bus_{device.bus_name.replace(' ', '_')}",))
    return Node(key, (), True, True)


class WindowsStorageProof:
    """Implements `storage.contracts.TopologyProbe` for Windows raw sources."""

    def __init__(self, api: Api) -> None:
        self._api = api

    def prove(
        self, source: tuple[int, ...], directory_fd: int, context: tuple[object, ...]
    ) -> Proof:
        parsed = extents_of(source)
        if parsed is None:
            return unknown_proof(context, "source_identity_unsupported")
        _layer, source_extents = parsed
        api = self._api
        try:
            guid = volume_of(api, directory_fd)
            target = inventory.volume_extents(api, f"\\\\?\\Volume{{{guid}}}\\")
        except _FAILURES:
            # Network shares and unresolved volumes are never proven disjoint.
            return unknown_proof(context, "destination_volume_unresolved")
        numbers = sorted({e.disk for e in source_extents} | {e.disk for e in target})
        if len(numbers) > MAX_DISKS:
            return unknown_proof(context, "disk_budget")
        disks = {n: disk_node(api, n) for n in numbers}
        source_node = Node(
            "win-source", tuple(sorted({disks[e.disk].key for e in source_extents})), True, False
        )
        target_node = Node(
            f"win-volume:{guid}", tuple(sorted({disks[e.disk].key for e in target})), True, False
        )
        try:
            graph = Graph([*disks.values(), source_node, target_node])
            a = closure(graph, source_node.key)
            b = closure(graph, target_node.key)
        except TopologyError:
            return unknown_proof(context, "observation_failed")
        # Bound to the volume, not to the directory or the file: the proof of
        # the pinned directory and of the created file must agree.
        bound = (*context, source, guid, tuple((e.disk, e.start, e.end) for e in target))
        return Proof(relation(a, b), digest(bound, a, b), a.reasons | b.reasons)
