"""Discovery and compilation of the bundled base ISO 20022 XSDs.

The schemas live in ``isorailkit/schemas/iso20022_base/`` and are read with
:mod:`importlib.resources`, so they work identically from a source checkout, an installed
wheel or a zip import. Nothing is hard-coded: every ``*.xsd`` file in that directory is
discovered at runtime.
"""

from __future__ import annotations

import threading
from functools import cache
from importlib.resources import files
from importlib.resources.abc import Traversable

from lxml import etree

from isorailkit.errors import SchemaNotFoundError
from isorailkit.models import SchemaInfo
from isorailkit.parser.xml_loader import parse_xml

__all__ = [
    "ISO20022_NS_PREFIX",
    "declared_element_names",
    "family_of",
    "family_versions",
    "get_schema",
    "get_schema_info",
    "is_bundled",
    "list_schemas",
    "message_id_from_namespace",
    "simple_type_bases",
]

ISO20022_NS_PREFIX = "urn:iso:std:iso:20022:tech:xsd:"
_XS = "{http://www.w3.org/2001/XMLSchema}"
_BASE_PACKAGE = "isorailkit.schemas"
_BASE_DIR = "iso20022_base"


def _schema_dir() -> Traversable:
    return files(_BASE_PACKAGE).joinpath(_BASE_DIR)


@cache
def _discover() -> dict[str, SchemaInfo]:
    found: dict[str, SchemaInfo] = {}
    for entry in sorted(_schema_dir().iterdir(), key=lambda t: t.name):
        if not entry.is_file() or not entry.name.endswith(".xsd"):
            continue
        root = parse_xml(entry.read_bytes()).getroot()
        namespace = root.get("targetNamespace", "")
        message_id = message_id_from_namespace(namespace)
        if message_id is None:
            raise RuntimeError(f"Bundled schema {entry.name} has unexpected namespace {namespace}")
        elements = [el.get("name", "") for el in root.iterchildren(f"{_XS}element")]
        if not elements:
            raise RuntimeError(f"Bundled schema {entry.name} declares no global element")
        found[message_id] = SchemaInfo(
            message_id=message_id,
            namespace=namespace,
            root_element=elements[0],
            filename=entry.name,
        )
    return found


def list_schemas() -> list[SchemaInfo]:
    """List every bundled base XSD, sorted by message identifier.

    Returns:
        One :class:`~isorailkit.models.SchemaInfo` per bundled schema.
    """
    return list(_discover().values())


def message_id_from_namespace(namespace: str) -> str | None:
    """Extract ``pacs.008.001.08`` from ``urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08``.

    Returns:
        The message identifier, or ``None`` if the namespace is not an ISO 20022 XSD one.
    """
    if not namespace.startswith(ISO20022_NS_PREFIX):
        return None
    message_id = namespace[len(ISO20022_NS_PREFIX) :]
    return message_id or None


def family_of(message_id: str) -> str:
    """Return the message family, e.g. ``pacs.008`` for ``pacs.008.001.08``."""
    return ".".join(message_id.split(".")[:2])


def is_bundled(message_id: str) -> bool:
    """Return ``True`` if a base XSD for ``message_id`` is bundled."""
    return message_id in _discover()


def family_versions(message_id: str) -> list[str]:
    """Return the bundled identifiers in the same family as ``message_id``."""
    return _family_versions(message_id)


def _family_versions(message_id: str) -> list[str]:
    fam = family_of(message_id)
    return [m for m in _discover() if family_of(m) == fam]


def get_schema_info(message_id: str) -> SchemaInfo:
    """Return metadata for a bundled schema.

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    try:
        return _discover()[message_id]
    except KeyError:
        raise SchemaNotFoundError(message_id, _family_versions(message_id)) from None


def _schema_bytes(message_id: str) -> bytes:
    return _schema_dir().joinpath(get_schema_info(message_id).filename).read_bytes()


@cache
def declared_element_names(message_id: str) -> frozenset[str]:
    """Return every element name declared anywhere in the bundled schema.

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    root = parse_xml(_schema_bytes(message_id)).getroot()
    return frozenset(el.get("name", "") for el in root.iter(f"{_XS}element") if el.get("name"))


@cache
def simple_type_bases(message_id: str) -> dict[str, str]:
    """Map each named simple type in the schema to its XSD built-in base type.

    For example ``BatchBookingIndicator`` maps to ``boolean`` and ``ISODateTime`` maps to
    ``dateTime``. Chains of restrictions are followed.

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    root = parse_xml(_schema_bytes(message_id)).getroot()
    direct: dict[str, str] = {}
    for st in root.iterchildren(f"{_XS}simpleType"):
        restriction = st.find(f"{_XS}restriction")
        if restriction is not None and st.get("name"):
            direct[st.get("name", "")] = restriction.get("base", "")
    resolved: dict[str, str] = {}
    for name in direct:
        base, seen = direct[name], {name}
        while not base.startswith("xs:") and base in direct and base not in seen:
            seen.add(base)
            base = direct[base]
        resolved[name] = base.removeprefix("xs:")
    return resolved


_local = threading.local()


def get_schema(message_id: str) -> etree.XMLSchema:
    """Return the compiled XSD for ``message_id``.

    Schemas are compiled lazily and cached *per thread*: an lxml ``XMLSchema`` keeps its
    error log as mutable state, so one instance must not be shared between threads.

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    get_schema_info(message_id)
    cache_: dict[str, etree.XMLSchema] | None = getattr(_local, "schemas", None)
    if cache_ is None:
        cache_ = {}
        _local.schemas = cache_
    schema = cache_.get(message_id)
    if schema is None:
        doc = parse_xml(_schema_bytes(message_id))
        schema = etree.XMLSchema(doc)
        cache_[message_id] = schema
    return schema
