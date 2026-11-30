"""Structured result models (part of the public SemVer contract)."""

from __future__ import annotations

from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, computed_field, model_validator

__all__ = [
    "IssueCode",
    "MessagePart",
    "SchemaInfo",
    "Severity",
    "Status",
    "TranslationResult",
    "ValidationIssue",
    "ValidationResult",
]

Status = Literal["valid", "invalid", "error"]


class Severity(StrEnum):
    """How serious a :class:`ValidationIssue` is."""

    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


class IssueCode(StrEnum):
    """Stable, documented issue codes. New codes may be added in minor releases."""

    # Input / parsing
    XML_MALFORMED = "XML_MALFORMED"
    XML_DTD_FORBIDDEN = "XML_DTD_FORBIDDEN"
    FILE_UNREADABLE = "FILE_UNREADABLE"
    MESSAGE_NOT_ISO20022 = "MESSAGE_NOT_ISO20022"
    MESSAGE_UNSUPPORTED = "MESSAGE_UNSUPPORTED"
    SCHEMA_UNREADABLE = "SCHEMA_UNREADABLE"
    SCHEMA_INVALID = "SCHEMA_INVALID"
    # XSD
    XSD_MISSING_ELEMENT = "XSD_MISSING_ELEMENT"
    XSD_UNEXPECTED_ELEMENT = "XSD_UNEXPECTED_ELEMENT"
    XSD_PATTERN = "XSD_PATTERN"
    XSD_ENUMERATION = "XSD_ENUMERATION"
    XSD_MAX_LENGTH = "XSD_MAX_LENGTH"
    XSD_MIN_LENGTH = "XSD_MIN_LENGTH"
    XSD_DATATYPE = "XSD_DATATYPE"
    XSD_TOTAL_DIGITS = "XSD_TOTAL_DIGITS"
    XSD_FRACTION_DIGITS = "XSD_FRACTION_DIGITS"
    XSD_RANGE = "XSD_RANGE"
    XSD_MISSING_ATTRIBUTE = "XSD_MISSING_ATTRIBUTE"
    XSD_OTHER = "XSD_OTHER"
    # Semantic / identifiers
    IBAN_FORMAT = "IBAN_FORMAT"
    IBAN_LENGTH = "IBAN_LENGTH"
    IBAN_CHECKSUM = "IBAN_CHECKSUM"
    BIC_FORMAT = "BIC_FORMAT"
    BIC_COUNTRY = "BIC_COUNTRY"
    LEI_FORMAT = "LEI_FORMAT"
    LEI_CHECKSUM = "LEI_CHECKSUM"
    UETR_FORMAT = "UETR_FORMAT"
    CURRENCY_UNKNOWN = "CURRENCY_UNKNOWN"
    AMOUNT_PRECISION = "AMOUNT_PRECISION"
    # MT translation
    MT_PARSE = "MT_PARSE"
    MT_FIELD_UNMAPPED = "MT_FIELD_UNMAPPED"
    MT_FIELD_TRUNCATED = "MT_FIELD_TRUNCATED"
    MT_FIELD_LOSSY = "MT_FIELD_LOSSY"


#: Codes meaning "the input could not be validated" (status ``error``, CLI exit code 2).
INPUT_ERROR_CODES: frozenset[IssueCode] = frozenset(
    {
        IssueCode.XML_MALFORMED,
        IssueCode.XML_DTD_FORBIDDEN,
        IssueCode.FILE_UNREADABLE,
        IssueCode.MESSAGE_NOT_ISO20022,
        IssueCode.MESSAGE_UNSUPPORTED,
        IssueCode.SCHEMA_UNREADABLE,
        IssueCode.SCHEMA_INVALID,
        IssueCode.MT_PARSE,
    }
)


