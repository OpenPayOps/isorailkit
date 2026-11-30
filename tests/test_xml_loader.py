"""Security tests for the hardened XML loader (XXE, DTD, entity expansion)."""

from __future__ import annotations

from pathlib import Path

import pytest
from lxml import etree

from isorailkit import XmlParseError, create_safe_parser, parse_xml, validate
from isorailkit.parser.xml_loader import _ExternalLoadBlockedError

XXE_FILE = (
    b'<?xml version="1.0"?>\n<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>\n<r>&x;</r>'
)
XXE_PARAMETER_ENTITY = (
    b'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY % p SYSTEM "file:///etc/passwd"> %p;]><r/>'
)
EXTERNAL_DTD = b'<?xml version="1.0"?><!DOCTYPE r SYSTEM "http://example.invalid/x.dtd"><r/>'
BILLION_LAUGHS = (
    b'<?xml version="1.0"?><!DOCTYPE r ['
    b'<!ENTITY a "aaaaaaaaaa">'
    b'<!ENTITY b "&a;&a;&a;&a;&a;&a;&a;&a;&a;&a;">'
    b'<!ENTITY c "&b;&b;&b;&b;&b;&b;&b;&b;&b;&b;">'
    b'<!ENTITY d "&c;&c;&c;&c;&c;&c;&c;&c;&c;&c;">'
    b"]><r>&d;</r>"
)
DOCTYPE_ONLY = b"<!DOCTYPE r><r/>"
DOCTYPE_AFTER_COMMENT = b'<?xml version="1.0"?><!-- c --><?pi x?>\n<!doctype r><r/>'

ATTACKS = {
    "xxe_file": XXE_FILE,
    "xxe_parameter_entity": XXE_PARAMETER_ENTITY,
    "external_dtd": EXTERNAL_DTD,
    "billion_laughs": BILLION_LAUGHS,
    "doctype_only": DOCTYPE_ONLY,
    "doctype_after_comment": DOCTYPE_AFTER_COMMENT,
    "xxe_utf16": XXE_FILE.decode().replace('1.0"?>', '1.0" encoding="UTF-16"?>').encode("utf-16"),
    "xxe_utf8_bom": b"\xef\xbb\xbf" + XXE_FILE,
}


@pytest.mark.parametrize("payload", ATTACKS.values(), ids=ATTACKS.keys())
def test_dtd_payloads_are_rejected(payload: bytes) -> None:
    with pytest.raises(XmlParseError) as info:
        parse_xml(payload)
    assert info.value.code == "XML_DTD_FORBIDDEN"
    assert "root:" not in info.value.message  # no /etc/passwd content leaks


@pytest.mark.parametrize("payload", ATTACKS.values(), ids=ATTACKS.keys())
def test_validate_reports_dtd_as_input_error(payload: bytes) -> None:
    result = validate(payload)
    assert result.status == "error"
    assert [i.code.value for i in result.issues] == ["XML_DTD_FORBIDDEN"]
    assert "root:" not in result.model_dump_json()


def test_str_input_with_dtd_is_rejected() -> None:
    with pytest.raises(XmlParseError):
        parse_xml(XXE_FILE.decode())


def test_xxe_line_number_reported() -> None:
    with pytest.raises(XmlParseError) as info:
        parse_xml(XXE_FILE)
    assert info.value.line == 2


def test_safe_parser_alone_never_reads_external_entities(tmp_path: Path) -> None:
    """Even without the DOCTYPE pre-check, the parser itself never reads external entities.

    Whether libxml2 asks to load an external parameter entity at all depends on its build:
    the Linux and macOS lxml wheels do (and the deny-all resolver must block it), the Windows
    wheel does not (so nothing is read). The test therefore asserts the outcome, using a real
    file so that a leak would be visible on every platform: when the file is read, the
    entity it declares shows up in the internal DTD.
    """
    root = etree.fromstring(XXE_FILE, create_safe_parser())
    assert "root:" not in etree.tostring(root, encoding="unicode")

    secret = tmp_path / "secret.ent"
    secret.write_text('<!ENTITY injected "TOP-SECRET">', encoding="utf-8")
    # No reference to &injected; in the body: libxml2 builds differ on whether an undefined
    # entity is an error, and the test must only observe whether the file was loaded.
    payload = (
        f'<?xml version="1.0"?><!DOCTYPE r [<!ENTITY % p SYSTEM "{secret.as_uri()}"> %p;]><r/>'
    ).encode()
    try:
        tree = etree.fromstring(payload, create_safe_parser()).getroottree()
    except _ExternalLoadBlockedError:  # the load was attempted and refused
        return
    dtd = tree.docinfo.internalDTD
    assert dtd is not None
    assert "injected" not in {entity.name for entity in dtd.iterentities()}


def test_safe_parser_options() -> None:
    parser = create_safe_parser()
    assert create_safe_parser() is not parser  # fresh parser per call
    # resolve_entities=False keeps entity references unexpanded
    root = etree.fromstring(b"<r>&amp;</r>", parser)
    assert root.text == "&"


def test_doctype_text_inside_cdata_is_not_a_false_positive() -> None:
    tree = parse_xml(b"<r><![CDATA[<!DOCTYPE x>]]></r>")
    assert tree.getroot().text == "<!DOCTYPE x>"


def test_xinclude_is_not_processed() -> None:
    xml = (
        b'<r xmlns:xi="http://www.w3.org/2001/XInclude">'
        b'<xi:include href="file:///etc/passwd" parse="text"/></r>'
    )
    tree = parse_xml(xml)
    assert "root:" not in etree.tostring(tree, encoding="unicode")


@pytest.mark.parametrize(
    ("payload", "line"),
    [
        (b"<r>\n<a></r>", 2),
        (b"<r>&undefined;</r>", 1),
        (b"not xml at all", 1),
        (b"<r>\n\n<unclosed>", 3),
    ],
)
def test_malformed_xml(payload: bytes, line: int) -> None:
    with pytest.raises(XmlParseError) as info:
        parse_xml(payload)
    assert info.value.code == "XML_MALFORMED"
    assert info.value.line == line
    assert "lxml" not in info.value.message


def test_empty_input() -> None:
    with pytest.raises(XmlParseError) as info:
        parse_xml(b"   \n")
    assert info.value.code == "XML_MALFORMED"


def test_str_with_encoding_declaration_is_accepted() -> None:
    tree = parse_xml('<?xml version="1.0" encoding="UTF-8"?><r>é</r>')
    assert tree.getroot().text == "é"


def test_line_numbers_preserved() -> None:
    tree = parse_xml(b"<r>\n  <a/>\n  <b/>\n</r>")
    assert [el.sourceline for el in tree.getroot()] == [2, 3]
