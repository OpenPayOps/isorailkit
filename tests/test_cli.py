"""CLI exit codes and the --json contract."""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from isorailkit import TranslationResult, ValidationResult
from isorailkit.cli import app
from isorailkit.schemas.registry import SCHEMA_PATH_ENV
from tests.conftest import MT103, VALID

runner = CliRunner()
GOOD = VALID / "pacs.008.001.08.xml"
GOOD_IBAN, BAD_IBAN = "DE89370400440532013000", "DE89370400440532013001"
ANSI = "\x1b["


@pytest.fixture
def bad_file(tmp_path: Path) -> Path:
    p = tmp_path / "bad.xml"
    p.write_text(GOOD.read_text().replace("<ChrgBr>SHAR</ChrgBr>", "<ChrgBr>XXXX</ChrgBr>"))
    return p


@pytest.fixture
def inputs(tmp_path: Path, bad_file: Path) -> dict[str, tuple[Path, int, str]]:
    xxe = tmp_path / "xxe.xml"
    xxe.write_bytes(
        b'<?xml version="1.0"?>\n<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>\n<r>&x;</r>'
    )
    malformed = tmp_path / "malformed.xml"
    malformed.write_text("<Document>\n<unclosed>\n</Document>")
    unbundled = tmp_path / "unbundled.xml"
    unbundled.write_text(GOOD.read_text().replace("pacs.008.001.08", "pacs.008.001.10"))
    non_iso = tmp_path / "non_iso.xml"
    non_iso.write_text("<Invoice/>")
    semantic = tmp_path / "semantic.xml"
    semantic.write_text(GOOD.read_text().replace(GOOD_IBAN, BAD_IBAN))
    return {
        "valid": (GOOD, 0, "valid"),
        "invalid": (bad_file, 1, "invalid"),
        "semantic": (semantic, 1, "invalid"),
        "xxe": (xxe, 2, "error"),
        "malformed": (malformed, 2, "error"),
        "unbundled": (unbundled, 2, "error"),
        "non_iso": (non_iso, 2, "error"),
        "missing": (tmp_path / "missing.xml", 2, "error"),
    }


CASES = ["valid", "invalid", "semantic", "xxe", "malformed", "unbundled", "non_iso", "missing"]


@pytest.mark.parametrize("case", CASES)
def test_validate_exit_codes(inputs: dict[str, tuple[Path, int, str]], case: str) -> None:
    path, code, _ = inputs[case]
    result = runner.invoke(app, ["validate", str(path)])
    assert result.exit_code == code, result.output


@pytest.mark.parametrize("case", CASES)
def test_validate_json_contract(inputs: dict[str, tuple[Path, int, str]], case: str) -> None:
    path, code, status = inputs[case]
    result = runner.invoke(app, ["validate", str(path), "--json"])
    assert result.exit_code == code
    assert ANSI not in result.stdout
    assert result.stderr == ""
    payload = json.loads(result.stdout)
    assert payload["status"] == status
    assert payload["valid"] is (status == "valid")
    parsed = ValidationResult.model_validate(payload)
    assert parsed.status == status
    for issue in payload["issues"]:
        assert set(issue) == {
            "code",
            "severity",
            "xpath",
            "line",
            "message",
            "remediation_hint",
            "part",
        }


def test_validate_human_output(bad_file: Path) -> None:
    result = runner.invoke(app, ["validate", str(bad_file)], env={"COLUMNS": "200"})
    assert "INVALID" in result.stdout
    assert "XSD_ENUMERATION" in result.stdout
    assert "/Document/FIToFICstmrCdtTrf/CdtTrfTxInf/ChrgBr" in result.stdout


def test_validate_stdin() -> None:
    result = runner.invoke(app, ["validate", "-", "--json"], input=GOOD.read_bytes())
    assert result.exit_code == 0
    assert json.loads(result.stdout)["source"] == "<stdin>"


def test_validate_schema_override_and_no_semantic(bad_file: Path, tmp_path: Path) -> None:
    result = runner.invoke(app, ["validate", str(GOOD), "--schema", "pacs.009.001.08", "--json"])
    assert result.exit_code == 1
    semantic = tmp_path / "s.xml"
    semantic.write_text(GOOD.read_text().replace(GOOD_IBAN, BAD_IBAN))
    assert runner.invoke(app, ["validate", str(semantic), "--no-semantic"]).exit_code == 0


def test_json_has_no_ansi_even_when_color_is_forced(bad_file: Path) -> None:
    env = {**os.environ, "FORCE_COLOR": "1", "TERM": "xterm-256color", "COLUMNS": "80"}
    proc = subprocess.run(
        [sys.executable, "-m", "isorailkit", "validate", str(bad_file), "--json"],
        capture_output=True,
        env=env,
        check=False,
    )
    assert proc.returncode == 1
    assert b"\x1b[" not in proc.stdout
    assert json.loads(proc.stdout)["status"] == "invalid"


