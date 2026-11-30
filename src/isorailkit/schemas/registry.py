"""Discovery and compilation of ISO 20022 XSDs: bundled base schemas and user-supplied ones.

The bundled schemas live in ``isorailkit/schemas/iso20022_base/`` and are read with
:mod:`importlib.resources`, so they work identically from a source checkout, an installed
wheel or a zip import. Nothing is hard-coded: every ``*.xsd`` file in that directory is
discovered at runtime.

Real deployments need schemas that cannot ship with the open core: other message versions,
market-infrastructure usage guidelines or bank-specific XSDs. A :class:`SchemaRegistry`
combines the bundled set with XSD files and directories supplied at runtime. External
schemas take precedence over bundled ones with the same message identifier. Nothing is ever
fetched over the network.
"""

from __future__ import annotations

import os
import threading
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from functools import cache
from importlib.resources import files
from importlib.resources.abc import Traversable
from pathlib import Path

from lxml import etree

from isorailkit.errors import SchemaLoadError, SchemaNotFoundError, XmlParseError
from isorailkit.models import SchemaInfo
from isorailkit.parser.xml_loader import parse_schema_file, parse_xml

__all__ = [
    "ISO20022_NS_PREFIX",
    "SCHEMA_PATH_ENV",
    "SchemaRegistry",
    "declared_element_names",
    "default_registry",
    "family_of",
    "family_versions",
    "get_schema",
    "get_schema_info",
    "is_bundled",
    "list_schemas",
    "message_id_from_namespace",
    "resolve_registry",
    "simple_type_bases",
]

ISO20022_NS_PREFIX = "urn:iso:std:iso:20022:tech:xsd:"
#: Environment variable read by :meth:`SchemaRegistry.from_env` (``os.pathsep``-separated).
SCHEMA_PATH_ENV = "ISORAILKIT_SCHEMA_PATH"
_XS = "{http://www.w3.org/2001/XMLSchema}"
_BASE_PACKAGE = "isorailkit.schemas"
_BASE_DIR = "iso20022_base"
_UNREADABLE = "SCHEMA_UNREADABLE"
_INVALID = "SCHEMA_INVALID"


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


# --------------------------------------------------------------------------------------
# Schema metadata
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Entry:
    info: SchemaInfo
    #: Directory that includes/imports may load from; ``None`` for bundled schemas.
    include_root: Path | None


def _metadata(root: etree._Element) -> tuple[str | None, str, list[str]]:
    namespace = root.get("targetNamespace", "")
    elements = [el.get("name", "") for el in root.iterchildren(f"{_XS}element")]
    return message_id_from_namespace(namespace), namespace, elements


def _bundled_dir() -> Traversable:
    return files(_BASE_PACKAGE).joinpath(_BASE_DIR)


@cache
def _bundled_entries() -> tuple[_Entry, ...]:
    entries: list[_Entry] = []
    for item in sorted(_bundled_dir().iterdir(), key=lambda t: t.name):
        if not item.is_file() or not item.name.endswith(".xsd"):
            continue
        message_id, namespace, elements = _metadata(parse_xml(item.read_bytes()).getroot())
        if message_id is None:
            raise RuntimeError(f"Bundled schema {item.name} has unexpected namespace {namespace}")
        if not elements:
            raise RuntimeError(f"Bundled schema {item.name} declares no global element")
        info = SchemaInfo(
            message_id=message_id,
            namespace=namespace,
            root_element=elements[0],
            filename=item.name,
        )
        entries.append(_Entry(info, None))
    return tuple(entries)


