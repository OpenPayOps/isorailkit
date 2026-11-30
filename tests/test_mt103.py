"""MT103 to pacs.008.001.08 translation: parser, field-by-field mapping, golden output."""

from __future__ import annotations

from datetime import UTC, datetime

import pytest
from lxml import etree

from isorailkit import IssueCode, MT103ParseError, Severity, TranslationResult, translate_mt103
from isorailkit.translate.mt.parser import parse_mt
from tests.conftest import MT103

NS = {"p": "urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08"}
WHEN = datetime(2026, 11, 30, 10, 0, tzinfo=UTC)
UETR = "eb6305c9-1f7f-49de-aed0-16487c27b42d"
B12 = "{1:F01TESTBEBBAXXX0000000000}{2:I103TESTDEFFXXXXN}"
HEADERS = B12 + "{3:{121:" + UETR + "}}"

BASE_FIELDS = {
    "20": "REF-0001",
    "23B": "CRED",
    "32A": "261130EUR1000,00",
    "50K": "/BE71096123456769\nEXAMPLE ORDERING CUSTOMER\n1 EXAMPLE ROAD",
    "59": "/DE89370400440532013000\nEXAMPLE BENEFICIARY",
    "71A": "SHA",
}
ORDER = [
    "20", "13C", "23B", "23E", "26T", "32A", "33B", "36", "50", "51A", "52", "53", "54", "55",
    "56", "57", "59", "70", "71A", "71F", "71G", "72", "77B", "77T",
]  # fmt: skip


def build(
    overrides: dict[str, str | list[str] | None] | None = None,
    *,
    headers: str | None = HEADERS,
) -> str:
    """Build an MT103 from BASE_FIELDS; ``None`` removes a field, a list repeats it."""
    fields: dict[str, str | list[str]] = dict(BASE_FIELDS)
    for tag, value in (overrides or {}).items():
        for existing in [t for t in fields if t[:2] == tag[:2] and tag[:2] in {"50", "59"}]:
            del fields[existing]
        if value is None:
            fields.pop(tag, None)
        else:
            fields[tag] = value

    def rank(tag: str) -> int:
        for i, key in enumerate(ORDER):
            if tag == key or (len(key) == 2 and tag[:2] == key):
                return i
        return len(ORDER)

    lines: list[str] = []
    for tag in sorted(fields, key=rank):
        values = fields[tag]
        for v in values if isinstance(values, list) else [values]:
            lines.append(f":{tag}:{v}")
    body = "\n".join(lines)
    if headers is None:
        return body
    return f"{headers}{{4:\n{body}\n-}}"


def run(mt: str) -> tuple[TranslationResult, etree._Element]:
    result = translate_mt103(mt, created_at=WHEN)
    assert result.xml is not None
    assert result.validation is not None
    xsd_issues = [i for i in result.validation.issues if i.code.value.startswith("XSD_")]
    assert xsd_issues == [], xsd_issues  # every translation must be schema-valid
    root = etree.fromstring(result.xml.encode())
    return result, root


def text(root: etree._Element, path: str) -> str | None:
    found = root.xpath(path, namespaces=NS)
    assert isinstance(found, list)
    if not found:
        return None
    el = found[0]
    assert isinstance(el, etree._Element)
    return el.text


def texts(root: etree._Element, path: str) -> list[str | None]:
    found = root.xpath(path, namespaces=NS)
    assert isinstance(found, list)
    return [el.text for el in found if isinstance(el, etree._Element)]


TX = "/p:Document/p:FIToFICstmrCdtTrf/p:CdtTrfTxInf"
GH = "/p:Document/p:FIToFICstmrCdtTrf/p:GrpHdr"


def codes(result: TranslationResult) -> list[str]:
    return [i.code.value for i in result.issues]


# --------------------------------------------------------------------------------------
# Parser
# --------------------------------------------------------------------------------------


def test_parse_full_message_blocks() -> None:
    mt = parse_mt((MT103 / "full.txt").read_text())
    assert mt.basic_header == "F01TESTBEBBAXXX0000000000"
    assert mt.application_header == "I103TESTDEFFXXXXU"
    assert mt.user_header["121"] == "eb6305c9-1f7f-49de-aed0-16487c27b42d"
    assert mt.message_type == "103"
    assert mt.trailer == "{CHK:123456789ABC}"
    assert [f.tag for f in mt.get_all("13C")] == ["13C", "13C"]
    f59 = mt.get("59")
    assert f59 is not None and f59.lines[1] == "EXAMPLE BENEFICIARY GMBH"
    assert f59.line == 22


