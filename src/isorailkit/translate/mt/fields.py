"""Typed parsers for the MT103 field formats and options.

Notation follows the SWIFT field-format conventions (``n`` digits, ``a`` letters,
``x`` any character, ``d`` decimal amount with a comma separator).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date

from isorailkit.errors import MT103ParseError
from isorailkit.translate.mt.parser import MTField

__all__ = [
    "AgentField",
    "AmountField",
    "PartyField",
    "PartyIdentifier",
    "TimeIndication",
    "mt_amount",
    "parse_32a",
    "parse_agent",
    "parse_ccy_amount",
    "parse_party",
    "parse_rate",
    "parse_time_indication",
    "split_codewords",
]

_BIC = re.compile(r"^[A-Z0-9]{4}[A-Z]{2}[A-Z0-9]{2}([A-Z0-9]{3})?$")
_AMOUNT = re.compile(r"^(?P<int>\d{1,15}),(?P<frac>\d*)$")
_32A = re.compile(r"^(?P<date>\d{6})(?P<ccy>[A-Z]{3})(?P<amt>[\d,]{2,15})$")
_CCY_AMT = re.compile(r"^(?P<ccy>[A-Z]{3})(?P<amt>[\d,]{2,15})$")
_13C = re.compile(r"^/(?P<code>[A-Z0-9]{1,8})/(?P<time>\d{4})(?P<sign>[+-])(?P<offset>\d{4})$")
_CLEARING = re.compile(r"^//(?P<code>[A-Z]{2})(?P<id>.*)$")
_DC_ACCOUNT = re.compile(r"^/(?P<mark>[CD])/(?P<acct>.+)$")
_50F_ID = re.compile(r"^(?P<code>[A-Z]{4})/(?P<ctry>[A-Z]{2})/(?P<id>.+)$")
_NUMBERED = re.compile(r"^(?P<n>[1-8])/(?P<text>.*)$")
_CODEWORD = re.compile(r"^/(?P<code>[A-Z0-9]{1,8})/(?P<text>.*)$")


def _fail(f: MTField, message: str) -> MT103ParseError:
    return MT103ParseError(f"Field :{f.tag}: {message}", line=f.line, tag=f.tag)


def mt_amount(f: MTField, text: str) -> str:
    """Convert an MT amount (``1234,56`` / ``1000,``) to an XML decimal (``1234.56`` / ``1000``)."""
    m = _AMOUNT.fullmatch(text)
    if not m:
        raise _fail(f, f"amount '{text}' must be digits with one ',' decimal separator.")
    integer = m.group("int").lstrip("0") or "0"
    frac = m.group("frac")
    return f"{integer}.{frac}" if frac else integer


def _yymmdd(f: MTField, text: str) -> date:
    try:
        yy, mm, dd = int(text[:2]), int(text[2:4]), int(text[4:6])
        return date(2000 + yy if yy < 80 else 1900 + yy, mm, dd)
    except ValueError:
        raise _fail(f, f"'{text}' is not a valid YYMMDD date.") from None


@dataclass(frozen=True)
class AmountField:
    """Value date (32A only), currency and XML-formatted amount."""

    currency: str
    amount: str
    value_date: date | None = None


def parse_32a(f: MTField) -> AmountField:
    """Parse ``:32A:`` (``6!n3!a15d``)."""
    m = _32A.fullmatch(f.value.strip())
    if not m:
        raise _fail(f, "must be YYMMDD + currency + amount, e.g. 261130EUR1250,50.")
    return AmountField(m.group("ccy"), mt_amount(f, m.group("amt")), _yymmdd(f, m.group("date")))


def parse_ccy_amount(f: MTField) -> AmountField:
    """Parse ``3!a15d`` fields (``:33B:``, ``:71F:``, ``:71G:``)."""
    m = _CCY_AMT.fullmatch(f.value.strip())
    if not m:
        raise _fail(f, "must be currency + amount, e.g. EUR10,00.")
    return AmountField(m.group("ccy"), mt_amount(f, m.group("amt")))


def parse_rate(f: MTField) -> str:
    """Parse ``:36:`` (``12d``) into an XML decimal."""
    return mt_amount(f, f.value.strip())


@dataclass(frozen=True)
class TimeIndication:
    """``:13C:`` time indication: code, local time ``HH:MM:00`` and offset ``+HH:MM``."""

    code: str
    time: str
    offset: str


def parse_time_indication(f: MTField) -> TimeIndication:
    """Parse ``:13C:`` (``/8c/4!n1!x4!n``), e.g. ``/CLSTIME/0915+0100``."""
    m = _13C.fullmatch(f.value.strip())
    if not m:
        raise _fail(f, "must be /CODE/HHMM+HHMM, e.g. /CLSTIME/0915+0100.")
    t, o = m.group("time"), m.group("offset")
    if int(t[:2]) > 23 or int(t[2:]) > 59 or int(o[:2]) > 13 or int(o[2:]) > 59:
        raise _fail(f, f"'{t}{m.group('sign')}{o}' is not a valid time and UTC offset.")
    return TimeIndication(
        m.group("code"), f"{t[:2]}:{t[2:]}:00", f"{m.group('sign')}{o[:2]}:{o[2:]}"
    )


@dataclass(frozen=True)
class PartyIdentifier:
    """The optional ``[/1!a][/34x]`` or ``//XX...`` line that starts many party fields."""

    account: str | None = None
    dc_mark: str | None = None
    clearing_code: str | None = None
    clearing_id: str | None = None