def _read_external(path: Path, include_root: Path, *, explicit: bool) -> SchemaInfo | None:
    """Read the metadata of a user-supplied XSD.

    Returns ``None`` for a file found by a directory scan that is not a standalone ISO 20022
    message schema (for example a fragment that is only included or imported). The same
    problem raises when the file was named explicitly.
    """
    try:
        tree = parse_schema_file(path, include_root=include_root)
    except OSError as exc:
        reason = exc.strerror or exc.__class__.__name__
        raise SchemaLoadError(
            str(path), f"Cannot read schema '{path}': {reason}.", code=_UNREADABLE
        ) from None
    except XmlParseError as exc:
        raise SchemaLoadError(
            str(path), f"Schema '{path}' cannot be parsed: {exc.message}", code=_INVALID
        ) from None
    root = tree.getroot()
    if root.tag != f"{_XS}schema":
        raise SchemaLoadError(
            str(path),
            f"'{path}' is not an XML Schema: its root element is <{etree.QName(root).localname}>"
            " instead of <xs:schema>.",
            code=_INVALID,
        )
    message_id, namespace, elements = _metadata(root)
    problem: str | None = None
    if message_id is None:
        problem = (
            f"Schema '{path}' has targetNamespace '{namespace}', which is not an ISO 20022 "
            f"message namespace ({ISO20022_NS_PREFIX}<message id>)."
        )
    elif not elements:
        problem = f"Schema '{path}' declares no global element (such as Document or AppHdr)."
    if problem is not None:
        if explicit:
            raise SchemaLoadError(str(path), problem, code=_INVALID)
        return None
    assert message_id is not None
    return SchemaInfo(
        message_id=message_id,
        namespace=namespace,
        root_element=elements[0],
        filename=path.name,
        origin="external",
        path=str(path),
    )


def _scan_path(raw: Path) -> list[_Entry]:
    """Discover the message schemas in one user-supplied file or directory."""
    path = raw.expanduser()
    if not path.exists():
        raise SchemaLoadError(str(raw), f"Schema path '{raw}' does not exist.", code=_UNREADABLE)
    if not path.is_dir():
        if path.suffix.lower() != ".xsd":
            raise SchemaLoadError(
                str(raw),
                f"Schema path '{raw}' must be an .xsd file or a directory of .xsd files.",
                code=_INVALID,
            )
        file = path.resolve()
        info = _read_external(file, file.parent, explicit=True)
        assert info is not None
        return [_Entry(info, file.parent)]

    root = path.resolve()
    found: dict[str, SchemaInfo] = {}
    for file in sorted(root.rglob("*.xsd")):
        if not file.is_file():
            continue
        info = _read_external(file, root, explicit=False)
        if info is None:
            continue
        previous = found.get(info.message_id)
        if previous is not None:
            raise SchemaLoadError(
                str(file),
                f"Both '{previous.path}' and '{file}' declare {info.message_id}. Keep one, "
                "or pass them as separate schema paths (the first path wins).",
                code=_INVALID,
            )
        found[info.message_id] = info
    if not found:
        raise SchemaLoadError(
            str(raw),
            f"No ISO 20022 message schemas found in '{raw}': no .xsd file there declares a "
            f"global element in an {ISO20022_NS_PREFIX}<message id> namespace.",
            code=_INVALID,
        )
    return [_Entry(info, root) for info in found.values()]


# --------------------------------------------------------------------------------------
# Registry
# --------------------------------------------------------------------------------------


