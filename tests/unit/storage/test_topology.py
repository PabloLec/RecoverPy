"""Topology proof against an independent fixed-point oracle (§15.2, §29.3)."""

import random

import pytest

from recoverpy.lib.storage.topology import (
    Graph,
    Node,
    Relation,
    TopologyError,
    closure,
    prove,
    relation,
    unknown_proof,
)


def _oracle(nodes, root):
    """Set fixed point plus leaf elimination; shares nothing with `closure`."""
    reached = {root}
    while True:
        after = reached | {
            p for k in reached if k in nodes and nodes[k].verified for p in nodes[k].parents
        }
        if after == reached:
            break
        reached = after
    known = {k for k in reached if k in nodes and nodes[k].verified}
    endpoints = {k for k in known if nodes[k].terminal and not nodes[k].parents}
    good = (
        known == reached
        and bool(endpoints)
        and all(
            nodes[k].complete
            and not nodes[k].reasons
            and (nodes[k].terminal == (not nodes[k].parents))
            for k in known
        )
    )
    left = set(known)
    while True:
        removable = {k for k in left if not set(nodes[k].parents) & left}
        if not removable:
            break
        left -= removable
    return known, endpoints, good and not left


def test_closure_and_relation_match_the_oracle_on_random_graphs():
    rng = random.Random(291701)
    for i in range(6000):
        n = rng.randrange(2, 20)
        nodes = []
        for j in range(n):
            candidates = list(range(n + 2)) if i % 2 else [*range(j), n]
            count = rng.randrange(min(3, len(candidates)) + 1)
            parents = tuple(str(x) for x in rng.sample(candidates, count))
            terminal = (not parents and rng.random() < 0.9) or (
                bool(parents) and rng.random() < 0.03
            )
            nodes.append(
                Node(str(j), parents, rng.random() < 0.94, terminal, rng.random() < 0.95)
            )
        graph = Graph(nodes)
        roots = [str(rng.randrange(n + 2)) for _ in range(2)]
        a, b = (closure(graph, r) for r in roots)
        oa, ob = (_oracle(graph.nodes, r) for r in roots)
        for got, want in ((a, oa), (b, ob)):
            assert (got.members, got.terminals, got.complete) == (
                frozenset(want[0]),
                frozenset(want[1]),
                want[2],
            ), i
        expected = (
            Relation.SHARED
            if oa[0] & ob[0]
            else Relation.DISJOINT
            if oa[2] and ob[2]
            else Relation.UNKNOWN
        )
        assert relation(a, b) is expected, i
        # Two observations never compare, even with the same node keys.
        assert relation(a, closure(Graph(nodes), roots[1])) is Relation.UNKNOWN


NODES = [
    Node("source", ("disk-a",), True, False),
    Node("disk-a", (), True, True),
    Node("disk-b", (), True, True),
    Node("ext4", ("disk-b",), False, False, reasons=("auxiliary_devices_unverified",)),
    Node("vfat", ("disk-b",), True, False),
    Node("partial", ("missing", "disk-a"), False, False),
]
CONTEXT = ("session1", "view1", "directory1", "request1")


def _prove(target, nodes=NODES, context=CONTEXT):
    return prove(Graph(nodes), "source", target, context)


def test_known_intersection_dominates_missing_evidence():
    assert _prove("partial").relation is Relation.SHARED
    assert _prove("ext4").relation is Relation.UNKNOWN
    assert _prove("vfat").relation is Relation.DISJOINT


def test_digest_binds_relevant_evidence_and_request_only():
    base = _prove("ext4")
    assert _prove("ext4", [*NODES, Node("unrelated", (), True, True)]) == base
    changed = [
        Node("ext4", ("disk-b",), False, False, reasons=("other",)) if n.key == "ext4" else n
        for n in NODES
    ]
    other = _prove("ext4", changed)
    assert other.relation is Relation.UNKNOWN and other.digest != base.digest
    assert _prove("ext4", context=(*CONTEXT[:-1], "request2")).digest != base.digest
    assert unknown_proof(CONTEXT, "no_probe").digest != unknown_proof(CONTEXT, "other").digest


def test_budgets_cycles_and_diamonds():
    graph = Graph(
        [Node("s", ("a", "b"), True, False), Node("a", (), True, True), Node("b", ("a",), True, False)]
    )
    assert closure(graph, "s").complete
    assert not closure(graph, "s", node_cap=1).complete
    assert not closure(graph, "s", edge_cap=1).complete
    assert not closure(graph, "s", depth_cap=1).complete
    cyclic = Graph([Node("x", ("y",), True, False), Node("y", ("x",), True, False)])
    assert "cycle" in closure(cyclic, "x").reasons
    with pytest.raises(TopologyError):
        Graph([Node("x", (), True, True), Node("x", (), True, True)])
    with pytest.raises(ValueError):
        closure(graph, "s", node_cap=0)