def _party_identifier(line: str) -> PartyIdentifier:
    m = _CLEARING.fullmatch(line)
    if m:
        return PartyIdentifier(
            clearing_code=m.group("code"), clearing_id=m.group("id").strip() or None
        )
    m = _DC_ACCOUNT.fullmatch(line)
    if m:
        return PartyIdentifier(account=m.group("acct").strip(), dc_mark=m.group("mark"))
    return PartyIdentifier(account=line[1:].strip() or None)


@dataclass(frozen=True)
class AgentField:
    """A financial-institution field (51A, 52a, 53a, 54a, 55a, 56a, 57a)."""

    tag: str
    line: int
    identifier: PartyIdentifier = PartyIdentifier()
    bic: str | None = None
    name: str | None = None
    address: list[str] = field(default_factory=list)
    location: str | None = None


def parse_agent(f: MTField) -> AgentField:
    """Parse agent options A (BIC), B (location), C (identifier only) and D (name/address)."""
    lines = [ln for ln in f.lines if ln.strip()]
    if not lines:
        raise _fail(f, "is empty.")
    ident = PartyIdentifier()
    if lines[0].startswith("/"):
        ident = _party_identifier(lines[0].strip())
        lines = lines[1:]
    opt = f.option
    if opt == "A":
        if not lines or not _BIC.fullmatch(lines[0].strip()):
            raise _fail(f, "option A must contain a BIC (8 or 11 characters).")
        return AgentField(f.tag, f.line, ident, bic=lines[0].strip())
    if opt == "B":
        return AgentField(f.tag, f.line, ident, location=lines[0].strip() if lines else None)
    if opt == "C":
        if lines:
            raise _fail(f, "option C allows only a party identifier line.")
        if ident == PartyIdentifier():
            raise _fail(f, "option C requires a party identifier.")
        return AgentField(f.tag, f.line, ident)
    if opt == "D":
        if not lines:
            raise _fail(f, "option D requires a name and address.")
        return AgentField(
            f.tag, f.line, ident, name=lines[0].strip(), address=[ln.strip() for ln in lines[1:]]
        )
    raise _fail(f, f"option '{opt or '(none)'}' is not valid for this field.")


@dataclass(frozen=True)
class PartyField:
    """A customer field (50a ordering customer, 59a beneficiary).

    Option F's numbered lines are decoded into ``name``, ``address``, ``country``, ``town``,
    ``birth_*`` and ``identifiers`` (``(scheme code, issuer, id)`` tuples).
    """

    tag: str
    line: int
    account: str | None = None
    bic: str | None = None
    name: str | None = None
    address: list[str] = field(default_factory=list)
    country: str | None = None
    town: str | None = None
    birth_date: date | None = None
    birth_city: str | None = None
    birth_country: str | None = None
    identifiers: list[tuple[str, str | None, str]] = field(default_factory=list)
    extra: list[str] = field(default_factory=list)

    @property
    def is_person(self) -> bool:
        """True when option F data identifies a natural person (birth data or person IDs)."""
        person_codes = {"ARNU", "CCPT", "DRLC", "NIDN", "SOSE"}
        return self.birth_date is not None or any(c in person_codes for c, _, _ in self.identifiers)


