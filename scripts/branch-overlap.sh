#!/usr/bin/env bash
# branch-overlap.sh <branchA> <branchB> <base>
# Compares two branches against their base and reports:
#   - what each one changed, which files BOTH changed
#   - whether merging them would conflict (simulated; nothing is merged)
# Read-only: it never changes files, branches or the remote.
export MSYS_NO_PATHCONV=1
set -u
A="${1:-}"; B="${2:-}"; BASE="${3:-}"
if [ -z "$A" ] || [ -z "$B" ] || [ -z "$BASE" ]; then echo "usage: branch-overlap.sh <branchA> <branchB> <base>"; exit 64; fi

resolve() {
  if git rev-parse --verify -q "refs/remotes/origin/$1" >/dev/null; then echo "origin/$1"
  elif git rev-parse --verify -q "$1^{commit}" >/dev/null; then echo "$1"
  else echo ""; fi
}
rA=$(resolve "$A"); rB=$(resolve "$B"); rBase=$(resolve "${BASE#origin/}")
[ -z "$rBase" ] && rBase=$(resolve "$BASE")
for pair in "$A:$rA" "$B:$rB" "$BASE:$rBase"; do
  [ -z "${pair#*:}" ] && { echo "Cannot find '${pair%%:*}'. Run: git fetch origin --prune"; exit 1; }
done

tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT
summary() { # label ref
  local n; n=$(git diff --shortstat "$rBase...$2" | sed 's/^ *//')
  echo "$1 ($2)"
  echo "  commits not in base : $(git rev-list --count "$rBase..$2")"
  echo "  base commits missing: $(git rev-list --count "$2..$rBase")"
  echo "  change size         : ${n:-no changes}"
  echo "  last commit         : $(git log -1 --format='%an, %ar: %s' "$2")"
}
echo "== BASE: $rBase =="
summary "A" "$rA"; summary "B" "$rB"

echo; echo "== RELATIONSHIP =="
if git merge-base --is-ancestor "$rA" "$rB"; then echo "B already contains all of A (B is stacked on A). Merge A first."
elif git merge-base --is-ancestor "$rB" "$rA"; then echo "A already contains all of B (A is stacked on B). Merge B first."
else echo "Independent: neither branch contains the other."; fi

git diff --name-only "$rBase...$rA" | sort > "$tmp/a"
git diff --name-only "$rBase...$rB" | sort > "$tmp/b"
comm -12 "$tmp/a" "$tmp/b" > "$tmp/both"
echo; echo "== FILES CHANGED BY BOTH: $(wc -l < "$tmp/both" | tr -d ' ') =="
while IFS= read -r f; do
  [ -z "$f" ] && continue
  sa=$(git diff --numstat "$rBase...$rA" -- "$f" | awk '{print "+"$1" -"$2}')
  sb=$(git diff --numstat "$rBase...$rB" -- "$f" | awk '{print "+"$1" -"$2}')
  echo "  $f   A: $sa   B: $sb"
done < "$tmp/both"
[ -s "$tmp/both" ] || echo "  (none - the two branches touch different files)"

echo; echo "== SIMULATED MERGES (nothing is changed) =="
if ! git merge-tree -h 2>&1 | grep -q -- '--write-tree'; then
  echo "This Git is too old to simulate merges (needs 2.38+). Overlap list above is still valid."
  echo "RESULT: UNKNOWN"; exit 0
fi
sim() { # label ours theirs
  local out rc
  out=$(git merge-tree --write-tree --name-only --no-messages "$2" "$3" 2>/dev/null); rc=$?
  if [ $rc -eq 0 ]; then echo "  $1: clean"; return 0
  elif [ $rc -eq 1 ]; then echo "  $1: CONFLICT in:"; echo "$out" | tail -n +2 | sed '/^$/d; s/^/      /'; return 1
  else echo "  $1: could not simulate"; return 2; fi
}
sim "A into base" "$rBase" "$rA"; ca=$?
sim "B into base" "$rBase" "$rB"; cb=$?
sim "A together with B" "$rA" "$rB"; cab=$?
echo
if [ $cab -eq 1 ]; then echo "RESULT: CONFLICT - A and B cannot both merge without someone resolving the files listed."
elif [ $ca -eq 1 ] || [ $cb -eq 1 ]; then echo "RESULT: STALE - A and B agree with each other, but at least one conflicts with the current base."
elif [ -s "$tmp/both" ]; then echo "RESULT: OVERLAP - same files edited, Git can combine them automatically. Still review those files: a clean merge is not proof the logic agrees."
else echo "RESULT: CLEAR - different files, no conflict."; fi
