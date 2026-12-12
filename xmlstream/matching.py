"""Streaming path matching: one combined automaton for all queries.

All queries share a single ancestor-chain automaton.  Every path step owns one
bit; for each element the matching bits are looked up by expanded name in one
dict (so per-query name comparisons collapse into a dict probe), then the
"path prefix ends here" bits are propagated in constant time with shifts:

* a ``child`` step continues only from the parent's exact bit;
* a ``descendant`` step continues from the *any ancestor* mask, the running
  OR of exact bits along the chain;
* the first step additionally matches its own element for ``//`` (for ``/``
  only at the document root).

Attribute predicates are checked only for bits that the name test already hit.
"""

INITIAL_CAPACITY = 64


class Matcher:
    def __init__(self, queries):
        self.queries = tuple(queries)
        by_name = {}
        attribute_steps = []
        child_mask = 0
        descendant_mask = 0
        first_bits = 0
        first_descendant = 0
        last_bits = 0
        query_bits = []
        offset = 0
        for query in queries:
            steps = query.steps
            span = 0
            for si, step in enumerate(steps):
                bit = 1 << (offset + si)
                span |= bit
                if step.name == ('*', '*'):
                    by_name['*'] = by_name.get('*', 0) | bit
                else:
                    by_name[step.name] = by_name.get(step.name, 0) | bit
                if step.attribute is not None:
                    attribute_steps.append((bit, step.attribute, step.value))
                if si == 0:
                    first_bits |= bit
                    if step.axis == 'descendant':
                        first_descendant |= bit
                elif step.axis == 'child':
                    child_mask |= bit
                else:
                    descendant_mask |= bit
            last_bits |= 1 << (offset + len(steps) - 1)
            query_bits.append(span)
            offset += len(steps)
        self.by_name = by_name
        self.attribute_steps = tuple(attribute_steps)
        self.child_mask = child_mask
        self.descendant_mask = descendant_mask
        self.first_bits = first_bits
        self.first_descendant = first_descendant
        self.last_bits = last_bits
        self.query_bits = tuple(query_bits)
        self.depth = 0
        self.exact = [0] * INITIAL_CAPACITY
        self.any = [0] * INITIAL_CAPACITY
        self.matched_by_depth = [0] * INITIAL_CAPACITY

    def push(self, name, depth, attrs, ns, attribute_value):
        mask = self.by_name.get(name, 0)
        if mask:
            if self.attribute_steps:
                for bit, attribute, value in self.attribute_steps:
                    if mask & bit and attribute_value(attrs, ns, attribute) != value:
                        mask &= ~bit
            if mask:
                position = self.depth
                parent_exact = self.exact[position]
                parent_any = self.any[position]
                root = mask & self.first_bits
                kept = root if depth == 0 else root & self.first_descendant
                if self.child_mask:
                    kept |= mask & self.child_mask & (parent_exact << 1)
                if self.descendant_mask:
                    kept |= mask & self.descendant_mask & (parent_any << 1)
                mask = kept
        position = self.depth + 1
        if position >= len(self.exact):
            self.exact.extend([0] * len(self.exact))
            self.any.extend([0] * len(self.any))
            self.matched_by_depth.extend([0] * len(self.matched_by_depth))
        self.exact[position] = mask
        self.any[position] = self.any[position - 1] | mask
        self.matched_by_depth[position] = mask & self.last_bits
        self.depth = position
        return mask

    def pop(self):
        if not self.depth:
            raise ValueError('matcher stack underflow')
        self.exact[self.depth] = 0
        self.any[self.depth] = 0
        self.matched_by_depth[self.depth] = 0
        self.depth -= 1

    def matched(self, depth):
        """Queries matched by the element at ``depth`` (empty if none)."""
        mask = self.matched_by_depth[depth + 1]
        if not mask:
            return None
        return tuple(
            query for index, query in enumerate(self.queries)
            if mask & self.query_bits[index]
        )