def _parse_option_f(f: MTField, lines: list[str]) -> PartyField:
    account: str | None = None
    identifiers: list[tuple[str, str | None, str]] = []
    first = lines[0].strip()
    if first.startswith("/"):
        account = first[1:].strip() or None
    else:
        m = _50F_ID.fullmatch(first)
        if not m:
            raise _fail(f, "option F line 1 must be /account or CODE/CC/identifier.")
        code, ctry, ident = m.group("code"), m.group("ctry"), m.group("id")
        if code == "CUST" and "/" in ident:
            issuer, ident = ident.split("/", 1)
            identifiers.append((code, f"{ctry}/{issuer}", ident))
        else:
            identifiers.append((code, ctry, ident))
    names: list[str] = []
    address: list[str] = []
    country = town = birth_city = birth_country = None
    birth_date: date | None = None
    extra: list[str] = []
    for raw in lines[1:]:
        m = _NUMBERED.fullmatch(raw.strip())
        if not m:
            raise _fail(f, f"option F line '{raw.strip()}' must start with a number 1-8 and '/'.")
        n, text = int(m.group("n")), m.group("text").strip()
        if n == 1:
            names.append(text)
        elif n == 2:
            address.append(text)
        elif n == 3:
            ctry, _, rest = text.partition("/")
            if country is None:
                country, town = ctry, rest or None
            else:
                address.append(text)
        elif n == 4:
            if len(text) != 8 or not text.isdigit():
                raise _fail(f, f"date of birth '{text}' must be YYYYMMDD.")
            try:
                birth_date = date(int(text[:4]), int(text[4:6]), int(text[6:]))
            except ValueError:
                raise _fail(f, f"date of birth '{text}' is not a valid date.") from None
        elif n == 5:
            birth_country, _, birth_city = text.partition("/")
        elif n == 6:
            parts = text.split("/", 2)
            if len(parts) == 3:
                identifiers.append(("CUST", f"{parts[0]}/{parts[1]}", parts[2]))
            else:
                identifiers.append(("CUST", None, text))
        elif n == 7:
            ctry, _, ident = text.partition("/")
            identifiers.append(("NIDN", ctry or None, ident or text))
        elif n == 8:
            if identifiers:
                code, issuer, ident = identifiers[-1]
                identifiers[-1] = (code, issuer, ident + text)
            else:
                extra.append(text)
    return PartyField(
        tag=f.tag,
        line=f.line,
        account=account,
        name=" ".join(names) or None,
        address=address,
        country=country,
        town=town,
        birth_date=birth_date,
        birth_city=birth_city or None,
        birth_country=birth_country or None,
        identifiers=identifiers,
        extra=extra,
    )


def parse_party(f: MTField) -> PartyField:
    """Parse 50A/50F/50K and 59/59A/59F."""
    lines = [ln for ln in f.lines if ln.strip()]
    if not lines:
        raise _fail(f, "is empty.")
    opt = f.option
    if opt == "F":
        return _parse_option_f(f, lines)
    account: str | None = None
    if lines[0].startswith("/"):
        account = lines[0][1:].strip() or None
        lines = lines[1:]
    if opt == "A":
        if not lines or not _BIC.fullmatch(lines[0].strip()):
            raise _fail(f, "option A must contain a BIC (8 or 11 characters).")
        return PartyField(f.tag, f.line, account=account, bic=lines[0].strip())
    if opt in ("K", ""):
        if not lines:
            if account is None:
                raise _fail(f, "requires a name and address or an account.")
            return PartyField(f.tag, f.line, account=account)
        return PartyField(
            f.tag,
            f.line,
            account=account,
            name=lines[0].strip(),
            address=[ln.strip() for ln in lines[1:]],
        )
    raise _fail(f, f"option '{opt}' is not valid for this field.")


def split_codewords(lines: list[str]) -> list[tuple[str | None, str]]:
    """Split ``/CODE/text`` lines (72, 77B, 70), merging ``//`` continuation lines.

    Returns:
        ``(code, text)`` pairs. ``code`` is ``None`` for text before any codeword.
    """
    out: list[tuple[str | None, str]] = []
    for raw in lines:
        line = raw.strip()
        if not line:
            continue
        if line.startswith("//") and out:
            code, text = out[-1]
            out[-1] = (code, f"{text} {line[2:].strip()}".strip())
            continue
        m = _CODEWORD.match(line)
        if m:
            out.append((m.group("code"), m.group("text").strip()))
        elif out:
            code, text = out[-1]
            out[-1] = (code, f"{text} {line}".strip())
        else:
            out.append((None, line))
    return out
