"""Turn libxml2 schema-validation log entries into plain-English :class:`ValidationIssue`s.

No raw lxml or libxml2 text ever reaches the caller. Each entry is classified by its
``type_name``, its location is resolved to an element and rendered as a readable,
namespace-free XPath, and its message is rewritten with a remediation hint.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass

from lxml import etree

from isorailkit.models import IssueCode, Severity, ValidationIssue
from isorailkit.parser.detect import readable_xpath

__all__ = ["map_schema_errors"]

# --------------------------------------------------------------------------------------
# Remediation hints keyed by ISO 20022 element (or attribute) local name.
# --------------------------------------------------------------------------------------

_BIC_HINT = (
    "Use an 8- or 11-character BIC in uppercase (e.g. BANKDEFF or BANKDEFFXXX): 4 letters or "
    "digits for the institution, a 2-letter country code, a 2-character location and an "
    "optional 3-character branch."
)
_ID_35 = "Use 1-35 characters; it must be unique per sender for the period the receiver checks."

ELEMENT_HINTS: dict[str, str] = {
    "Ccy": "Use a 3-letter uppercase ISO 4217 currency code, e.g. EUR, USD or GBP.",
    "BICFI": _BIC_HINT,
    "AnyBIC": _BIC_HINT,
    "BIC": _BIC_HINT,
    "IBAN": "Use the electronic IBAN format: uppercase country code, 2 check digits and the "
    "account number with no spaces, e.g. DE89370400440532013000.",
    "LEI": "Use the 20-character ISO 17442 LEI: 18 uppercase letters/digits and 2 check digits.",
    "UETR": "Use a lowercase UUID version 4, e.g. eb6305c9-1f7f-49de-aed0-16487c27b42d.",
    "MsgId": "Use a message identifier of 1-35 characters, unique per sender.",
    "BizMsgIdr": "Use a business message identifier of 1-35 characters.",
    "MsgDefIdr": "Use the message definition identifier of the payload, e.g. pacs.008.001.08.",
    "InstrId": _ID_35,
    "EndToEndId": "Use 1-35 characters. If the originator supplied no reference, use NOTPROVIDED.",
    "TxId": _ID_35,
    "CreDtTm": "Use an ISO 8601 date-time, e.g. 2026-11-30T09:30:00 or 2026-11-30T09:30:00+01:00.",
    "CreDt": "Use an ISO 8601 date-time, e.g. 2026-11-30T09:30:00Z.",
    "IntrBkSttlmDt": "Use an ISO 8601 date (YYYY-MM-DD), e.g. 2026-11-30.",
    "ReqdExctnDt": "Provide a valid ISO 8601 date in YYYY-MM-DD format (or wrap in <Dt> / <DtTm> "
    "for pain.001.001.08+).",
    "NbOfTxs": "Use the number of transactions as digits only (1-15 digits), e.g. 1.",
    "CtrlSum": "Use the sum of all individual amounts as a decimal number, e.g. 1250.50.",
    "ChrgBr": "Use one of DEBT (debtor pays all), CRED (creditor pays all), SHAR (shared) or "
    "SLEV (per service level).",
    "SttlmMtd": "Use one of INDA, INGA, COVE or CLRG.",
    "IntrBkSttlmAmt": "Use a non-negative decimal amount with a Ccy attribute, e.g. "
    '<IntrBkSttlmAmt Ccy="EUR">1250.50</IntrBkSttlmAmt>.',
    "InstdAmt": "Use a non-negative decimal amount with a Ccy attribute, e.g. "
    '<InstdAmt Ccy="EUR">1250.50</InstdAmt>.',
    "Amt": "Use a non-negative decimal amount with a Ccy attribute, e.g. "
    '<Amt Ccy="EUR">10.00</Amt>.',
    "Ctry": "Use a 2-letter uppercase ISO 3166 country code, e.g. DE.",
    "CtryOfRes": "Use a 2-letter uppercase ISO 3166 country code, e.g. DE.",
    "CdtDbtInd": "Use CRDT (credit) or DBIT (debit).",
    "PmtMtd": "Use TRF (credit transfer), CHK (cheque) or TRA (transfer advice).",
    "XchgRate": "Use the exchange rate as a decimal number, e.g. 1.0825.",
    "Nm": "Use 1-140 characters for the name.",
    "AdrLine": "Each address line may hold at most 70 characters; split long lines.",
    "Ustrd": "Unstructured remittance information is limited to 140 characters per occurrence.",
    "PhneNb": "Use the format +CountryCode-Number, e.g. +49-6912345678.",
    "MobNb": "Use the format +CountryCode-Number, e.g. +49-1701234567.",
    "TxSts": "Use an external payment status code, e.g. ACSC, ACCP, PDNG or RJCT.",
    "GrpSts": "Use an external payment group status code, e.g. ACCP, PART or RJCT.",
    "Cd": "Use a code from the code set this element is defined with.",
}

# Hints for elements that hold child elements but were given bare text, typically a value
# carried over from an older message version where the element was a simple type.
_TEXT_IN_ELEMENT_ONLY_HINTS: dict[str, str] = {
    "ReqdExctnDt": "Wrap the date in a child element, e.g. "
    "<ReqdExctnDt><Dt>2026-11-30</Dt></ReqdExctnDt>, or use <DtTm> for a date-time. "
    "A bare date is only valid in older versions such as pain.001.001.03.",
}

_TYPE_HINTS: dict[str, str] = {
    "dateTime": "Use an ISO 8601 date-time, e.g. 2026-11-30T09:30:00 or 2026-11-30T09:30:00Z.",
    "date": "Use an ISO 8601 date in the form YYYY-MM-DD, e.g. 2026-11-30.",
    "time": "Use an ISO 8601 time, e.g. 09:30:00 or 09:30:00+01:00.",
    "gYear": "Use a 4-digit year, e.g. 2026.",
    "gYearMonth": "Use the form YYYY-MM, e.g. 2026-11.",
    "boolean": "Use true or false (lowercase).",
    "decimal": "Use digits with an optional '.' decimal separator, e.g. 1250.50 (no commas).",
}

_TYPE_LABELS: dict[str, str] = {
    "dateTime": "ISO date-time",
    "date": "ISO date",
    "time": "ISO time",
    "gYear": "year",
    "gYearMonth": "year-month",
    "boolean": "boolean (true/false)",
    "decimal": "decimal number",
}

# --------------------------------------------------------------------------------------
# Parsing of libxml2 messages
# --------------------------------------------------------------------------------------

_NS = re.compile(r"\{[^}]*\}")
_HEAD = re.compile(
    r"^Element '(?P<el>[^']+)'(?:, attribute '(?P<attr>[^']+)')?:\s*(?P<rest>.*)$", re.S
)
_EXPECTED = re.compile(r"Expected is(?: one of)? \(\s*(?P<names>.*?)\s*\)")
_QUOTED = re.compile(r"'([^']*)'")
_VALUE = re.compile(r"The value '(?P<v>.*?)' ")
_ATOMIC = re.compile(
    r"^'(?P<v>.*)' is not a valid value of the (?:atomic|list|union) type '(?P<t>[^']+)'"
)
_LENGTH = re.compile(
    r"length of '(?P<len>\d+)'; this (?:exceeds|underruns) the allowed "
    r"(?:maximum|minimum) length of '(?P<lim>\d+)'"
)
_SET = re.compile(r"set \{(?P<set>.*)\}")
_DIGITS_LIMIT = re.compile(r"allowed \('(?P<lim>[^']+)'\)")


def _local(name: str) -> str:
    return _NS.sub("", name).split(":")[-1]


def _strip_ns(text: str) -> str:
    return _NS.sub("", text)


def _names(text: str) -> list[str]:
    m = _EXPECTED.search(text)
    if not m:
        return []
    return [_local(n.strip()) for n in m.group("names").split(",") if n.strip()]


def _fmt_names(names: list[str], limit: int = 6) -> str:
    shown = ", ".join(f"<{n}>" for n in names[:limit])
    if len(names) > limit:
        shown += f" and {len(names) - limit} more"
    return shown


# --------------------------------------------------------------------------------------
# Location resolution
# --------------------------------------------------------------------------------------

_STEP = re.compile(r"^(?P<name>[^\[]+)(?:\[(?P<idx>\d+)\])?$")


def _resolve_path(part_root: etree._Element, path: str | None) -> etree._Element | None:
    """Walk a libxml2 ``xmlGetNodePath`` path (``/*/*[2]/ns:X``) from the part root."""
    if not path or not path.startswith("/"):
        return None
    steps = [s for s in path.split("/") if s]
    if not steps:
        return None
    node = part_root
    for step in steps[1:]:
        m = _STEP.match(step)
        if not m:
            return None
        name, idx = m.group("name"), int(m.group("idx") or 1)
        if name.startswith(("text()", "@", "comment()")):
            break
        if name == "*":
            candidates = [c for c in node.iterchildren(tag=etree.Element)]
        else:
            local = name.split(":")[-1]
            candidates = [
                c for c in node.iterchildren(tag=etree.Element) if etree.QName(c).localname == local
            ]
        if idx > len(candidates):
            return None
        node = candidates[idx - 1]
    return node


def _element_on_line(
    part_root: etree._Element, line: int, local: str | None
) -> etree._Element | None:
    best: etree._Element | None = None
    for el in part_root.iter(tag=etree.Element):
        if el.sourceline == line and (local is None or etree.QName(el).localname == local):
            best = el
    return best


# --------------------------------------------------------------------------------------
# Mapping
# --------------------------------------------------------------------------------------


@dataclass(frozen=True)
class _Mapped:
    code: IssueCode
    message: str
    hint: str


def _hint_for(local: str, attr: str | None, fallback: str) -> str:
    if attr and attr in ELEMENT_HINTS:
        return ELEMENT_HINTS[attr]
    return ELEMENT_HINTS.get(local, fallback)


def _map_one(
    type_name: str,
    rest: str,
    local: str,
    attr: str | None,
    element: etree._Element | None,
    declared: frozenset[str],
    type_bases: Mapping[str, str],
) -> _Mapped:
    target = f"attribute '{attr}' of <{local}>" if attr else f"<{local}>"
    value_m = _VALUE.search(rest)
    value = value_m.group("v") if value_m else None

    if "PATTERN_VALID" in type_name:
        pat = _QUOTED.findall(rest)
        pattern = pat[-1] if pat else "?"
        return _Mapped(
            IssueCode.XSD_PATTERN,
            f"The value '{value}' of {target} does not match the required format ({pattern}).",
            _hint_for(local, attr, f"Change the value so that it matches the pattern {pattern}."),
        )
    if "ENUMERATION_VALID" in type_name:
        set_m = _SET.search(rest)
        allowed = [s.strip().strip("'") for s in set_m.group("set").split(",")] if set_m else []
        shown = ", ".join(allowed[:12]) + (
            f" and {len(allowed) - 12} more" if len(allowed) > 12 else ""
        )
        return _Mapped(
            IssueCode.XSD_ENUMERATION,
            f"The value '{value}' of {target} is not an allowed code. Allowed: {shown}.",
            _hint_for(local, attr, f"Use one of the allowed codes: {shown}."),
        )
    if (
        "MAXLENGTH_VALID" in type_name
        or "MINLENGTH_VALID" in type_name
        or "LENGTH_VALID" in type_name
    ):
        lm = _LENGTH.search(rest)
        length, limit = (lm.group("len"), lm.group("lim")) if lm else ("?", "?")
        if "MAX" in type_name:
            return _Mapped(
                IssueCode.XSD_MAX_LENGTH,
                f"{target[0].upper() + target[1:]} is {length} characters long; "
                f"the maximum is {limit}.",
                f"Shorten <{local}> to at most {limit} characters.",
            )
        if "MIN" in type_name:
            what = "is empty" if length == "0" else f"is {length} characters long"
            return _Mapped(
                IssueCode.XSD_MIN_LENGTH,
                f"{target[0].upper() + target[1:]} {what}; the minimum is {limit}.",
                f"Provide a value of at least {limit} character(s) for <{local}>, "
                "or remove the element if it is optional.",
            )
    if "FRACTIONDIGITS_VALID" in type_name:
        lim = _DIGITS_LIMIT.search(rest)
        n = lim.group("lim") if lim else "?"
        return _Mapped(
            IssueCode.XSD_FRACTION_DIGITS,
            f"The value '{value}' of {target} has more than {n} decimal places.",
            f"Round <{local}> to at most {n} decimal places "
            "(and no more than its currency allows).",
        )
    if "TOTALDIGITS_VALID" in type_name:
        lim = _DIGITS_LIMIT.search(rest)
        n = lim.group("lim") if lim else "?"
        return _Mapped(
            IssueCode.XSD_TOTAL_DIGITS,
            f"The value '{value}' of {target} has more than {n} digits in total.",
            f"Use at most {n} digits in total for <{local}>.",
        )
    if any(
        k in type_name for k in ("MININCLUSIVE", "MAXINCLUSIVE", "MINEXCLUSIVE", "MAXEXCLUSIVE")
    ):
        lim = _DIGITS_LIMIT.search(rest)
        n = lim.group("lim") if lim else "?"
        bound = {
            "MININCLUSIVE": f"less than the minimum allowed ({n})",
            "MAXINCLUSIVE": f"greater than the maximum allowed ({n})",
            "MINEXCLUSIVE": f"not greater than {n}",
            "MAXEXCLUSIVE": f"not less than {n}",
        }
        which = next(k for k in bound if k in type_name)
        return _Mapped(
            IssueCode.XSD_RANGE,
            f"The value '{value}' of {target} is {bound[which]}.",
            _hint_for(local, attr, f"Use a value within the allowed range (limit {n})."),
        )
    atomic = _ATOMIC.match(rest)
    if "DATATYPE_VALID" in type_name or atomic:
        if atomic:
            bad, type_local = atomic.group("v"), _local(atomic.group("t"))
            base = type_bases.get(type_local, type_local)
            label = _TYPE_LABELS.get(base, f"value of type {type_local}")
            fallback = _TYPE_HINTS.get(base, f"Use a valid {type_local} value.")
            return _Mapped(
                IssueCode.XSD_DATATYPE,
                f"The value '{bad}' of {target} is not a valid {label}.",
                _hint_for(local, attr, fallback),
            )
        return _Mapped(
            IssueCode.XSD_DATATYPE,
            f"The value of {target} has the wrong data type.",
            _hint_for(local, attr, "Check the value's format against the schema."),
        )
    if "COMPLEX_TYPE_4" in type_name:
        missing = _QUOTED.findall(rest)
        name = missing[0] if missing else "?"
        hint = f'Add the {name}="..." attribute to <{local}>.'
        if name == "Ccy":
            hint = f'Add the ISO 4217 currency, e.g. <{local} Ccy="EUR">.'
        return _Mapped(
            IssueCode.XSD_MISSING_ATTRIBUTE,
            f"<{local}> is missing the required attribute '{name}'.",
            hint,
        )
    if "COMPLEX_TYPE_3_2" in type_name:
        return _Mapped(
            IssueCode.XSD_OTHER,
            f"Attribute '{attr}' is not allowed on <{local}>.",
            f"Remove the '{attr}' attribute from <{local}>.",
        )
    if "COMPLEX_TYPE_2" in type_name and "Character content" in rest:
        return _Mapped(
            IssueCode.XSD_OTHER,
            f"<{local}> must contain child elements, not text.",
            _TEXT_IN_ELEMENT_ONLY_HINTS.get(
                local, f"Remove the text inside <{local}> and add the expected child elements."
            ),
        )
    if "CVC_ELT_1" in type_name:
        return _Mapped(
            IssueCode.XSD_UNEXPECTED_ELEMENT,
            f"<{local}> is not a valid root element for this message type.",
            "Check that the root element and its xmlns namespace match the message type "
            '(e.g. <Document xmlns="urn:iso:std:iso:20022:tech:xsd:pacs.008.001.08">).',
        )
    if "ELEMENT_CONTENT" in type_name or "not expected" in rest or "Missing child" in rest:
        return _map_content(rest, local, element, declared)
    return _Mapped(
        IssueCode.XSD_OTHER,
        f"{target[0].upper() + target[1:]}: {_strip_ns(rest).strip()}",
        _hint_for(local, attr, "Correct the element so that it conforms to the message schema."),
    )


def _map_content(
    rest: str, local: str, element: etree._Element | None, declared: frozenset[str]
) -> _Mapped:
    expected = _names(rest)
    if "Missing child element" in rest:
        return _Mapped(
            IssueCode.XSD_MISSING_ELEMENT,
            f"<{local}> is missing required child element(s): expected {_fmt_names(expected)}.",
            f"Add {_fmt_names(expected)} inside <{local}>, following the schema's element order.",
        )
    parent = element.getparent() if element is not None else None
    parent_name = etree.QName(parent).localname if parent is not None else None
    in_parent = f" in <{parent_name}>" if parent_name else ""
    if not expected:
        return _Mapped(
            IssueCode.XSD_UNEXPECTED_ELEMENT,
            f"<{local}> is not allowed{in_parent} at this position.",
            f"Remove <{local}>; no further elements are allowed here, or it appears more "
            "times than the schema permits.",
        )
    if local not in declared:
        return _Mapped(
            IssueCode.XSD_UNEXPECTED_ELEMENT,
            f"<{local}> is not an element of this message type{in_parent}.",
            f"Remove <{local}> or correct its spelling and namespace. At this position the "
            f"schema expects {_fmt_names(expected)}.",
        )
    siblings = (
        {etree.QName(c).localname for c in parent.iterchildren(tag=etree.Element)}
        if parent is not None
        else set()
    )
    if not siblings.intersection(expected):
        return _Mapped(
            IssueCode.XSD_MISSING_ELEMENT,
            f"A required element is missing before <{local}>{in_parent}: "
            f"expected {_fmt_names(expected)}.",
            f"Add the missing element ({_fmt_names(expected)}) before <{local}>.",
        )
    return _Mapped(
        IssueCode.XSD_UNEXPECTED_ELEMENT,
        f"<{local}> is out of order or repeated too often{in_parent}.",
        f"Move <{local}> to its position in the schema's element order (here the schema "
        f"expects {_fmt_names(expected)}), and check that it does not appear more times than "
        "allowed.",
    )


def map_schema_errors(
    entries: Iterable[etree._LogEntry],
    part_root: etree._Element,
    *,
    part: str,
    declared_names: frozenset[str],
    type_bases: Mapping[str, str] | None = None,
) -> list[ValidationIssue]:
    """Convert libxml2 schema log entries for one message part into issues.

    Args:
        entries: The ``error_log`` of an ``XMLSchema`` after validating ``part_root``.
        part_root: The validated ``Document``/``AppHdr`` element. Its tree is used to resolve
            locations, so XPaths are absolute in the original document.
        part: The message identifier, recorded on each issue.
        declared_names: Every element name declared by the schema, used to tell unknown
            elements apart from misplaced ones.
        type_bases: Named simple type to XSD built-in base (see
            :func:`~isorailkit.schemas.registry.simple_type_bases`), used to explain
            datatype errors.
    """
    type_bases = type_bases or {}
    issues: list[ValidationIssue] = []
    seen: set[tuple[str, str | None, str]] = set()
    for entry in entries:
        head = _HEAD.match(entry.message or "")
        if head:
            local, attr, rest = _local(head.group("el")), head.group("attr"), head.group("rest")
        else:
            local, attr, rest = "", None, entry.message or ""
        element = _resolve_path(part_root, entry.path)
        if element is None and entry.line:
            element = _element_on_line(part_root, entry.line, local or None)
        mapped = _map_one(
            entry.type_name, rest.strip(), local, attr, element, declared_names, type_bases
        )
        xpath = readable_xpath(element) if element is not None else None
        if xpath and attr:
            xpath = f"{xpath}/@{attr}"
        line = element.sourceline if element is not None else (entry.line or None)
        key = (mapped.code.value, xpath, mapped.message)
        if key in seen:
            continue
        seen.add(key)
        issues.append(
            ValidationIssue(
                code=mapped.code,
                severity=Severity.ERROR,
                xpath=xpath,
                line=line,
                message=mapped.message,
                remediation_hint=mapped.hint,
                part=part,
            )
        )
    return issues
