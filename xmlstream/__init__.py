from .aggregation import Aggregation
from .lexer import Lexer
from .matching import Matcher
from .namespaces import Namespaces
from .query import compile_query
from .results import Results, Result
from .retention import Retention
from .structure import Structure, attribute_value


class Engine:
    def __init__(self, queries, bindings=None):
        if not queries:
            raise ValueError('queries required')
        self.queries = tuple(
            compile_query(k, v, dict(bindings or {})) for k, v in queries.items()
        )
        self.namespaces = Namespaces()
        self.structure = Structure()
        self.retention = Retention()
        self.results = Results()
        self.aggregation = Aggregation(self.queries)
        self.matching = Matcher(self.queries)
        self.document_valid = False
        # Local aliases for the hot callbacks.
        self._ns = self.namespaces
        self._structure = self.structure
        self._retention = self.retention
        self._results = self.results
        self._aggregation = self.aggregation
        self._matching = self.matching
        self.lexer = Lexer(self._start, self._end, self._retention.text)

    def _start(self, raw, attrs):
        ns = self._ns
        ns.enter(attrs)
        structure = self._structure
        node_id = structure.enter(raw, attrs, ns)
        depth = structure.depth
        matching = self._matching
        matching.push(structure.names[depth], depth, attrs, ns, attribute_value)
        matched = matching.matched(depth)
        if matched is not None:
            self._results.candidate(structure.frame(node_id), matched)
            self._retention.start(node_id, raw, attrs, ns.current, True)
        elif self._retention.active:
            self._retention.start(node_id, raw, attrs, ns.current, False)
        aggregation = self._aggregation
        if matched is not None or aggregation._open:
            aggregation.enter(node_id, depth, structure.names, attrs, ns, matched)

    def _end(self, raw):
        structure = self._structure
        depth = structure.depth
        node_id = structure.ids[depth]
        decisions = self._aggregation.close(node_id, depth)
        results = self._results
        if decisions and not results.needs_payload(node_id, dict(decisions)):
            # Every query on this node rejected: no payload is ever delivered.
            self._retention.discard(node_id, raw)
            results.close(node_id, None, dict(decisions))
        else:
            payload = self._retention.end(node_id, raw)
            if payload is not None:
                results.close(node_id, payload, dict(decisions))
        self._matching.pop()
        structure.exit(raw)
        self._ns.exit()

    def feed(self, chunk):
        try:
            self.lexer.feed(chunk)
        except Exception:
            self._abort()
            raise
        return self._results.drain()

    def finish(self):
        try:
            self.lexer.feed(b'', True)
        except Exception:
            self._abort()
            raise
        self.document_valid = True
        return self._results.drain()

    def _abort(self):
        self._results.abort()
        self._aggregation.abort()
        self._retention.active.clear()
        self._retention.events = []
        self._retention.bytes_live = 0
