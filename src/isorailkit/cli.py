"""``isorailkit`` command-line interface.

Exit codes for ``validate`` and ``translate``: ``0`` valid, ``1`` validation failure, ``2``
file, parse or unsupported-input error.

``--json`` writes exactly one JSON document to stdout, with no Rich markup or ANSI codes.

Schemas: the bundled base XSDs are always available unless ``--no-bundled`` is given. Add
your own with ``--schema-path`` (repeatable; files or directories) or the
``ISORAILKIT_SCHEMA_PATH`` environment variable (``os.pathsep``-separated). External XSDs
override bundled ones with the same message identifier. ``--schema-path`` entries come before
the environment variable's.
"""

from __future__ import annotations

import json
import sys
from enum import StrEnum
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from isorailkit.errors import MT103ParseError, SchemaLoadError
from isorailkit.models import (
    IssueCode,
    Severity,
    Status,
    TranslationResult,
    ValidationIssue,
    ValidationResult,
)
from isorailkit.schemas.registry import SCHEMA_PATH_ENV, SchemaRegistry
from isorailkit.translate.mt103_to_pacs008 import translate_mt103
from isorailkit.validation import identifiers
from isorailkit.validation.validator import schema_load_issue, validate, validate_file

__all__ = ["app"]

EXIT_CODES: dict[Status, int] = {"valid": 0, "invalid": 1, "error": 2}

app = typer.Typer(
    name="isorailkit",
    help="Independent developer toolkit derived from the ISO 20022 financial messaging "
    "standard: validate messages, check identifiers and translate MT103 to pacs.008.",
    no_args_is_help=True,
    add_completion=False,
    pretty_exceptions_enable=False,
)
translate_app = typer.Typer(help="Translate legacy MT messages to ISO 20022.", no_args_is_help=True)
app.add_typer(translate_app, name="translate")

SchemaPathOption = Annotated[
    list[Path] | None,
    typer.Option(
        "--schema-path",
        "-S",
        help="An .xsd file or a directory of .xsd files to use in addition to the bundled "
        "schemas (repeatable). Overrides bundled schemas with the same message ID. Also read "
        f"from ${SCHEMA_PATH_ENV}.",
    ),
]
NoBundledOption = Annotated[
    bool,
    typer.Option("--no-bundled", help="Use only the schemas from --schema-path / the env var."),
]

_SEVERITY_STYLE = {Severity.ERROR: "bold red", Severity.WARNING: "yellow", Severity.INFO: "cyan"}
_STATUS_STYLE = {"valid": "bold green", "invalid": "bold red", "error": "bold magenta"}


def _write_json(payload: str) -> None:
    sys.stdout.write(payload)
    sys.stdout.write("\n")
    sys.stdout.flush()


def _issues_table(issues: list[ValidationIssue]) -> Table:
    table = Table(show_lines=True, expand=True)
    table.add_column("Severity", no_wrap=True)
    table.add_column("Code", no_wrap=True)
    table.add_column("Line", justify="right", no_wrap=True)
    table.add_column("Location / message / fix", ratio=1, overflow="fold")
    for issue in issues:
        where = issue.xpath or "(document)"
        detail = f"[bold]{where}[/bold]\n{issue.message}\n[dim]Fix:[/dim] {issue.remediation_hint}"
        table.add_row(
            f"[{_SEVERITY_STYLE[issue.severity]}]{issue.severity.value}[/]",
            issue.code.value,
            str(issue.line) if issue.line is not None else "",
            detail,
            end_section=False,
        )
    return table


def _load_registry(paths: list[Path] | None, no_bundled: bool) -> SchemaRegistry | SchemaLoadError:
    try:
        return SchemaRegistry.from_env(paths or [], include_bundled=not no_bundled)
    except SchemaLoadError as exc:
        return exc


def _part_label(message_id: str, schema_source: str | None) -> str:
    if schema_source in (None, "bundled"):
        return message_id
    return f"{message_id} via {schema_source}"


