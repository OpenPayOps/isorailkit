"""Pure-Python identifier and ISO 4217 checks."""

from __future__ import annotations

from decimal import Decimal

import pytest

from isorailkit import (
    IssueCode,
    Severity,
    ValidationIssue,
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
from isorailkit.validation.identifiers import currency_minor_units, iso7064_mod97


def codes(issues: list[ValidationIssue]) -> list[str]:
    return [i.code.value for i in issues]


# Published example IBANs from the IBAN registry / national documentation.
VALID_IBANS = [
    "DE89370400440532013000",
    "GB82WEST12345698765432",
    "BE71096123456769",
    "FR1420041010050500013M02606",
    "NO9386011117947",
    "MT84MALT011000012345MTLCAST001S",
    "KW81CBKU0000000000001234560101",
    "CH9300762011623852957",
    "NL91ABNA0417164300",
    "GB82 WEST 1234 5698 7654 32",  # print format with spaces
    "gb82west12345698765432",  # lowercase is normalised
]


@pytest.mark.parametrize("iban", VALID_IBANS)
def test_valid_ibans(iban: str) -> None:
    assert validate_iban(iban) == []
    assert is_valid_iban(iban)


@pytest.mark.parametrize(
    ("iban", "code"),
    [
        ("DE89370400440532013001", "IBAN_CHECKSUM"),
        ("DE8937040044053201300", "IBAN_LENGTH"),
        ("DE89-3704", "IBAN_FORMAT"),
        ("1234", "IBAN_FORMAT"),
        ("", "IBAN_FORMAT"),
        ("ZZ89370400440532013000", "IBAN_FORMAT"),  # not an ISO 3166 country
    ],
)
def test_invalid_ibans(iban: str, code: str) -> None:
    issues = validate_iban(iban)
    assert code in codes(issues)
    assert not is_valid_iban(iban)
    assert all(i.remediation_hint for i in issues)


def test_iban_unknown_registry_country_is_a_warning() -> None:
    # US is an ISO country but does not issue IBANs; checksum still verified.
    body = "US" + "00" + "123456789"
    check = 98 - iso7064_mod97(body[4:] + body[:2] + "00")
    iban = f"US{check:02d}123456789"
    issues = validate_iban(iban)
    assert [(i.code.value, i.severity) for i in issues] == [("IBAN_FORMAT", Severity.WARNING)]
    assert is_valid_iban(iban)


@pytest.mark.parametrize(
    "bic", ["DEUTDEFF", "DEUTDEFF500", "TESTDEFFXXX", "1234DEFFXXX", "TESTXKPR"]
)
def test_valid_bics(bic: str) -> None:
    assert validate_bic(bic) == []
    assert is_valid_bic(bic)


@pytest.mark.parametrize(
    ("bic", "code", "hint"),
    [
        ("testdeff", "BIC_FORMAT", "TESTDEFF"),
        ("TESTDEF", "BIC_FORMAT", "8 or 11"),
        ("TESTDEFFXX", "BIC_FORMAT", "8 or 11"),
        ("TEST12FFXXX", "BIC_FORMAT", "8 or 11"),
        ("TESTZZFFXXX", "BIC_COUNTRY", "country"),
    ],
)
def test_invalid_bics(bic: str, code: str, hint: str) -> None:
    (issue,) = validate_bic(bic)
    assert issue.code.value == code
    assert hint in issue.remediation_hint
    assert not is_valid_bic(bic)


@pytest.mark.parametrize("lei", ["5299000J2N45DDNE4Y28", "5493001KJTIIGC8Y1R12"])
def test_valid_leis(lei: str) -> None:
    assert validate_lei(lei) == []
    assert is_valid_lei(lei)


@pytest.mark.parametrize(
    ("lei", "code"),
    [
        ("5299000J2N45DDNE4Y29", "LEI_CHECKSUM"),
        ("5299000J2N45DDNE4Y2", "LEI_FORMAT"),
        ("5299000j2n45ddne4y28", "LEI_FORMAT"),
        ("5299000J2N45DDNE4YAB", "LEI_FORMAT"),
    ],
)
def test_invalid_leis(lei: str, code: str) -> None:
    assert codes(validate_lei(lei)) == [code]
    assert not is_valid_lei(lei)


def test_uetr() -> None:
    good = "eb6305c9-1f7f-49de-aed0-16487c27b42d"
    assert is_valid_uetr(good) and validate_uetr(good) == []
    upper = good.upper()
    (issue,) = validate_uetr(upper)
    assert issue.code is IssueCode.UETR_FORMAT
    assert good in issue.remediation_hint
    assert not is_valid_uetr("eb6305c9-1f7f-39de-aed0-16487c27b42d")  # version 3
    assert not is_valid_uetr("eb6305c9-1f7f-49de-ced0-16487c27b42d")  # bad variant
    assert not is_valid_uetr("not-a-uuid")


@pytest.mark.parametrize(
    ("amount", "ccy", "expected"),
    [
        ("100.50", "EUR", []),
        ("100", "EUR", []),
        ("100.5", "EUR", []),
        ("100.505", "EUR", [("AMOUNT_PRECISION", "error")]),
        ("100.500", "EUR", [("AMOUNT_PRECISION", "warning")]),
        ("100", "JPY", []),
        ("100.5", "JPY", [("AMOUNT_PRECISION", "error")]),
        ("100.0", "JPY", [("AMOUNT_PRECISION", "warning")]),
        ("1.234", "KWD", []),
        ("1.2345", "BHD", [("AMOUNT_PRECISION", "error")]),
        ("1.2345", "CLF", []),
        ("1.123456", "XAU", []),  # no minor unit
        (Decimal("10.25"), "USD", []),
        (7, "USD", []),
        ("1", "usd", [("CURRENCY_UNKNOWN", "error")]),
        ("1", "ABC", [("CURRENCY_UNKNOWN", "error")]),
        ("1", "HRK", [("CURRENCY_UNKNOWN", "warning")]),
        ("abc", "EUR", [("AMOUNT_PRECISION", "error")]),
        ("NaN", "EUR", [("AMOUNT_PRECISION", "error")]),
    ],
)
def test_amount_precision(
    amount: str | Decimal | int, ccy: str, expected: list[tuple[str, str]]
) -> None:
    assert [(i.code.value, i.severity.value) for i in validate_amount(amount, ccy)] == expected


def test_amount_messages_are_plain_english() -> None:
    (issue,) = validate_amount("100.5", "JPY")
    assert issue.message == "Amount 100.5 JPY has 1 significant decimal; JPY allows 0 decimals."
    assert "no fractional part" in issue.remediation_hint
    (issue,) = validate_amount("1", "usd")
    assert "'USD'" in issue.remediation_hint


def test_currency_helpers() -> None:
    assert currency_minor_units("EUR") == 2
    assert currency_minor_units("JPY") == 0
    assert currency_minor_units("KWD") == 3
    assert currency_minor_units("XAU") is None
    assert currency_minor_units("HRK") == 2
    assert currency_minor_units("NOPE") is None
    assert validate_currency("EUR") == []


def test_mod97() -> None:
    assert iso7064_mod97("370400440532013000DE89") == 1
    assert iso7064_mod97("5299000J2N45DDNE4Y28") == 1
