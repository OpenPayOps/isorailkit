"""XSD errors become structured, plain-English ValidationIssues."""

from __future__ import annotations

from pathlib import Path

import pytest

from isorailkit import IssueCode, SchemaRegistry, Severity, ValidationIssue, validate
from tests.conftest import line_of, read_valid

TX = "/Document/FIToFICstmrCdtTrf/CdtTrfTxInf"
GH = "/Document/FIToFICstmrCdtTrf/GrpHdr"

# (id, old, new, expected code, expected xpath, text marking the expected line, hint fragment)
CASES = [
    (
        "pattern",
        "<BICFI>TESTDEFFXXX</BICFI>",
        "<BICFI>testdeff</BICFI>",
        IssueCode.XSD_PATTERN,
        f"{GH}/InstgAgt/FinInstnId/BICFI",
        "<BICFI>testdeff",
        "BIC",
    ),
    (
        "enumeration",
        "<ChrgBr>SHAR</ChrgBr>",
        "<ChrgBr>XXXX</ChrgBr>",
        IssueCode.XSD_ENUMERATION,
        f"{TX}/ChrgBr",
        "<ChrgBr>XXXX",
        "SHAR",
    ),
    (
        "max_length",
        "<MsgId>MSG-20261130-0001</MsgId>",
        "<MsgId>" + "A" * 40 + "</MsgId>",
        IssueCode.XSD_MAX_LENGTH,
        f"{GH}/MsgId",
        "<MsgId>AAAA",
        "35 characters",
    ),
    (
        "min_length",
        "<EndToEndId>E2E-0001</EndToEndId>",
        "<EndToEndId></EndToEndId>",
        IssueCode.XSD_MIN_LENGTH,
        f"{TX}/PmtId/EndToEndId",
        "<EndToEndId></EndToEndId>",
        "at least 1",
    ),
    (
        "missing_element",
        "<NbOfTxs>1</NbOfTxs>",
        "",
        IssueCode.XSD_MISSING_ELEMENT,
        f"{GH}/IntrBkSttlmDt",
        "<IntrBkSttlmDt>",
        "<NbOfTxs>",
    ),
    (
        "unknown_element",
        "<ChrgBr>SHAR</ChrgBr>",
        "<ChrgBr>SHAR</ChrgBr><Foo>1</Foo>",
        IssueCode.XSD_UNEXPECTED_ELEMENT,
        f"{TX}/Foo",
        "<Foo>",
        "spelling",
    ),
    (
        "out_of_order",
        "<NbOfTxs>1</NbOfTxs>",
        "<NbOfTxs>1</NbOfTxs><BtchBookg>true</BtchBookg>",
        IssueCode.XSD_UNEXPECTED_ELEMENT,
        f"{GH}/BtchBookg",
        "<BtchBookg>",
        "element order",
    ),
    (
        "datatype",
        "<CreDtTm>2026-11-30T10:00:00Z</CreDtTm>",
        "<CreDtTm>yesterday</CreDtTm>",
        IssueCode.XSD_DATATYPE,
        f"{GH}/CreDtTm",
        "<CreDtTm>yesterday",
        "ISO 8601",
    ),
    (
        "fraction_digits",
        'Ccy="EUR">100.00<',
        'Ccy="EUR">100.123456<',
        IssueCode.XSD_FRACTION_DIGITS,
        f"{TX}/IntrBkSttlmAmt",
        "100.123456",
        "5 decimal places",
    ),
    (
        "total_digits",
        'Ccy="EUR">100.00<',
        'Ccy="EUR">1234567890123456789<',
        IssueCode.XSD_TOTAL_DIGITS,
        f"{TX}/IntrBkSttlmAmt",
        "1234567890123456789",
        "18 digits",
    ),
    (
        "range",
        'Ccy="EUR">100.00<',
        'Ccy="EUR">-5<',
        IssueCode.XSD_RANGE,
        f"{TX}/IntrBkSttlmAmt",
        ">-5<",
        "non-negative",
    ),
    (
        "missing_attribute",
        '<IntrBkSttlmAmt Ccy="EUR">',
        "<IntrBkSttlmAmt>",
        IssueCode.XSD_MISSING_ATTRIBUTE,
        f"{TX}/IntrBkSttlmAmt",
        "<IntrBkSttlmAmt>",
        'Ccy="EUR"',
    ),
    (
        "attribute_pattern",
        '<IntrBkSttlmAmt Ccy="EUR">',
        '<IntrBkSttlmAmt Ccy="eur">',
        IssueCode.XSD_PATTERN,
        f"{TX}/IntrBkSttlmAmt/@Ccy",
        'Ccy="eur"',
        "ISO 4217",
    ),
    (
        "missing_child",
        "<SttlmInf>\n        <SttlmMtd>INDA</SttlmMtd>\n      </SttlmInf>",
        "<SttlmInf/>",
        IssueCode.XSD_MISSING_ELEMENT,
        f"{GH}/SttlmInf",
        "<SttlmInf/>",
        "<SttlmMtd>",
    ),
    (
        "boolean",
        "<NbOfTxs>1</NbOfTxs>",
        "<BtchBookg>maybe</BtchBookg><NbOfTxs>1</NbOfTxs>",
        IssueCode.XSD_DATATYPE,
        f"{GH}/BtchBookg",
        "<BtchBookg>maybe",
        "true or false",
    ),
    (
        "unknown_attribute",
        '<IntrBkSttlmAmt Ccy="EUR">',
        '<IntrBkSttlmAmt Ccy="EUR" Foo="x">',
        IssueCode.XSD_OTHER,
        f"{TX}/IntrBkSttlmAmt/@Foo",
        'Foo="x"',
        "Remove",
    ),
    (
        "text_in_element_only",
        "<PmtId>",
        "<PmtId>stray text",
        IssueCode.XSD_OTHER,
        f"{TX}/PmtId",
        "<PmtId>stray",
        "child elements",
    ),
]


