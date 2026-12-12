"""Retention of serialized selected subtrees via one flat append-only log.

Selected subtrees must be delivered as self-contained XML.  A candidate is
only known to be accepted when it closes, so re-serialising eagerly wastes
time on groups that are later rejected.  Instead the engine records a compact
event stream for the elements below its outermost open selected candidate:

* the events live in one flat list of existing objects (marker, raw name,
  attribute mapping, text) so a plain element inside an open candidate costs
  list appends and no tuple/object allocation;
* selected candidates are properly nested, so each open candidate stores the
  index at which its slice starts; closing the outermost candidate releases
  the whole log;
* markup is materialised once, at close, and only when at least one query on
  the node accepted, so a rejected group never yields a payload.

The peak-state counter is an internal estimate over the live log (never RSS).
"""

from xml.sax.saxutils import escape, quoteattr

START = 0
TEXT = 1
END = 2
EVENT_BYTES = 24
_NO_EVENTS = ()


class Retention:
    def __init__(self):
        # node id -> (raw name with in-scope xmlns attrs, event start index)
        self.active = {}
        self.events = []
        self.bytes_live = 0
        self.peak_bytes = 0

    @staticmethod
    def _markup(raw_name, attrs):
        return '<' + raw_name + ''.join(
            ' ' + key + '=' + quoteattr(value) for key, value in attrs.items()
        ) + '>'

    def _charge(self):
        size = len(self.events) * EVENT_BYTES
        self.bytes_live = size
        if size > self.peak_bytes:
            self.peak_bytes = size

    def start(self, node_id, raw_name, attrs, scope, selected):
        active = self.active
        if active:
            self.events.append(START)
            self.events.append(raw_name)
            self.events.append(attrs)
            self._charge()
        if selected:
            copied = dict(attrs)
            for prefix, uri in scope.items():
                if prefix == 'xml':
                    continue
                copied['xmlns' + (':' + prefix if prefix else '')] = uri
            # The root is rendered from the serialised attrs in ``end``, so the
            # log only needs to record the element's inner content.
            self.active[node_id] = (raw_name, self._markup(raw_name, copied),
                                    len(self.events))
            self._charge()

    def text(self, value):
        if not self.active:
            return
        self.events.append(TEXT)
        self.events.append(value)
        self._charge()

    def _close(self, node_id, raw_name):
        """Release the node's slice; returns ``(entry, events, end index)``."""
        if not self.active:
            return None, _NO_EVENTS, 0
        entry = self.active.pop(node_id, None)
        if not self.active:
            # Outermost open selected candidate: the log ends with its close.
            events = self.events
            self.events = []
            self.bytes_live = 0
            if entry is not None:
                events.append(END)
                events.append(raw_name)
            return entry, events, len(events)
        events = self.events
        events.append(END)
        events.append(raw_name)
        self._charge()
        return entry, events, len(events)

    def discard(self, node_id, raw_name):
        """Drop an open subtree without serialising it (all queries rejected)."""
        if self.active:
            self._close(node_id, raw_name)

    def end(self, node_id, raw_name):
        """Close one subtree and materialise its payload if it was selected."""
        if not self.active:
            return None
        entry, events, stop = self._close(node_id, raw_name)
        if entry is None:
            return None
        _raw, root_markup, index = entry
        parts = [root_markup]
        while index < stop:
            marker = events[index]
            if marker == START:
                parts.append(self._markup(events[index + 1], events[index + 2]))
                index += 3
            elif marker == TEXT:
                parts.append(escape(events[index + 1]))
                index += 2
            else:
                parts.append('</' + events[index + 1] + '>')
                index += 2
        return ''.join(parts)
