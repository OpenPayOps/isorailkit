"""Schema-agnostic semantic checks on an XSD-valid message part.

The checks match elements by local name, so they apply to every ISO 20022 message type:

* ``IBAN``: country length and ISO 7064 Mod-97 checksum
* ``BICFI``, ``AnyBIC``, ``BIC``: ISO 9362 structure and country code
* ``LEI``: ISO 17442 Mod-97 checksum
* ``UETR``: lowercase UUIDv4
* ``Ccy`` elements: active ISO 4217 code
* any element with a ``Ccy`` attribute (amounts): ISO 4217 code and minor-unit precision
"""

from __future__ import annotations

from collections.abc import Callable

from lxml import etree

from isorailkit.models import ValidationIssue
from isorailkit.parser.detect import readable_xpath
from isorailkit.validation.identifiers import (
    validate_amount,
    validate_bic,
    validate_currency,
    validate_iban,
    validate_lei,
    validate_uetr,
)

__all__ = ["check_semantics"]

_TEXT_CHECKS: dict[str, Callable[[str], list[ValidationIssue]]] = {
    "IBAN": validate_iban,
    "BICFI": validate_bic,
    "AnyBIC": validate_bic,
    "BIC": validate_bic,
    "LEI": validate_lei,
    "UETR": validate_uetr,
    "Ccy": validate_currency,
}


def _locate(
    issues: list[ValidationIssue], el: etree._Element, part: str, attr: str | None = None
) -> list[ValidationIssue]:
    xpath = readable_xpath(el) + (f"/@{attr}" if attr else "")
    return [
        i.model_copy(update={"xpath": xpath, "line": el.sourceline, "part": part}) for i in issues
    ]


def check_semantics(part_root: etree._Element, *, part: str) -> list[ValidationIssue]:
    """Run identifier and currency checks over every element of one message part.

    Args:
        part_root: The ``Document`` or ``AppHdr`` element.
        part: The message identifier, recorded on each issue.

    Returns:
        Issues in document order.
    """
    issues: list[ValidationIssue] = []
    for el in part_root.iter(tag=etree.Element):
        local = etree.QName(el).localname
        text = (el.text or "").strip()
        check = _TEXT_CHECKS.get(local)
        if check is not None and text:
            issues.extend(_locate(check(text), el, part))
        ccy = el.get("Ccy")
        if ccy is not None and text:
            issues.extend(_locate(validate_amount(text, ccy), el, part))
    return issues