def _render_validation(result: ValidationResult, console: Console) -> None:
    label = result.source or "input"
    parts = (
        ", ".join(_part_label(p.message_id, p.schema_source) for p in result.parts)
        or "no ISO 20022 parts"
    )
    console.print(
        f"[{_STATUS_STYLE[result.status]}]{result.status.upper()}[/] {label} ({parts})",
        highlight=False,
    )
    if result.issues:
        console.print(_issues_table(result.issues))
    errors, warnings = len(result.errors), len(result.warnings)
    console.print(f"{errors} error(s), {warnings} warning(s)", highlight=False)


def _read_input(file: str) -> bytes:
    if file == "-":
        return sys.stdin.buffer.read()
    return Path(file).read_bytes()


@app.command("validate")
def validate_command(
    file: Annotated[str, typer.Argument(help="XML file to validate, or '-' for stdin.")],
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit the ValidationResult as JSON.")
    ] = False,
    schema: Annotated[
        str | None,
        typer.Option(
            "--schema",
            help="Force a schema by message ID (bundled or from --schema-path), "
            "e.g. pacs.008.001.08.",
        ),
    ] = None,
    no_semantic: Annotated[
        bool, typer.Option("--no-semantic", help="Skip identifier and currency checks.")
    ] = False,
    schema_path: SchemaPathOption = None,
    no_bundled: NoBundledOption = False,
) -> None:
    """Validate an ISO 20022 message against its XSD and semantic checks."""
    source = "<stdin>" if file == "-" else file
    registry = _load_registry(schema_path, no_bundled)
    if isinstance(registry, SchemaLoadError):
        result = ValidationResult.from_issues([schema_load_issue(registry)], source=source)
    elif file == "-":
        result = validate(
            sys.stdin.buffer.read(),
            message_type=schema,
            semantic=not no_semantic,
            source=source,
            schemas=registry,
        )
    else:
        result = validate_file(
            file, message_type=schema, semantic=not no_semantic, schemas=registry
        )
    if json_output:
        _write_json(result.model_dump_json(indent=2))
    else:
        _render_validation(result, Console(highlight=False))
    raise typer.Exit(EXIT_CODES[result.status])


@app.command("schemas")
def schemas_command(
    json_output: Annotated[bool, typer.Option("--json", help="Emit JSON.")] = False,
    schema_path: SchemaPathOption = None,
    no_bundled: NoBundledOption = False,
) -> None:
    """List the available ISO 20022 schemas: bundled ones and any you supply.

    Exit code 0, or 2 if a supplied schema path cannot be loaded.
    """
    registry = _load_registry(schema_path, no_bundled)
    if isinstance(registry, SchemaLoadError):
        result = ValidationResult.from_issues([schema_load_issue(registry)])
        if json_output:
            _write_json(result.model_dump_json(indent=2))
        else:
            _render_validation(result, Console(highlight=False))
        raise typer.Exit(EXIT_CODES[result.status])
    schemas = registry.list_schemas()
    if json_output:
        _write_json(json.dumps([s.model_dump() for s in schemas], indent=2))
        return
    table = Table(title="Available ISO 20022 schemas")
    table.add_column("Message")
    table.add_column("Root")
    table.add_column("Namespace")
    table.add_column("Source", overflow="fold")
    for s in schemas:
        table.add_row(s.message_id, s.root_element, s.namespace, s.source)
    Console(highlight=False).print(table)


class IdentifierKind(StrEnum):
    """Identifier types accepted by ``isorailkit check``."""

    iban = "iban"
    bic = "bic"
    lei = "lei"
    uetr = "uetr"


_CHECKS = {
    IdentifierKind.iban: identifiers.validate_iban,
    IdentifierKind.bic: identifiers.validate_bic,
    IdentifierKind.lei: identifiers.validate_lei,
    IdentifierKind.uetr: identifiers.validate_uetr,
}


