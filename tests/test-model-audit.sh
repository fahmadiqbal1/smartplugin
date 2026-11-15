#!/usr/bin/env bash
# Tests scripts/model-audit.sh against made-up transcripts in a temp folder. Prints PASS/FAIL per check; exit 1 on any failure.
export MSYS_NO_PATHCONV=1
set -u
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
script="$here/../scripts/model-audit.sh"
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
export MODEL_AUDIT_PROJECTS_DIR="$(cygpath -m "$tmp/projects" 2>/dev/null || echo "$tmp/projects")"
sid="11111111-2222-3333-4444-555555555555"
proj="$tmp/projects/demo-project"
mkdir -p "$proj/$sid/subagents"
a() { printf '{"type":"assistant","message":{"id":"%s","model":"%s","content":[{"type":"text","text":"x"}]}}\n' "$1" "$2"; }
{ a m1 claude-opus-5-5; a m1 claude-opus-5-5; a m2 claude-opus-5-5; a m3 claude-haiku-5-5; a m4 "<synthetic>"; echo '{"type":"user","message":{"content":"hi"}}'; } > "$proj/$sid.jsonl"
{ a s1 claude-sonnet-5-5; a s2 claude-sonnet-5-5; } > "$proj/$sid/subagents/agent-aaa111.jsonl"
echo '{"agentType":"implementation-engineer"}' > "$proj/$sid/subagents/agent-aaa111.meta.json"
{ a h1 claude-haiku-5-5; } > "$proj/$sid/subagents/agent-bbb222.jsonl"

fail=0
check() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1"; echo "  expected: $3"; echo "  actual:   $2"; fail=1; fi; }
nl=$'\n'; t=$'\t'

out=$(bash "$script" "$sid"); rc=$?
check "exit 0" "$rc" "0"
check "main line (dedupe by message id, synthetic ignored)" "$(echo "$out" | sed -n 1p)" "main${t}-${t}claude-haiku-5-5=1 claude-opus-5-5=2"
check "agent line with meta type" "$(echo "$out" | grep '^aaa111')" "aaa111${t}implementation-engineer${t}claude-sonnet-5-5=2"
check "agent line without meta" "$(echo "$out" | grep '^bbb222')" "bbb222${t}-${t}claude-haiku-5-5=1"
check "models line" "$(echo "$out" | tail -n 1)" "models: claude-haiku-5-5=2 claude-opus-5-5=2 claude-sonnet-5-5=2"

out=$(bash "$script" "$sid" demo-project --expect implementation-engineer=claude-sonnet-5-5); rc=$?
check "expect satisfied exits 0" "$rc" "0"

out=$(bash "$script" "$sid" --expect implementation-engineer=claude-haiku-5-5); rc=$?
check "expect mismatch exits 1" "$rc" "1"
check "expect mismatch prints MISMATCH" "$(echo "$out" | grep -c '^MISMATCH:')" "1"

out=$(bash "$script" "$sid" --expect main=claude-opus-5-5); rc=$?
check "background haiku in main is a mismatch by default" "$rc" "1"
out=$(bash "$script" "$sid" --expect main=claude-opus-5-5 --allow-background-haiku); rc=$?
check "background haiku allowed with flag" "$rc" "0"

# missing model field
echo '{"type":"assistant","message":{"id":"z1","content":[]}}' > "$proj/$sid/subagents/agent-ccc333.jsonl"
out=$(bash "$script" "$sid"); rc=$?
check "missing model exits 2" "$rc" "2"
check "missing model message" "$(echo "$out" | grep '^ERROR:' | sed 's#in .*[/\]#in #')" "ERROR: no model field in agent-ccc333.jsonl"

# Interpreter selection: the script must find python3 on its own, and say clearly when no Python 3 exists.
# Each PATH below holds only wrapper scripts (never shell aliases), so the other names really are absent.
. "$here/../scripts/find-python.sh"
if ! find_python; then echo "FAIL no Python 3.9+ to run the interpreter tests with"; fail=1; else
  realpy=$(command -v "${PYTHON[0]}")
  mkbin() { mkdir -p "$1"; local n; for n in "${@:2}"; do printf '#!/bin/sh\nexec "%s" %s "$@"\n' "$realpy" "${PYTHON[*]:1}" > "$1/$n"; chmod +x "$1/$n"; done; }
  mkbin "$tmp/bin-py3" python3; mkbin "$tmp/bin-py" python; mkbin "$tmp/bin-none"
  rm -f "$proj/$sid/subagents/agent-ccc333.jsonl"          # back to the valid transcripts

  out=$(PATH="$tmp/bin-py3" "$BASH" "$script" "$sid"); rc=$?
  check "only python3 on PATH: exit 0" "$rc" "0"
  check "only python3 on PATH: models line" "$(echo "$out" | tail -n 1)" "models: claude-haiku-5-5=2 claude-opus-5-5=2 claude-sonnet-5-5=2"
  out=$(PATH="$tmp/bin-py" "$BASH" "$script" "$sid"); rc=$?
  check "only python on PATH: exit 0" "$rc" "0"
  out=$(PATH="$tmp/bin-none" "$BASH" "$script" "$sid" 2>&1); rc=$?
  check "no Python on PATH: exit 69" "$rc" "69"
  check "no Python on PATH: clear message" "$(echo "$out" | grep -c '^ERROR: Python 3.9 or newer is required')" "1"
fi

[ $fail -eq 0 ] && echo "ALL PASSED" || { echo "FAILURES"; exit 1; }