def test_parse_block4_only_and_crlf() -> None:
    mt = parse_mt(build(headers=None).replace("\n", "\r\n"))
    assert mt.basic_header is None and mt.message_type is None
    assert [f.tag for f in mt.fields] == ["20", "23B", "32A", "50K", "59", "71A"]
    f50 = mt.get("50")
    assert f50 is not None and f50.option == "K" and f50.number == "50"
    assert f50.lines == ["/BE71096123456769", "EXAMPLE ORDERING CUSTOMER", "1 EXAMPLE ROAD"]


@pytest.mark.parametrize(
    ("text", "fragment"),
    [
        ("", "empty"),
        ("{1:F01X}{2:I103", "not closed"),
        ("{1:F01X}{2:I103X}", "no text block"),
        ("{1:F01X}garbage{4:\n:20:X\n-}", "outside"),
        ("{1:F01X}{1:F01Y}{4:\n:20:X\n-}", "more than once"),
        ("hello\n:20:X", "before the first field"),
    ],
)
def test_parser_errors(text: str, fragment: str) -> None:
    with pytest.raises(MT103ParseError, match=fragment):
        parse_mt(text)


# --------------------------------------------------------------------------------------
# Golden output
# --------------------------------------------------------------------------------------


def test_full_message_matches_golden_output() -> None:
    result = translate_mt103((MT103 / "full.txt").read_text(), created_at=WHEN)
    assert result.status == "valid"
    assert result.xml == (MT103 / "full.expected.xml").read_text()
    assert {(i.code, i.severity) for i in result.issues} == {
        (IssueCode.MT_FIELD_UNMAPPED, Severity.INFO)
    }


def test_minimal_message() -> None:
    result, root = run(build())
    assert result.status == "valid"
    assert result.issues == []
    assert text(root, f"{GH}/p:MsgId") == "REF-0001"
    assert text(root, f"{GH}/p:CreDtTm") == "2026-11-30T10:00:00+00:00"
    assert text(root, f"{GH}/p:NbOfTxs") == "1"
    assert text(root, f"{GH}/p:SttlmInf/p:SttlmMtd") == "INDA"
    assert text(root, f"{TX}/p:PmtId/p:InstrId") == "REF-0001"
    assert text(root, f"{TX}/p:PmtId/p:EndToEndId") == "NOTPROVIDED"
    assert text(root, f"{TX}/p:PmtId/p:UETR") == "eb6305c9-1f7f-49de-aed0-16487c27b42d"
    assert text(root, f"{TX}/p:IntrBkSttlmAmt") == "1000.00"
    assert root.xpath(f"string({TX}/p:IntrBkSttlmAmt/@Ccy)", namespaces=NS) == "EUR"
    assert text(root, f"{TX}/p:IntrBkSttlmDt") == "2026-11-30"
    assert text(root, f"{TX}/p:ChrgBr") == "SHAR"
    assert text(root, f"{TX}/p:InstgAgt/p:FinInstnId/p:BICFI") == "TESTBEBBXXX"
    assert text(root, f"{TX}/p:InstdAgt/p:FinInstnId/p:BICFI") == "TESTDEFFXXX"
    assert text(root, f"{TX}/p:DbtrAgt/p:FinInstnId/p:BICFI") == "TESTBEBBXXX"
    assert text(root, f"{TX}/p:CdtrAgt/p:FinInstnId/p:BICFI") == "TESTDEFFXXX"
    assert text(root, f"{TX}/p:Dbtr/p:Nm") == "EXAMPLE ORDERING CUSTOMER"
    assert texts(root, f"{TX}/p:Dbtr/p:PstlAdr/p:AdrLine") == ["1 EXAMPLE ROAD"]
    assert text(root, f"{TX}/p:DbtrAcct/p:Id/p:IBAN") == "BE71096123456769"
    assert text(root, f"{TX}/p:CdtrAcct/p:Id/p:IBAN") == "DE89370400440532013000"


