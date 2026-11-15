#!/usr/bin/env bash
# run-all.sh - runs every test suite of the plugin and fails if any one fails. CI runs exactly this.
# Suites: manifests and scripts parse; the goal ledger; the guard table and log hook; the guard against real
# temporary repositories; the model audit. A suite that cannot start (no Python 3.9+) counts as a failure.
export MSYS_NO_PATHCONV=1
set -u
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
. "$ROOT/scripts/find-python.sh"
find_python || { echo "$PYTHON_MISSING_MSG"; exit 69; }
cd "$ROOT" || exit 2
failed=()
run() { local label="$1"; shift; echo; echo "=== $label"; "$@" || failed+=("$label"); }

run "shell syntax" bash -c 'for f in install.sh hooks/*.sh scripts/*.sh tests/*.sh; do bash -n "$f" || { echo "syntax error: $f"; exit 1; }; done; echo ok'
run "Python syntax" "${PYTHON[@]}" -m py_compile hooks/guard-push.py scripts/ledger.py
run "JSON files parse" "${PYTHON[@]}" -c '
import json, sys
for f in (".claude-plugin/plugin.json", ".claude-plugin/marketplace.json", "hooks/hooks.json", "settings/user-settings.snippet.json"):
    json.load(open(f, encoding="utf-8")); print("ok", f)
p = json.load(open(".claude-plugin/plugin.json")); m = json.load(open(".claude-plugin/marketplace.json"))
assert m["plugins"][0]["name"] == p["name"], "plugin name differs between plugin.json and marketplace.json"
assert m["plugins"][0]["version"] == p["version"], "version differs between plugin.json and marketplace.json"
print("plugin identity consistent:", p["name"], p["version"])'
run "goal ledger (unittest)" "${PYTHON[@]}" -m unittest discover -s tests -p "test_*.py"
run "guard table and log hook" bash tests/test-hooks.sh
run "model audit" bash tests/test-model-audit.sh

echo
if [ ${#failed[@]} -eq 0 ]; then echo "ALL SUITES PASSED"; else echo "FAILED SUITES: ${failed[*]}"; exit 1; fi
