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