def test_msg_id_override_and_naive_datetime() -> None:
    result = translate_mt103(build(), msg_id="CUSTOM-ID", created_at=datetime(2026, 1, 2, 3, 4, 5))
    assert result.xml is not None
    assert "<MsgId>CUSTOM-ID</MsgId>" in result.xml
    assert "<CreDtTm>2026-01-02T03:04:05+00:00</CreDtTm>" in result.xml


def test_default_created_at_is_now() -> None:
    result = translate_mt103(build())
    assert result.status == "valid"


def test_block4_only_reports_unidentified_agents() -> None:
    result, root = run(build(headers=None))
    assert result.status == "valid"
    assert codes(result) == ["MT_FIELD_LOSSY", "MT_FIELD_LOSSY"]
    assert text(root, f"{TX}/p:InstgAgt/p:FinInstnId/p:BICFI") is None
    assert text(root, f"{TX}/p:PmtId/p:UETR") is None


def test_output_message_headers() -> None:
    headers = "{1:F01TESTDEFFAXXX0000000000}{2:O1031200261130TESTBEBBAXXX12345678902611301200U}"
    _, root = run(build(headers=headers))
    assert text(root, f"{TX}/p:InstgAgt/p:FinInstnId/p:BICFI") == "TESTBEBBXXX"
    assert text(root, f"{TX}/p:InstdAgt/p:FinInstnId/p:BICFI") == "TESTDEFFXXX"
    assert text(root, f"{TX}/p:PmtTpInf/p:InstrPrty") == "HIGH"


# --------------------------------------------------------------------------------------
# Field-by-field mappings
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(("mt", "iso"), [("OUR", "DEBT"), ("SHA", "SHAR"), ("BEN", "CRED")])
def test_71a_charge_bearer(mt: str, iso: str) -> None:
    _, root = run(build({"71A": mt}))
    assert text(root, f"{TX}/p:ChrgBr") == iso


def test_71f_and_71g_charges() -> None:
    _, root = run(build({"71A": "BEN", "71F": ["EUR5,00", "EUR2,50"], "71G": "EUR1,00"}))
    assert texts(root, f"{TX}/p:ChrgsInf/p:Amt") == ["5.00", "2.50", "1.00"]
    assert texts(root, f"{TX}/p:ChrgsInf/p:Agt/p:FinInstnId/p:BICFI") == [
        "TESTBEBBXXX",
        "TESTBEBBXXX",
        "TESTDEFFXXX",
    ]


def test_71f_without_headers_is_lossy() -> None:
    result, _ = run(build({"71F": "EUR5,00", "71G": "EUR1,00"}, headers=None))
    assert codes(result).count("MT_FIELD_LOSSY") == 4


def test_33b_and_36() -> None:
    _, root = run(build({"33B": "USD1100,", "36": "0,90909"}))
    assert text(root, f"{TX}/p:InstdAmt") == "1100"
    assert root.xpath(f"string({TX}/p:InstdAmt/@Ccy)", namespaces=NS) == "USD"
    assert text(root, f"{TX}/p:XchgRate") == "0.90909"


def test_32a_amount_precision_is_validated() -> None:
    result, _ = run(build({"32A": "261130JPY1000,5"}))
    assert result.status == "invalid"
    assert result.validation is not None
    assert [i.code.value for i in result.validation.issues] == ["AMOUNT_PRECISION"]


def test_13c_time_indications() -> None:
    _, root = run(
        build(
            {
                "13C": [
                    "/CLSTIME/0915+0100",
                    "/TILTIME/1600+0100",
                    "/FROTIME/0800+0100",
                    "/REJTIME/1700+0100",
                    "/SNDTIME/1100-0500",
                    "/RNCTIME/1200+0000",
                ]
            }
        )
    )
    assert text(root, f"{TX}/p:SttlmTmReq/p:CLSTm") == "09:15:00+01:00"
    assert text(root, f"{TX}/p:SttlmTmReq/p:TillTm") == "16:00:00+01:00"
    assert text(root, f"{TX}/p:SttlmTmReq/p:FrTm") == "08:00:00+01:00"
    assert text(root, f"{TX}/p:SttlmTmReq/p:RjctTm") == "17:00:00+01:00"
    assert text(root, f"{TX}/p:SttlmTmIndctn/p:DbtDtTm") == "2026-11-30T11:00:00-05:00"
    assert text(root, f"{TX}/p:SttlmTmIndctn/p:CdtDtTm") == "2026-11-30T12:00:00+00:00"


