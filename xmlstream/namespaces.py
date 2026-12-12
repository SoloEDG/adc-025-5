"""Namespace binding stack and expanded-name resolution.

Binding sets are immutable dicts shared by all elements until a declaration
appears (in which case a new dict is built once and kept for the whole
subtree).  Expanded names are memoised per binding generation, so the hot path
is a single dict lookup plus a stack append; the memo is dropped whenever the
binding set actually changes.
"""

XML = 'http://www.w3.org/XML/1998/namespace'
XMLNS = 'http://www.w3.org/2000/xmlns/'


class Namespaces:
    def __init__(self):
        self.bindings = {'xml': XML}
        self._previous = []
        self._elements = {}
        self._attributes = {}

    @property
    def current(self):
        return self.bindings

    def enter(self, attrs):
        declarations = None
        for key, value in attrs.items():
            if key == 'xmlns':
                prefix = ''
            elif key.startswith('xmlns:'):
                prefix = key[6:]
            else:
                continue
            if ':' in prefix or prefix == 'xmlns' or value == XMLNS or (prefix == 'xml') != (value == XML):
                raise ValueError('reserved namespace binding')
            if prefix and not value:
                raise ValueError('prefix cannot be undeclared in Namespaces1.0')
            if declarations is None:
                declarations = dict(self.bindings)
            declarations[prefix] = value
        if declarations is None:
            self._previous.append(None)
            return None
        self._previous.append(self.bindings)
        self.bindings = declarations
        self._elements = {}
        self._attributes = {}

    def exit(self):
        if not self._previous:
            raise ValueError('namespace stack underflow')
        previous = self._previous.pop()
        if previous is not None:
            self.bindings = previous
            self._elements = {}
            self._attributes = {}

    def expand(self, name, attribute=False):
        cache = self._attributes if attribute else self._elements
        expanded = cache.get(name)
        if expanded is not None:
            return expanded
        bindings = self.bindings
        bits = name.split(':')
        if len(bits) > 2 or any(not x for x in bits):
            raise ValueError('invalid qualified name')
        if len(bits) == 2:
            prefix, local = bits
            uri = bindings.get(prefix)
            if not uri:
                raise ValueError('unbound namespace prefix')
            expanded = (uri, local)
        else:
            expanded = (('' if attribute else bindings.get('', '')), name)
        cache[name] = expanded
        return expanded

    def expand_attribute(self, name):
        return self.expand(name, True)