class SchemaRegistry:
    """The set of XSDs available for validation: bundled base schemas plus your own.

    Pass files or directories of XSDs you are entitled to use, for example newer message
    versions or market-infrastructure usage-guideline schemas, which isorailkit does not
    bundle. Directories are scanned recursively for ``*.xsd`` files.

    * External schemas override bundled ones with the same message identifier. Among
      external paths, the first one that declares an identifier wins.
    * ``xs:include`` and ``xs:import`` may load local files inside the directory you
      supplied (or, for a single file, its parent directory). URLs, files outside that
      directory and files with a DOCTYPE are refused, so the registry never touches the
      network.
    * Paths are scanned when the registry is created, so a bad path fails immediately.
      Schemas are compiled lazily and cached per registry and per thread.

    Example::

        registry = SchemaRegistry(["./schemas/cbpr"])
        result = validate_file("payment.xml", schemas=registry)

    Args:
        paths: XSD files and/or directories, in order of precedence.
        include_bundled: Set to ``False`` to use only the external schemas.

    Raises:
        SchemaLoadError: If a path is missing, unreadable, or holds an unusable schema.
    """

    def __init__(
        self,
        paths: Iterable[str | os.PathLike[str]] = (),
        *,
        include_bundled: bool = True,
    ) -> None:
        self._paths = tuple(str(p) for p in paths)
        self._include_bundled = include_bundled
        entries: dict[str, _Entry] = {}
        for raw in self._paths:
            for entry in _scan_path(Path(raw)):
                entries.setdefault(entry.info.message_id, entry)
        if include_bundled:
            for entry in _bundled_entries():
                entries.setdefault(entry.info.message_id, entry)
        self._entries = dict(sorted(entries.items()))
        self._names: dict[str, frozenset[str]] = {}
        self._bases: dict[str, dict[str, str]] = {}
        self._local = threading.local()

    @classmethod
    def from_env(
        cls,
        paths: Iterable[str | os.PathLike[str]] = (),
        *,
        include_bundled: bool = True,
        environ: Mapping[str, str] | None = None,
    ) -> SchemaRegistry:
        """Build a registry from ``paths`` followed by ``$ISORAILKIT_SCHEMA_PATH``.

        The environment variable holds ``os.pathsep``-separated files or directories (``:``
        on POSIX, ``;`` on Windows). Explicit ``paths`` take precedence over it.

        Args:
            paths: XSD files and/or directories with the highest precedence.
            include_bundled: Set to ``False`` to use only the external schemas.
            environ: Mapping to read instead of :data:`os.environ`.

        Raises:
            SchemaLoadError: If a path is missing, unreadable, or holds an unusable schema.
        """
        env = os.environ if environ is None else environ
        from_env = [p for p in env.get(SCHEMA_PATH_ENV, "").split(os.pathsep) if p.strip()]
        return cls([*paths, *from_env], include_bundled=include_bundled)

    def __repr__(self) -> str:
        paths = list(self._paths)
        return f"SchemaRegistry(paths={paths!r}, include_bundled={self._include_bundled})"

    def __contains__(self, message_id: object) -> bool:
        return message_id in self._entries

    @property
    def paths(self) -> tuple[str, ...]:
        """The external paths this registry was built from, in order of precedence."""
        return self._paths

    @property
    def include_bundled(self) -> bool:
        """Whether the bundled base schemas are part of this registry."""
        return self._include_bundled

    def list_schemas(self) -> list[SchemaInfo]:
        """List every available schema, sorted by message identifier."""
        return [e.info for e in self._entries.values()]

    def get_info(self, message_id: str) -> SchemaInfo:
        """Return metadata for an available schema.

        Raises:
            SchemaNotFoundError: If no schema for ``message_id`` is available.
        """
        return self._entry(message_id).info

    def family_versions(self, message_id: str) -> list[str]:
        """Return the available identifiers in the same family as ``message_id``."""
        fam = family_of(message_id)
        return [m for m in self._entries if family_of(m) == fam]

    def get_schema(self, message_id: str) -> etree.XMLSchema:
        """Return the compiled XSD for ``message_id``.

        Schemas are compiled lazily and cached *per thread*: an lxml ``XMLSchema`` keeps its
        error log as mutable state, so one instance must not be shared between threads.

        Raises:
            SchemaNotFoundError: If no schema for ``message_id`` is available.
            SchemaLoadError: If an external schema can no longer be read or fails to compile
                (for example because an include points outside its directory).
        """
        entry = self._entry(message_id)
        cache_: dict[str, etree.XMLSchema] | None = getattr(self._local, "schemas", None)
        if cache_ is None:
            cache_ = {}
            self._local.schemas = cache_
        schema = cache_.get(message_id)
        if schema is None:
            doc = self._document(entry)
            try:
                schema = etree.XMLSchema(doc)
            except etree.XMLSchemaParseError as exc:
                raise _compile_error(entry, exc) from None
            cache_[message_id] = schema
        return schema

    def declared_element_names(self, message_id: str) -> frozenset[str]:
        """Return every element name declared anywhere in the schema's main file.

        Raises:
            SchemaNotFoundError: If no schema for ``message_id`` is available.
        """
        names = self._names.get(message_id)
        if names is None:
            root = self._document(self._entry(message_id)).getroot()
            names = frozenset(
                el.get("name", "") for el in root.iter(f"{_XS}element") if el.get("name")
            )
            self._names[message_id] = names
        return names

    def simple_type_bases(self, message_id: str) -> dict[str, str]:
        """Map each named simple type in the schema to its XSD built-in base type.

        For example ``BatchBookingIndicator`` maps to ``boolean`` and ``ISODateTime`` maps
        to ``dateTime``. Chains of restrictions are followed.

        Raises:
            SchemaNotFoundError: If no schema for ``message_id`` is available.
        """
        bases = self._bases.get(message_id)
        if bases is None:
            bases = _simple_type_bases(self._document(self._entry(message_id)).getroot())
            self._bases[message_id] = bases
        return bases

    def _entry(self, message_id: str) -> _Entry:
        try:
            return self._entries[message_id]
        except KeyError:
            raise SchemaNotFoundError(message_id, self.family_versions(message_id)) from None

    @staticmethod
    def _document(entry: _Entry) -> etree._ElementTree:
        if entry.include_root is None:
            return parse_xml(_bundled_dir().joinpath(entry.info.filename).read_bytes())
        path = entry.info.path or ""
        try:
            return parse_schema_file(path, include_root=entry.include_root)
        except OSError as exc:
            reason = exc.strerror or exc.__class__.__name__
            raise SchemaLoadError(
                path, f"Cannot read schema '{path}': {reason}.", code=_UNREADABLE
            ) from None
        except XmlParseError as exc:
            raise SchemaLoadError(
                path, f"Schema '{path}' cannot be parsed: {exc.message}", code=_INVALID
            ) from None