def test_13c_unknown_code_and_duplicate() -> None:
    times = ["/ABCTIME/0915+0100", "/CLSTIME/0915+0100", "/CLSTIME/1000+0100"]
    result, _ = run(build({"13C": times}))
    assert codes(result) == ["MT_FIELD_UNMAPPED", "MT_FIELD_LOSSY"]


@pytest.mark.parametrize(
    ("code", "path", "value"),
    [
        ("SPRI", "p:PmtTpInf/p:SvcLvl/p:Prtry", "SPRI"),
        ("SSTD", "p:PmtTpInf/p:SvcLvl/p:Prtry", "SSTD"),
        ("SPAY", "p:PmtTpInf/p:SvcLvl/p:Prtry", "SPAY"),
    ],
)
def test_23b_swiftpay_codes_are_proprietary(code: str, path: str, value: str) -> None:
    result, root = run(build({"23B": code}))
    assert text(root, f"{TX}/{path}") == value
    assert codes(result) == ["MT_FIELD_LOSSY"]


def test_23b_crts_is_flagged() -> None:
    result, root = run(build({"23B": "CRTS"}))
    assert codes(result) == ["MT_FIELD_LOSSY"]
    assert text(root, f"{TX}/p:PmtTpInf/p:SvcLvl/p:Prtry") is None


def test_23e_instruction_codes() -> None:
    result, root = run(
        build(
            {
                "23E": [
                    "CHQB",
                    "HOLD/PASSPORT REQUIRED",
                    "PHON/+32 2 555 0100",
                    "TELE",
                    "TELI/ADVISE",
                    "PHOI",
                    "REPA",
                    "SDVA",
                    "INTC",
                    "CORT",
                ]
            }
        )
    )
    assert texts(root, f"{TX}/p:InstrForCdtrAgt/p:Cd") == ["CHQB", "HOLD"]
    assert texts(root, f"{TX}/p:InstrForCdtrAgt/p:InstrInf") == ["PASSPORT REQUIRED"]
    assert texts(root, f"{TX}/p:InstrForNxtAgt/p:Cd") == ["PHOA", "TELA"]
    assert texts(root, f"{TX}/p:InstrForNxtAgt/p:InstrInf") == [
        "+32 2 555 0100",
        "/TELI/ADVISE",
        "/PHOI",
        "/REPA",
    ]
    assert text(root, f"{TX}/p:PmtTpInf/p:SvcLvl/p:Cd") == "SDVA"
    assert text(root, f"{TX}/p:PmtTpInf/p:CtgyPurp/p:Cd") == "INTC"
    assert codes(result) == ["MT_FIELD_LOSSY"]  # CORT dropped: only one category purpose


def test_23e_info_on_coded_instruction_is_lossy() -> None:
    result, _ = run(build({"23E": "SDVA/TODAY"}))
    assert codes(result) == ["MT_FIELD_LOSSY"]


def test_26t_purpose() -> None:
    _, root = run(build({"26T": "K90"}))
    assert text(root, f"{TX}/p:Purp/p:Prtry") == "K90"


def test_50a_ordering_customer_bic() -> None:
    _, root = run(build({"50A": "/12345678\nTESTUS33XXX"}))
    assert text(root, f"{TX}/p:Dbtr/p:Id/p:OrgId/p:AnyBIC") == "TESTUS33XXX"
    assert text(root, f"{TX}/p:DbtrAcct/p:Id/p:Othr/p:Id") == "12345678"


