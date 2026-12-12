"""Closed-group aggregation over the streaming ancestor stack.

A group is one candidate ancestor for one aggregate query.  Its members are
the detail elements selected by the query's explicit *relative child path*:
the detail must sit exactly ``len(path)`` levels below the ancestor and every
intermediate frame must match the corresponding name.  Consequently each real
detail belongs to at most one group per ancestor level, nested orders never
leak into an outer group, and no "deepest ancestor" or textual heuristic is
involved.

State is owned only while the group is open.  ``close`` returns the decision
and releases the accumulator in the same call, so a closed group occupies no
cumulative state; a rejected group can never be handed to the result queue.

Bookkeeping is O(1) per element: open groups are indexed by (identity, depth),
and each detail depth points at the identities whose groups watch it, with a
per-identity counter so a watcher list never grows with closed siblings.
"""

from .numeric import Total, parse_scaled
from .structure import attribute_value

MISSING = 'missing attribute'
INVALID = 'invalid or out-of-range decimal'


class GroupState:
    __slots__ = ('identity', 'node_id', 'total', 'count', 'failed', 'reason')

    def __init__(self, identity, node_id):
        self.identity = identity
        self.node_id = node_id
        self.total = Total()
        self.count = 0
        self.failed = False
        self.reason = None


class Aggregation:
    """Per-query depth-indexed open groups plus detail attribution."""

    def __init__(self, queries):
        self._spec = {}
        for query in queries:
            if query.aggregate is not None:
                self._spec[query.identity] = query.aggregate
        # (identity, ancestor depth) -> open GroupState
        self._open = {}
        # ancestor depth -> number of open groups at that depth
        self._groups_at_depth = {}
        # detail depth -> list of [identity, number of open groups watching]
        self._watch = {}
        self._watchers = {}
        self._path_lengths = {
            identity: len(aggregate.path)
            for identity, aggregate in self._spec.items()
        }

    @property
    def queries(self):
        return tuple(self._spec)

    @property
    def has_open(self):
        return bool(self._open)

    @property
    def active(self):
        return len(self._open)

    def _open_group(self, identity, depth, node_id):
        self._open[identity, depth] = GroupState(identity, node_id)
        self._groups_at_depth[depth] = self._groups_at_depth.get(depth, 0) + 1
        detail_depth = depth + self._path_lengths[identity]
        entry = self._watchers.get((detail_depth, identity))
        if entry is None:
            entry = [identity, 0]
            self._watch.setdefault(detail_depth, []).append(entry)
            self._watchers[detail_depth, identity] = entry
        entry[1] += 1

    def _close_group(self, identity, depth):
        state = self._open.pop((identity, depth), None)
        if state is None:
            return None
        remaining = self._groups_at_depth[depth] - 1
        if remaining:
            self._groups_at_depth[depth] = remaining
        else:
            del self._groups_at_depth[depth]
        detail_depth = depth + self._path_lengths[identity]
        entry = self._watchers[(detail_depth, identity)]
        entry[1] -= 1
        if not entry[1]:
            del self._watchers[detail_depth, identity]
            watching = self._watch[detail_depth]
            watching.remove(entry)
            if not watching:
                del self._watch[detail_depth]
        return state

    def enter(self, node_id, depth, stack_names, attrs, ns, matched):
        """Open candidate groups, then attribute the frame as a detail.

        ``stack_names`` is the live ancestor name stack ending with this frame;
        ``attrs``/``ns`` describe the current element's attribute values.
        Attribution uses only the depth offset and the explicit relative path
        names; it never searches for a "nearest" candidate.
        """
        spec = self._spec
        if not spec:
            return
        if matched:
            for query in matched:
                identity = query.identity
                if identity in spec:
                    self._open_group(identity, depth, node_id)
        watching = self._watch.get(depth)
        if not watching:
            return
        names = stack_names
        for entry in watching:
            identity = entry[0]
            aggregate = spec[identity]
            path = aggregate.path
            owner_depth = depth - len(path)
            state = self._open.get((identity, owner_depth))
            if state is None or state.failed:
                continue
            for offset, expected in enumerate(path):
                if expected != ('*', '*') and names[owner_depth + offset + 1] != expected:
                    break
            else:
                text = attribute_value(attrs, ns, aggregate.attribute)
                if text is None:
                    state.failed = True
                    state.reason = MISSING
                    state.total = None
                    continue
                try:
                    coefficient, exponent = parse_scaled(text)
                except ValueError:
                    state.failed = True
                    state.reason = INVALID
                    state.total = None
                    continue
                state.total.add(coefficient, exponent)
                state.count += 1

    def close(self, node_id, depth):
        """Finalise this candidate; return ``(identity, values|None)`` pairs."""
        if depth not in self._groups_at_depth:
            return ()
        decisions = []
        for identity in tuple(self._spec):
            state = self._open.get((identity, depth))
            if state is None or state.node_id != node_id:
                continue
            self._close_group(identity, depth)
            aggregate = self._spec[identity]
            if state.failed:
                decisions.append((identity, None))
                continue
            count = state.count
            total = state.total
            state.total = None
            accepted = count > 0 or aggregate.empty_allowed
            if accepted and aggregate.count_lower is not None:
                accepted = aggregate.count_lower <= count <= aggregate.count_upper
            if accepted:
                low_c, low_e = aggregate.lower_scaled
                high_c, high_e = aggregate.upper_scaled
                accepted = (total.compare(low_c, low_e) >= 0
                            and total.compare(high_c, high_e) <= 0)
            if accepted:
                decisions.append(
                    (identity,
                     {'aggregate_value': total.canonical(), 'detail_count': count})
                )
            else:
                decisions.append((identity, None))
        return decisions

    def abort(self):
        self._open.clear()
        self._groups_at_depth.clear()
        self._watch.clear()
        self._watchers.clear()
