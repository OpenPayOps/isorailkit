# isorailkit architecture

isorailkit is an independent developer toolkit derived from the ISO 20022 financial messaging standard. This document explains how the package is put together: the layers, how a message flows through validation and translation, the security model, and the contracts that callers rely on. It is written for contributors and for anyone who needs to judge whether the library is safe to embed.

> isorailkit is not affiliated with, endorsed by, or certified by ISO or SWIFT.

Code references name the function or class and link to its file. They don't use line numbers, which change with every edit.

## Contents

1. [Scope and non-goals](#1-scope-and-non-goals)
2. [Package layout](#2-package-layout)
3. [Layering](#3-layering)
4. [Validation pipeline](#4-validation-pipeline)
5. [XML security model](#5-xml-security-model)
6. [Schema registry](#6-schema-registry)
7. [Error-mapping contract](#7-error-mapping-contract)
8. [Identifier and currency checks](#8-identifier-and-currency-checks)
9. [MT103 → pacs.008.001.08 translation](#9-mt103--pacs00800108-translation)
10. [CLI contract](#10-cli-contract)
11. [Public API and versioning](#11-public-api-and-versioning)
12. [Concurrency and statelessness](#12-concurrency-and-statelessness)
13. [Packaging, CI and release](#13-packaging-ci-and-release)
14. [Extending isorailkit](#14-extending-isorailkit)

## 1. Scope and non-goals

**In scope.** isorailkit is stateless and works offline. It provides:

- hardened XML parsing;
- validation against the bundled base ISO 20022 XSDs or against XSDs supplied at runtime;
- plain-English `ValidationIssue`s;
- pure-Python identifier checks;
- MT103 → `pacs.008.001.08` translation;
- a CLI with a stable exit-code and JSON contract.

**Out of scope, by design (the open-core boundary):**

- **Proprietary rule sets.** There are no CBPR+, SEPA, CHAPS or FedNow usage-guideline schemas and no Schematron packs. Only freely redistributable base XSDs from iso20022.org ship in the wheel. Users who are licensed to use other schemas load them at runtime ([§6](#6-schema-registry)).
- **Servers and storage.** There is no web framework, HTTP middleware, database driver or persistent state.
- **Network access.** No schema, code list or registry is ever fetched over the network.

**Runtime dependencies** are deliberately limited to four packages:

| Package | Used for |
|---|---|
| `lxml` | XML parsing and XSD validation (libxml2) |
| `pydantic` | Immutable result models with a JSON contract |
| `typer` | CLI argument parsing |
| `rich` | Human-readable terminal output (never in `--json` mode) |

## 2. Package layout

```text
src/isorailkit/
├── __init__.py              Public API re-exports; __all__ is the SemVer contract
├── __main__.py              `python -m isorailkit` → CLI
├── cli.py                   Typer app: validate, schemas, check, translate mt103
├── errors.py                Exception hierarchy (low-level building blocks only)
├── models.py                Pydantic models, Severity, IssueCode, status rules
├── py.typed                 PEP 561 marker: the package ships type information
├── parser/
│   ├── xml_loader.py        create_safe_parser, parse_xml, parse_schema_file, DOCTYPE defence
│   └── detect.py            Finds Document/AppHdr parts, readable XPaths
├── schemas/
│   ├── registry.py          SchemaRegistry: bundled and external XSD discovery and compilation
│   └── iso20022_base/       Bundled base XSDs (*.xsd), discovered at runtime
├── validation/
│   ├── validator.py         validate, validate_file, validate_tree: orchestration
│   ├── error_mapping.py     libxml2 error log → ValidationIssue
│   ├── semantic.py          Identifier and currency checks on XSD-valid parts
│   ├── identifiers.py       IBAN, BIC, LEI, UETR, ISO 4217 (pure Python)
│   └── _reference_data.py   Static tables: IBAN lengths, countries, currencies, MT clearing codes
└── translate/
    ├── mt/parser.py         FIN tokenizer: blocks 1–5 → MTMessage / MTField
    ├── mt/fields.py         Typed MT field parsers (32A, 50a, 52a–57a, 59a, 13C, …)
    └── mt103_to_pacs008.py  Mapping → intermediate Pacs008 model → XML → self-validation
```

## 3. Layering

Each module imports only from the layers below it, and there are no import cycles. `errors` and `models` sit at the bottom and import nothing from the package.

```mermaid
flowchart BT
    errors["errors"]
    models["models"]
    refdata["validation/_reference_data"]
    loader["parser/xml_loader"]
    registry["schemas/registry"]
    detect["parser/detect"]
    identifiers["validation/identifiers"]
    mapping["validation/error_mapping"]
    semantic["validation/semantic"]
    validator["validation/validator"]
    mtparser["translate/mt/parser"]
    mtfields["translate/mt/fields"]
    mt103["translate/mt103_to_pacs008"]
    cli["cli"]

    loader --> errors
    registry --> loader & errors & models
    detect --> registry & loader & models
    identifiers --> models & refdata
    mapping --> detect & models
    semantic --> identifiers & detect & models
    validator --> mapping & semantic & detect & registry & loader & errors & models
    mtparser --> errors
    mtfields --> mtparser & errors
    mt103 --> validator & mtfields & mtparser & identifiers & refdata & registry & models & errors
    cli --> validator & mt103 & identifiers & registry & models & errors
```

Arrows point from a module to the modules it imports. [`__init__.py`](../src/isorailkit/__init__.py) re-exports the public names from every layer, and [`__main__.py`](../src/isorailkit/__main__.py) starts the CLI.

## 4. Validation pipeline

[`validate_file`](../src/isorailkit/validation/validator.py), [`validate`](../src/isorailkit/validation/validator.py) and [`validate_tree`](../src/isorailkit/validation/validator.py) **never raise for bad input**. Every problem, including an unreadable file, malformed XML, a forbidden DTD or a broken user schema, comes back inside a `ValidationResult`. Exceptions in [`errors.py`](../src/isorailkit/errors.py) are raised only by low-level building blocks such as `parse_xml`, `SchemaRegistry(...)` and `translate_mt103`, which a caller uses directly.

```mermaid
flowchart TD
    A["validate_file(path)"] -->|"read_bytes (OSError → FILE_UNREADABLE)"| B["validate(xml)"]
    B --> C["parse_xml: safe parser (§5)"]
    C -->|"XmlParseError → XML_MALFORMED / XML_DTD_FORBIDDEN"| R
    C --> D["validate_tree"]
    D --> E["resolve_registry(schemas): default = bundled only"]
    E --> F["find_parts: Document / AppHdr parts, envelope-aware"]
    F -->|"message_type given"| F2["_forced_targets"]
    F -->|"no parts → MESSAGE_NOT_ISO20022"| R
    F --> G{"for each part"}
    F2 --> G
    G -->|"not in registry → MESSAGE_UNSUPPORTED"| R
    G --> H["registry.get_schema(id)"]
    H -->|"SchemaLoadError → SCHEMA_UNREADABLE / SCHEMA_INVALID"| R
    H --> I["schema.validate(part element)"]
    I -->|"invalid"| J["map_schema_errors → XSD_* issues"]
    I -->|"valid and semantic=True"| K["check_semantics → IBAN_*, BIC_*, LEI_*, UETR_*, CURRENCY_*, AMOUNT_*"]
    J --> R["ValidationResult.from_issues → status_for"]
    K --> R
```

The steps in detail:

1. **Read.** `validate_file` reads the file as bytes. The CLI reads stdin when given `-`. Bytes are preferred because libxml2 then honours the encoding declared in the document.
2. **Parse safely.** [`parse_xml`](../src/isorailkit/parser/xml_loader.py) applies the three-layer DOCTYPE defence described in [§5](#5-xml-security-model).
3. **Find message parts.** [`find_parts`](../src/isorailkit/parser/detect.py) looks for elements named `Document` or `AppHdr` (`ISO_ROOT_NAMES`) in a namespace that starts with `urn:iso:std:iso:20022:tech:xsd:`. If the root itself is such an element, it is the only part. Otherwise a depth-first walk of the envelope collects the parts in document order, without descending into a part once it is found. A business application header plus its document, wrapped in any envelope, therefore validates as two parts. Each `MessagePart` records:
   - whether the registry has a schema for it (`supported`);
   - where that schema comes from (`schema_source`, either `"bundled"` or an absolute path).
4. **Force a schema (optional).** If the caller passes `message_type` (CLI `--schema`), [`_forced_targets`](../src/isorailkit/validation/validator.py) points the matching part at that schema, whatever its namespace says.
5. **Validate each part against its XSD.** [`_validate_part`](../src/isorailkit/validation/validator.py) compiles the schema (or fetches it from cache) and validates the part's element, not the whole document. This is why envelopes work.
6. **Map errors.** On failure, the libxml2 error log goes through [`map_schema_errors`](../src/isorailkit/validation/error_mapping.py) ([§7](#7-error-mapping-contract)).
7. **Run semantic checks.** These run only on parts that are XSD-valid, and only when `semantic=True`. [`check_semantics`](../src/isorailkit/validation/semantic.py) matches elements by local name, so the same checks work for every message type:

   | Element | Check |
   |---|---|
   | `IBAN` | Country length and ISO 7064 Mod-97 checksum |
   | `BICFI`, `AnyBIC`, `BIC` | ISO 9362 structure and country code |
   | `LEI` | ISO 17442 checksum |
   | `UETR` | Lowercase UUIDv4 |
   | `Ccy` elements | Active ISO 4217 currency code |
   | Any element with a `Ccy` attribute | Currency code and minor-unit precision of the amount |

8. **Set the status.** [`status_for`](../src/isorailkit/models.py) decides the result:

   | Issues found | `status` |
   |---|---|
   | Any error whose code is in `INPUT_ERROR_CODES` | `error` |
   | Any other error | `invalid` |
   | No errors | `valid` |

   Warnings never invalidate a message.

## 5. XML security model

Payment messages arrive from outside the trust boundary, so all XML is hostile until parsed. This includes isorailkit's own bundled XSDs. ISO 20022 messages never need a DTD, so **any `DOCTYPE` is rejected**. Three independent layers in [`xml_loader.py`](../src/isorailkit/parser/xml_loader.py) enforce this:

1. **Prolog scan before libxml2.** `_find_prolog_doctype` scans the bytes before the root element, skipping comments and processing instructions, and rejects `<!DOCTYPE`.
   - It works out the encoding from the BOM, or from null-byte patterns for UTF-16 and UTF-32, so an attacker can't hide the DOCTYPE by switching encodings.
   - This layer exists because libxml2 still fetches external *parameter* entities in the internal subset even with `resolve_entities=False`. Parser options alone are not enough.
2. **A hardened parser with a deny-all resolver.** [`create_safe_parser`](../src/isorailkit/parser/xml_loader.py) builds an `lxml.etree.XMLParser` with these settings:
   - `resolve_entities=False`
   - `no_network=True`
   - `load_dtd=False`
   - `dtd_validation=False`
   - `huge_tree=False`

   It also attaches `_DenyAllResolver`, which refuses every external load (files, URLs and catalogs) by raising `_ExternalLoadBlockedError`. That error is reported as `XML_DTD_FORBIDDEN`.
3. **A post-parse check.** If the parsed tree still carries a doctype or an internal DTD, it is rejected.

A fresh parser is created on every call, because lxml parsers are not thread-safe.

**User-supplied XSDs.** These are the only documents allowed to load other files. [`parse_schema_file`](../src/isorailkit/parser/xml_loader.py) gives them a `_SandboxedFileResolver` in place of the deny-all resolver.

- It allows `xs:include` and `xs:import` only for local paths or `file:` URLs that resolve **inside the include root**: the directory the user supplied, or the parent directory of a single file.
- It follows symlinks before the containment check, so a symlink can't escape the root.
- It refuses any file that contains a DOCTYPE.
- It never returns `None`, so libxml2 can't fall back to its default loader.

Code elsewhere in the package must never call `lxml.etree.fromstring()` or `etree.parse()` without one of these parsers. This rule is enforced in review and covered by `tests/test_xml_loader.py`, which includes XXE, billion-laughs, UTF-16-encoded XXE and XInclude cases.

## 6. Schema registry

[`SchemaRegistry`](../src/isorailkit/schemas/registry.py) is the set of XSDs available for validation. A message identifier such as `pacs.008.001.08` is the namespace with `urn:iso:std:iso:20022:tech:xsd:` stripped off (`message_id_from_namespace`).

**Bundled schemas.**
- `_bundled_entries` discovers every `*.xsd` in `isorailkit/schemas/iso20022_base/` with `importlib.resources`. Nothing is hard-coded, and the same code works from a source checkout, an installed wheel or a zip import.
- The XSDs themselves go through `parse_xml`, so they get the deny-all parser.
- The discovered list is computed once (`@functools.cache`).
- [`default_registry`](../src/isorailkit/schemas/registry.py) is the cached bundled-only registry that `resolve_registry(None)` returns.

**External schemas.**
- `SchemaRegistry(paths)` scans each file or directory when it is constructed (`_scan_path`). Directories are scanned recursively.
- A file counts as a message schema if it has an ISO 20022 target namespace and a global `Document` or `AppHdr` element.
- While scanning a directory, files without one are treated as include/import fragments and skipped.
- A file named explicitly must be a message schema.
- Two files in one directory that declare the same identifier raise `SCHEMA_INVALID`.
- Bad paths fail at construction, never halfway through a validation run.

**Precedence.** The first source that declares an identifier wins, checked in this order:

1. explicit `paths`, in the order given (CLI `--schema-path`);
2. `$ISORAILKIT_SCHEMA_PATH`, split on `os.pathsep`, read only by `SchemaRegistry.from_env()`;
3. the bundled base schemas, unless `include_bundled=False` (CLI `--no-bundled`).

The Python API never reads the environment variable unless the caller asks for it with `from_env()`.

**Compilation.**
- [`get_schema`](../src/isorailkit/schemas/registry.py) compiles a schema on first use and caches it **per registry, per thread** (`threading.local`). An lxml `XMLSchema` keeps its error log as mutable state, so one instance must not be shared between threads.
- Compile failures become `SchemaLoadError(code="SCHEMA_INVALID")` via `_compile_error`.
- The registry also extracts schema facts that the error mapper uses, each computed once per registry:
  - `declared_element_names`, which tells an unknown element apart from a misplaced one;
  - `simple_type_bases`, which explains datatype errors in terms of the base type.

## 7. Error-mapping contract

Callers never see raw lxml or libxml2 output. Every problem is a [`ValidationIssue`](../src/isorailkit/models.py):

| Field | Meaning |
|---|---|
| `code` | A stable `IssueCode` |
| `severity` | `error`, `warning` or `info` |
| `xpath` | Readable, namespace-free XPath. A 1-based position is added only where siblings share a name, for example `/Document/FIToFICstmrCdtTrf/CdtTrfTxInf[2]/ChrgBr`. `None` when there is no location. |
| `line` | Source line, or `None` |
| `message` | What is wrong, in plain English |
| `remediation_hint` | How to fix it |
| `part` | Message identifier of the part the issue belongs to |

**Issue codes** ([`IssueCode`](../src/isorailkit/models.py)):

| Group | Codes | Status effect |
|---|---|---|
| Input | `XML_MALFORMED`, `XML_DTD_FORBIDDEN`, `FILE_UNREADABLE`, `MESSAGE_NOT_ISO20022`, `MESSAGE_UNSUPPORTED`, `SCHEMA_UNREADABLE`, `SCHEMA_INVALID`, `MT_PARSE` (`INPUT_ERROR_CODES`) | `error` (exit 2) |
| XSD | `XSD_MISSING_ELEMENT`, `XSD_UNEXPECTED_ELEMENT`, `XSD_PATTERN`, `XSD_ENUMERATION`, `XSD_MAX_LENGTH`, `XSD_MIN_LENGTH`, `XSD_DATATYPE`, `XSD_TOTAL_DIGITS`, `XSD_FRACTION_DIGITS`, `XSD_RANGE`, `XSD_MISSING_ATTRIBUTE`, `XSD_OTHER` | `invalid` (exit 1) |
| Semantic | `IBAN_FORMAT`, `IBAN_LENGTH`, `IBAN_CHECKSUM`, `BIC_FORMAT`, `BIC_COUNTRY`, `LEI_FORMAT`, `LEI_CHECKSUM`, `UETR_FORMAT`, `CURRENCY_UNKNOWN`, `AMOUNT_PRECISION` | `invalid` if severity is `error`; warnings don't count |
| MT translation | `MT_FIELD_UNMAPPED`, `MT_FIELD_TRUNCATED`, `MT_FIELD_LOSSY` (warnings) | none on their own |

**How mapping works** ([`error_mapping.py`](../src/isorailkit/validation/error_mapping.py)). For each libxml2 log entry, `map_schema_errors` does three things:

1. **Find the element.** `_resolve_path` walks the libxml2 path inside the part. If that fails, `_element_on_line` falls back to the reported line.
2. **Classify the error.** `_map_one` sorts the entry into an `XSD_*` code by its `type_name`. Content-model errors go to `_map_content`, which uses `declared_element_names` to tell "unknown element" from "element in the wrong place" from "required element missing".
3. **Rewrite the message.** The message is rewritten in plain English. Hints come from `ELEMENT_HINTS` (keyed by element local name, such as `ChrgBr`, `BICFI` or `IntrBkSttlmAmt`), then `_TYPE_HINTS` (keyed by base type), then a generic fallback.

Mapped issues are de-duplicated on `(code, xpath, message)`, and all XSD issues have severity `error`.

## 8. Identifier and currency checks

[`identifiers.py`](../src/isorailkit/validation/identifiers.py) uses only the standard library and the static tables in [`_reference_data.py`](../src/isorailkit/validation/_reference_data.py). It never touches the network, so results are deterministic. Each identifier has two forms: `is_valid_x(value) -> bool` and `validate_x(value) -> list[ValidationIssue]`, where an empty list means the value is valid.

| Check | Rules |
|---|---|
| IBAN | Format, per-country registry length (`IBAN_LENGTHS`), ISO 7064 Mod-97 (`iso7064_mod97`). An unknown country is a warning, not an error. |
| BIC | ISO 9362 8- or 11-character structure, ISO 3166 country (`COUNTRY_CODES`) |
| LEI | ISO 17442: 20 characters, Mod-97 check digits |
| UETR | Lowercase UUIDv4 (version nibble `4`, variant `8`–`b`) |
| Currency and amount | Active ISO 4217 code (`CURRENCY_MINOR_UNITS`, `WITHDRAWN_CURRENCIES`). `validate_amount` checks that the number of decimal places does not exceed the currency's minor units, using `Decimal` and never `float`. |

## 9. MT103 → pacs.008.001.08 translation

[`translate_mt103`](../src/isorailkit/translate/mt103_to_pacs008.py) is an independent field mapping onto the **base** ISO `pacs.008.001.08` schema. It is not an official SWIFT translation and applies no CBPR+ or other usage guidelines.

```mermaid
flowchart LR
    T["MT103 text<br/>(blocks 1–5, or block 4 only)"] --> P["parse_mt<br/>mt/parser.py"]
    P --> M["map_mt103 / _Mapper.run<br/>uses typed parsers from mt/fields.py"]
    M --> D["Pacs008 dataclass<br/>+ MT_FIELD_* issues"]
    D --> S["serialize_pacs008<br/>strict XSD sequence order"]
    S --> V["validate(xml, message_type='pacs.008.001.08', schemas=...)"]
    V --> R["TranslationResult(xml, issues, validation)"]
```

1. **Tokenize.** [`parse_mt`](../src/isorailkit/translate/mt/parser.py) splits the FIN blocks and turns block 4 into `MTField(tag, value, line)` values. It accepts a full FIN message or block-4 text only, with either CRLF or LF line endings.
2. **Type and map.**
   - `_Mapper.check_structure` requires an MT103 with the mandatory tags 20, 23B, 32A, 50a, 59a and 71A, and checks the allowed options and repeatability.
   - Typed parsers in [`mt/fields.py`](../src/isorailkit/translate/mt/fields.py) handle each field: `parse_32a`, `parse_agent`, `parse_party`, `parse_time_indication`, `split_codewords`, and others.
   - BICs, IBANs and the UETR are re-checked with the identifier functions. National clearing codes come from `MT_CLEARING_CODES`.
   - The results fill an intermediate `Pacs008` model.
3. **Report loss explicitly.** Anything that cannot be carried over faithfully is recorded as a warning on the `part` `pacs.008.001.08`, never dropped silently:
   - `MT_FIELD_TRUNCATED` comes from `_Mapper.fit`, when text exceeds the ISO length;
   - `MT_FIELD_LOSSY` comes from `_Mapper.lossy`;
   - `MT_FIELD_UNMAPPED` comes from `_Mapper.unmapped`.
4. **Serialize.** `serialize_pacs008` writes elements in the strict XSD sequence order.
5. **Self-validate.** The output goes through the normal `validate` pipeline. The caller's `schemas=` registry is honoured, so a licensed usage-guideline `pacs.008.001.08` XSD can check the output.

**Determinism.** `created_at` sets `GrpHdr/CreDtTm`. Pass it for reproducible output; a naive datetime is treated as UTC. `msg_id` defaults to field `:20:`.

**Errors.** Input that is not a parseable MT103 raises `MT103ParseError` from the library function. The CLI converts that error into an `MT_PARSE` issue.

## 10. CLI contract

[`cli.py`](../src/isorailkit/cli.py) is a thin Typer layer over the public API.

| Command | Purpose | Exit codes |
|---|---|---|
| `validate FILE\|-` | Validate a message (`--schema`, `--schema-path/-S`, `--no-bundled`, `--no-semantic`, `--json`) | `0` valid, `1` invalid, `2` input or schema error |
| `schemas` | List available message types and where each comes from | `0`, or `2` for a bad schema path |
| `check {iban,bic,lei,uetr} VALUE` | Check one identifier | `0` valid, `1` invalid |
| `translate mt103 FILE\|-` | MT103 → pacs.008.001.08 (`-o/--output`, `--msg-id`, `--schema-path/-S`, `--json`) | Same as `validate` |

Rules that the tests and `scripts/verify_wheel.sh` enforce:

- **Exit codes.** `EXIT_CODES = {"valid": 0, "invalid": 1, "error": 2}` maps a result's `status` directly to the process exit code.
- **`--json`.** stdout carries **exactly one** JSON document, `model_dump_json(indent=2)` of the result, with no Rich markup or ANSI escape codes. Consumers can pipe it straight into `jq` or `json.loads`.
- **Registry errors.** `--schema-path` / `ISORAILKIT_SCHEMA_PATH` problems are reported as `SCHEMA_*` issues, never as a traceback.
- **Output streams.** Without `--json`, `translate` writes XML to stdout and the Rich report to stderr, so the XML can be redirected safely.

## 11. Public API and versioning

Everything in `isorailkit.__all__` ([`__init__.py`](../src/isorailkit/__init__.py)) is the public API and follows SemVer. `tests/test_public_api.py` pins that list and the version string.

- **Models.** All models in [`models.py`](../src/isorailkit/models.py) are frozen pydantic models with `extra="forbid"`: `ValidationIssue`, `ValidationResult`, `MessagePart`, `SchemaInfo` and `TranslationResult`.
  - Computed fields (`ValidationResult.valid`, `TranslationResult.status`) are serialized but ignored on input. That way `model_validate_json(result.model_dump_json())` round-trips.
- **Issue codes.** New `IssueCode` values may be added in **minor** releases, so consumers should handle unknown codes gracefully. Removing or renaming a code is a **major** change.
- **Exceptions.** All exceptions derive from `IsorailkitError`.
- **Typing.** The package ships `py.typed` and passes `mypy --strict`.
- **Version string.** The version is declared in two places, `pyproject.toml` and `isorailkit.__version__`, and a test asserts that they agree with the installed metadata.

## 12. Concurrency and statelessness

- **No global mutable state.** The only module-level caches hold immutable facts: `_bundled_entries` and `default_registry`, both behind `@functools.cache`.
- **Parsers.** A new `XMLParser` is created for every parse, because lxml parsers are not thread-safe.
- **Compiled schemas.** These are cached per registry and per thread, because `XMLSchema.error_log` is mutable. A single `SchemaRegistry` can safely be shared across threads.
- **Unlocked caches.** The per-registry caches of schema facts, `_names` and `_bases`, are plain dicts without a lock. The worst case of a race is that the same value is computed twice, which is harmless.
- **No I/O beyond what you ask for.** isorailkit reads the files you pass it and the bundled package data. It reads no other files, makes no network calls and writes nothing except the CLI's `-o` output.

## 13. Packaging, CI and release

**The wheel.** Hatchling builds the package from `src/isorailkit` (see `[tool.hatch.build.targets.wheel]` in [`pyproject.toml`](../pyproject.toml)). Because the XSDs live inside the package and are loaded with `importlib.resources`, they are bundled as package data automatically, with no `MANIFEST.in` or `package_data` needed. The sdist also carries the tests, fixtures and scripts.

**Wheel verification.** [`scripts/verify_wheel.sh`](../scripts/verify_wheel.sh) is the end-to-end check. It:

1. builds the sdist and the wheel;
2. checks that the wheel contains **every** XSD from the source tree, plus `py.typed`;
3. installs the wheel into a throwaway virtual environment **outside the repository** and checks that `isorailkit` is imported from there, not from the source tree;
4. runs the CLI contract against the installed package:
   - the 0/1/2 exit codes, including XXE and a missing file;
   - clean JSON;
   - MT103 translation and re-validation;
   - the schema count;
   - external schemas through `--schema-path` and `ISORAILKIT_SCHEMA_PATH`.

**CI** ([`.github/workflows/ci.yml`](../.github/workflows/ci.yml)) runs on every pull request and every push to `main`:

| Job | What it runs |
|---|---|
| `lint` | `ruff check`, `ruff format --check`, `mypy src` (strict) |
| `test` | `pytest` on Python 3.11–3.14 on Linux, plus macOS and Windows |
| `wheel` | `scripts/verify_wheel.sh` |

All jobs install from the locked `uv.lock` (`uv sync --locked`).

**Release** ([`.github/workflows/release.yml`](../.github/workflows/release.yml)) is triggered by publishing a GitHub Release. The jobs run in order:

```mermaid
flowchart LR
    R["GitHub Release published<br/>tag vX.Y.Z"] --> G["gate<br/>(full ci.yml)"]
    G --> B["build<br/>tag == v+version?<br/>verify_wheel.sh<br/>twine check --strict"]
    B --> T["publish-testpypi<br/>env: testpypi"]
    T --> P["publish-pypi<br/>env: pypi (approval)"]
```

- **Exactly what was verified gets uploaded.** The `dist/` files uploaded are the ones `verify_wheel.sh` just built and tested. They pass from job to job as a workflow artifact and are never rebuilt.
- **No stored credentials.** Publishing uses [PyPI Trusted Publishing](https://docs.pypi.org/trusted-publishers/) (OIDC), so the repository stores no PyPI token. Only the two publish jobs get `id-token: write`.
- **Attestations.** `pypa/gh-action-pypi-publish` uploads PEP 740 attestations, which link each file to the workflow run that built it.
- **Pinned actions.** Every third-party action is pinned to a full commit SHA, and Dependabot keeps those pins current.

**Release checklist:**

1. Bump the version in **both** `pyproject.toml` and `src/isorailkit/__init__.py`. `tests/test_public_api.py` fails if they differ.
2. Run `uv lock` so that `uv.lock` records the new version. CI installs with `--locked`, so a stale lock fails the build.
3. Merge to `main` with CI green.
4. Create a GitHub Release whose tag is exactly `v<version>`, for example `v0.2.0`, and publish it. The `build` job refuses any other tag.
5. Check the upload at https://test.pypi.org/project/isorailkit/, then approve the `pypi` deployment in the Actions run.

**One-time setup.** This was done once and is recorded here for maintainers:

- **Pending publishers.** Register a trusted publisher on both [pypi.org](https://pypi.org/manage/account/publishing/) and [test.pypi.org](https://test.pypi.org/manage/account/publishing/) with these values:

  | Field | Value |
  |---|---|
  | Project | `isorailkit` |
  | Owner | `OpenPayOps` |
  | Repository | `isorailkit` |
  | Workflow | `release.yml` |
  | Environment | `pypi` on PyPI, `testpypi` on TestPyPI |

- **GitHub environments.** Create the environments `testpypi` and `pypi`. `pypi` requires a reviewer and allows deployments only from tags matching `v*`.

## 14. Extending isorailkit

**Add a bundled base XSD.**
1. Drop the freely redistributable XSD from iso20022.org into `src/isorailkit/schemas/iso20022_base/`, named `<message id>.xsd`. Discovery and wheel bundling are automatic.
2. Add a valid sample message to `tests/fixtures/valid/<message id>.xml`. The test suite parametrizes over every bundled schema and fails if a fixture is missing.
3. Update the "Bundled schemas" table in the README.

Never add CBPR+, SEPA, CHAPS, FedNow or other proprietary usage-guideline schemas. Users load those at runtime with `--schema-path`.

**Improve an error message.** Add an entry to `ELEMENT_HINTS` (keyed by element local name) or `_TYPE_HINTS` (keyed by XSD base type) in [`error_mapping.py`](../src/isorailkit/validation/error_mapping.py), with a test in `tests/test_error_mapping.py`.

**Add an issue code.** Add it to `IssueCode` in [`models.py`](../src/isorailkit/models.py). If it means the input could not be validated, add it to `INPUT_ERROR_CODES` as well. Adding a code is a minor-version change.

**Add an identifier check.**
1. Implement `validate_x` and `is_valid_x` in [`identifiers.py`](../src/isorailkit/validation/identifiers.py). Keep them pure Python with no network access, and put static data in `_reference_data.py`.
2. Wire the check into `_TEXT_CHECKS` in [`semantic.py`](../src/isorailkit/validation/semantic.py) and into `_CHECKS` / `IdentifierKind` for the CLI `check` command.
3. Export it from `__init__.py`. This is a public API addition, so update `tests/test_public_api.py`.
