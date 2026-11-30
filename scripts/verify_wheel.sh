#!/usr/bin/env bash
# Build the wheel, check that it bundles every base XSD, then install it into an isolated
# virtual environment outside the source tree and exercise the CLI contract from there.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT"

fail() { echo "FAIL: $*" >&2; exit 1; }

rm -rf dist
uv build --quiet
WHEEL="$(ls dist/isorailkit-*.whl)"
echo "Built $WHEEL"

expected="$(find src/isorailkit/schemas/iso20022_base -name '*.xsd' | wc -l | tr -d ' ')"
# List the wheel once. Piping unzip straight into `grep -q` is flaky under pipefail: grep
# exits on the first match, unzip gets SIGPIPE (141) and the whole pipeline "fails".
listing="$(unzip -Z1 "$WHEEL")"
bundled="$(grep -c '^isorailkit/schemas/iso20022_base/.*\.xsd$' <<< "$listing" || true)"
[ "$expected" -gt 0 ] || fail "no XSDs found in the source tree"
[ "$bundled" -eq "$expected" ] || fail "wheel bundles $bundled of $expected XSDs"
grep -qx 'isorailkit/py.typed' <<< "$listing" || fail "py.typed missing from wheel"
echo "Wheel bundles all $bundled XSDs and py.typed"

TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT
uv venv --quiet "$TMP/venv"
uv pip install --quiet --python "$TMP/venv/bin/python" "$WHEEL"
cp tests/fixtures/valid/pacs.008.001.08.xml "$TMP/valid.xml"
sed 's/<ChrgBr>SHAR<\/ChrgBr>/<ChrgBr>XXXX<\/ChrgBr>/' tests/fixtures/valid/pacs.008.001.08.xml > "$TMP/invalid.xml"
printf '<?xml version="1.0"?>\n<!DOCTYPE r [<!ENTITY x SYSTEM "file:///etc/passwd">]>\n<r>&x;</r>\n' > "$TMP/xxe.xml"
cp tests/fixtures/mt103/full.txt "$TMP/mt103.txt"

cd "$TMP"
BIN="$TMP/venv/bin"
PY="$BIN/python"

location="$("$PY" -c 'import isorailkit; print(isorailkit.__file__)')"
case "$location" in
  "$ROOT"/*) fail "isorailkit was imported from the source tree: $location" ;;
esac
echo "Imported from $location"

expect_exit() {
  local want="$1"; shift
  set +e
  "$@" > "$TMP/out.json"
  local got=$?
  set -e
  [ "$got" -eq "$want" ] || fail "'$*' exited $got, expected $want"
  if [[ " $* " == *" --json "* ]]; then
    "$PY" -c 'import json,sys; d=sys.stdin.read(); assert "\x1b[" not in d; json.loads(d)' \
      < "$TMP/out.json" || fail "'$*' did not emit clean JSON"
  fi
}

expect_exit 0 "$BIN/isorailkit" validate valid.xml --json
expect_exit 1 "$BIN/isorailkit" validate invalid.xml --json
expect_exit 2 "$BIN/isorailkit" validate xxe.xml --json
expect_exit 2 "$BIN/isorailkit" validate missing.xml --json
expect_exit 0 "$BIN/isorailkit" translate mt103 mt103.txt -o out.xml
expect_exit 0 "$BIN/isorailkit" validate out.xml --json
expect_exit 0 "$BIN/isorailkit" schemas --json
count="$("$PY" -c 'import json; print(len(json.load(open("out.json"))))')"
[ "$count" -eq "$expected" ] || fail "installed package lists $count schemas, expected $expected"

# User-supplied schemas: an unbundled version (generated from the installed base XSD) is
# rejected by default and validates once its XSD is passed with --schema-path / the env var.
mkdir -p "$TMP/ext"
"$PY" -c 'from importlib.resources import files; print(files("isorailkit.schemas").joinpath("iso20022_base", "pacs.008.001.08.xsd").read_text(), end="")' \
  | sed 's/pacs\.008\.001\.08/pacs.008.001.10/g' > "$TMP/ext/pacs.008.001.10.xsd"
sed 's/pacs\.008\.001\.08/pacs.008.001.10/g' valid.xml > "$TMP/v10.xml"
expect_exit 2 "$BIN/isorailkit" validate v10.xml --json
expect_exit 0 "$BIN/isorailkit" validate v10.xml --schema-path ext --json
expect_exit 2 "$BIN/isorailkit" validate v10.xml --schema-path missing-dir --json
expect_exit 0 env ISORAILKIT_SCHEMA_PATH="$TMP/ext" "$BIN/isorailkit" validate v10.xml --json
expect_exit 0 "$BIN/isorailkit" schemas --schema-path ext --json
ext_count="$("$PY" -c 'import json; print(sum(s["origin"] == "external" for s in json.load(open("out.json"))))')"
[ "$ext_count" -eq 1 ] || fail "expected 1 external schema, got $ext_count"
echo "External --schema-path schemas work from the installed wheel"

echo "OK: wheel installs cleanly and validates outside the source tree ($count schemas)"
