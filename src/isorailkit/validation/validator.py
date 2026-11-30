"""Validation entry points: safe parse, detect parts, run XSD checks, then semantic checks."""

from __future__ import annotations

import os
from pathlib import Path

from lxml import etree

from isorailkit.errors import SchemaLoadError, XmlParseError
from isorailkit.models import (
    IssueCode,
    MessagePart,
    Severity,
    ValidationIssue,
    ValidationResult,
)
from isorailkit.parser.detect import find_parts, readable_xpath
from isorailkit.parser.xml_loader import parse_xml
from isorailkit.schemas.registry import SchemaRegistry, family_of, resolve_registry
from isorailkit.validation.error_mapping import map_schema_errors
from isorailkit.validation.semantic import check_semantics

__all__ = ["schema_load_issue", "validate", "validate_file", "validate_tree"]


def _error(
    code: IssueCode,
    message: str,
    hint: str,
    *,
    line: int | None = None,
    xpath: str | None = None,
    part: str | None = None,
) -> ValidationIssue:
    return ValidationIssue(
        code=code,
        severity=Severity.ERROR,
        xpath=xpath,
        line=line,
        message=message,
        remediation_hint=hint,
        part=part,
    )


_SUPPLY_HINT = (
    "Supply the {id} XSD yourself with 'isorailkit validate --schema-path <file-or-dir>' "
    "(or the ISORAILKIT_SCHEMA_PATH environment variable, or SchemaRegistry in Python)."
)


def _unsupported(part: MessagePart, registry: SchemaRegistry) -> ValidationIssue:
    versions = registry.family_versions(part.message_id)
    supply = _SUPPLY_HINT.format(id=part.message_id)
    if versions:
        hint = (
            f"{supply} Available {family_of(part.message_id)} versions: "
            f"{', '.join(versions)}; you can also convert the message to one of them."
        )
    else:
        hint = f"{supply} Run 'isorailkit schemas' to list the available message types."
    return _error(
        IssueCode.MESSAGE_UNSUPPORTED,
        f"No schema available for {part.message_id}; the message could not be validated.",
        hint,
        line=part.line,
        xpath=part.xpath,
        part=part.message_id,
    )


def schema_load_issue(exc: SchemaLoadError, *, part: str | None = None) -> ValidationIssue:
    """Turn a :class:`SchemaLoadError` into a structured ``SCHEMA_*`` issue."""
    code = IssueCode(exc.code)
    if code is IssueCode.SCHEMA_UNREADABLE:
        hint = (
            "Check that the schema path exists and is readable. Pass an .xsd file or a "
            "directory of .xsd files."
        )
    else:
        hint = (
            "Use an XML Schema whose targetNamespace is "
            "urn:iso:std:iso:20022:tech:xsd:<message id> and that declares a global Document "
            "or AppHdr element. Keep xs:include/xs:import targets as local files inside the "
            "supplied directory, without a DOCTYPE."
        )
    return _error(code, exc.message, hint, part=part)


def _validate_part(
    part: MessagePart,
    element: etree._Element,
    registry: SchemaRegistry,
    *,
    semantic: bool,
) -> list[ValidationIssue]:
    if not part.supported:
        return [_unsupported(part, registry)]
    try:
        schema = registry.get_schema(part.message_id)
    except SchemaLoadError as exc:
        return [schema_load_issue(exc, part=part.message_id)]
    if schema.validate(element):
        return check_semantics(element, part=part.message_id) if semantic else []
    return map_schema_errors(
        schema.error_log,
        element,
        part=part.message_id,
        declared_names=registry.declared_element_names(part.message_id),
        type_bases=registry.simple_type_bases(part.message_id),
    )


def _forced_targets(
    tree: etree._ElementTree,
    found: list[tuple[MessagePart, etree._Element]],
    message_type: str,
    registry: SchemaRegistry,
) -> list[tuple[MessagePart, etree._Element]]:
    """Re-target parts when the caller forces a schema with ``message_type``."""
    supported = message_type in registry
    info = registry.get_info(message_type) if supported else None
    root_name = info.root_element if info is not None else "Document"
    source = info.source if info is not None else None
    targets: list[tuple[MessagePart, etree._Element]] = []
    for part, el in found:
        if part.root_element == root_name:
            part = part.model_copy(
                update={
                    "message_id": message_type,
                    "supported": supported,
                    "schema_source": source,
                }
            )
        targets.append((part, el))
    if not any(p.message_id == message_type for p, _ in targets):
        root = tree.getroot()
        qname = etree.QName(root)
        targets = [
            (
                MessagePart(
                    message_id=message_type,
                    namespace=qname.namespace or "",
                    root_element=qname.localname,
                    xpath=readable_xpath(root),
                    line=root.sourceline,
                    supported=supported,
                    schema_source=source,
                ),
                root,
            )
        ]
    return targets


