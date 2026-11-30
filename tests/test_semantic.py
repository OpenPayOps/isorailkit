"""Semantic (identifier and currency) checks on schema-valid messages."""

from __future__ import annotations

from pathlib import Path

import pytest

from isorailkit import IssueCode, Severity, validate, validate_file
from tests.conftest import VALID, line_of, read_valid

TX = "/Document/FIToFICstmrCdtTrf/CdtTrfTxInf"


def test_iban_checksum_failure_has_location(pacs008: str) -> None:
    xml = pacs008.replace("DE89370400440532013000", "DE89370400440532013001", 1)
    result = validate(xml)
    assert result.status == "invalid"
    (issue,) = result.issues
    assert issue.code is IssueCode.IBAN_CHECKSUM
    assert issue.xpath == f"{TX}/DbtrAcct/Id/IBAN"
    assert issue.line == line_of(xml, "DE89370400440532013001")
    assert issue.part == "pacs.008.001.08"
    assert "transposed" in issue.remediation_hint


def test_currency_precision_on_amount(pacs008: str) -> None:
    xml = pacs008.replace('Ccy="EUR">100.00<', 'Ccy="JPY">100.50<')
    (issue,) = validate(xml).issues
    assert issue.code is IssueCode.AMOUNT_PRECISION
    assert issue.xpath == f"{TX}/IntrBkSttlmAmt"


def test_trailing_zero_amount_is_only_a_warning(pacs008: str) -> None:
    xml = pacs008.replace('Ccy="EUR">100.00<', 'Ccy="EUR">100.000<')
    result = validate(xml)
    assert result.status == "valid"
    assert result.valid
    (issue,) = result.warnings
    assert issue.severity is Severity.WARNING


def test_unknown_currency_code(pacs008: str) -> None:
    xml = pacs008.replace('Ccy="EUR">100.00<', 'Ccy="ABC">100.00<')
    (issue,) = validate(xml).issues
    assert issue.code is IssueCode.CURRENCY_UNKNOWN
    assert issue.xpath == f"{TX}/IntrBkSttlmAmt"


def test_bic_country_check(pacs008: str) -> None:
    xml = pacs008.replace("<BICFI>TESTDEFFXXX</BICFI>", "<BICFI>TESTZZFFXXX</BICFI>", 1)
    (issue,) = validate(xml).issues
    assert issue.code is IssueCode.BIC_COUNTRY
    assert issue.xpath == "/Document/FIToFICstmrCdtTrf/GrpHdr/InstgAgt/FinInstnId/BICFI"


@pytest.mark.parametrize(
    ("lei", "issues"), [("5299000J2N45DDNE4Y28", []), ("5299000J2N45DDNE4Y29", ["LEI_CHECKSUM"])]
)
def test_lei_in_financial_institution(pacs008: str, lei: str, issues: list[str]) -> None:
    old = "<DbtrAgt>\n        <FinInstnId>\n          <BICFI>TESTDEFFXXX</BICFI>"
    assert old in pacs008
    xml = pacs008.replace(old, old + f"\n          <LEI>{lei}</LEI>")
    result = validate(xml)
    assert [i.code.value for i in result.issues] == issues
    if issues:
        assert result.issues[0].xpath == f"{TX}/DbtrAgt/FinInstnId/LEI"


def test_messages_other_than_pacs008_get_semantic_checks() -> None:
    xml = read_valid("camt.053.001.08").replace("DE89370400440532013000", "DE00370400440532013000")
    (issue,) = validate(xml).issues
    assert issue.code is IssueCode.IBAN_CHECKSUM
    assert issue.part == "camt.053.001.08"


def test_semantic_can_be_disabled(pacs008: str) -> None:
    xml = pacs008.replace("DE89370400440532013000", "DE89370400440532013001", 1)
    assert validate(xml, semantic=False).status == "valid"


@pytest.mark.parametrize("path", sorted(VALID.glob("*.xml")), ids=lambda p: p.stem)
def test_valid_fixtures_pass_semantic_checks(path: Path) -> None:
    assert validate_file(path).issues == []


def test_missing_file() -> None:
    result = validate_file(VALID / "does-not-exist.xml")
    assert result.status == "error"
    (issue,) = result.issues
    assert issue.code is IssueCode.FILE_UNREADABLE
    assert result.source and result.source.endswith("does-not-exist.xml")


def test_result_json_round_trip(pacs008: str) -> None:
    from isorailkit import ValidationResult

    xml = pacs008.replace("<ChrgBr>SHAR</ChrgBr>", "<ChrgBr>X</ChrgBr>")
    result = validate(xml)
    data = result.model_dump_json()
    again = ValidationResult.model_validate_json(data)
    assert again.status == result.status
    assert again.issues == result.issues
    assert again == result
