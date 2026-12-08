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
    walk = _Walk(graph, node_cap=node_cap, edge_cap=edge_cap, depth_cap=depth_cap)
    walk.run(root)
    reasons = walk.reasons
    if not walk.terminals:
        reasons.add("no_terminal")
    if not reasons:
        reasons |= _longest_path_problems(graph, walk.members, root, depth_cap)
    return Footprint(
        graph.sample,
        root,
        frozenset(walk.members),
        frozenset(walk.terminals),
        not reasons,
        frozenset(reasons),
        tuple(walk.record[key] for key in sorted(walk.record)),
    )


class _Walk:
    """Depth-first walk of the backing parents of a root, under budgets.

    Every object met is recorded as evidence. Whatever prevents a certified
    closure (a cycle, a budget, a missing, unverified or incomplete object,
    a leaf that is not a terminal) adds a reason.
    """

    def __init__(self, graph: Graph, *, node_cap: int, edge_cap: int, depth_cap: int) -> None:
        self._graph = graph
        self._node_cap = node_cap
        self._edge_cap = edge_cap
        self._depth_cap = depth_cap
        self.members: set[str] = set()
        self.terminals: set[str] = set()
        self.reasons: set[str] = set()
        self.record: dict[str, tuple[object, ...]] = {}
        self._active: set[str] = set()  # on the current path
        self._done: set[str] = set()
        self._edges = 0

    def run(self, root: str) -> None:
        stack: list[tuple[str, int, bool]] = [(root, 0, False)]
        while stack:
            key, depth, leaving = stack.pop()
            if leaving:
                self._active.remove(key)
                self._done.add(key)
                continue
            parents = self._enter(key, depth)
            if parents is None:
                continue
            self._active.add(key)
            stack.append((key, depth, True))
            stack.extend((parent, depth + 1, False) for parent in reversed(parents))

    def _enter(self, key: str, depth: int) -> list[str] | None:
        """Record `key`; return the parents to visit, None to go no further."""
        if key in self._active:
            self.reasons.add("cycle")
            return None
        if depth > self._depth_cap:
            self.reasons.add("depth_budget")
            return None
        if key in self._done:
            return None
        if len(self.record) >= self._node_cap:
            self.reasons.add("node_budget")
            return None
        node = self._graph.nodes.get(key)
        if node is None:
            return self._unusable(key, "missing")
        if not node.verified:
            return self._unusable(key, "unverified")
        self._accept(node)
        return self._parents_within_budget(node)

    def _unusable(self, key: str, state: str) -> None:
        self.reasons.add(f"{state}_node")
        self.record[key] = (key, state)
        self._done.add(key)

    def _accept(self, node: Node) -> None:
        self.members.add(node.key)
        self.record[node.key] = (
            node.key,
            tuple(sorted(node.parents)),
            node.complete,
            node.terminal,
            tuple(sorted(node.reasons)),
        )
        self.reasons.update(node.reasons)
        if not node.complete:
            self.reasons.add("incomplete_node")
        if node.terminal and node.parents:
            self.reasons.add("terminal_with_parents")
        elif node.terminal:
            self.terminals.add(node.key)
        elif not node.parents:
            self.reasons.add("unresolved_leaf")

    def _parents_within_budget(self, node: Node) -> list[str]:
        ordered = sorted(node.parents)
        capacity = self._edge_cap - self._edges
        if len(ordered) > capacity:
            self.reasons.add("edge_budget")
        parents = ordered[:capacity]
        self._edges += len(parents)
        return parents


def _longest_path_problems(graph: Graph, members: set[str], root: str, depth_cap: int) -> set[str]:
    """The first-seen depth of a depth-first walk is not the longest path of
    a DAG: compute it (Kahn's order), which also detects a cycle."""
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
    problems: set[str] = set()
    if processed != len(members):
        problems.add("cycle")
    if max(longest.values(), default=0) > depth_cap:
        problems.add("depth_budget")
    return problems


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
