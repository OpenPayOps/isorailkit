# isorailkit (Open-Source Core)

## Purpose & Scope
Stateless ISO 20022 parsing, base XSD validation, human-readable error mapping, identifier validation, MT103 -> `pacs.008` translation, and CLI (`pip install isorailkit`).

## Commands
- Install/sync: `uv sync`
- Test: `uv run pytest`
- Typecheck: `uv run mypy src`
- Lint & format: `uv run ruff check . && uv run ruff format --check .`

## Architectural Guardrails
1. **Strict Dependency Diet:** Keep runtime dependencies minimal (`lxml`, `typer`, `rich`, `pydantic`). NEVER add `fastapi`, `sqlalchemy`, HTTP server middlewares, or database drivers.
2. **Open-Core Boundary & Wheel Packaging:** Only include free, publicly redistributable XSDs from `iso20022.org` inside `src/isorailkit/schemas/iso20022_base/` and load them via `importlib.resources` so Hatchling bundles them automatically into the PyPI wheel. Never add CBPR+, CHAPS, SEPA, or FedNow proprietary schemas or Schematron packs here.
3. **XML Security:** Always construct parsers using `isorailkit.parser.xml_loader.create_safe_parser()`. Never call `lxml.etree.fromstring()` directly without safe parser options.
4. **Identifier & Currency Determinism:** All IBAN (ISO 7064 Mod-97), BIC (ISO 9362), LEI (ISO 17442), UUIDv4 UETR, and ISO 4217 minor-unit decimal checks in `validation/identifiers.py` must be pure-Python and deterministic with zero external network calls.
5. **Error Mapping Contract:** Validation errors must return structured `ValidationIssue` objects containing `code`, `severity`, `xpath`, `line`, `message`, and `remediation_hint`—never raw `lxml` stack traces.
6. **Public API Stability:** Everything exported in `src/isorailkit/__init__.py` is part of the public SemVer contract. Do not break function signatures without updating tests and docstrings.
7. **Trademark & Descriptive Framing:** Never claim official ISO or SWIFT endorsement. Describe `isorailkit` as an *"independent developer toolkit derived from the ISO 20022 financial messaging standard."*

## Definition of Success (Done Criteria)
A task or sprint is complete ONLY when all of the following pass:
1. **Static Analysis & Style:** `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src` (`strict = true`) all exit with `0` warnings and `0` errors.
2. **Test Suite & Security Coverage:** `uv run pytest` passes 100%, including dedicated tests verifying:
   - XXE / external DTD entity injection rejection (`XmlParseError`).
   - Dynamic discovery and validation across all bundled base XSDs (`pacs.008`, `pacs.009`, `pacs.002`, `pacs.004`, `pain.001`, `pain.002`, `camt.053`, `camt.054`, `head.001`).
   - Structured `ValidationIssue` output with accurate XPath, line numbers, and plain-English `remediation_hint` values.
   - Pure-Python identifier checks (IBAN Mod-97, BIC, LEI, UETR, ISO 4217 decimal precision) and MT103 -> `pacs.008.001.08` translation.
3. **CLI Exit Code & JSON Contract:** `uv run isorailkit validate <file>` returns exit code `0` for valid XML, `1` for schema/semantic validation failures, and `2` for file/parse errors, and `--json` emits valid, parseable `ValidationResult` JSON with zero Rich formatting artifacts.
4. **Wheel Build Integrity:** `uv build` produces a `.whl` containing all `.xsd` files under `isorailkit/schemas/iso20022_base/` and works cleanly when installed into an isolated virtual environment outside the repo directory.

## Definition of Success & Autonomous Verification Loop
After writing or modifying code, **loop autonomously without stopping** through the following verification pipeline until every check passes with zero errors:

1. **Run the Full Verification Gate:**
   `uv run ruff check --fix . && uv run ruff format . && uv run mypy src && uv run pytest`
2. **Self-Heal on Failure (Max 5 Iterations per Blocker):**
   - If `ruff`, `mypy --strict`, or `pytest` fails, inspect the exact error trace, fix the root cause (never silence errors with `# type: ignore` or `# noqa` unless genuinely unavoidable and documented), and re-run the full verification gate from step 1.
   - If the same root failure persists after 5 consecutive attempts, stop and report the exact blocker, attempted fixes, and options.
3. **Final Completion Criteria (All Must Be True Before Concluding):**
   - **Static Analysis & Style:** `uv run ruff check .`, `uv run ruff format --check .`, and `uv run mypy src` (`strict = true`) all exit `0`.
   - **Test Suite & Security Coverage:** `uv run pytest` passes 100%, covering XXE/DTD rejection, dynamic discovery across all bundled base XSDs (`pacs.008`, `pacs.009`, `pacs.002`, `pacs.004`, `pain.001`, `pain.002`, `camt.053`, `camt.054`, `head.001`), structured `ValidationIssue` remediation hints, pure-Python identifier checks, and MT103 -> `pacs.008.001.08` translation.
   - **CLI Exit Code & JSON Contract:** `uv run isorailkit validate <file>` returns `0` (valid), `1` (validation failure), or `2` (file/parse error), and `--json` emits clean, parseable `ValidationResult` JSON with zero Rich formatting artifacts.
   - **Wheel Build Integrity:** `uv build` produces a `.whl` bundling all `.xsd` files under `isorailkit/schemas/iso20022_base/` and validates cleanly when invoked outside the source tree.