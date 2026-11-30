"""Hardened XML loading.

Every XML document isorailkit touches (including its own bundled XSDs) is parsed through
:func:`create_safe_parser`. ISO 20022 messages never need a DTD, so any DOCTYPE is rejected
outright. Three independent layers enforce this:

1. A prolog scan rejects ``<!DOCTYPE`` *before* libxml2 sees the input. This matters because
   libxml2 still fetches external *parameter* entities in the internal subset even with
   ``resolve_entities=False``.
2. The parser carries a resolver that refuses every external load (files, URLs, catalogs).
3. After parsing, any document that still has a DOCTYPE is rejected.

Entity expansion, network access, DTD loading and huge-tree mode are all disabled as well.
"""

from __future__ import annotations

import codecs
import re
from typing import Any

from lxml import etree

from isorailkit.errors import XmlParseError

__all__ = ["create_safe_parser", "parse_xml"]

DTD_FORBIDDEN = "XML_DTD_FORBIDDEN"
MALFORMED = "XML_MALFORMED"


class _ExternalLoadBlockedError(Exception):
    """Raised by the deny-all resolver; never escapes this module."""


class _DenyAllResolver(etree.Resolver):
    """An lxml resolver that refuses every external entity, DTD or schema load."""

    def resolve(self, system_url: str | None, public_id: str | None, context: Any) -> Any:
        raise _ExternalLoadBlockedError(f"external resource '{system_url}' blocked")


def create_safe_parser() -> etree.XMLParser:
    """Return a new lxml parser configured for untrusted input.

    The parser does not expand entities, load DTDs, access the network or accept huge
    trees, and it refuses every external resource through a deny-all resolver. A new parser
    is returned on each call because lxml parsers are not thread-safe.

    Returns:
        A fresh :class:`lxml.etree.XMLParser`.
    """
    parser = etree.XMLParser(
        resolve_entities=False,
        no_network=True,
        load_dtd=False,
        dtd_validation=False,
        huge_tree=False,
        collect_ids=False,
        remove_blank_text=False,
    )
    parser.resolvers.add(_DenyAllResolver())
    return parser


def parse_xml(data: bytes | str) -> etree._ElementTree:
    """Safely parse an XML document.

    ``str`` input is encoded as UTF-8 before parsing, and any ``encoding=`` declaration is
    then interpreted against those bytes. Pass the raw ``bytes`` when the source uses
    another encoding.

    Args:
        data: The XML document.

    Returns:
        The parsed element tree. Element ``sourceline`` values are preserved.

    Raises:
        XmlParseError: If the input is empty, malformed, or contains a DOCTYPE/DTD
            (``code`` is ``XML_MALFORMED`` or ``XML_DTD_FORBIDDEN``).
    """
    raw = _to_utf8_bytes(data) if isinstance(data, str) else data
    if not raw.strip():
        raise XmlParseError("The document is empty.", code=MALFORMED, line=1)

    doctype_line = _find_prolog_doctype(raw)
    if doctype_line is not None:
        raise _dtd_forbidden(doctype_line)

    parser = create_safe_parser()
    try:
        root = etree.fromstring(raw, parser)
    except etree.XMLSyntaxError as exc:
        if "DOCTYPE" in str(exc):
            raise _dtd_forbidden(exc.lineno) from None
        line = exc.lineno if exc.lineno else None
        raise XmlParseError(
            f"The document is not well-formed XML: {_clean_syntax_message(exc)}",
            code=MALFORMED,
            line=line,
        ) from None
    except _ExternalLoadBlockedError:
        raise _dtd_forbidden(None) from None

    tree = root.getroottree()
    if tree.docinfo.doctype or tree.docinfo.internalDTD is not None:
        raise _dtd_forbidden(1)
    return tree


def _dtd_forbidden(line: int | None) -> XmlParseError:
    return XmlParseError(
        "DOCTYPE/DTD declarations are not allowed in ISO 20022 messages "
        "(they enable XML external entity and entity-expansion attacks).",
        code=DTD_FORBIDDEN,
        line=line,
    )


def _to_utf8_bytes(text: str) -> bytes:
    return text.encode("utf-8")


_SYNTAX_SUFFIX = re.compile(r",\s*line \d+, column \d+\s*(\(.*\))?\s*$")


def _clean_syntax_message(exc: etree.XMLSyntaxError) -> str:
    msg = str(exc.msg if exc.msg else exc)
    msg = _SYNTAX_SUFFIX.sub("", msg).strip()
    return msg[:1].upper() + msg[1:] if msg else "unknown syntax error"


# --------------------------------------------------------------------------------------
# Prolog scanner
# --------------------------------------------------------------------------------------

_BOMS: tuple[tuple[bytes, str], ...] = (
    (codecs.BOM_UTF32_BE, "utf-32-be"),
    (codecs.BOM_UTF32_LE, "utf-32-le"),
    (codecs.BOM_UTF8, "utf-8"),
    (codecs.BOM_UTF16_BE, "utf-16-be"),
    (codecs.BOM_UTF16_LE, "utf-16-le"),
)
_NULL_PATTERNS: tuple[tuple[bytes, str], ...] = (
    (b"\x00\x00\x00<", "utf-32-be"),
    (b"<\x00\x00\x00", "utf-32-le"),
    (b"\x00<\x00?", "utf-16-be"),
    (b"<\x00?\x00", "utf-16-le"),
    (b"\x00<", "utf-16-be"),
    (b"<\x00", "utf-16-le"),
)


def _decode_for_scan(raw: bytes) -> str:
    """Decode enough to find markup. ASCII-compatible encodings decode as latin-1."""
    for bom, enc in _BOMS:
        if raw.startswith(bom):
            return raw[len(bom) :].decode(enc, errors="replace")
    for prefix, enc in _NULL_PATTERNS:
        if raw.startswith(prefix):
            return raw.decode(enc, errors="replace")
    return raw.decode("latin-1")


def _find_prolog_doctype(raw: bytes) -> int | None:
    """Return the 1-based line of a DOCTYPE in the prolog, or ``None`` if there is none.

    Only the prolog (before the root element) is scanned, so ``<!DOCTYPE`` text inside
    CDATA or comments in the body is never a false positive.
    """
    text = _decode_for_scan(raw)
    i, n = 0, len(text)
    while i < n:
        ch = text[i]
        if ch in " \t\r\n﻿":
            i += 1
            continue
        if text.startswith("<?", i):
            end = text.find("?>", i + 2)
            if end < 0:
                return None
            i = end + 2
            continue
        if text.startswith("<!--", i):
            end = text.find("-->", i + 4)
            if end < 0:
                return None
            i = end + 3
            continue
        if text.startswith("<!", i) and text[i + 2 : i + 9].upper() == "DOCTYPE":
            return text.count("\n", 0, i) + 1
        # Root element (or garbage the parser will report): the prolog is over.
        return None
    return None
