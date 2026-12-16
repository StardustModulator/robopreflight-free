"""Stdlib XML parsing that keeps source line numbers on every element."""

from __future__ import annotations

import xml.etree.ElementTree as ET
from xml.parsers import expat


class LElement(ET.Element):
    """Element subclass carrying `sourceline` (1-based, or None)."""

    sourceline: int | None = None


class XMLError(Exception):
    def __init__(self, msg: str, line: int | None = None):
        super().__init__(msg)
        self.line = line


def parse_xml_string(text: str | bytes) -> LElement:
    """Parse XML, returning the root LElement. Raises XMLError with a line number."""
    parser = expat.ParserCreate()
    stack: list[LElement] = []
    root: list[LElement] = []
    textbuf: list[str] = []

    def flush_text():
        if not textbuf or not stack:
            textbuf.clear()
            return
        s = "".join(textbuf)
        textbuf.clear()
        cur = stack[-1]
        if len(cur):
            last = cur[-1]
            last.tail = (last.tail or "") + s
        else:
            cur.text = (cur.text or "") + s

    def start(tag, attrs):
        flush_text()
        el = LElement(tag, attrs)
        el.sourceline = parser.CurrentLineNumber
        if stack:
            stack[-1].append(el)
        else:
            root.append(el)
        stack.append(el)

    def end(tag):
        flush_text()
        stack.pop()

    def chars(data):
        textbuf.append(data)

    parser.StartElementHandler = start
    parser.EndElementHandler = end
    parser.CharacterDataHandler = chars
    try:
        parser.Parse(text, True)
    except expat.ExpatError as e:
        raise XMLError(str(e), getattr(e, "lineno", None)) from None
    if not root:
        raise XMLError("empty document", 1)
    return root[0]


def parse_xml_file(path: str) -> LElement:
    try:
        with open(path, "rb") as fh:
            data = fh.read()
    except OSError as e:
        raise XMLError(f"cannot read file ({e.strerror or e})", None) from None
    return parse_xml_string(data)


def line_of(el) -> int | None:
    return getattr(el, "sourceline", None)
