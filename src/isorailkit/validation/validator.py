"""Validation entry points: safe parse, detect parts, run XSD checks, then semantic checks."""

from __future__ import annotations

import os
from pathlib import Path

from lxml import etree

from isorailkit.errors import XmlParseError
from isorailkit.models import (
    IssueCode,
    MessagePart,
    Severity,
    ValidationIssue,
    ValidationResult,
)
from isorailkit.parser.detect import find_parts, readable_xpath
from isorailkit.parser.xml_loader import parse_xml
from isorailkit.schemas.registry import (
    declared_element_names,
    family_of,
    family_versions,
    get_schema,
    get_schema_info,
    is_bundled,
    simple_type_bases,
)
from isorailkit.validation.error_mapping import map_schema_errors
from isorailkit.validation.semantic import check_semantics

__all__ = ["validate", "validate_file", "validate_tree"]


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


def _unsupported(part: MessagePart) -> ValidationIssue:
    versions = family_versions(part.message_id)
    if versions:
        hint = (
            f"isorailkit bundles these {family_of(part.message_id)} versions: "
            f"{', '.join(versions)}. Convert the message to one of them, or validate with a "
            "toolkit that has this version's schema."
        )
    else:
        hint = (
            "This message type is not bundled. Run 'isorailkit schemas' to list supported "
            "message types."
        )
    return _error(
        IssueCode.MESSAGE_UNSUPPORTED,
        f"No bundled base schema for {part.message_id}; the message could not be validated.",
        hint,
        line=part.line,
        xpath=part.xpath,
        part=part.message_id,
    )


def _validate_part(
    part: MessagePart, element: etree._Element, *, semantic: bool
) -> list[ValidationIssue]:
    if not part.supported:
        return [_unsupported(part)]
    schema = get_schema(part.message_id)
    if schema.validate(element):
        return check_semantics(element, part=part.message_id) if semantic else []
    return map_schema_errors(
        schema.error_log,
        element,
        part=part.message_id,
        declared_names=declared_element_names(part.message_id),
        type_bases=simple_type_bases(part.message_id),
    )


def _forced_targets(
    tree: etree._ElementTree,
    found: list[tuple[MessagePart, etree._Element]],
    message_type: str,
) -> list[tuple[MessagePart, etree._Element]]:
    """Re-target parts when the caller forces a schema with ``message_type``."""
    supported = is_bundled(message_type)
    root_name = get_schema_info(message_type).root_element if supported else "Document"
    targets: list[tuple[MessagePart, etree._Element]] = []
    for part, el in found:
        if part.root_element == root_name:
            part = part.model_copy(update={"message_id": message_type, "supported": supported})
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
) -> ValidationResult:
    """Validate an already safely parsed tree (see :func:`validate`)."""
    found = find_parts(tree)
    if message_type is not None:
        found = _forced_targets(tree, found, message_type)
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
        issues.extend(_validate_part(part, element, semantic=semantic))
    return ValidationResult.from_issues(issues, parts=[p for p, _ in found], source=source)


def validate(
    xml: bytes | str,
    *,
    message_type: str | None = None,
    semantic: bool = True,
    source: str | None = None,
) -> ValidationResult:
    """Validate an ISO 20022 message against its bundled base XSD, then semantically.

    Every ``Document``/``AppHdr`` part is validated against the XSD matching its namespace,
    including parts wrapped in a non-ISO envelope. Parts that pass the XSD then go through
    identifier and currency checks (IBAN, BIC, LEI, UETR, ISO 4217 precision).

    This function never raises for bad input. Problems are reported in the returned
    result, whose ``status`` is ``valid``, ``invalid`` (schema or semantic errors) or
    ``error`` (malformed XML, forbidden DTD, unknown or unbundled message type).

    Args:
        xml: The document, as ``bytes`` (preferred) or ``str``.
        message_type: Force a bundled schema (e.g. ``"pacs.008.001.08"``) for the
            ``Document`` part instead of detecting it from the namespace.
        semantic: Set to ``False`` to skip the identifier and currency checks.
        source: Optional label, such as a file name, copied into the result.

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
    return validate_tree(tree, message_type=message_type, semantic=semantic, source=source)


def validate_file(
    path: str | os.PathLike[str],
    *,
    message_type: str | None = None,
    semantic: bool = True,
) -> ValidationResult:
    """Read a file and :func:`validate` it.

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
    return validate(data, message_type=message_type, semantic=semantic, source=str(p))