def test_50f_person_with_birth_details_and_ids() -> None:
    value = "\n".join(
        [
            "CCPT/BE/EH123456",
            "1/JANE",
            "1/EXAMPLE",
            "2/RUE EXEMPLE 1",
            "3/BE/BRUSSELS",
            "4/19800131",
            "5/BE/GHENT",
            "7/BE/12345678",
            "8/90",
        ]
    )
    result, root = run(build({"50F": value}))
    dbtr = f"{TX}/p:Dbtr"
    assert text(root, f"{dbtr}/p:Nm") == "JANE EXAMPLE"
    assert text(root, f"{dbtr}/p:PstlAdr/p:TwnNm") == "BRUSSELS"
    assert text(root, f"{dbtr}/p:PstlAdr/p:Ctry") == "BE"
    prvt = f"{dbtr}/p:Id/p:PrvtId"
    assert text(root, f"{prvt}/p:DtAndPlcOfBirth/p:BirthDt") == "1980-01-31"
    assert text(root, f"{prvt}/p:DtAndPlcOfBirth/p:CityOfBirth") == "GHENT"
    assert text(root, f"{prvt}/p:DtAndPlcOfBirth/p:CtryOfBirth") == "BE"
    assert texts(root, f"{prvt}/p:Othr/p:Id") == ["EH123456", "1234567890"]
    assert texts(root, f"{prvt}/p:Othr/p:SchmeNm/p:Cd") == ["CCPT", "NIDN"]
    assert texts(root, f"{prvt}/p:Othr/p:Issr") == ["BE", "BE"]
    assert text(root, f"{TX}/p:DbtrAcct") is None
    assert result.issues == []


def test_50f_organisation_customer_id() -> None:
    _, root = run(build({"50F": "CUST/DE/REGISTRY/HRB12345\n1/EXAMPLE AG\n3/DE/BERLIN"}))
    org = f"{TX}/p:Dbtr/p:Id/p:OrgId/p:Othr"
    assert text(root, f"{org}/p:Id") == "HRB12345"
    assert text(root, f"{org}/p:SchmeNm/p:Cd") == "CUST"
    assert text(root, f"{org}/p:Issr") == "DE/REGISTRY"


def test_50f_birth_date_without_place_is_lossy() -> None:
    value = "/BE71096123456769\n1/JOHN EXAMPLE\n4/19800131\n6/BE/BANK/C1"
    result, root = run(build({"50F": value}))
    assert "MT_FIELD_LOSSY" in codes(result)
    assert text(root, f"{TX}/p:Dbtr/p:Id/p:PrvtId/p:DtAndPlcOfBirth/p:BirthDt") is None
    assert text(root, f"{TX}/p:Dbtr/p:Id/p:PrvtId/p:Othr/p:SchmeNm/p:Cd") == "CUST"


def test_59a_and_59f_beneficiary() -> None:
    _, root = run(build({"59A": "/DE89370400440532013000\nTESTDEFFXXX"}))
    assert text(root, f"{TX}/p:Cdtr/p:Id/p:OrgId/p:AnyBIC") == "TESTDEFFXXX"
    value = "/DE89370400440532013000\n1/EXAMPLE GMBH\n2/STRASSE 1\n3/DE/BERLIN"
    _, root = run(build({"59F": value}))
    assert text(root, f"{TX}/p:Cdtr/p:Nm") == "EXAMPLE GMBH"
    assert text(root, f"{TX}/p:Cdtr/p:PstlAdr/p:Ctry") == "DE"
    assert texts(root, f"{TX}/p:Cdtr/p:PstlAdr/p:AdrLine") == ["STRASSE 1"]


def test_non_iban_account_uses_other_identification() -> None:
    _, root = run(build({"59": "/123456789\nEXAMPLE BENEFICIARY"}))
    assert text(root, f"{TX}/p:CdtrAcct/p:Id/p:Othr/p:Id") == "123456789"
    assert text(root, f"{TX}/p:CdtrAcct/p:Id/p:IBAN") is None


def test_52a_and_52d_ordering_institution() -> None:
    _, root = run(build({"52A": "/D/987654\nTESTFRPPXXX"}))
    assert text(root, f"{TX}/p:DbtrAgt/p:FinInstnId/p:BICFI") == "TESTFRPPXXX"
    assert text(root, f"{TX}/p:DbtrAgtAcct/p:Id/p:Othr/p:Id") == "987654"
    result, root = run(build({"52D": "//FW021000021\nEXAMPLE BANK\nNEW YORK"}))
    fin = f"{TX}/p:DbtrAgt/p:FinInstnId"
    assert text(root, f"{fin}/p:ClrSysMmbId/p:ClrSysId/p:Cd") == "USABA"
    assert text(root, f"{fin}/p:ClrSysMmbId/p:MmbId") == "021000021"
    assert text(root, f"{fin}/p:Nm") == "EXAMPLE BANK"
    assert texts(root, f"{fin}/p:PstlAdr/p:AdrLine") == ["NEW YORK"]
    assert result.issues == []


