"""Which vertex type a node id lives in — so every Cypher anchor can name it.

An anchor without a label — ``(n {id})`` instead of ``(n:Entity {id})`` —
cannot use a per-type index: ArcadeDB has to scan EVERY vertex type for the id. On the dev graph that
is a few thousand rows and invisible; on the full import (14.2M entities + 13.8M
persons) the same match ran for more than 400 seconds while the labelled form
took 10–70 ms. The profile endpoint did exactly that in ``_voting_groups_of``
and answered HTTP 500 at the 60 s timeout for every company, on a database
whose direct queries were fine.

The rule: an anchor by id names its label. When the caller does not know which
— a manual OWNS write, where the owner may be a person or a company — it asks
here first: two indexed point reads, Entity then Person, which is what the scan
was for.

The label is half of it. ArcadeDB starts a pattern it cannot plan at the node
written FIRST, so ``MATCH (x)-[r:OWNS]->(c:Entity {id: $id})`` names its label
and still walks from every vertex of the graph to its edges; the known node
goes first, ``MATCH (c:Entity {id: $id})<-[r:OWNS]-(x)``. And SQL's
``FROM OWNS WHERE @in.id = :id`` reads every edge: no index holds an edge's
ends (`edges_sql`). Some twenty lookups had one of the two forms on 2026-12-27,
one of them on every company page (findings item 413). Neither fails a test by
itself, a small database answers at once; the integration suite therefore asks
the database for the plan of every statement the code sends
(``tests/integration/query_plans.py``).
"""
from __future__ import annotations

from typing import Callable

#: The vertex types a node id can live in. A 13D filing group is its own
#: type since 2026-10-26 — not an Entity of type `voting_group` that every
#: query assuming a legal person had to fence off.
NODE_LABELS = ("Entity", "Person", "VotingGroup")


def node_label(node_id: str, session=None, query: Callable | None = None) -> str | None:
    """The label — ``Entity``, ``Person`` or ``VotingGroup`` — holding ``node_id``, or None.

    Pass either an open ``session`` (``session.run(cypher, **params)``) or a
    ``query`` callable with the ``run_query(cypher, params)`` signature.
    """
    if not node_id:
        return None
    for label in NODE_LABELS:
        cypher = f"MATCH (n:{label} {{id: $id}}) RETURN n.id AS id LIMIT 1"
        if session is not None:
            hit = session.run(cypher, id=node_id).single()
        elif query is not None:
            rows = query(cypher, {"id": node_id})
            hit = rows[0] if rows else None
        else:
            raise TypeError("node_label needs a session or a query callable")
        if hit:
            return label
    return None


def edges_sql(edge: str, side: str, label: str = "Entity", where: str = "id = :id") -> str:
    """What a SQL read over the edges of a node known by id reads FROM:
    ``SELECT … FROM {edges_sql("OWNS", "in")} WHERE until IS NULL`` are the
    holdings in the company ``:id``, with ``"out"`` its own holdings.

    The node is found by its id's index and only its edges are read. ``FROM
    OWNS WHERE @in.id = :id`` answers the same rows after reading every edge
    there is: 243 ms on a graph of 262,000 companies where this form takes 6,
    and a register's import has 14 million (findings item 413). The rows are
    whole edges, ``@rid``, ``@out.id`` and ``@in.id`` included. ``where`` names
    the nodes when one id does not (``"id IN :ids"``)."""
    if side not in ("in", "out"):
        raise ValueError(f"an edge has the sides 'in' and 'out', not {side!r}")
    return f"(SELECT expand({side}E('{edge}')) FROM {label} WHERE {where})"


def label_or_entity(label: str | None) -> str:
    """Coerce a label from data (a snapshot's ``kind``, a ``labels(n)[0]``
    result) to one of the vertex types; anything else is a company."""
    return label if label in NODE_LABELS else "Entity"