def test_schemas_command() -> None:
    result = runner.invoke(app, ["schemas", "--json"])
    assert result.exit_code == 0
    ids = [s["message_id"] for s in json.loads(result.stdout)]
    assert "pacs.008.001.08" in ids and "head.001.001.02" in ids
    human = runner.invoke(app, ["schemas"])
    assert "pacs.008.001.08" in human.stdout


@pytest.mark.parametrize(
    ("args", "code"),
    [
        (["iban", "DE89370400440532013000"], 0),
        (["iban", "DE89370400440532013001"], 1),
        (["bic", "TESTDEFFXXX"], 0),
        (["bic", "testdeff"], 1),
        (["lei", "5299000J2N45DDNE4Y28"], 0),
        (["uetr", "eb6305c9-1f7f-49de-aed0-16487c27b42d"], 0),
        (["uetr", "nope"], 1),
    ],
)
def test_check_command(args: list[str], code: int) -> None:
    result = runner.invoke(app, ["check", *args])
    assert result.exit_code == code
    as_json = runner.invoke(app, ["check", *args, "--json"])
    payload = json.loads(as_json.stdout)
    assert payload["valid"] is (code == 0)
    assert ANSI not in as_json.stdout


def test_translate_to_stdout() -> None:
    result = runner.invoke(app, ["translate", "mt103", str(MT103 / "full.txt")])
    assert result.exit_code == 0
    assert result.stdout.startswith("<?xml")
    assert "VALID" in result.stderr


def test_translate_to_file(tmp_path: Path) -> None:
    out = tmp_path / "out.xml"
    result = runner.invoke(app, ["translate", "mt103", str(MT103 / "full.txt"), "-o", str(out)])
    assert result.exit_code == 0
    assert out.read_text().startswith("<?xml")
    check = runner.invoke(app, ["validate", str(out), "--json"])
    assert check.exit_code == 0


def test_translate_json() -> None:
    result = runner.invoke(
        app, ["translate", "mt103", str(MT103 / "full.txt"), "--json", "--msg-id", "X1"]
    )
    assert result.exit_code == 0
    assert ANSI not in result.stdout
    parsed = TranslationResult.model_validate_json(result.stdout)
    assert parsed.xml is not None and "<MsgId>X1</MsgId>" in parsed.xml
    assert parsed.validation is not None and parsed.validation.status == "valid"


def test_translate_errors(tmp_path: Path) -> None:
    bad = tmp_path / "bad.txt"
    bad.write_text(":20:REF\n:32A:BAD\n")
    result = runner.invoke(app, ["translate", "mt103", str(bad), "--json"])
    assert result.exit_code == 2
    payload = json.loads(result.stdout)
    assert payload["status"] == "error"
    assert payload["xml"] is None
    assert payload["issues"][0]["code"] == "MT_PARSE"
    missing = runner.invoke(app, ["translate", "mt103", str(tmp_path / "nope.txt"), "--json"])
    assert missing.exit_code == 2
    assert json.loads(missing.stdout)["issues"][0]["code"] == "FILE_UNREADABLE"
    human = runner.invoke(app, ["translate", "mt103", str(bad)])
    assert human.exit_code == 2
    assert "MT_PARSE" in human.stderr


def test_translate_invalid_output_exit_code(tmp_path: Path) -> None:
    mt = tmp_path / "jpy.txt"
    mt.write_text(
        ":20:REF\n:23B:CRED\n:32A:261130JPY100,5\n:50K:ORDERING\n:59:BENEFICIARY\n:71A:SHA\n"
    )
    result = runner.invoke(app, ["translate", "mt103", str(mt), "--json"])
    assert result.exit_code == 1
    assert json.loads(result.stdout)["status"] == "invalid"


def test_no_args_shows_help() -> None:
    result = runner.invoke(app, [])
    assert "validate" in result.output


# --------------------------------------------------------------------------------------
# User-supplied schemas: --schema-path, ISORAILKIT_SCHEMA_PATH, --no-bundled
# --------------------------------------------------------------------------------------


def _json(args: list[str], env: dict[str, str] | None = None) -> tuple[int, dict[str, object]]:
    result = runner.invoke(app, args, env=env)
    assert ANSI not in result.stdout
    assert result.stderr == ""
    return result.exit_code, json.loads(result.stdout)


def test_validate_with_schema_path(v10_dir: Path, v10_message: Path, tmp_path: Path) -> None:
    code, payload = _json(["validate", str(v10_message), "--json"])
    assert code == 2
    code, payload = _json(["validate", str(v10_message), "--schema-path", str(v10_dir), "--json"])
    assert code == 0
    assert ValidationResult.model_validate(payload).parts[0].schema_source == str(
        (v10_dir / "pacs.008.001.10.xsd").resolve()
    )
    bad = tmp_path / "bad_v10.xml"
    bad.write_text(v10_message.read_text().replace("<ChrgBr>SHAR</ChrgBr>", "<ChrgBr>XX</ChrgBr>"))
    code, payload = _json(["validate", str(bad), "-S", str(v10_dir), "--json"])
    assert code == 1
    assert payload["status"] == "invalid"