def _assert_clean(issue: ValidationIssue) -> None:
    assert issue.severity is Severity.ERROR
    assert issue.message and issue.remediation_hint
    for raw in ("{urn:", "Element '", "SCHEMAV", "lxml", "[facet"):
        assert raw not in issue.message
        assert raw not in issue.remediation_hint
    assert issue.part == "pacs.008.001.08"


@pytest.mark.parametrize(
    ("old", "new", "code", "xpath", "marker", "hint"),
    [c[1:] for c in CASES],
    ids=[c[0] for c in CASES],
)
def test_xsd_error_mapping(
    pacs008: str, old: str, new: str, code: IssueCode, xpath: str, marker: str, hint: str
) -> None:
    assert old in pacs008
    xml = pacs008.replace(old, new, 1)
    result = validate(xml)
    assert result.status == "invalid"
    assert result.issues, "expected at least one issue"
    issue = result.issues[0]
    assert issue.code is code, issue
    assert issue.xpath == xpath
    assert issue.line == line_of(xml, marker)
    assert hint in issue.remediation_hint or hint in issue.message
    _assert_clean(issue)


def test_repeated_sibling_gets_positional_xpath(pacs008: str) -> None:
    start = pacs008.index("    <CdtTrfTxInf>")
    end = pacs008.index("</CdtTrfTxInf>") + len("</CdtTrfTxInf>\n")
    tx = pacs008[start:end]
    second = tx.replace("<ChrgBr>SHAR</ChrgBr>", "<ChrgBr>BAD</ChrgBr>")
    xml = pacs008[:end] + second + pacs008[end:]
    result = validate(xml)
    (issue,) = result.issues
    assert issue.xpath == "/Document/FIToFICstmrCdtTrf/CdtTrfTxInf[2]/ChrgBr"
    assert issue.line == line_of(xml, "<ChrgBr>BAD")


def test_multiple_errors_are_all_reported(pacs008: str) -> None:
    xml = pacs008.replace("<ChrgBr>SHAR</ChrgBr>", "<ChrgBr>X</ChrgBr>").replace(
        "<MsgId>MSG-20261130-0001</MsgId>", "<MsgId>" + "B" * 36 + "</MsgId>"
    )
    codes = [i.code for i in validate(xml).issues]
    assert codes == [IssueCode.XSD_MAX_LENGTH, IssueCode.XSD_ENUMERATION]


