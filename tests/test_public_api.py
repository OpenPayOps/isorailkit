"""Guard the public SemVer contract exported from ``isorailkit``."""

from __future__ import annotations

import inspect
import tomllib
from importlib.metadata import version
from pathlib import Path

import isorailkit

EXPECTED_ALL = [
    "IsorailkitError",
    "IssueCode",
    "MT103ParseError",
    "MessagePart",
    "SchemaInfo",
    "SchemaNotFoundError",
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


def test_all_snapshot() -> None:
    assert sorted(isorailkit.__all__) == sorted(EXPECTED_ALL)
    for name in isorailkit.__all__:
        assert hasattr(isorailkit, name)


def test_every_export_is_documented() -> None:
    for name in isorailkit.__all__:
        obj = getattr(isorailkit, name)
        if name == "__version__":
            continue
        assert inspect.getdoc(obj), f"{name} needs a docstring"


def test_version_matches_metadata() -> None:
    pyproject = tomllib.loads((Path(__file__).parents[1] / "pyproject.toml").read_text())
    assert isorailkit.__version__ == pyproject["project"]["version"] == version("isorailkit")


def test_key_signatures() -> None:
    sig = inspect.signature(isorailkit.validate)
    assert list(sig.parameters) == ["xml", "message_type", "semantic", "source"]
    sig = inspect.signature(isorailkit.translate_mt103)
    assert list(sig.parameters) == ["mt103", "msg_id", "created_at"]
    assert list(isorailkit.ValidationIssue.model_fields) == [
        "code",
        "severity",
        "xpath",
        "line",
        "message",
        "remediation_hint",
        "part",
    ]


def test_framing_makes_no_endorsement_claim() -> None:
    doc = isorailkit.__doc__ or ""
    assert "independent developer toolkit derived from the ISO 20022" in " ".join(doc.split())
    assert "not affiliated with or endorsed by ISO or SWIFT" in " ".join(doc.split())