def validate_tree(
    tree: etree._ElementTree,
    *,
    message_type: str | None = None,
    semantic: bool = True,
    source: str | None = None,
    schemas: SchemaRegistry | None = None,
) -> ValidationResult:
    """Validate an already safely parsed tree (see :func:`validate`)."""
    registry = resolve_registry(schemas)
    found = find_parts(tree, schemas=registry)
    if message_type is not None:
        found = _forced_targets(tree, found, message_type, registry)
    if not found:
        root = tree.getroot()
        qname = etree.QName(root)
        ns = f" in namespace '{qname.namespace}'" if qname.namespace else " with no namespace"
        return ValidationResult.from_issues(
            [
                _error(
                    IssueCode.MESSAGE_NOT_ISO20022,
                    f"No ISO 20022 message found: the root element is <{qname.localname}>{ns}.",
                    "An ISO 20022 message has a <Document> (or <AppHdr>) element in a namespace "
                    "like urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08. Check the root "
                    "element and its xmlns declaration, or pass an explicit message type.",
                    line=root.sourceline,
                    xpath=readable_xpath(root),
                )
            ],
            source=source,
        )
    issues: list[ValidationIssue] = []
    for part, element in found:
        issues.extend(_validate_part(part, element, registry, semantic=semantic))
    return ValidationResult.from_issues(issues, parts=[p for p, _ in found], source=source)


def validate(
    xml: bytes | str,
    *,
    message_type: str | None = None,
    semantic: bool = True,
    source: str | None = None,
    schemas: SchemaRegistry | None = None,
) -> ValidationResult:
    """Validate an ISO 20022 message against its XSD, then semantically.

    Every ``Document``/``AppHdr`` part is validated against the XSD matching its namespace,
    including parts wrapped in a non-ISO envelope. By default only the bundled base schemas
    are used; pass ``schemas`` to validate with XSDs you supply yourself. Parts that pass
    the XSD then go through identifier and currency checks (IBAN, BIC, LEI, UETR, ISO 4217
    precision).

    This function never raises for bad input. Problems are reported in the returned
    result, whose ``status`` is ``valid``, ``invalid`` (schema or semantic errors) or
    ``error`` (malformed XML, forbidden DTD, unknown message type or no schema for it, or
    an external schema that fails to compile).

    Args:
        xml: The document, as ``bytes`` (preferred) or ``str``.
        message_type: Force a schema by message identifier (e.g. ``"pacs.008.001.08"``)
            for the ``Document`` part instead of detecting it from the namespace.
        semantic: Set to ``False`` to skip the identifier and currency checks.
        source: Optional label, such as a file name, copied into the result.
        schemas: A :class:`~isorailkit.schemas.registry.SchemaRegistry` with your own XSDs
            (they override bundled ones with the same identifier). Defaults to the bundled
            base schemas only.

    Returns:
        A :class:`~isorailkit.models.ValidationResult`.
    """
    try:
        tree = parse_xml(xml)
    except XmlParseError as exc:
        code = IssueCode(exc.code)
        hint = (
            "Remove the <!DOCTYPE ...> declaration; ISO 20022 messages must not contain DTDs "
            "or entity declarations."
            if code is IssueCode.XML_DTD_FORBIDDEN
            else "Fix the XML syntax at the reported line (unclosed or mismatched tags, "
            "unescaped '&' or '<', or wrong encoding)."
        )
        return ValidationResult.from_issues(
            [_error(code, exc.message, hint, line=exc.line)], source=source
        )
    return validate_tree(
        tree, message_type=message_type, semantic=semantic, source=source, schemas=schemas
    )


def validate_file(
    path: str | os.PathLike[str],
    *,
    message_type: str | None = None,
    semantic: bool = True,
    schemas: SchemaRegistry | None = None,
) -> ValidationResult:
    """Read a file and :func:`validate` it (see :func:`validate` for the arguments).

    Never raises for a missing or unreadable file; it returns status ``error`` with a
    ``FILE_UNREADABLE`` issue instead.
    """
    p = Path(path)
    try:
        data = p.read_bytes()
    except OSError as exc:
        reason = exc.strerror or exc.__class__.__name__
        return ValidationResult.from_issues(
            [
                _error(
                    IssueCode.FILE_UNREADABLE,
                    f"Cannot read '{p}': {reason}.",
                    "Check that the path is correct and that the file is readable.",
                )
            ],
            source=str(p),
        )
    return validate(
        data, message_type=message_type, semantic=semantic, source=str(p), schemas=schemas
    )
