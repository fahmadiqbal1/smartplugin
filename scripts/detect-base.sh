#!/usr/bin/env bash
# detect-base.sh <branch>
# Works out which branch <branch> was most likely cut from (its "base").
# Read-only: it never changes files, branches or the remote.
# Prints facts plus one final line:  VERDICT: CLEAR <base>   or   VERDICT: AMBIGUOUS
export MSYS_NO_PATHCONV=1
set -u
branch="${1:-}"
if [ -z "$branch" ]; then echo "usage: detect-base.sh <branch>"; exit 64; fi

if git rev-parse --verify -q "refs/heads/$branch" >/dev/null; then ref="$branch"
elif git rev-parse --verify -q "refs/remotes/origin/$branch" >/dev/null; then ref="origin/$branch"
else echo "Branch '$branch' not found locally or on origin. Run: git fetch origin --prune"; echo "VERDICT: AMBIGUOUS"; exit 1; fi
echo "Branch examined: $ref"

# 1. An open pull request states the base explicitly. Trust that first.
if command -v gh >/dev/null 2>&1; then
  prbase=$(gh pr view "$branch" --json baseRefName,state -q 'select(.state=="OPEN") | .baseRefName' 2>/dev/null || true)
  if [ -n "$prbase" ]; then
    echo "Open pull request targets: $prbase"
    echo "VERDICT: CLEAR origin/$prbase"
    exit 0
  fi
fi

# 2. Otherwise compare against the usual long-lived branches.
default=$(git symbolic-ref -q --short refs/remotes/origin/HEAD 2>/dev/null | sed 's#^origin/##')
best=""; bestahead=""; tie=0; seen=""
echo "Candidate bases (ahead = commits only on $ref, behind = commits $ref is missing):"
for c in $default dev develop development staging main master; do
  [ "$c" = "$branch" ] && continue
  git rev-parse --verify -q "refs/remotes/origin/$c" >/dev/null || continue
  case " $seen " in *" $c "*) continue;; esac
  seen="$seen $c"
  ahead=$(git rev-list --count "origin/$c..$ref")
  behind=$(git rev-list --count "$ref..origin/$c")
  echo "  origin/$c  ahead=$ahead  behind=$behind"
  if [ -z "$best" ] || [ "$ahead" -lt "$bestahead" ]; then best="$c"; bestahead="$ahead"; tie=0
  elif [ "$ahead" -eq "$bestahead" ]; then tie=1; fi
done

if [ -z "$best" ]; then echo "No candidate base branch found on origin."; echo "VERDICT: AMBIGUOUS"; exit 1; fi
if [ "$tie" -eq 1 ]; then
  echo "Two or more candidates are equally close, so the base cannot be decided from history alone."
  echo "VERDICT: AMBIGUOUS"; exit 1
fi
echo "Closest base: origin/$best"
echo "Note: if this branch was stacked on a teammate's feature branch, history alone will not show it. Ask."
echo "VERDICT: CLEAR origin/$best"