def test_unknown_clearing_code_is_proprietary() -> None:
    result, root = run(build({"52D": "//ZZ12345\nEXAMPLE BANK"}))
    assert text(root, f"{TX}/p:DbtrAgt/p:FinInstnId/p:ClrSysMmbId/p:ClrSysId/p:Prtry") == "ZZ"
    assert codes(result) == ["MT_FIELD_LOSSY"]


def test_dc_mark_is_lossy() -> None:
    result, _ = run(build({"52A": "/C/987654\nTESTFRPPXXX"}))
    assert codes(result) == ["MT_FIELD_LOSSY"]


@pytest.mark.parametrize(
    ("fields", "method"),
    [
        ({"53A": "TESTGB2LXXX"}, "COVE"),
        ({"53D": "EXAMPLE CORRESPONDENT\nLONDON"}, "COVE"),
        ({"54A": "TESTDEFFXXX"}, "COVE"),
        ({"55A": "TESTCHZZXXX"}, "COVE"),
        ({"53B": "/C/123456"}, "INGA"),
        ({"53B": "/D/123456"}, "INDA"),
        ({"53B": "/123456"}, "INDA"),
        ({"53B": "LONDON"}, "INDA"),
    ],
)
def test_settlement_method(fields: dict[str, str | list[str] | None], method: str) -> None:
    _, root = run(build(fields))
    assert text(root, f"{GH}/p:SttlmInf/p:SttlmMtd") == method


def test_reimbursement_agents_and_settlement_account() -> None:
    _, root = run(
        build({"53A": "/111\nTESTGB2LXXX", "54B": "/222\nFRANKFURT", "55D": "EXAMPLE BANK\nZURICH"})
    )
    sttl = f"{GH}/p:SttlmInf"
    assert text(root, f"{sttl}/p:InstgRmbrsmntAgt/p:FinInstnId/p:BICFI") == "TESTGB2LXXX"
    assert text(root, f"{sttl}/p:InstgRmbrsmntAgtAcct/p:Id/p:Othr/p:Id") == "111"
    instd = f"{sttl}/p:InstdRmbrsmntAgt/p:FinInstnId"
    assert texts(root, f"{instd}/p:PstlAdr/p:AdrLine") == ["FRANKFURT"]
    assert text(root, f"{sttl}/p:InstdRmbrsmntAgtAcct/p:Id/p:Othr/p:Id") == "222"
    assert text(root, f"{sttl}/p:ThrdRmbrsmntAgt/p:FinInstnId/p:Nm") == "EXAMPLE BANK"
    _, root = run(build({"53B": "/C/123456"}))
    assert text(root, f"{sttl}/p:SttlmAcct/p:Id/p:Othr/p:Id") == "123456"


def test_56_intermediary_options() -> None:
    _, root = run(build({"56A": "/IBK1\nTESTNL2AXXX"}))
    assert text(root, f"{TX}/p:IntrmyAgt1/p:FinInstnId/p:BICFI") == "TESTNL2AXXX"
    assert text(root, f"{TX}/p:IntrmyAgt1Acct/p:Id/p:Othr/p:Id") == "IBK1"
    _, root = run(build({"56C": "//SC123456"}))
    assert text(root, f"{TX}/p:IntrmyAgt1/p:FinInstnId/p:ClrSysMmbId/p:ClrSysId/p:Cd") == "GBDSC"
    _, root = run(build({"56D": "EXAMPLE INTERMEDIARY\nAMSTERDAM"}))
    assert text(root, f"{TX}/p:IntrmyAgt1/p:FinInstnId/p:Nm") == "EXAMPLE INTERMEDIARY"


def test_rt_clearing_code_sets_rtgs_channel() -> None:
    _, root = run(build({"57A": "//RT\nTESTDEFFXXX"}))
    assert text(root, f"{TX}/p:PmtTpInf/p:ClrChanl") == "RTGS"
    assert text(root, f"{TX}/p:CdtrAgt/p:FinInstnId/p:BICFI") == "TESTDEFFXXX"


