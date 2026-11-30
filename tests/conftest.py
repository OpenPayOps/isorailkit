from __future__ import annotations

from pathlib import Path

import pytest

FIXTURES = Path(__file__).parent / "fixtures"
VALID = FIXTURES / "valid"
MT103 = FIXTURES / "mt103"


def read_valid(message_id: str) -> str:
    return (VALID / f"{message_id}.xml").read_text(encoding="utf-8")


def line_of(text: str, needle: str, occurrence: int = 1) -> int:
    """1-based line of the n-th occurrence of ``needle`` in ``text``."""
    idx = -1
    for _ in range(occurrence):
        idx = text.index(needle, idx + 1)
    return text.count("\n", 0, idx) + 1


@pytest.fixture
def pacs008() -> str:
    return read_valid("pacs.008.001.08")


# --------------------------------------------------------------------------------------
# External (user-supplied) schemas, generated from the bundled base XSDs
# --------------------------------------------------------------------------------------

SHAR_ENUM = '<xs:enumeration value="SHAR"/>'


def bundled_xsd(message_id: str) -> str:
    """Text of a bundled base XSD."""
    from importlib.resources import files

    return (
        files("isorailkit.schemas")
        .joinpath("iso20022_base", f"{message_id}.xsd")
        .read_text(encoding="utf-8")
    )


def retargeted(text: str, old: str, new: str) -> str:
    """Rewrite every occurrence of a message identifier (namespace included)."""
    return text.replace(old, new)


@pytest.fixture
def v10_dir(tmp_path: Path) -> Path:
    """A directory holding a ``pacs.008.001.10`` XSD (not bundled)."""
    d = tmp_path / "ext_v10"
    d.mkdir()
    xsd = retargeted(bundled_xsd("pacs.008.001.08"), "pacs.008.001.08", "pacs.008.001.10")
    (d / "pacs.008.001.10.xsd").write_text(xsd, encoding="utf-8")
    return d


@pytest.fixture
def v10_message(tmp_path: Path) -> Path:
    """The valid pacs.008.001.08 fixture, re-labelled as pacs.008.001.10."""
    p = tmp_path / "msg_v10.xml"
    p.write_text(
        retargeted(read_valid("pacs.008.001.08"), "pacs.008.001.08", "pacs.008.001.10"),
        encoding="utf-8",
    )
    return p


@pytest.fixture
def tight_dir(tmp_path: Path) -> Path:
    """A stricter pacs.008.001.08 XSD (ChrgBr SHAR not allowed), like a usage guideline."""
    d = tmp_path / "ext_tight"
    d.mkdir()
    text = bundled_xsd("pacs.008.001.08")
    assert SHAR_ENUM in text
    (d / "pacs.008.001.08.xsd").write_text(text.replace(SHAR_ENUM, ""), encoding="utf-8")
    return d