def test_semantic_checks_skipped_when_xsd_fails(pacs008: str) -> None:
    xml = pacs008.replace("<ChrgBr>SHAR</ChrgBr>", "<ChrgBr>X</ChrgBr>").replace(
        "DE89370400440532013000", "DE89370400440532013001"
    )
    codes = {i.code for i in validate(xml).issues}
    assert codes == {IssueCode.XSD_ENUMERATION}


def test_prefixed_namespace_document(pacs008: str) -> None:
    xml = pacs008.replace('<Document xmlns="', '<doc:Document xmlns:doc="').replace(
        "</Document>", "</doc:Document>"
    )
    # Re-prefix every element so the whole document uses the "doc:" prefix
    import re

    xml = re.sub(r"<(/?)(?!doc:|\?)([A-Za-z])", r"<\1doc:\2", xml)
    assert validate(xml).status == "valid"
    bad = xml.replace("<doc:ChrgBr>SHAR", "<doc:ChrgBr>BAD")
    (issue,) = validate(bad).issues
    assert issue.xpath == f"{TX}/ChrgBr"


# --------------------------------------------------------------------------------------
# ReqdExctnDt: plain ISODate before pain.001.001.08, <Dt>/<DtTm> choice from .08 onwards.
# --------------------------------------------------------------------------------------

PAIN001_V03_NS = "urn:iso:std:iso:20022:tech:xsd:pain.001.001.03"

# Minimal synthetic stand-in for the legacy shape, generated at test time so no unbundled
# schema is committed: ReqdExctnDt is a bare xs:date, not a choice wrapper.
PAIN001_V03_XSD = (
    '<?xml version="1.0"?>\n'
    f'<xs:schema xmlns="{PAIN001_V03_NS}" xmlns:xs="http://www.w3.org/2001/XMLSchema" '
    f'elementFormDefault="qualified" targetNamespace="{PAIN001_V03_NS}">\n'
    '  <xs:element name="Document" type="Document"/>\n'
    '  <xs:complexType name="Document"><xs:sequence>\n'
    '    <xs:element name="ReqdExctnDt" type="ISODate"/>\n'
    "  </xs:sequence></xs:complexType>\n"
    '  <xs:simpleType name="ISODate"><xs:restriction base="xs:date"/></xs:simpleType>\n'
    "</xs:schema>\n"
)


def test_reqd_exctn_dt_hint_for_legacy_plain_date(tmp_path: Path) -> None:
    (tmp_path / "pain.001.001.03.xsd").write_text(PAIN001_V03_XSD, encoding="utf-8")
    xml = (
        f'<Document xmlns="{PAIN001_V03_NS}">\n  <ReqdExctnDt>2026-13-01</ReqdExctnDt>\n</Document>'
    )
    result = validate(xml, schemas=SchemaRegistry([tmp_path]))
    assert result.status == "invalid"
    issue = result.issues[0]
    assert issue.xpath == "/Document/ReqdExctnDt"
    assert issue.line == line_of(xml, "<ReqdExctnDt>")
    assert "YYYY-MM-DD" in issue.remediation_hint
    assert "pain.001.001.08+" in issue.remediation_hint
    assert "Element '" not in issue.message


def test_reqd_exctn_dt_bare_date_in_choice_wrapper() -> None:
    valid = read_valid("pain.001.001.09")
    wrapped = "<ReqdExctnDt>\n        <Dt>2026-11-30</Dt>\n      </ReqdExctnDt>"
    assert wrapped in valid
    xml = valid.replace(wrapped, "<ReqdExctnDt>2026-11-30</ReqdExctnDt>", 1)
    result = validate(xml)
    assert result.status == "invalid"
    issue = result.issues[0]
    assert issue.code is IssueCode.XSD_OTHER
    assert issue.xpath.endswith("/ReqdExctnDt")
    assert issue.line == line_of(xml, "<ReqdExctnDt>")
    assert "<Dt>2026-11-30</Dt>" in issue.remediation_hint
    assert "<DtTm>" in issue.remediation_hint


def test_text_in_element_only_keeps_generic_hint_elsewhere(pacs008: str) -> None:
    xml = pacs008.replace("<PmtId>", "<PmtId>stray text", 1)
    issue = validate(xml).issues[0]
    assert issue.remediation_hint == (
        "Remove the text inside <PmtId> and add the expected child elements."
    )