def test_57_account_with_institution_options() -> None:
    _, root = run(build({"57B": "/ACC1\nMUNICH BRANCH"}))
    assert text(root, f"{TX}/p:CdtrAgt/p:FinInstnId/p:BICFI") == "TESTDEFFXXX"
    assert text(root, f"{TX}/p:CdtrAgt/p:BrnchId/p:Nm") == "MUNICH BRANCH"
    assert text(root, f"{TX}/p:CdtrAgtAcct/p:Id/p:Othr/p:Id") == "ACC1"
    result, root = run(build({"57C": "/ACC2"}))
    assert text(root, f"{TX}/p:CdtrAgtAcct/p:Id/p:Othr/p:Id") == "ACC2"
    assert codes(result) == ["MT_FIELD_LOSSY"]
    _, root = run(build({"57D": "//BL37040044\nEXAMPLE BANK AG"}))
    assert text(root, f"{TX}/p:CdtrAgt/p:FinInstnId/p:ClrSysMmbId/p:ClrSysId/p:Cd") == "DEBLZ"


def test_70_remittance_and_roc_end_to_end_id() -> None:
    _, root = run(build({"70": "/ROC/E2E-123/INV/2026-0042\nPAYMENT FOR INVOICE 42"}))
    assert text(root, f"{TX}/p:PmtId/p:EndToEndId") == "E2E-123"
    assert texts(root, f"{TX}/p:RmtInf/p:Ustrd") == [
        "/ROC/E2E-123/INV/2026-0042PAYMENT FOR INVOICE 42"
    ]


def test_72_codewords() -> None:
    value = "\n".join(
        [
            "/ACC/PAY ON PRESENTATION",
            "/INS/EXAMPLE PREVIOUS BANK",
            "/INS/TESTFRPPXXX",
            "/INT/CHECK NAME",
            "//CONTINUED",
            "/ROC/REF-FROM-72",
            "/PHONBEN/",
        ]
    )
    _, root = run(build({"72": value}))
    assert texts(root, f"{TX}/p:InstrForCdtrAgt/p:InstrInf") == ["PAY ON PRESENTATION"]
    assert text(root, f"{TX}/p:PrvsInstgAgt1/p:FinInstnId/p:Nm") == "EXAMPLE PREVIOUS BANK"
    assert text(root, f"{TX}/p:PmtId/p:EndToEndId") == "REF-FROM-72"
    assert texts(root, f"{TX}/p:InstrForNxtAgt/p:InstrInf") == [
        "/INS/TESTFRPPXXX",
        "/INT/CHECK NAME CONTINUED",
        "/ROC/REF-FROM-72",
        "/PHONBEN/",
    ]


def test_72_bic_previous_agent() -> None:
    _, root = run(build({"72": "/INS/TESTFRPPXXX"}))
    assert text(root, f"{TX}/p:PrvsInstgAgt1/p:FinInstnId/p:BICFI") == "TESTFRPPXXX"


def test_72_long_text_is_truncated_with_warning() -> None:
    long_lines = ["/REC/" + "A" * 30] + ["//" + "B" * 33] * 5
    result, root = run(build({"72": "\n".join(long_lines)}))
    (info,) = texts(root, f"{TX}/p:InstrForNxtAgt/p:InstrInf")
    assert info is not None and len(info) == 140
    assert codes(result) == ["MT_FIELD_TRUNCATED"]
    assert result.issues[0].xpath is not None
    assert result.issues[0].xpath.endswith("InstrForNxtAgt/InstrInf")


def test_77b_regulatory_reporting() -> None:
    _, root = run(build({"77B": "/BENEFRES/DE//EXPORT OF MACHINERY\n/ORDERRES/BE//IMPORT"}))
    assert texts(root, f"{TX}/p:RgltryRptg/p:DbtCdtRptgInd") == ["CRED", "DEBT"]
    assert texts(root, f"{TX}/p:RgltryRptg/p:Dtls/p:Ctry") == ["DE", "BE"]
    assert texts(root, f"{TX}/p:RgltryRptg/p:Dtls/p:Inf") == ["EXPORT OF MACHINERY", "IMPORT"]
    _, root = run(build({"77B": "/XYZ/" + "C" * 30 + "\n//" + "D" * 30}))
    assert text(root, f"{TX}/p:RgltryRptg/p:Dtls/p:Tp") == "XYZ"
    assert len(texts(root, f"{TX}/p:RgltryRptg/p:Dtls/p:Inf")) == 2


