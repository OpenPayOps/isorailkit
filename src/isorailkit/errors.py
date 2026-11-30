"""Exception hierarchy for isorailkit.

Library functions that *validate* never raise for bad input; they return a
:class:`~isorailkit.models.ValidationResult`. Exceptions are reserved for lower-level
building blocks (parsing, schema lookup, MT parsing) where there is no result to return.
"""

from __future__ import annotations

__all__ = [
    "IsorailkitError",
    "MT103ParseError",
    "SchemaNotFoundError",
    "XmlParseError",
]


class IsorailkitError(Exception):
    """Base class for every exception raised by isorailkit."""


class XmlParseError(IsorailkitError):
    """Raised when input is not well-formed XML or contains a forbidden DOCTYPE/DTD.

    Attributes:
        code: Stable issue code (``XML_MALFORMED`` or ``XML_DTD_FORBIDDEN``).
        line: 1-based line number where the problem was detected, if known.
    """

    def __init__(self, message: str, *, code: str = "XML_MALFORMED", line: int | None = None):
        super().__init__(message)
        self.message = message
        self.code = code
        self.line = line


class SchemaNotFoundError(IsorailkitError):
    """Raised when a message identifier has no bundled base XSD.

    Attributes:
        message_id: The requested identifier, e.g. ``"pacs.008.001.10"``.
        available: Bundled identifiers in the same message family.
    """

    def __init__(self, message_id: str, available: list[str] | None = None):
        self.message_id = message_id
        self.available = available or []
        hint = f" Bundled versions: {', '.join(self.available)}." if self.available else ""
        super().__init__(f"No bundled schema for '{message_id}'.{hint}")


class MT103ParseError(IsorailkitError):
    """Raised when an MT103 message cannot be parsed.

    Attributes:
        line: 1-based line number in the MT input, if known.
        tag: The MT field tag being parsed (e.g. ``"32A"``), if known.
    """

    def __init__(self, message: str, *, line: int | None = None, tag: str | None = None):
        super().__init__(message)
        self.message = message
        self.line = line
        self.tag = tag
