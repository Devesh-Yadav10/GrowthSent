"""Structural body-tag discovery for static HTML entrypoints."""

import re
from html.parser import HTMLParser


class _BodyParser(HTMLParser):
    """Find a document body boundary, ignoring comments, script/style text, and attributes."""

    def __init__(self, source):
        super().__init__(convert_charrefs=False)
        self.lines = [0] + [match.end() for match in re.finditer("\n", source)]
        self.opened = []
        self.closed = []
        self.nested = 0

    def _source_offset(self):
        row, column = self.getpos()
        return self.lines[row - 1] + column

    def handle_starttag(self, tag, attrs):
        if tag in {"template", "svg", "math", "textarea", "title", "noscript"}:
            self.nested += 1
        if tag == "body" and not self.nested:
            self.opened.append(self._source_offset())

    def handle_endtag(self, tag):
        if tag in {"template", "svg", "math", "textarea", "title", "noscript"}:
            self.nested = max(0, self.nested - 1)
        if tag == "body" and not self.nested:
            self.closed.append(self._source_offset())


def body_bounds(source):
    parser = _BodyParser(source)
    parser.feed(source)
    parser.close()
    if (len(parser.opened) != 1 or len(parser.closed) != 1
            or parser.opened[0] >= parser.closed[0]):
        raise ValueError("Expected exactly one explicit <body>...</body>. No edits made.")
    return parser.opened[0], parser.closed[0]