def _compile_error(entry: _Entry, exc: etree.XMLSchemaParseError) -> SchemaLoadError:
    path = entry.info.path or entry.info.filename
    detail = str(exc).strip()
    message = f"Schema '{path}' for {entry.info.message_id} could not be compiled: {detail}"
    # Case-insensitive: some libxml2 messages name the function, e.g. when a schemaLocation
    # is a Windows path it cannot turn into a URI ("xmlSchemaParseIncludeOrRedefine, ...").
    lowered = detail.lower()
    if entry.include_root is not None and ("include" in lowered or "import" in lowered):
        message += (
            f" Includes and imports must point to local files inside '{entry.include_root}' "
            "and must not contain a DOCTYPE; URLs are never fetched."
        )
    return SchemaLoadError(path, message, code=_INVALID)


def _simple_type_bases(root: etree._Element) -> dict[str, str]:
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


# --------------------------------------------------------------------------------------
# Module-level helpers over the bundled-only default registry
# --------------------------------------------------------------------------------------


@cache
def default_registry() -> SchemaRegistry:
    """Return the shared registry of bundled base schemas only."""
    return SchemaRegistry()


def resolve_registry(schemas: SchemaRegistry | None) -> SchemaRegistry:
    """Return ``schemas``, or the bundled-only default registry when it is ``None``."""
    return default_registry() if schemas is None else schemas


def list_schemas() -> list[SchemaInfo]:
    """List every bundled base XSD, sorted by message identifier.

    Use :meth:`SchemaRegistry.list_schemas` to include schemas you supply yourself.

    Returns:
        One :class:`~isorailkit.models.SchemaInfo` per bundled schema.
    """
    return default_registry().list_schemas()


def is_bundled(message_id: str) -> bool:
    """Return ``True`` if a base XSD for ``message_id`` is bundled."""
    return message_id in default_registry()


def family_versions(message_id: str) -> list[str]:
    """Return the bundled identifiers in the same family as ``message_id``."""
    return default_registry().family_versions(message_id)


def get_schema_info(message_id: str) -> SchemaInfo:
    """Return metadata for a bundled schema.

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    return default_registry().get_info(message_id)


def declared_element_names(message_id: str) -> frozenset[str]:
    """Return every element name declared anywhere in the bundled schema.

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    return default_registry().declared_element_names(message_id)


def simple_type_bases(message_id: str) -> dict[str, str]:
    """Map each named simple type in the bundled schema to its XSD built-in base type.

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    return default_registry().simple_type_bases(message_id)


def get_schema(message_id: str) -> etree.XMLSchema:
    """Return the compiled bundled XSD for ``message_id`` (cached per thread).

    Raises:
        SchemaNotFoundError: If ``message_id`` is not bundled.
    """
    return default_registry().get_schema(message_id)