@app.command("check")
def check_command(
    kind: Annotated[IdentifierKind, typer.Argument(help="Identifier type.")],
    value: Annotated[str, typer.Argument(help="Value to check.")],
    json_output: Annotated[bool, typer.Option("--json", help="Emit JSON.")] = False,
) -> None:
    """Check a single IBAN, BIC, LEI or UETR. Exit code 0 if valid, 1 otherwise."""
    issues = _CHECKS[kind](value)
    valid = not any(i.severity is Severity.ERROR for i in issues)
    if json_output:
        payload = {
            "kind": kind.value,
            "value": value,
            "valid": valid,
            "issues": [i.model_dump(mode="json") for i in issues],
        }
        _write_json(json.dumps(payload, indent=2))
    else:
        console = Console(highlight=False)
        style = "bold green" if valid else "bold red"
        console.print(f"[{style}]{'VALID' if valid else 'INVALID'}[/] {kind.value.upper()} {value}")
        for issue in issues:
            console.print(
                f"  [{_SEVERITY_STYLE[issue.severity]}]{issue.code.value}[/] {issue.message}\n"
                f"  [dim]Fix:[/dim] {issue.remediation_hint}"
            )
    raise typer.Exit(0 if valid else 1)


def _input_error(code: IssueCode, message: str, hint: str, line: int | None) -> TranslationResult:
    return TranslationResult(
        issues=[
            ValidationIssue(
                code=code,
                severity=Severity.ERROR,
                line=line,
                message=message,
                remediation_hint=hint,
            )
        ]
    )


def _translate(file: str, msg_id: str | None, registry: SchemaRegistry) -> TranslationResult:
    try:
        raw = _read_input(file)
    except OSError as exc:
        return _input_error(
            IssueCode.FILE_UNREADABLE,
            f"Cannot read '{file}': {exc.strerror or exc.__class__.__name__}.",
            "Check that the path is correct and that the file is readable.",
            None,
        )
    try:
        return translate_mt103(
            raw.decode("utf-8", errors="replace"), msg_id=msg_id, schemas=registry
        )
    except MT103ParseError as exc:
        return _input_error(
            IssueCode.MT_PARSE,
            exc.message,
            "Fix the MT103 at the reported line. Each field starts with ':TAG:' on a new "
            "line, and :20:, :23B:, :32A:, :50a:, :59a: and :71A: are mandatory.",
            exc.line,
        )


@translate_app.command("mt103")
def translate_mt103_command(
    file: Annotated[str, typer.Argument(help="MT103 file, or '-' for stdin.")],
    output: Annotated[
        Path | None,
        typer.Option("--output", "-o", help="Write the pacs.008.001.08 XML to this file."),
    ] = None,
    json_output: Annotated[
        bool, typer.Option("--json", help="Emit the TranslationResult (including XML) as JSON.")
    ] = False,
    msg_id: Annotated[
        str | None, typer.Option("--msg-id", help="GrpHdr/MsgId (default: field :20:).")
    ] = None,
    schema_path: SchemaPathOption = None,
    no_bundled: NoBundledOption = False,
) -> None:
    """Translate an MT103 into an ISO 20022 pacs.008.001.08 message.

    The output is validated against the pacs.008.001.08 XSD: the bundled one, or your own
    from --schema-path.
    """
    registry = _load_registry(schema_path, no_bundled)
    if isinstance(registry, SchemaLoadError):
        result = TranslationResult(issues=[schema_load_issue(registry)])
    else:
        result = _translate(file, msg_id, registry)

    if output is not None and result.xml is not None:
        output.write_text(result.xml, encoding="utf-8")

    if json_output:
        _write_json(result.model_dump_json(indent=2))
    else:
        if output is None and result.xml is not None:
            sys.stdout.write(result.xml)
        console = Console(stderr=output is None, highlight=False)
        console.print(
            f"[{_STATUS_STYLE[result.status]}]{result.status.upper()}[/] MT103 -> pacs.008.001.08"
            + (f" written to {output}" if output is not None and result.xml is not None else ""),
            highlight=False,
        )
        issues = list(result.issues) + (result.validation.issues if result.validation else [])
        if issues:
            console.print(_issues_table(issues))
    raise typer.Exit(EXIT_CODES[result.status])


def main() -> None:  # pragma: no cover - console entry point convenience
    """Run the CLI."""
    app()
