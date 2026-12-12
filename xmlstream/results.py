from collections import deque
from dataclasses import dataclass


@dataclass(frozen=True)
class Result:
    node_id: int
    query: str
    expanded_name: tuple
    xml: str
    confirmation: str = 'subtree_closed'
    aggregate_value: object = None
    detail_count: object = None


class Results:
    """Candidate order, closed payloads and confirmation bookkeeping.

    Candidates are registered in start order.  A payload is delivered only
    after its node closed *and* every earlier candidate drained, so an
    unclosed ancestor keeps blocking later closed descendants.  Aggregate
    decisions are resolved once per node when it closes: rejected candidates
    are skipped and never enter the output, while accepted ones carry their
    aggregate values.  Node bookkeeping is released when the node's last
    pending query drains, so a delivered or rejected group leaves no
    cumulative state behind.
    """

    def __init__(self):
        self.pending = deque()
        self.closed = {}
        self.accepted = {}
        self.left = {}
        # node id -> identities registered on it, in registration order
        self.registered = {}

    def candidate(self, frame, queries):
        identities = [query.identity for query in queries]
        node_id = frame.node_id
        self.pending.extend((frame, identity) for identity in identities)
        self.registered.setdefault(node_id, []).extend(identities)
        self.left[node_id] = self.left.get(node_id, 0) + len(identities)

    def needs_payload(self, node_id, aggregate_decisions):
        """True when a payload must be materialised for this closing node.

        A rejected aggregate candidate saves the work only if no query on the
        same node accepted.  Plain (non-aggregate) queries registered on the
        node always accept, so they keep the payload alive.
        """
        if node_id not in self.left:
            return False
        if any(aggregate_decisions.values()):
            return True
        for identity in self.registered.get(node_id, ()):
            if identity not in aggregate_decisions:
                return True
        return False

    def close(self, node_id, xml, aggregate_decisions):
        """Record the payload and the accepted query identities of a node.

        ``aggregate_decisions`` maps aggregate query identities matched at the
        node to extras when accepted, or ``None`` when rejected.  Every other
        query registered on the node is accepted unconditionally.  ``xml`` is
        ``None`` when the node produced no payload because every query on it
        was rejected.
        """
        if node_id not in self.left:
            return
        accepted = {k: v for k, v in aggregate_decisions.items() if v is not None}
        for identity in self.registered.get(node_id, ()):
            if identity not in aggregate_decisions:
                accepted[identity] = None
        self.accepted[node_id] = accepted
        self.closed[node_id] = xml if accepted else None

    def drain(self):
        out = []
        while self.pending:
            frame, query_id = self.pending[0]
            node_id = frame.node_id
            if node_id not in self.accepted:
                break
            self.pending.popleft()
            accepted = self.accepted[node_id]
            self.left[node_id] -= 1
            if query_id in accepted:
                extras = accepted[query_id]
                out.append(
                    Result(
                        node_id,
                        query_id,
                        frame.name,
                        self.closed[node_id],
                        aggregate_value=extras['aggregate_value'] if extras else None,
                        detail_count=extras['detail_count'] if extras else None,
                    )
                )
            if not self.left[node_id]:
                del self.left[node_id]
                del self.accepted[node_id]
                del self.closed[node_id]
                del self.registered[node_id]
        return out

    def abort(self):
        self.pending.clear()
        self.closed.clear()
        self.accepted.clear()
        self.left.clear()
        self.registered.clear()