def test_validate_with_schema_path_env(v10_dir: Path, v10_message: Path) -> None:
    code, _ = _json(["validate", str(v10_message), "--json"], env={SCHEMA_PATH_ENV: str(v10_dir)})
    assert code == 0


def test_schema_path_overrides_bundled(tight_dir: Path) -> None:
    code, payload = _json(["validate", str(GOOD), "-S", str(tight_dir), "--json"])
    assert code == 1
    issues = payload["issues"]
    assert isinstance(issues, list) and issues[0]["code"] == "XSD_ENUMERATION"


def test_bad_schema_path_is_exit_2(tmp_path: Path) -> None:
    code, payload = _json(["validate", str(GOOD), "-S", str(tmp_path / "nope"), "--json"])
    assert code == 2
    parsed = ValidationResult.model_validate(payload)
    assert parsed.status == "error"
    assert parsed.issues[0].code == "SCHEMA_UNREADABLE"
    assert parsed.issues[0].remediation_hint
    human = runner.invoke(app, ["validate", str(GOOD), "-S", str(tmp_path / "nope")])
    assert human.exit_code == 2
    assert "SCHEMA_UNREADABLE" in human.stdout


def test_invalid_schema_file_is_exit_2(tmp_path: Path) -> None:
    evil = tmp_path / "evil.xsd"
    evil.write_text(
        '<?xml version="1.0"?>\n<!DOCTYPE x [<!ENTITY e SYSTEM "file:///etc/passwd">]>\n<x/>'
    )
    code, payload = _json(["validate", str(GOOD), "-S", str(evil), "--json"])
    assert code == 2
    issues = payload["issues"]
    assert isinstance(issues, list) and issues[0]["code"] == "SCHEMA_INVALID"


def test_no_bundled(v10_dir: Path, v10_message: Path) -> None:
    code, payload = _json(["validate", str(GOOD), "--no-bundled", "-S", str(v10_dir), "--json"])
    assert code == 2
    issues = payload["issues"]
    assert isinstance(issues, list) and issues[0]["code"] == "MESSAGE_UNSUPPORTED"
    code, _ = _json(["validate", str(v10_message), "--no-bundled", "-S", str(v10_dir), "--json"])
    assert code == 0


def test_force_external_schema(v10_dir: Path, v10_message: Path) -> None:
    args = ["validate", str(v10_message), "--schema", "pacs.008.001.10", "-S", str(v10_dir)]
    code, _ = _json([*args, "--json"])
    assert code == 0


def test_human_output_names_external_schema(v10_dir: Path, v10_message: Path) -> None:
    result = runner.invoke(
        app, ["validate", str(v10_message), "-S", str(v10_dir)], env={"COLUMNS": "300"}
    )
    assert result.exit_code == 0
    assert "pacs.008.001.10 via" in result.stdout


def test_schemas_command_with_schema_path(v10_dir: Path, tmp_path: Path) -> None:
    result = runner.invoke(app, ["schemas", "-S", str(v10_dir), "--json"])
    assert result.exit_code == 0
    rows = {s["message_id"]: s for s in json.loads(result.stdout)}
    assert rows["pacs.008.001.10"]["origin"] == "external"
    assert rows["pacs.008.001.10"]["path"].endswith("pacs.008.001.10.xsd")
    assert rows["pacs.008.001.08"]["origin"] == "bundled"
    assert rows["pacs.008.001.08"]["path"] is None
    only = runner.invoke(app, ["schemas", "--no-bundled", "-S", str(v10_dir), "--json"])
    assert [s["message_id"] for s in json.loads(only.stdout)] == ["pacs.008.001.10"]
    human = runner.invoke(app, ["schemas", "-S", str(v10_dir)], env={"COLUMNS": "300"})
    assert "pacs.008.001.10.xsd" in human.stdout and "bundled" in human.stdout
    code, payload = _json(["schemas", "-S", str(tmp_path / "nope"), "--json"])
    assert code == 2
    issues = payload["issues"]
    assert isinstance(issues, list) and issues[0]["code"] == "SCHEMA_UNREADABLE"
    assert runner.invoke(app, ["schemas", "-S", str(tmp_path / "nope")]).exit_code == 2


def test_translate_with_schema_path(tight_dir: Path, tmp_path: Path) -> None:
    mt = str(MT103 / "full.txt")
    code, payload = _json(["translate", "mt103", mt, "-S", str(tight_dir), "--json"])
    assert code == 1
    assert payload["status"] == "invalid"
    code, payload = _json(["translate", "mt103", mt, "-S", str(tmp_path / "nope"), "--json"])
    assert code == 2
    parsed = TranslationResult.model_validate(payload)
    assert parsed.xml is None
    assert parsed.issues[0].code == "SCHEMA_UNREADABLE"
