"""Deterministic, pure-Python identifier and currency checks.

Everything here uses only the standard library and the static tables in
:mod:`isorailkit.validation._reference_data`, and never touches the network.

Each identifier has two forms: ``is_valid_<x>(value) -> bool`` for quick checks and
``validate_<x>(value) -> list[ValidationIssue]`` for explanations. An empty list means the
value is valid. Warnings, such as an unknown IBAN country, do not make
``is_valid_<x>`` return ``False``.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from isorailkit.models import IssueCode, Severity, ValidationIssue
from isorailkit.validation._reference_data import (
    COUNTRY_CODES,
    CURRENCY_MINOR_UNITS,
    IBAN_LENGTHS,
    WITHDRAWN_CURRENCIES,
)

__all__ = [
    "currency_minor_units",
    "is_valid_bic",
    "is_valid_iban",
    "is_valid_lei",
    "is_valid_uetr",
    "iso7064_mod97",
    "validate_amount",
    "validate_bic",
    "validate_currency",
    "validate_iban",
    "validate_lei",
    "validate_uetr",
]

_IBAN_RE = re.compile(r"^[A-Z]{2}[0-9]{2}[A-Z0-9]{1,30}$")
_BIC_RE = re.compile(r"^[A-Z0-9]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_LEI_RE = re.compile(r"^[A-Z0-9]{18}[0-9]{2}$")
_UETR_RE = re.compile(r"^[a-f0-9]{8}-[a-f0-9]{4}-4[a-f0-9]{3}-[89ab][a-f0-9]{3}-[a-f0-9]{12}$")
_CCY_RE = re.compile(r"^[A-Z]{3}$")


def _issue(
    code: IssueCode, message: str, hint: str, severity: Severity = Severity.ERROR
) -> ValidationIssue:
    return ValidationIssue(code=code, severity=severity, message=message, remediation_hint=hint)


def _has_errors(issues: list[ValidationIssue]) -> bool:
    return any(i.severity is Severity.ERROR for i in issues)


def iso7064_mod97(value: str) -> int:
    """Return ``value mod 97`` after mapping letters A-Z to 10-35 (ISO 7064 MOD 97-10).

    Args:
        value: Uppercase alphanumeric string.
    """
    digits = "".join(str(int(ch, 36)) for ch in value)
    return int(digits) % 97


# --------------------------------------------------------------------------------------
# IBAN
# --------------------------------------------------------------------------------------


def validate_iban(value: str) -> list[ValidationIssue]:
    """Check an IBAN's format, country length and ISO 7064 Mod-97 check digits.

    Spaces are ignored and letters are compared case-insensitively, so the printed format
    ``"DE89 3704 0044 0532 0130 00"`` is accepted.

    Returns:
        Issues found. An unknown country gives a *warning*, because the registry grows over
        time; format, length and checksum failures are errors.
    """
    iban = value.replace(" ", "").upper()
    if not _IBAN_RE.fullmatch(iban):
        return [
            _issue(
                IssueCode.IBAN_FORMAT,
                f"'{value}' is not a valid IBAN format.",
                "An IBAN is a 2-letter country code, 2 check digits and up to 30 letters or "
                "digits, with no spaces in XML (e.g. DE89370400440532013000).",
            )
        ]
    issues: list[ValidationIssue] = []
    country = iban[:2]
    expected = IBAN_LENGTHS.get(country)
    if country not in COUNTRY_CODES:
        return [
            _issue(
                IssueCode.IBAN_FORMAT,
                f"IBAN '{value}' starts with '{country}', which is not an ISO 3166 country code.",
                "The first two letters of an IBAN must be the account's ISO 3166 country code.",
            )
        ]
    if expected is None:
        issues.append(
            _issue(
                IssueCode.IBAN_FORMAT,
                f"Country '{country}' is not in isorailkit's IBAN registry table; "
                "length could not be checked.",
                "Confirm that this country issues IBANs; the account may need a non-IBAN "
                "identifier (Othr/Id) instead.",
                Severity.WARNING,
            )
        )
    elif len(iban) != expected:
        issues.append(
            _issue(
                IssueCode.IBAN_LENGTH,
                f"IBAN '{value}' has {len(iban)} characters; {country} IBANs have {expected}.",
                f"Check for missing or extra characters: {country} IBANs are exactly "
                f"{expected} characters long.",
            )
        )
    if iso7064_mod97(iban[4:] + iban[:4]) != 1:
        issues.append(
            _issue(
                IssueCode.IBAN_CHECKSUM,
                f"IBAN '{value}' fails the ISO 7064 Mod-97 checksum.",
                "The check digits do not match the account number. This usually means a "
                "mistyped or transposed character: re-copy the IBAN from the source.",
            )
        )
    return issues


def is_valid_iban(value: str) -> bool:
    """Return ``True`` if :func:`validate_iban` reports no errors."""
    return not _has_errors(validate_iban(value))


# --------------------------------------------------------------------------------------
# BIC
# --------------------------------------------------------------------------------------


def validate_bic(value: str) -> list[ValidationIssue]:
    """Check an ISO 9362 BIC (8 or 11 characters, valid country code).

    BICs must be uppercase, as the ISO 20022 schemas require.
    """
    if not _BIC_RE.fullmatch(value):
        hint = "A BIC is 8 or 11 uppercase letters/digits, e.g. BANKDEFF or BANKDEFFXXX."
        if _BIC_RE.fullmatch(value.upper()):
            hint = f"Use uppercase letters: '{value.upper()}'."
        return [_issue(IssueCode.BIC_FORMAT, f"'{value}' is not a valid BIC.", hint)]
    country = value[4:6]
    if country not in COUNTRY_CODES:
        return [
            _issue(
                IssueCode.BIC_COUNTRY,
                f"BIC '{value}' has country code '{country}', which is not an ISO 3166 code.",
                "Characters 5-6 of a BIC are the institution's ISO 3166 country code.",
            )
        ]
    return []


def is_valid_bic(value: str) -> bool:
    """Return ``True`` if :func:`validate_bic` reports no errors."""
    return not _has_errors(validate_bic(value))


# --------------------------------------------------------------------------------------
# LEI
# --------------------------------------------------------------------------------------


def validate_lei(value: str) -> list[ValidationIssue]:
    """Check an ISO 17442 Legal Entity Identifier (20 chars, Mod-97 check digits)."""
    if not _LEI_RE.fullmatch(value):
        return [
            _issue(
                IssueCode.LEI_FORMAT,
                f"'{value}' is not a valid LEI format.",
                "An LEI is 18 uppercase letters/digits followed by 2 check digits "
                "(20 characters in total).",
            )
        ]
    if iso7064_mod97(value) != 1:
        return [
            _issue(
                IssueCode.LEI_CHECKSUM,
                f"LEI '{value}' fails the ISO 7064 Mod-97 checksum.",
                "The check digits do not match. Re-copy the LEI from the GLEIF record.",
            )
        ]
    return []


def is_valid_lei(value: str) -> bool:
    """Return ``True`` if :func:`validate_lei` reports no errors."""
    return not _has_errors(validate_lei(value))


# --------------------------------------------------------------------------------------
# UETR
# --------------------------------------------------------------------------------------


def validate_uetr(value: str) -> list[ValidationIssue]:
    """Check a UETR: a lowercase RFC 4122 version 4 UUID."""
    if _UETR_RE.fullmatch(value):
        return []
    hint = "A UETR is a lowercase UUID version 4, e.g. eb6305c9-1f7f-49de-aed0-16487c27b42d."
    if _UETR_RE.fullmatch(value.lower()):
        hint = f"Use lowercase hexadecimal: '{value.lower()}'."
    return [_issue(IssueCode.UETR_FORMAT, f"'{value}' is not a valid UETR.", hint)]


def is_valid_uetr(value: str) -> bool:
    """Return ``True`` if ``value`` is a valid UETR (lowercase UUIDv4)."""
    return not validate_uetr(value)


# --------------------------------------------------------------------------------------
# ISO 4217
# --------------------------------------------------------------------------------------


def currency_minor_units(code: str) -> int | None:
    """Return the ISO 4217 minor units for ``code``.

    Returns:
        Number of decimals, or ``None`` when the currency has no minor unit (e.g. XAU) or
        is unknown.
    """
    if code in CURRENCY_MINOR_UNITS:
        return CURRENCY_MINOR_UNITS[code]
    return WITHDRAWN_CURRENCIES.get(code)


def validate_currency(code: str) -> list[ValidationIssue]:
    """Check that ``code`` is an active ISO 4217 currency code.

    Recently withdrawn codes (e.g. HRK, BGN) give a warning rather than an error.
    """
    if code in CURRENCY_MINOR_UNITS:
        return []
    if code in WITHDRAWN_CURRENCIES:
        return [
            _issue(
                IssueCode.CURRENCY_UNKNOWN,
                f"Currency '{code}' has been withdrawn from ISO 4217.",
                "Use the currency's current replacement code unless you are processing a "
                "historical message.",
                Severity.WARNING,
            )
        ]
    hint = "Use an active 3-letter uppercase ISO 4217 code such as EUR, USD or GBP."
    if _CCY_RE.fullmatch(code.upper()) and code.upper() in CURRENCY_MINOR_UNITS:
        hint = f"Use uppercase letters: '{code.upper()}'."
    return [_issue(IssueCode.CURRENCY_UNKNOWN, f"'{code}' is not an ISO 4217 currency code.", hint)]


def validate_amount(amount: str | Decimal | int, currency: str) -> list[ValidationIssue]:
    """Check that ``amount`` uses no more decimals than ``currency`` allows (ISO 4217).

    Only :class:`~decimal.Decimal` arithmetic is used, never ``float``. Significant digits
    beyond the minor unit are an error, e.g. ``100.505 EUR`` or ``100.5 JPY``. Excess
    trailing zeros only are a warning, e.g. ``100.500 EUR``.

    Args:
        amount: Amount as text (``"100.50"``), ``Decimal`` or ``int``.
        currency: ISO 4217 code.
    """
    issues = validate_currency(currency)
    if _has_errors(issues):
        return issues
    text = str(amount).strip()
    try:
        value = Decimal(text)
    except InvalidOperation:
        return [
            *issues,
            _issue(
                IssueCode.AMOUNT_PRECISION,
                f"'{text}' is not a decimal number.",
                "Write amounts with digits and an optional '.' decimal separator, e.g. 1250.50.",
            ),
        ]
    if not value.is_finite():
        return [
            *issues,
            _issue(
                IssueCode.AMOUNT_PRECISION,
                f"'{text}' is not a finite amount.",
                "Write amounts with digits and an optional '.' decimal separator, e.g. 1250.50.",
            ),
        ]
    minor = currency_minor_units(currency)
    if minor is None:
        return issues
    exponent = value.as_tuple().exponent
    written = -exponent if isinstance(exponent, int) and exponent < 0 else 0
    normalized = value.normalize().as_tuple().exponent
    significant = -normalized if isinstance(normalized, int) and normalized < 0 else 0

    def plural(n: int) -> str:
        return "decimal" if n == 1 else "decimals"

    unit = plural(minor)
    if significant > minor:
        issues.append(
            _issue(
                IssueCode.AMOUNT_PRECISION,
                f"Amount {text} {currency} has {significant} significant {plural(significant)}; "
                f"{currency} allows {minor} {unit}.",
                f"Round the amount to {minor} {unit} for {currency}"
                + (" (no fractional part)." if minor == 0 else "."),
            )
        )
    elif written > minor:
        issues.append(
            _issue(
                IssueCode.AMOUNT_PRECISION,
                f"Amount {text} {currency} is written with {written} {plural(written)}; "
                f"{currency} uses {minor} {unit}.",
                "Remove the extra trailing zeros. Some receivers reject over-precise amounts.",
                Severity.WARNING,
            )
        )
    return issues