class _Frozen(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


def _drop_computed(data: Any, *keys: str) -> Any:
    """Let models re-parse their own JSON, which includes computed fields."""
    if isinstance(data, dict):
        return {k: v for k, v in data.items() if k not in keys}
    return data


class ValidationIssue(_Frozen):
    """A single, human-readable finding.

    Attributes:
        code: Stable machine-readable code.
        severity: ``error``, ``warning`` or ``info``.
        xpath: Readable location, e.g. ``/Document/FIToFICstmrCdtTrf/GrpHdr/MsgId``.
        line: 1-based source line, when known.
        message: Plain-English description of the problem.
        remediation_hint: Plain-English suggestion for fixing it.
        part: Message identifier of the part the issue belongs to, e.g. ``pacs.008.001.08``.
    """

    code: IssueCode
    severity: Severity
    xpath: str | None = None
    line: int | None = None
    message: str
    remediation_hint: str
    part: str | None = None


class MessagePart(_Frozen):
    """An ISO 20022 element (``Document`` or ``AppHdr``) found in the input.

    Attributes:
        message_id: e.g. ``pacs.008.001.08``.
        namespace: The XML namespace of the root element.
        root_element: ``Document`` or ``AppHdr``.
        xpath: Location of the part within the input.
        line: Source line of the part's root element.
        supported: Whether a schema (bundled or external) is available for this identifier.
        schema_source: ``"bundled"``, or the absolute path of the external XSD used for
            this part. ``None`` when no schema is available.
    """

    message_id: str
    namespace: str
    root_element: str
    xpath: str
    line: int | None = None
    supported: bool
    schema_source: str | None = None


class SchemaInfo(_Frozen):
    """An available XSD: a bundled base schema or one supplied by the user.

    Attributes:
        message_id: e.g. ``pacs.008.001.08``.
        namespace: ``urn:iso:std:iso:20022:tech:xsd:<message_id>``.
        root_element: Global root element declared by the schema.
        filename: File name of the XSD (inside ``isorailkit/schemas/iso20022_base/`` for
            bundled schemas).
        origin: ``"bundled"`` or ``"external"`` (loaded from a user-supplied path).
        path: Absolute path of an external XSD; ``None`` for bundled schemas.
    """

    message_id: str
    namespace: str
    root_element: str
    filename: str
    origin: Literal["bundled", "external"] = "bundled"
    path: str | None = None

    @property
    def source(self) -> str:
        """``"bundled"``, or the absolute path of an external XSD."""
        return self.path if self.origin == "external" and self.path else "bundled"


class ValidationResult(_Frozen):
    """Outcome of validating one input.

    ``status`` maps 1:1 to CLI exit codes: ``valid`` -> 0, ``invalid`` -> 1, ``error`` -> 2.
    Warnings and info issues never make a result invalid.
    """

    status: Status
    parts: list[MessagePart] = []
    issues: list[ValidationIssue] = []
    source: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _ignore_computed(cls, data: Any) -> Any:
        return _drop_computed(data, "valid")

    @computed_field  # type: ignore[prop-decorator]  # pydantic's documented decorator pattern
    @property
    def valid(self) -> bool:
        """``True`` when ``status == "valid"``."""
        return self.status == "valid"

    @property
    def errors(self) -> list[ValidationIssue]:
        """Issues with ``error`` severity."""
        return [i for i in self.issues if i.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[ValidationIssue]:
        """Issues with ``warning`` severity."""
        return [i for i in self.issues if i.severity is Severity.WARNING]

    @classmethod
    def from_issues(
        cls,
        issues: list[ValidationIssue],
        *,
        parts: list[MessagePart] | None = None,
        source: str | None = None,
    ) -> ValidationResult:
        """Build a result, deriving ``status`` from the issues."""
        return cls(status=status_for(issues), parts=parts or [], issues=issues, source=source)


def status_for(issues: list[ValidationIssue]) -> Status:
    """Derive the overall status from a list of issues."""
    errors = [i for i in issues if i.severity is Severity.ERROR]
    if any(i.code in INPUT_ERROR_CODES for i in errors):
        return "error"
    if errors:
        return "invalid"
    return "valid"


class TranslationResult(_Frozen):
    """Outcome of an MT103 to pacs.008.001.08 translation.

    Attributes:
        xml: The generated pacs.008.001.08 document (UTF-8 text with XML declaration), or
            ``None`` if the MT input could not be parsed (status ``error``).
        issues: Translation findings (unmapped, truncated or lossy fields; parse errors).
        validation: Result of validating ``xml`` against the bundled base XSD and the
            semantic checks, or ``None`` when no XML was produced.
    """

    xml: str | None = None
    issues: list[ValidationIssue] = []
    validation: ValidationResult | None = None

    @model_validator(mode="before")
    @classmethod
    def _ignore_computed(cls, data: Any) -> Any:
        return _drop_computed(data, "status")

    @computed_field  # type: ignore[prop-decorator]  # pydantic's documented decorator pattern
    @property
    def status(self) -> Status:
        """Overall status, combining translation issues and output validation."""
        statuses = {status_for(self.issues)}
        statuses.add(self.validation.status if self.validation is not None else "error")
        if "error" in statuses:
            return "error"
        if "invalid" in statuses:
            return "invalid"
        return "valid"
