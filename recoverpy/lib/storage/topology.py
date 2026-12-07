"""Storage topology proof: may a destination share storage with a source? (§15.2, §29.3)

Pure and portable. Platform adapters observe storage objects and their
*backing* relations (never `holders`, never names); this module closes the
graph from a root under budgets and compares two closures:

- SHARED: both closures contain a common verified node (refuse a raw source);
- DISJOINT: both closures are complete and reach at least one endpoint the
  OS exposes as distinct storage ("distinct storage known to the OS", never
  a promise about hardware behind a hypervisor, SAN or RAID controller);
- UNKNOWN: anything else, which needs a targeted, fresh user consent.

A consent is bound to the semantic digest of the evidence: any change of the
relevant subgraph, of the request or of the session retires it.
"""

from __future__ import annotations

import hashlib
import json
from collections import deque
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType

MAX_NODES = 4096
MAX_EDGES = 16384
MAX_DEPTH = 64


class Relation(Enum):
    SHARED = "shared"
    DISJOINT = "disjoint"
    UNKNOWN = "unknown"


class TopologyError(ValueError):
    """The observation itself is unusable (budget, duplicate): proof lost."""


@dataclass(frozen=True, slots=True)
class Node:
    """One verified storage object of a single observation.

    `key` includes the OS namespace, the layer and the incarnation when one
    exists; it is never a user-visible label. `parents` are backing objects.
    `terminal` is set by a qualified adapter policy, never from a name or an
    empty parent list.
    """

    key: str
    parents: tuple[str, ...]
    complete: bool
    terminal: bool
    verified: bool = True
    reasons: tuple[str, ...] = ()


class Graph:
    """One coherent observation; footprints of different graphs never compare."""

    def __init__(self, nodes: Iterable[Node]) -> None:
        data: dict[str, Node] = {}
        edges = 0
        for index, node in enumerate(nodes):
            if index >= MAX_NODES:
                raise TopologyError("graph budget")
            if node.key in data:
                raise TopologyError("duplicate observation")
            edges += len(node.parents)
            if edges > MAX_EDGES or len(set(node.parents)) != len(node.parents):
                raise TopologyError("edge budget or duplicate edge")
            data[node.key] = node
        self.nodes: Mapping[str, Node] = MappingProxyType(data)
        self.sample = object()


@dataclass(frozen=True, slots=True)
class Footprint:
    sample: object
    root: str
    members: frozenset[str]
    terminals: frozenset[str]
    complete: bool
    reasons: frozenset[str]
    evidence: tuple[tuple[object, ...], ...]


def closure(
    graph: Graph,
    root: str,
    *,
    node_cap: int = MAX_NODES,
    edge_cap: int = MAX_EDGES,
    depth_cap: int = MAX_DEPTH,
) -> Footprint:
    """Backing closure of `root`; partial evidence is kept, never certified."""
    if not (1 <= node_cap <= MAX_NODES and 1 <= edge_cap <= MAX_EDGES and 0 <= depth_cap <= MAX_DEPTH):
        raise ValueError("invalid proof budget")
    members: set[str] = set()
    terminals: set[str] = set()
    reasons: set[str] = set()
    record: dict[str, tuple[object, ...]] = {}
    active: set[str] = set()
    done: set[str] = set()
    edges = 0
    stack: list[tuple[str, int, bool]] = [(root, 0, False)]
    while stack:
        key, depth, leave = stack.pop()
        if leave:
            active.remove(key)
            done.add(key)
            continue
        if key in active:
            reasons.add("cycle")
            continue
        if depth > depth_cap:
            reasons.add("depth_budget")
            continue
        if key in done:
            continue
        if len(record) >= node_cap:
            reasons.add("node_budget")
            continue
        node = graph.nodes.get(key)
        if node is None:
            reasons.add("missing_node")
            record[key] = (key, "missing")
            done.add(key)
            continue
        if not node.verified:
            reasons.add("unverified_node")
            record[key] = (key, "unverified")
            done.add(key)
            continue
        members.add(key)
        record[key] = (
            key,
            tuple(sorted(node.parents)),
            node.complete,
            node.terminal,
            tuple(sorted(node.reasons)),
        )
        reasons.update(node.reasons)
        if not node.complete:
            reasons.add("incomplete_node")
        if node.terminal:
            if node.parents:
                reasons.add("terminal_with_parents")
            else:
                terminals.add(key)
        elif not node.parents:
            reasons.add("unresolved_leaf")
        ordered = sorted(node.parents)
        capacity = edge_cap - edges
        if len(ordered) > capacity:
            reasons.add("edge_budget")
        parents = ordered[:capacity]
        edges += len(parents)
        active.add(key)
        stack.append((key, depth, True))
        for parent in reversed(parents):
            stack.append((parent, depth + 1, False))
    if not terminals:
        reasons.add("no_terminal")
    if not reasons:
        # First-seen DFS depth is not the longest path on a DAG: check it.
        incoming = dict.fromkeys(members, 0)
        for key in members:
            for parent in graph.nodes[key].parents:
                incoming[parent] += 1
        queue = deque(key for key, count in incoming.items() if count == 0)
        longest = {root: 0}
        processed = 0
        while queue:
            key = queue.popleft()
            processed += 1
            for parent in graph.nodes[key].parents:
                longest[parent] = max(longest.get(parent, 0), longest.get(key, 0) + 1)
                incoming[parent] -= 1
                if incoming[parent] == 0:
                    queue.append(parent)
        if processed != len(members):
            reasons.add("cycle")
        if max(longest.values(), default=0) > depth_cap:
            reasons.add("depth_budget")
    evidence = tuple(record[key] for key in sorted(record))
    return Footprint(
        graph.sample,
        root,
        frozenset(members),
        frozenset(terminals),
        not reasons,
        frozenset(reasons),
        evidence,
    )


def relation(a: Footprint, b: Footprint) -> Relation:
    if a.sample is not b.sample:
        return Relation.UNKNOWN
    if a.members & b.members:
        return Relation.SHARED
    if a.complete and b.complete and a.terminals and b.terminals:
        return Relation.DISJOINT
    return Relation.UNKNOWN


def _row(footprint: Footprint) -> list[object]:
    return [
        footprint.root,
        sorted(footprint.members),
        sorted(footprint.terminals),
        footprint.complete,
        sorted(footprint.reasons),
        [list(item) for item in footprint.evidence],
    ]


def digest(context: tuple[object, ...], *footprints: Footprint) -> str:
    """Semantic digest binding a consent to the evidence and the request."""
    packed = json.dumps(
        [list(context), *(_row(f) for f in footprints)],
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=True,
        default=str,
    ).encode()
    return hashlib.sha256(packed).hexdigest()


@dataclass(frozen=True, slots=True)
class Proof:
    """Result of one fresh observation for one export request."""

    relation: Relation
    digest: str
    reasons: frozenset[str] = frozenset()


def prove(graph: Graph, source: str, destination: str, context: tuple[object, ...]) -> Proof:
    a = closure(graph, source)
    b = closure(graph, destination)
    return Proof(relation(a, b), digest(context, a, b), a.reasons | b.reasons)


def unknown_proof(context: tuple[object, ...], reason: str) -> Proof:
    """No usable observation: UNKNOWN, still bound to the request."""
    return Proof(Relation.UNKNOWN, digest((*context, reason)), frozenset({reason}))
