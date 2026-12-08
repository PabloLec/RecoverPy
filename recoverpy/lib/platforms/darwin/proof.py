"""macOS source/destination storage proof (reference §9.5, §15.4, §29.7).

The destination is the parent directory descriptor pinned by
`PosixDestination`: `fstatfs` on that handle (never a path prefix) names
the BSD medium of its filesystem, and the IOMedia now published under that
name is the destination medium. Both media are then walked up the IOService
plane in one observation; graph nodes are IOMedia objects and their parents
the nearest IOMedia providers.

A medium is a terminal endpoint only when it is whole, nothing virtual lies
under it and no other medium backs it. APFS containers and volumes, disk
images, RAID and CoreStorage stay incomplete: a common physical medium
proves SHARED, but a raw source on another APFS container is UNKNOWN and
needs a consent. Only single-device filesystems (FAT family) are complete.
"""

from __future__ import annotations

from recoverpy.lib.platforms.darwin import wire
from recoverpy.lib.platforms.darwin.api import Ancestry, Native, NativeError
from recoverpy.lib.platforms.darwin.device import layers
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

_SINGLE_DEVICE_FS = frozenset({b"msdos", b"exfat"})
_FAILURES = (NativeError, wire.Malformed, OSError, ValueError)


def media_key(registry_id: int) -> str:
    return f"mac-media:{registry_id}"


def media_nodes(ancestry: Ancestry) -> list[Node]:
    nodes: list[Node] = []
    for registry_id, entry in sorted(ancestry.entries.items()):
        if not entry.media:
            continue
        under = layers(ancestry, registry_id)
        reasons = {f"virtual_{mark.lower()}" for mark in under.virtual}
        if not under.complete:
            reasons.add("registry_incomplete")
        if under.rooted and not reasons and not entry.whole:
            reasons.add("no_physical_store")
        terminal = under.rooted and not reasons
        nodes.append(
            Node(
                media_key(registry_id),
                tuple(media_key(parent) for parent in under.media),
                not reasons,
                terminal,
                True,
                tuple(sorted(reasons)),
            )
        )
    return nodes


class DarwinStorageProof:
    """Implements `storage.contracts.TopologyProbe` for macOS raw sources."""

    def __init__(self, native: Native) -> None:
        self._native = native

    def prove(
        self, source: tuple[int, ...], directory_fd: int, context: tuple[object, ...]
    ) -> Proof:
        """`source` is the identity frozen at open: (registry id, st_rdev)."""
        if len(source) != 2:
            return unknown_proof(context, "source_identity_unsupported")
        native = self._native
        try:
            mount = native.fstatfs(directory_fd)
        except _FAILURES:
            return unknown_proof(context, "observation_failed")
        bsd = wire.bsd_of_mount_source(mount.source)
        if bsd is None:
            # Network, synthetic and memory filesystems have no medium to compare.
            return unknown_proof(context, "destination_medium_unresolved")
        try:
            target = native.lookup(bsd)
            if target is None:
                return unknown_proof(context, "destination_medium_unresolved")
            ancestry = native.ancestry((source[0], target.registry_id))
        except _FAILURES:
            return unknown_proof(context, "observation_failed")
        if source[0] not in ancestry.entries or not ancestry.entries[source[0]].media:
            return unknown_proof(context, "source_incarnation_changed")
        reasons = () if mount.fstype in _SINGLE_DEVICE_FS else ("filesystem_dependencies_unverified",)
        fs_node = Node(
            f"mac-fs:{mount.fsid[0]}:{mount.fsid[1]}",
            (media_key(target.registry_id),),
            not reasons,
            False,
            True,
            reasons,
        )
        try:
            graph = Graph([*media_nodes(ancestry), fs_node])
            a = closure(graph, media_key(source[0]))
            b = closure(graph, fs_node.key)
        except TopologyError:
            return unknown_proof(context, "observation_failed")
        bound = (*context, source, mount.source, mount.fsid)
        return Proof(relation(a, b), digest(bound, a, b), a.reasons | b.reasons)
