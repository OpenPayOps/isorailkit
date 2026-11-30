"""isorailkit: an independent developer toolkit derived from the ISO 20022 financial
messaging standard.

It provides stateless, offline building blocks:

* hardened XML parsing (:func:`parse_xml`, :func:`create_safe_parser`)
* validation against the bundled base ISO 20022 XSDs, or against XSDs you supply at
  runtime (:class:`SchemaRegistry`), with plain-English issues (:func:`validate`,
  :func:`validate_file`)
* pure-Python identifier checks (IBAN, BIC, LEI, UETR, ISO 4217 precision)
* MT103 to ``pacs.008.001.08`` translation (:func:`translate_mt103`)

isorailkit is not affiliated with or endorsed by ISO or SWIFT.

Everything listed in ``__all__`` is part of the public, semantically versioned API.
"""

from isorailkit.errors import (
    IsorailkitError,
    MT103ParseError,
    SchemaLoadError,
    SchemaNotFoundError,
    XmlParseError,
)
from isorailkit.models import (
    IssueCode,
    MessagePart,
    SchemaInfo,
    Severity,
    TranslationResult,
    ValidationIssue,
    ValidationResult,
)
from isorailkit.parser.detect import detect_message_types
from isorailkit.parser.xml_loader import create_safe_parser, parse_xml
from isorailkit.schemas.registry import SchemaRegistry, list_schemas
from isorailkit.translate.mt103_to_pacs008 import translate_mt103
from isorailkit.validation.identifiers import (
    is_valid_bic,
    is_valid_iban,
    is_valid_lei,
    is_valid_uetr,
    validate_amount,
    validate_bic,
    validate_currency,
    validate_iban,
    validate_lei,
    validate_uetr,
)
from isorailkit.validation.validator import validate, validate_file

__version__ = "0.1.0"

__all__ = [
    "IsorailkitError",
    "IssueCode",
    "MT103ParseError",
    "MessagePart",
    "SchemaInfo",
    "SchemaLoadError",
    "SchemaNotFoundError",
    "SchemaRegistry",
    "Severity",
    "TranslationResult",
    "ValidationIssue",
    "ValidationResult",
    "XmlParseError",
    "__version__",
    "create_safe_parser",
    "detect_message_types",
    "is_valid_bic",
    "is_valid_iban",
    "is_valid_lei",
    "is_valid_uetr",
    "list_schemas",
    "parse_xml",
    "translate_mt103",
    "validate",
    "validate_amount",
    "validate_bic",
    "validate_currency",
    "validate_file",
    "validate_iban",
    "validate_lei",
    "validate_uetr",
]
