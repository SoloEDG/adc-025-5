"""Element structure: the live ancestor stack of expanded names.

The hot path needs only the expanded name, the raw name and the node id of
each open element, so those live in depth-indexed arrays preallocated for the
expected nesting (they only grow by doubling if the document nests deeper).
No object is allocated per element; a frame record is materialised only for
elements a query actually selects.

Attribute lookups stay lazy: values come straight from the lexer's raw
mapping, expanding prefixed names through the namespace memo.  Duplicate
expanded attributes are rejected among prefixed attributes, the only place a
collision is possible.
"""

INITIAL_DEPTH_CAPACITY = 64


class Frame:
    """Record for a selected candidate element; passed through to results."""

    __slots__ = ('node_id', 'raw_name', 'name', 'depth')

    def __init__(self, node_id, raw_name, name, depth):
        self.node_id = node_id
        self.raw_name = raw_name
        self.name = name
        self.depth = depth


def attribute_value(attrs, ns, expanded):
    """Value of the attribute with expanded name ``expanded``, or ``None``."""
    uri, local = expanded
    if uri == '':
        return attrs.get(local)
    for key, value in attrs.items():
        if ':' in key and key != 'xmlns' and not key.startswith('xmlns:'):
            if ns.expand(key, True) == expanded:
                return value
    return None


class Structure:
    def __init__(self):
        self.names = [None] * INITIAL_DEPTH_CAPACITY
        self.raw_names = [None] * INITIAL_DEPTH_CAPACITY
        self.ids = [0] * INITIAL_DEPTH_CAPACITY
        self.depth = -1
        self.count = 0

    def _grow(self):
        extra = len(self.names)
        self.names.extend([None] * extra)
        self.raw_names.extend([None] * extra)
        self.ids.extend([0] * extra)

    def enter(self, raw, attrs, ns):
        name = ns.expand(raw)
        prefixed = None
        for key in attrs:
            if ':' not in key:
                continue
            if key == 'xmlns' or key.startswith('xmlns:'):
                continue
            expanded = ns.expand(key, True)
            if prefixed is None:
                prefixed = {expanded}
            elif expanded in prefixed:
                raise ValueError('duplicate expanded attribute')
            else:
                prefixed.add(expanded)
        self.count += 1
        depth = self.depth + 1
        if depth >= len(self.names):
            self._grow()
        self.names[depth] = name
        self.raw_names[depth] = raw
        self.ids[depth] = self.count
        self.depth = depth
        return self.count

    def frame(self, node_id):
        depth = self.depth
        return Frame(node_id, self.raw_names[depth], self.names[depth], depth)

    def exit(self, raw):
        depth = self.depth
        if depth < 0 or self.raw_names[depth] != raw:
            raise ValueError('unbalanced element')
        self.names[depth] = None
        self.raw_names[depth] = None
        node_id = self.ids[depth]
        self.ids[depth] = 0
        self.depth = depth - 1
        return node_id
