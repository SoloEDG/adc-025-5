"""Whole-tree reference baseline for the aggregate benchmark.

This is the obvious non-streaming implementation of the same semantics, built
on the *same* input layer as the engine: the project lexer, namespace and
structure modules (Python callbacks into expat).  Sharing the input layer is
what makes the time comparison meaningful; a C-parsing ElementTree baseline
would measure the parser, not the algorithm.

For every candidate ancestor it re-traverses that ancestor's **complete**
subtree (every element, whether on the relative path or not), sums the group
with exact scaled decimals in a fresh accumulator, and, when accepted,
serialises the whole subtree.  Nothing is shared between candidates.
"""

from xml.sax.saxutils import quoteattr

from xmlstream.lexer import Lexer
from xmlstream.namespaces import Namespaces
from xmlstream.numeric import Total, parse_scaled
from xmlstream.query import compile_query
from xmlstream.structure import Structure


class TreeNode:
    __slots__ = ('node_id', 'name', 'raw_name', 'attrs', 'raw_attrs', 'children')

    def __init__(self, node_id, name, raw_name, attrs, raw_attrs):
        self.node_id = node_id
        self.name = name
        self.raw_name = raw_name
        self.attrs = attrs
        self.raw_attrs = raw_attrs
        self.children = []


def _matches(step, node):
    return step.name == ('*', '*') or step.name == node.name


class TreeReference:
    def __init__(self, queries, bindings=None):
        self.queries = tuple(
            compile_query(key, source, dict(bindings or {}))
            for key, source in queries.items()
        )

    # -- input -----------------------------------------------------------
    def parse(self, chunks):
        ns = Namespaces()
        structure = Structure()
        roots = []
        stack = []

        def start(raw, attrs):
            ns.enter(attrs)
            structure.enter(raw, attrs, ns)
            expanded = {}
            for key, value in attrs.items():
                if key == 'xmlns' or key.startswith('xmlns:'):
                    continue
                expanded[ns.expand(key, True)] = value
            node = TreeNode(structure.count, structure.names[structure.depth],
                            raw, expanded, attrs)
            if stack:
                stack[-1].children.append(node)
            else:
                roots.append(node)
            stack.append(node)

        def end(raw):
            stack.pop()
            structure.exit(raw)
            ns.exit()

        lexer = Lexer(start, end, lambda value: None)
        for chunk in chunks:
            lexer.feed(chunk)
        lexer.feed(b'', True)
        return roots[0]

    # -- selection -------------------------------------------------------
    def select(self, root, query):
        frontier = [root]
        for index, step in enumerate(query.steps):
            if step.axis == 'child':
                candidates = [
                    child for node in frontier for child in node.children
                    if _matches(step, child)
                ]
            elif index == 0:
                candidates = []
                stack = [root]
                while stack:
                    node = stack.pop()
                    if _matches(step, node):
                        candidates.append(node)
                    stack.extend(reversed(node.children))
            else:
                candidates = []
                for node in frontier:
                    stack = list(node.children)
                    while stack:
                        child = stack.pop()
                        if _matches(step, child):
                            candidates.append(child)
                        stack.extend(child.children)
            if step.attribute is not None:
                candidates = [
                    node for node in candidates
                    if node.attrs.get(step.attribute) == step.value
                ]
            frontier = candidates
        return frontier

    # -- evaluation ------------------------------------------------------
    @staticmethod
    def _visit_all(ancestor):
        """Visit every element below the ancestor (the baseline's gesture)."""
        seen = 0
        stack = list(ancestor.children)
        while stack:
            node = stack.pop()
            seen += 1
            stack.extend(node.children)
        return seen

    @staticmethod
    def _members(ancestor, path):
        nodes = [ancestor]
        for expected in path:
            nodes = [
                child for node in nodes for child in node.children
                if expected == ('*', '*') or expected == child.name
            ]
        return nodes

    def screen(self, ancestor, aggregate):
        self._visit_all(ancestor)  # complete-subtree re-traversal per candidate
        total = Total()
        count = 0
        for member in self._members(ancestor, aggregate.path):
            text = member.attrs.get(aggregate.attribute)
            if text is None:
                return None
            try:
                coefficient, exponent = parse_scaled(text)
            except ValueError:
                return None
            total.add(coefficient, exponent)
            count += 1
        if count == 0 and not aggregate.empty_allowed:
            return None
        if aggregate.count_lower is not None and not (
                aggregate.count_lower <= count <= aggregate.count_upper):
            return None
        low_c, low_e = aggregate.lower_scaled
        high_c, high_e = aggregate.upper_scaled
        if total.compare(low_c, low_e) < 0 or total.compare(high_c, high_e) > 0:
            return None
        return {'aggregate_value': total.canonical(), 'detail_count': count}

    # -- output ----------------------------------------------------------
    @staticmethod
    def _markup(node):
        return '<' + node.raw_name + ''.join(
            ' ' + key + '=' + quoteattr(value) for key, value in node.raw_attrs.items()
        ) + '>'

    def serialize(self, node):
        parts = []
        stack = [node]
        while stack:
            current = stack.pop()
            if isinstance(current, str):
                parts.append(current)
                continue
            parts.append(self._markup(current))
            parts.append('</' + current.raw_name + '>')
            stack.extend(reversed(current.children))
        return ''.join(parts)

    def run(self, chunks):
        root = self.parse(chunks)
        values = {}
        payloads = {}
        for query in self.queries:
            for node in self.select(root, query):
                if query.aggregate is not None:
                    decision = self.screen(node, query.aggregate)
                    if decision is None:
                        continue
                    values[node.node_id, query.identity] = decision
                payloads[node.node_id, query.identity] = self.serialize(node)
        return values, payloads


def run_tree_reference(chunks, queries, bindings=None):
    return TreeReference(queries, bindings).run(chunks)
