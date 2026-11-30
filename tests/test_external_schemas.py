"""User-supplied XSDs loaded at runtime through SchemaRegistry.

All schemas here are generated in tmp_path, either from the bundled base XSDs or as small
synthetic ISO-namespaced schemas, so no proprietary schema ever lands in the repository.
"""

from __future__ import annotations

import os
import threading
from pathlib import Path

import pytest

from isorailkit import (
    SchemaLoadError,
    SchemaNotFoundError,
    SchemaRegistry,
    detect_message_types,
    list_schemas,
    translate_mt103,
    validate,
    validate_file,
)
from isorailkit.schemas.registry import SCHEMA_PATH_ENV
from tests.conftest import MT103, VALID, bundled_xsd

NS = "urn:iso:std:iso:20022:tech:xsd:test.001.001.01"
XS = 'xmlns:xs="http://www.w3.org/2001/XMLSchema"'


def _main_including(location: str) -> str:
    return (
        '<?xml version="1.0"?>\n'
        f'<xs:schema xmlns="{NS}" {XS} elementFormDefault="qualified" targetNamespace="{NS}">\n'
        f'  <xs:include schemaLocation="{location}"/>\n'
        '  <xs:element name="Document" type="Doc"/>\n'
        "</xs:schema>\n"
    )


FRAGMENT = (
    '<?xml version="1.0"?>\n'
    f'<xs:schema xmlns="{NS}" {XS} elementFormDefault="qualified" targetNamespace="{NS}">\n'
    '  <xs:complexType name="Doc"><xs:sequence>\n'
    '    <xs:element name="Id" type="Max5Text"/>\n'
    "  </xs:sequence></xs:complexType>\n"
    '  <xs:simpleType name="Max5Text"><xs:restriction base="xs:string">\n'
    '    <xs:maxLength value="5"/>\n'
    "  </xs:restriction></xs:simpleType>\n"
    "</xs:schema>\n"
)


def _msg(value: str) -> str:
    return f'<Document xmlns="{NS}"><Id>{value}</Id></Document>'


