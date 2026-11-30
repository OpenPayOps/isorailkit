"""Message-part detection, including envelopes and unsupported versions."""

from __future__ import annotations

from isorailkit import detect_message_types, validate
from tests.conftest import read_valid


def _body(message_id: str) -> str:
    return read_valid(message_id).split("\n", 1)[1]


def test_bare_document() -> None:
    parts = detect_message_types(read_valid("pacs.008.001.08"))
    assert [(p.message_id, p.root_element, p.xpath, p.line) for p in parts] == [
        ("pacs.008.001.08", "Document", "/Document", 2)
    ]


def test_bare_app_header() -> None:
    parts = detect_message_types(read_valid("head.001.001.02"))
    assert [(p.message_id, p.root_element) for p in parts] == [("head.001.001.02", "AppHdr")]


def test_envelope_with_header_and_document() -> None:
    xml = (
        '<?xml version="1.0" encoding="UTF-8"?>\n<Envelope xmlns="urn:example:envelope">\n'
        + _body("head.001.001.02")
        + _body("pacs.008.001.08")
        + "</Envelope>\n"
    )
    parts = detect_message_types(xml)
    assert [(p.message_id, p.xpath) for p in parts] == [
        ("head.001.001.02", "/Envelope/AppHdr"),
        ("pacs.008.001.08", "/Envelope/Document"),
    ]
    result = validate(xml)
    assert result.status == "valid", result.issues


def test_envelope_error_has_absolute_xpath_and_line() -> None:
    body = _body("pacs.008.001.08").replace("<ChrgBr>SHAR</ChrgBr>", "<ChrgBr>NOPE</ChrgBr>")
    xml = "<Envelope>\n" + _body("head.001.001.02") + body + "</Envelope>\n"
    result = validate(xml)
    assert result.status == "invalid"
    (issue,) = result.issues
    assert issue.xpath == "/Envelope/Document/FIToFICstmrCdtTrf/CdtTrfTxInf/ChrgBr"
    assert issue.part == "pacs.008.001.08"
    assert issue.line is not None
    assert xml.split("\n")[issue.line - 1].strip() == "<ChrgBr>NOPE</ChrgBr>"


def test_unbundled_version_is_an_input_error() -> None:
    xml = read_valid("pacs.008.001.08").replace("pacs.008.001.08", "pacs.008.001.10")
    (part,) = detect_message_types(xml)
    assert part.message_id == "pacs.008.001.10"
    assert not part.supported
    result = validate(xml)
    assert result.status == "error"
    (issue,) = result.issues
    assert issue.code.value == "MESSAGE_UNSUPPORTED"
    assert "pacs.008.001.08" in issue.remediation_hint
    assert "pacs.008.001.14" in issue.remediation_hint


def test_unknown_family_hint() -> None:
    xml = read_valid("pacs.008.001.08").replace("pacs.008.001.08", "acmt.023.001.03")
    result = validate(xml)
    assert result.status == "error"
    assert "isorailkit schemas" in result.issues[0].remediation_hint


def test_non_iso_document() -> None:
    result = validate(b"<Invoice xmlns='urn:example'><Id>1</Id></Invoice>")
    assert result.status == "error"
    (issue,) = result.issues
    assert issue.code.value == "MESSAGE_NOT_ISO20022"
    assert "<Invoice>" in issue.message
    assert detect_message_types(b"<Invoice/>") == []


def test_forced_message_type() -> None:
    # A Document with a wrong namespace can still be validated against a forced schema
    xml = read_valid("pacs.008.001.08")
    result = validate(xml, message_type="pacs.008.001.08")
    assert result.status == "valid"
    forced = validate(xml, message_type="pacs.009.001.08")
    assert forced.status == "invalid"
    assert forced.parts[0].message_id == "pacs.009.001.08"
    unknown = validate(xml, message_type="pacs.008.001.99")
    assert unknown.status == "error"
    assert unknown.issues[0].code.value == "MESSAGE_UNSUPPORTED"


def test_forced_message_type_on_non_iso_root() -> None:
    xml = read_valid("pacs.008.001.08").replace(
        'xmlns="urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08"', 'xmlns="urn:example"'
    )
    result = validate(xml, message_type="pacs.008.001.08")
    assert result.status == "invalid"
    assert result.issues[0].code.value == "XSD_UNEXPECTED_ELEMENT"
    assert "namespace" in result.issues[0].remediation_hint
