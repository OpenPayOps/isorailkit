"""Locate ISO 20022 message parts (``Document`` / ``AppHdr``) inside an XML tree."""

from __future__ import annotations

from lxml import etree

from isorailkit.models import MessagePart
from isorailkit.parser.xml_loader import parse_xml
from isorailkit.schemas.registry import (
    SchemaRegistry,
    message_id_from_namespace,
    resolve_registry,
)

__all__ = ["ISO_ROOT_NAMES", "detect_message_types", "find_parts", "readable_xpath"]

#: Local names of elements that start an independently validated ISO 20022 part.
ISO_ROOT_NAMES = frozenset({"Document", "AppHdr"})


def readable_xpath(element: etree._Element) -> str:
    """Build a namespace-free XPath from local names.

    A positional predicate is added only when siblings share the same name, for example
    ``/Document/FIToFICstmrCdtTrf/CdtTrfTxInf[2]/IntrBkSttlmAmt``.
    """
    steps: list[str] = []
    node: etree._Element | None = element
    while node is not None:
        name = etree.QName(node).localname
        parent = node.getparent()
        if parent is not None:
            same = [c for c in parent.iterchildren() if c.tag == node.tag]
            if len(same) > 1:
                name = f"{name}[{same.index(node) + 1}]"
        steps.append(name)
        node = parent
    return "/" + "/".join(reversed(steps))


def _part_for(element: etree._Element, registry: SchemaRegistry) -> MessagePart | None:
    if not isinstance(element.tag, str):
        return None
    qname = etree.QName(element)
    if qname.localname not in ISO_ROOT_NAMES or qname.namespace is None:
        return None
    message_id = message_id_from_namespace(qname.namespace)
    if message_id is None:
        return None
    supported = message_id in registry
    return MessagePart(
        message_id=message_id,
        namespace=qname.namespace,
        root_element=qname.localname,
        xpath=readable_xpath(element),
        line=element.sourceline,
        supported=supported,
        schema_source=registry.get_info(message_id).source if supported else None,
    )


def find_parts(
    tree: etree._ElementTree, *, schemas: SchemaRegistry | None = None
) -> list[tuple[MessagePart, etree._Element]]:
    """Find every ISO 20022 part in a parsed tree, outermost first, in document order.

    If the root is itself a ``Document``/``AppHdr`` it is the only part. Otherwise (for
    example a bank envelope wrapping a header and a document) descendants are searched,
    and the search does not descend into a part once found.

    ``schemas`` decides each part's ``supported`` flag and ``schema_source`` (default: the
    bundled schemas only).
    """
    registry = resolve_registry(schemas)
    root = tree.getroot()
    part = _part_for(root, registry)
    if part is not None:
        return [(part, root)]

    found: list[tuple[MessagePart, etree._Element]] = []

    def walk(el: etree._Element) -> None:
        for child in el.iterchildren(tag=etree.Element):
            p = _part_for(child, registry)
            if p is not None:
                found.append((p, child))
            else:
                walk(child)

    walk(root)
    return found


def detect_message_types(
    xml: bytes | str, *, schemas: SchemaRegistry | None = None
) -> list[MessagePart]:
    """Identify the ISO 20022 message parts in a document without validating it.

    Args:
        xml: The XML document.
        schemas: Registry that decides whether each part is ``supported`` (default: the
            bundled schemas only).

    Returns:
        The parts found, in document order. The list is empty if none are found.

    Raises:
        XmlParseError: If the document is malformed or contains a DOCTYPE.
    """
    return [part for part, _ in find_parts(parse_xml(xml), schemas=schemas)]