def _write(path: Path, text: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


@pytest.fixture
def root(tmp_path: Path) -> Path:
    d = tmp_path / "schemas"
    d.mkdir()
    return d


# --------------------------------------------------------------------------------------
# Unbundled versions and precedence
# --------------------------------------------------------------------------------------


def test_unbundled_version_needs_external_schema(v10_dir: Path, v10_message: Path) -> None:
    without = validate_file(v10_message)
    assert without.status == "error"
    issue = without.issues[0]
    assert issue.code == "MESSAGE_UNSUPPORTED"
    assert "--schema-path" in issue.remediation_hint
    assert "pacs.008.001.08" in issue.remediation_hint  # available family versions

    registry = SchemaRegistry([v10_dir])
    result = validate_file(v10_message, schemas=registry)
    assert result.status == "valid", result.issues
    part = result.parts[0]
    assert part.message_id == "pacs.008.001.10"
    assert part.supported
    assert part.schema_source == str((v10_dir / "pacs.008.001.10.xsd").resolve())


def test_registry_lists_bundled_and_external(v10_dir: Path) -> None:
    registry = SchemaRegistry([v10_dir])
    ids = [s.message_id for s in registry.list_schemas()]
    assert ids == sorted(ids)
    assert set(ids) == {s.message_id for s in list_schemas()} | {"pacs.008.001.10"}
    info = registry.get_info("pacs.008.001.10")
    assert info.origin == "external"
    assert info.path is not None and Path(info.path).is_absolute()
    assert info.filename == "pacs.008.001.10.xsd"
    assert info.root_element == "Document"
    assert registry.family_versions("pacs.008.001.99") == [
        "pacs.008.001.08",
        "pacs.008.001.10",
        "pacs.008.001.14",
    ]
    assert "pacs.008.001.10" in registry
    assert registry.paths == (str(v10_dir),)
    assert registry.include_bundled
    assert "SchemaRegistry(" in repr(registry)
    # The library default stays bundled-only.
    assert "pacs.008.001.10" not in {s.message_id for s in list_schemas()}


def test_external_overrides_bundled(tight_dir: Path) -> None:
    good = (VALID / "pacs.008.001.08.xml").read_bytes()
    assert validate(good).status == "valid"
    result = validate(good, schemas=SchemaRegistry([tight_dir]))
    assert result.status == "invalid"
    assert [i.code for i in result.errors] == ["XSD_ENUMERATION"]
    assert result.parts[0].schema_source == str((tight_dir / "pacs.008.001.08.xsd").resolve())
    assert SchemaRegistry([tight_dir]).get_info("pacs.008.001.08").origin == "external"


def test_first_path_wins(tmp_path: Path, tight_dir: Path) -> None:
    loose = tmp_path / "loose"
    _write(loose / "base.xsd", bundled_xsd("pacs.008.001.08"))
    good = (VALID / "pacs.008.001.08.xml").read_bytes()
    assert validate(good, schemas=SchemaRegistry([tight_dir, loose])).status == "invalid"
    assert validate(good, schemas=SchemaRegistry([loose, tight_dir])).status == "valid"


def test_without_bundled(v10_dir: Path) -> None:
    registry = SchemaRegistry([v10_dir], include_bundled=False)
    assert [s.message_id for s in registry.list_schemas()] == ["pacs.008.001.10"]
    assert not registry.include_bundled
    result = validate_file(VALID / "pacs.008.001.08.xml", schemas=registry)
    assert result.status == "error"
    assert result.issues[0].code == "MESSAGE_UNSUPPORTED"
    assert SchemaRegistry(include_bundled=False).list_schemas() == []


def test_forced_external_message_type(v10_dir: Path, v10_message: Path) -> None:
    registry = SchemaRegistry([v10_dir])
    result = validate_file(v10_message, message_type="pacs.008.001.10", schemas=registry)
    assert result.status == "valid"
    assert result.parts[0].schema_source is not None
    assert result.parts[0].schema_source != "bundled"


def test_detect_uses_registry(v10_dir: Path, v10_message: Path) -> None:
    xml = v10_message.read_bytes()
    assert not detect_message_types(xml)[0].supported
    assert detect_message_types(xml)[0].schema_source is None
    part = detect_message_types(xml, schemas=SchemaRegistry([v10_dir]))[0]
    assert part.supported and part.schema_source is not None


def test_single_file_path(v10_dir: Path, v10_message: Path) -> None:
    registry = SchemaRegistry([v10_dir / "pacs.008.001.10.xsd"])
    assert validate_file(v10_message, schemas=registry).status == "valid"


def test_translate_mt103_with_external_schema(tight_dir: Path) -> None:
    mt = (MT103 / "full.txt").read_text()
    assert translate_mt103(mt).status == "valid"
    result = translate_mt103(mt, schemas=SchemaRegistry([tight_dir]))
    assert result.status == "invalid"
    assert result.validation is not None
    assert result.validation.parts[0].schema_source is not None


def test_from_env(tmp_path: Path, v10_dir: Path, tight_dir: Path) -> None:
    env = {SCHEMA_PATH_ENV: os.pathsep.join([str(v10_dir), "", str(tight_dir)])}
    registry = SchemaRegistry.from_env(environ=env)
    assert registry.paths == (str(v10_dir), str(tight_dir))
    assert registry.get_info("pacs.008.001.08").origin == "external"
    # Explicit paths come first.
    loose = tmp_path / "loose"
    _write(loose / "base.xsd", bundled_xsd("pacs.008.001.08"))
    registry = SchemaRegistry.from_env([loose], environ=env)
    assert registry.get_info("pacs.008.001.08").path == str((loose / "base.xsd").resolve())
    assert SchemaRegistry.from_env(environ={}).list_schemas() == list_schemas()


def test_from_env_reads_os_environ(monkeypatch: pytest.MonkeyPatch, v10_dir: Path) -> None:
    monkeypatch.setenv(SCHEMA_PATH_ENV, str(v10_dir))
    assert "pacs.008.001.10" in SchemaRegistry.from_env()
    # The library default never reads the environment.
    assert all(s.origin == "bundled" for s in list_schemas())


def test_cache_is_per_registry_and_per_thread(v10_dir: Path) -> None:
    a, b = SchemaRegistry([v10_dir]), SchemaRegistry([v10_dir])
    schema = a.get_schema("pacs.008.001.10")
    assert a.get_schema("pacs.008.001.10") is schema
    assert b.get_schema("pacs.008.001.10") is not schema
    other: list[object] = []
    t = threading.Thread(target=lambda: other.append(a.get_schema("pacs.008.001.10")))
    t.start()
    t.join()
    assert other and other[0] is not schema
    assert "Document" in a.declared_element_names("pacs.008.001.10")
    assert a.simple_type_bases("pacs.008.001.10")["ISODateTime"] == "dateTime"


def test_unknown_message_in_registry(v10_dir: Path) -> None:
    with pytest.raises(SchemaNotFoundError) as info:
        SchemaRegistry([v10_dir]).get_schema("pacs.008.001.99")
    assert "pacs.008.001.10" in info.value.available


# --------------------------------------------------------------------------------------
# Includes and imports: sandboxed to the supplied directory
# --------------------------------------------------------------------------------------


def test_include_inside_root(root: Path) -> None:
    _write(root / "main.xsd", _main_including("types/common.xsd"))
    _write(root / "types" / "common.xsd", FRAGMENT)
    registry = SchemaRegistry([root])
    # The fragment has no global element, so the scan skips it.
    assert [s.filename for s in registry.list_schemas() if s.origin == "external"] == ["main.xsd"]
    assert validate(_msg("abc"), schemas=registry).status == "valid"
    bad = validate(_msg("abcdefg"), schemas=registry)
    assert bad.status == "invalid"
    assert bad.errors[0].code == "XSD_MAX_LENGTH"


def test_include_via_file_url_inside_root(root: Path) -> None:
    common = _write(root / "common.xsd", FRAGMENT)
    _write(root / "main.xsd", _main_including(common.resolve().as_uri()))
    assert validate(_msg("abc"), schemas=SchemaRegistry([root])).status == "valid"


def test_import_of_other_namespace_inside_root(root: Path) -> None:
    _write(
        root / "main.xsd",
        '<?xml version="1.0"?>\n'
        f'<xs:schema xmlns="{NS}" xmlns:c="urn:example:common" {XS} '
        f'elementFormDefault="qualified" targetNamespace="{NS}">\n'
        '  <xs:import namespace="urn:example:common" schemaLocation="lib/common.xsd"/>\n'
        '  <xs:element name="Document" type="c:Doc"/>\n'
        "</xs:schema>\n",
    )
    _write(
        root / "lib" / "common.xsd",
        f'<?xml version="1.0"?>\n<xs:schema {XS} targetNamespace="urn:example:common">\n'
        '  <xs:complexType name="Doc"><xs:sequence>\n'
        '    <xs:element name="Id" type="xs:string"/>\n'
        "  </xs:sequence></xs:complexType>\n"
        "</xs:schema>\n",
    )
    registry = SchemaRegistry([root])  # lib/common.xsd is skipped: non-ISO namespace
    assert [s.message_id for s in registry.list_schemas() if s.origin == "external"] == [
        "test.001.001.01"
    ]
    msg = f'<t:Document xmlns:t="{NS}"><Id>x</Id></t:Document>'
    assert validate(msg, schemas=registry).status == "valid"


def _escape_cases(tmp_path: Path, root: Path) -> dict[str, str]:
    outside = _write(tmp_path / "outside.xsd", FRAGMENT)
    link = root / "link.xsd"
    link.symlink_to(outside)
    _write(
        root / "doctype.inc",
        '<?xml version="1.0"?>\n<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>\n'
        + FRAGMENT.split("\n", 1)[1],
    )
    return {
        "parent": "../outside.xsd",
        "absolute": str(outside.resolve()),
        "symlink": "link.xsd",
        "http": "http://127.0.0.1:9/common.xsd",
        "file_url_outside": outside.resolve().as_uri(),
        "missing": "nope.xsd",
        "doctype": "doctype.inc",
        # libxml2 cannot build a URI from these on any OS, so it fails before the resolver
        # runs; the error must still explain the include rules.
        "windows_drive_path": "C:\\outside\\outside.xsd",
        "windows_unc_path": "\\\\server\\share\\outside.xsd",
    }


@pytest.mark.parametrize(
    "case",
    [
        "parent",
        "absolute",
        "symlink",
        "http",
        "file_url_outside",
        "missing",
        "doctype",
        "windows_drive_path",
        "windows_unc_path",
    ],
)
def test_include_escapes_are_blocked(tmp_path: Path, root: Path, case: str) -> None:
    location = _escape_cases(tmp_path, root)[case]
    _write(root / "main.xsd", _main_including(location))
    registry = SchemaRegistry([root])
    with pytest.raises(SchemaLoadError) as info:
        registry.get_schema("test.001.001.01")
    assert info.value.code == "SCHEMA_INVALID"
    assert "local files inside" in info.value.message

    result = validate(_msg("abc"), schemas=registry)
    assert result.status == "error"
    issue = result.issues[0]
    assert issue.code == "SCHEMA_INVALID"
    assert issue.part == "test.001.001.01"
    assert issue.remediation_hint


def test_parent_include_allowed_when_root_contains_it(tmp_path: Path, root: Path) -> None:
    """Control for the escape tests: the same include works once it is inside the root."""
    _write(tmp_path / "outside.xsd", FRAGMENT)
    _write(root / "main.xsd", _main_including("../outside.xsd"))
    assert validate(_msg("abc"), schemas=SchemaRegistry([root])).status == "error"
    assert validate(_msg("abc"), schemas=SchemaRegistry([tmp_path])).status == "valid"


# --------------------------------------------------------------------------------------
# Load errors
# --------------------------------------------------------------------------------------


def _load_error(path: Path) -> SchemaLoadError:
    with pytest.raises(SchemaLoadError) as info:
        SchemaRegistry([path])
    return info.value


def test_missing_path(tmp_path: Path) -> None:
    err = _load_error(tmp_path / "nope")
    assert err.code == "SCHEMA_UNREADABLE"
    assert "does not exist" in err.message


def test_malformed_xsd(root: Path) -> None:
    _write(root / "broken.xsd", "<xs:schema")
    err = _load_error(root)
    assert err.code == "SCHEMA_INVALID"
    assert "cannot be parsed" in err.message


def test_doctype_in_main_xsd_is_rejected(root: Path) -> None:
    xsd = bundled_xsd("pacs.008.001.08").replace(
        '<?xml version="1.0" encoding="UTF-8"?>',
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>',
    )
    _write(root / "evil.xsd", xsd)
    err = _load_error(root)
    assert err.code == "SCHEMA_INVALID"
    assert "DOCTYPE" in err.message


def test_non_iso_namespace_explicit_file(root: Path) -> None:
    f = _write(
        root / "other.xsd",
        f'<xs:schema {XS} targetNamespace="urn:example"><xs:element name="A"/></xs:schema>',
    )
    err = _load_error(f)
    assert err.code == "SCHEMA_INVALID"
    assert "not an ISO 20022 message namespace" in err.message


def test_no_global_element_explicit_file(root: Path) -> None:
    err = _load_error(_write(root / "frag.xsd", FRAGMENT))
    assert "declares no global element" in err.message


def test_not_an_xsd(root: Path) -> None:
    err = _load_error(_write(root / "schema.txt", "x"))
    assert "must be an .xsd file" in err.message
    err = _load_error(_write(root / "fake.xsd", "<root/>"))
    assert "is not an XML Schema" in err.message


def test_directory_without_message_schemas(root: Path) -> None:
    _write(root / "frag.xsd", FRAGMENT)
    err = _load_error(root)
    assert "No ISO 20022 message schemas found" in err.message


def test_duplicate_message_id_in_one_directory(root: Path) -> None:
    _write(root / "a.xsd", bundled_xsd("pacs.008.001.08"))
    _write(root / "nested" / "b.xsd", bundled_xsd("pacs.008.001.08"))
    err = _load_error(root)
    assert err.code == "SCHEMA_INVALID"
    assert "pacs.008.001.08" in err.message
    assert "first path wins" in err.message


def test_schema_deleted_after_discovery(root: Path) -> None:
    xsd = bundled_xsd("pacs.008.001.08").replace("pacs.008.001.08", "pacs.008.001.10")
    f = _write(root / "v10.xsd", xsd)
    registry = SchemaRegistry([root])
    f.unlink()
    msg = (VALID / "pacs.008.001.08.xml").read_text().replace("pacs.008.001.08", "pacs.008.001.10")
    result = validate(msg, schemas=registry)
    assert result.status == "error"
    assert result.issues[0].code == "SCHEMA_UNREADABLE"
