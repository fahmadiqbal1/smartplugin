#!/usr/bin/env bash
# fahmad-pipeline installer helper.
#   bash install.sh            dry run: prints what it would do and the merged settings preview
#   bash install.sh --apply    asks "Type yes to merge", backs up settings, writes the merge, prints the diff
# It never runs the `claude plugin` commands itself; it only prints them.
export MSYS_NO_PATHCONV=1
set -u

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
SNIPPET="$ROOT/settings/user-settings.snippet.json"
SETTINGS="${CLAUDE_SETTINGS_FILE:-$HOME/.claude/settings.json}"
APPLY=0
[ "${1:-}" = "--apply" ] && APPLY=1

PY=""
for c in python3 python py; do
  if command -v "$c" >/dev/null 2>&1 && "$c" -c "import json" >/dev/null 2>&1; then PY="$c"; break; fi
done
if [ -z "$PY" ]; then echo "python is required" >&2; exit 1; fi
[ -f "$SNIPPET" ] || { echo "missing $SNIPPET" >&2; exit 1; }

# The claude CLI on Windows wants a Windows path; show that form when cygpath is available.
ROOT_NATIVE="$ROOT"; command -v cygpath >/dev/null 2>&1 && ROOT_NATIVE="$(cygpath -w "$ROOT")"
echo "Plugin root: $ROOT_NATIVE"
echo
echo "1. Register and install the plugin (run these yourself):"
echo "   claude plugin marketplace add \"$ROOT_NATIVE\""
echo "   claude plugin install fahmad-pipeline@fahmad-pipeline-local --scope user"
echo
echo "2. Settings file to merge into: $SETTINGS"

MERGED="$(mktemp)"
trap 'rm -f "$MERGED"' EXIT

# Native Windows Python cannot open /c/... paths, so convert them when cygpath exists.
pp() { if command -v cygpath >/dev/null 2>&1; then cygpath -m "$1"; else printf '%s' "$1"; fi; }
"$PY" - "$(pp "$SNIPPET")" "$(pp "$SETTINGS")" "$(pp "$MERGED")" <<'PYEOF'
import json, os, sys
snippet_path, settings_path, out_path = sys.argv[1:4]
with open(snippet_path, encoding="utf-8") as f:
    snippet = json.load(f)
existing = {}
if os.path.exists(settings_path):
    with open(settings_path, encoding="utf-8") as f:
        existing = json.load(f)

def merge(base, add):
    for key, val in add.items():
        if key not in base:
            base[key] = val
        elif isinstance(base[key], dict) and isinstance(val, dict):
            merge(base[key], val)
        elif isinstance(base[key], list) and isinstance(val, list):
            for item in val:
                if item not in base[key]:
                    base[key].append(item)
        # scalar already set: existing value kept
    return base

merged = merge(existing, snippet)
with open(out_path, "w", encoding="utf-8", newline="\n") as f:
    json.dump(merged, f, indent=2, ensure_ascii=False)
    f.write("\n")
PYEOF
[ $? -eq 0 ] || { echo "merge failed" >&2; exit 1; }

echo
if [ "$APPLY" -eq 0 ]; then
  echo "DRY RUN. Merged settings preview (existing keys kept, lists de-duplicated):"
  cat "$MERGED"
  echo
  echo "Nothing was written. To apply: bash install.sh --apply"
  exit 0
fi

echo "Changes that would be made to $SETTINGS:"
if [ -f "$SETTINGS" ]; then diff -u "$SETTINGS" "$MERGED" || true; else cat "$MERGED"; fi
echo
printf 'Type yes to merge: '
read -r ANSWER
if [ "$ANSWER" != "yes" ]; then echo "Cancelled. Nothing written."; exit 0; fi

mkdir -p "$(dirname "$SETTINGS")"
if [ -f "$SETTINGS" ]; then
  BACKUP="$SETTINGS.bak.$(date +%Y%m%d-%H%M%S)"
  cp "$SETTINGS" "$BACKUP"
  echo "Backup: $BACKUP"
  cp "$MERGED" "$SETTINGS"
  echo "Written. Diff against the backup:"
  diff -u "$BACKUP" "$SETTINGS" || true
else
  cp "$MERGED" "$SETTINGS"
  echo "Written (new file)."
fi
echo "Restart Claude Code for the settings to apply."
