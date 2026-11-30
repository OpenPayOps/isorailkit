"""Dynamic discovery and validation across every bundled base XSD."""

from __future__ import annotations

import threading
from importlib.resources import files

import pytest

from isorailkit import SchemaInfo, SchemaNotFoundError, list_schemas, validate_file
from isorailkit.schemas.registry import (
    ISO20022_NS_PREFIX,
    declared_element_names,
    family_of,
    get_schema,
    get_schema_info,
    is_bundled,
)
from tests.conftest import VALID

SCHEMAS = list_schemas()
REQUIRED_FAMILIES = {
    "pacs.008",
    "pacs.009",
    "pacs.002",
    "pacs.004",
    "pain.001",
    "pain.002",
    "camt.053",
    "camt.054",
    "head.001",
}


def test_discovers_every_xsd_on_disk() -> None:
    on_disk = sorted(
        t.name
        for t in files("isorailkit.schemas").joinpath("iso20022_base").iterdir()
        if t.name.endswith(".xsd")
    )
    assert sorted(s.filename for s in SCHEMAS) == on_disk
    assert len(SCHEMAS) >= len(REQUIRED_FAMILIES)


def test_required_families_are_bundled() -> None:
    assert {family_of(s.message_id) for s in SCHEMAS} >= REQUIRED_FAMILIES


@pytest.mark.parametrize("info", SCHEMAS, ids=lambda s: s.message_id)
def test_schema_metadata(info: SchemaInfo) -> None:
    assert info.namespace == ISO20022_NS_PREFIX + info.message_id
    assert info.filename == f"{info.message_id}.xsd"
    expected_root = "AppHdr" if info.message_id.startswith("head.") else "Document"
    assert info.root_element == expected_root
    assert info.origin == "bundled"
    assert info.path is None
    assert info.source == "bundled"
    assert is_bundled(info.message_id)
    assert get_schema_info(info.message_id) == info


@pytest.mark.parametrize("info", SCHEMAS, ids=lambda s: s.message_id)
def test_schema_compiles(info: SchemaInfo) -> None:
    schema = get_schema(info.message_id)
    assert get_schema(info.message_id) is schema  # cached within a thread
    assert info.root_element in declared_element_names(info.message_id)


@pytest.mark.parametrize("info", SCHEMAS, ids=lambda s: s.message_id)
def test_every_schema_has_a_valid_fixture(info: SchemaInfo) -> None:
    fixture = VALID / f"{info.message_id}.xml"
    assert fixture.exists(), f"add a minimal valid fixture for {info.message_id}"
    result = validate_file(fixture)
    assert result.status == "valid", result.issues
    assert result.issues == []
    assert [p.message_id for p in result.parts] == [info.message_id]
    assert result.parts[0].supported


def test_unknown_schema() -> None:
    with pytest.raises(SchemaNotFoundError) as info:
        get_schema("pacs.008.001.99")
    assert info.value.available == ["pacs.008.001.08", "pacs.008.001.14"]
    assert not is_bundled("pacs.008.001.99")


def test_schema_cache_is_per_thread() -> None:
    main = get_schema("pacs.008.001.08")
    other: list[object] = []
    t = threading.Thread(target=lambda: other.append(get_schema("pacs.008.001.08")))
    t.start()
    t.join()
    assert other and other[0] is not main


def test_concurrent_validation_is_isolated() -> None:
    good = (VALID / "pacs.008.001.08.xml").read_bytes()
    bad = good.replace(b"<ChrgBr>SHAR</ChrgBr>", b"<ChrgBr>XXXX</ChrgBr>")
    results: dict[int, str] = {}

    def work(i: int) -> None:
        from isorailkit import validate

        results[i] = validate(good if i % 2 else bad).status

    threads = [threading.Thread(target=work, args=(i,)) for i in range(16)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    assert all(results[i] == ("valid" if i % 2 else "invalid") for i in range(16))