def test_51a_77t_and_unknown_tags_are_reported() -> None:
    result, _ = run(build({"51A": "TESTBEBBXXX", "77T": "/NARR/ENVELOPE", "99Z": "X"}))
    assert [(i.code.value, i.severity.value) for i in result.issues] == [
        ("MT_FIELD_UNMAPPED", "info"),
        ("MT_FIELD_UNMAPPED", "warning"),
        ("MT_FIELD_UNMAPPED", "warning"),
    ]


def test_block3_fields() -> None:
    headers = B12 + "{3:{103:TGT}{121:" + UETR.upper() + "}{999:X}}"
    result, root = run(build(headers=headers))
    assert text(root, f"{TX}/p:PmtId/p:UETR") == "eb6305c9-1f7f-49de-aed0-16487c27b42d"
    assert [(i.code.value, i.severity.value) for i in result.issues] == [
        ("MT_FIELD_UNMAPPED", "warning"),
        ("MT_FIELD_UNMAPPED", "info"),
    ]
    bad = headers.replace(UETR.upper(), "not-a-uetr")
    result, root = run(build(headers=bad))
    assert text(root, f"{TX}/p:PmtId/p:UETR") is None
    assert "MT_FIELD_LOSSY" in codes(result)


# --------------------------------------------------------------------------------------
# Errors
# --------------------------------------------------------------------------------------


@pytest.mark.parametrize(
    ("overrides", "headers", "fragment"),
    [
        ({"20": None}, HEADERS, ":20:"),
        ({"71A": None, "32A": None}, HEADERS, ":32A:, :71A:"),
        ({}, "{1:F01TESTBEBBAXXX0000000000}{2:I202TESTDEFFXXXXN}", "MT202"),
        ({"50D": "X"}, HEADERS, "option 'D'"),
        ({"57E": "X"}, HEADERS, "option 'E'"),
        ({"20": "/BADREF"}, HEADERS, ":20:"),
        ({"20": "A" * 17}, HEADERS, ":20:"),
        ({"23B": "XXXX"}, HEADERS, ":23B:"),
        ({"23E": "NOPE"}, HEADERS, ":23E:"),
        ({"32A": "261330EUR1,00"}, HEADERS, "YYMMDD"),
        ({"32A": "261130EUR1.00"}, HEADERS, "32A"),
        ({"71A": "XXX"}, HEADERS, ":71A:"),
        ({"33B": "USD1.0"}, HEADERS, "33B"),
        ({"13C": "/CLSTIME/2575+0100"}, HEADERS, "13C"),
        ({"52A": "NOTABIC"}, HEADERS, "BIC"),
        ({"57C": "NO IDENTIFIER"}, HEADERS, "option C"),
        ({"50F": "1/NAME ONLY"}, HEADERS, "line 1"),
        ({"50F": "/123\nX/BAD"}, HEADERS, "number 1-8"),
        ({"50F": "/123\n4/1980"}, HEADERS, "YYYYMMDD"),
    ],
)
def test_invalid_mt103(
    overrides: dict[str, str | list[str] | None], headers: str, fragment: str
) -> None:
    with pytest.raises(MT103ParseError, match=fragment):
        translate_mt103(build(overrides, headers=headers), created_at=WHEN)


def test_duplicate_field_is_rejected() -> None:
    mt = build().replace(":71A:SHA", ":71A:SHA\n:71A:OUR")
    with pytest.raises(MT103ParseError, match="more than once") as info:
        translate_mt103(mt)
    assert info.value.tag == "71A"
    assert info.value.line is not None


def test_parse_error_carries_line() -> None:
    mt = build({"32A": "BAD"})
    with pytest.raises(MT103ParseError) as info:
        translate_mt103(mt)
    assert info.value.line == mt.split("\n").index(":32A:BAD") + 1
