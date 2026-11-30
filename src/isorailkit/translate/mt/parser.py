"""Tokenizer for SWIFT MT FIN messages: blocks ``{1:}`` to ``{5:}`` and block-4 fields.

The input can be a complete FIN message (header blocks optional) or just the block-4
text (``:20:...`` lines). CRLF and LF line endings are both accepted.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from isorailkit.errors import MT103ParseError

__all__ = ["MTField", "MTMessage", "parse_mt"]

_FIELD_START = re.compile(r"^:(?P<tag>\d{2}[A-Z]?):(?P<rest>.*)$")
_USER_HEADER_TAG = re.compile(r"\{(?P<tag>\d{3}):(?P<value>[^{}]*)\}")


@dataclass(frozen=True)
class MTField:
    """One block-4 field.

    Attributes:
        tag: Tag including option letter, e.g. ``"50K"`` or ``"59"``.
        value: Field content; lines are joined with ``\\n``.
        line: 1-based line of the field tag in the original input.
    """

    tag: str
    value: str
    line: int

    @property
    def number(self) -> str:
        """The two-digit tag number without option letter, e.g. ``"50"``."""
        return self.tag[:2]

    @property
    def option(self) -> str:
        """The option letter, or ``""`` when there is none."""
        return self.tag[2:]

    @property
    def lines(self) -> list[str]:
        """The field content split into lines."""
        return self.value.split("\n")


@dataclass(frozen=True)
class MTMessage:
    """A tokenized MT message.

    Attributes:
        basic_header: Block 1 content, e.g. ``"F01BANKBEBBAXXX0000000000"``.
        application_header: Block 2 content, e.g. ``"I103BANKDEFFXXXXN"``.
        user_header: Block 3 tags, e.g. ``{"121": "eb63...", "119": "STP"}``.
        fields: Block 4 fields in order.
        trailer: Raw block 5 content.
    """

    basic_header: str | None = None
    application_header: str | None = None
    user_header: dict[str, str] = field(default_factory=dict)
    fields: list[MTField] = field(default_factory=list)
    trailer: str | None = None

    def get(self, number: str) -> MTField | None:
        """Return the first field whose tag number (with any option) is ``number``."""
        for f in self.fields:
            if f.tag == number or f.number == number:
                return f
        return None

    def get_all(self, number: str) -> list[MTField]:
        """Return every field whose tag number (with any option) is ``number``."""
        return [f for f in self.fields if f.tag == number or f.number == number]

    @property
    def message_type(self) -> str | None:
        """The MT type from block 2, e.g. ``"103"``, if block 2 is present."""
        app = self.application_header
        if app and len(app) >= 4 and app[0] in "IO":
            return app[1:4]
        return None


def _line_of(text: str, offset: int) -> int:
    return text.count("\n", 0, offset) + 1


def _split_blocks(text: str) -> tuple[dict[str, tuple[str, int]], list[str]]:
    """Split ``{n:...}`` blocks, honouring nested braces (blocks 3 and 5)."""
    blocks: dict[str, tuple[str, int]] = {}
    order: list[str] = []
    i, n = 0, len(text)
    while i < n:
        if text[i].isspace():
            i += 1
            continue
        if text[i] != "{":
            raise MT103ParseError(
                f"Unexpected character {text[i]!r} outside a {{n:...}} block.",
                line=_line_of(text, i),
            )
        colon = text.find(":", i)
        if colon < 0:
            raise MT103ParseError("Unterminated block header.", line=_line_of(text, i))
        name = text[i + 1 : colon]
        if not name.isalnum():
            raise MT103ParseError(f"Invalid block identifier {name!r}.", line=_line_of(text, i))
        depth, j = 1, colon + 1
        while j < n and depth:
            if text[j] == "{":
                depth += 1
            elif text[j] == "}":
                depth -= 1
            j += 1
        if depth:
            raise MT103ParseError(f"Block {name} is not closed with '}}'.", line=_line_of(text, i))
        if name in blocks:
            raise MT103ParseError(f"Block {name} appears more than once.", line=_line_of(text, i))
        blocks[name] = (text[colon + 1 : j - 1], colon + 1)
        order.append(name)
        i = j
    return blocks, order


def _parse_block4(body: str, base_line: int) -> list[MTField]:
    fields: list[MTField] = []
    tag: str | None = None
    tag_line = 0
    buf: list[str] = []
    lines = body.split("\n")
    for idx, raw in enumerate(lines):
        line = raw.rstrip("\r")
        lineno = base_line + idx
        if line.strip() == "-" and all(not rest.strip() for rest in lines[idx + 1 :]):
            break
        m = _FIELD_START.match(line)
        if m:
            if tag is not None:
                fields.append(MTField(tag, "\n".join(buf), tag_line))
            tag, tag_line, buf = m.group("tag"), lineno, [m.group("rest")]
            continue
        if tag is None:
            if not line.strip():
                continue
            raise MT103ParseError(f"Text before the first field tag: {line[:40]!r}.", line=lineno)
        buf.append(line)
    if tag is not None:
        fields.append(MTField(tag, "\n".join(buf), tag_line))
    return fields


def parse_mt(text: str) -> MTMessage:
    """Tokenize an MT message.

    Args:
        text: A full FIN message (``{1:...}{2:...}{4:...-}``) or only the block-4 text.

    Returns:
        The tokenized message. No MT103-specific rules are applied here.

    Raises:
        MT103ParseError: If the block structure or field layout is malformed.
    """
    text = text.replace("\r\n", "\n").replace("\r", "\n").lstrip("﻿")
    stripped = text.strip()
    if not stripped:
        raise MT103ParseError("The MT message is empty.", line=1)

    if not stripped.startswith("{"):
        leading = len(text) - len(text.lstrip())
        return MTMessage(fields=_parse_block4(text.strip(), _line_of(text, leading)))

    blocks, _ = _split_blocks(text)
    if "4" not in blocks:
        raise MT103ParseError("The message has no text block {4:...}.", line=1)
    body, offset = blocks["4"]
    base_line = _line_of(text, offset)
    if body.startswith("\n"):
        body = body[1:]
        base_line += 1
    user_header = {
        m.group("tag"): m.group("value")
        for m in _USER_HEADER_TAG.finditer(blocks.get("3", ("", 0))[0])
    }
    return MTMessage(
        basic_header=blocks["1"][0] if "1" in blocks else None,
        application_header=blocks["2"][0] if "2" in blocks else None,
        user_header=user_header,
        fields=_parse_block4(body, base_line),
        trailer=blocks["5"][0] if "5" in blocks else None,
    )
