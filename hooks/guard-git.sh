#!/usr/bin/env bash
# guard-git.sh - PreToolUse hook for the Bash and PowerShell tools (fahmad-pipeline).
# Blocks hard-to-undo Git/GitHub commands, secret-file access and live-AWS tools before they run.
# A block prints a deny decision as JSON and exits 0 (documented to block even in bypass mode).
# It reads command TEXT, so it is a seatbelt, not a vault: keep GitHub branch protection on.
export MSYS_NO_PATHCONV=1
PROTECTED="main dev"   # space-separated branch names nobody pushes to directly

deny() {   # $1 = plain reason (no double quotes)
  printf '{"hookSpecificOutput":{"hookEventName":"PreToolUse","permissionDecision":"deny","permissionDecisionReason":"BLOCKED by guard-git.sh: %s Stop and ask the user how to proceed."}}\n' "$1"
  exit 0
}

# --- read the command from the hook JSON (python; standalone jq is not installed). Fail closed. ---
src="${BASH_SOURCE[0]}"; case "$src" in */*) here="${src%/*}" ;; *) here="." ;; esac
. "$here/../scripts/find-python.sh" 2>/dev/null
find_python 2>/dev/null || deny "no Python 3.9 or newer found to read the hook input, so nothing can be checked."
input=$(cat)
raw=$(printf '%s' "$input" | "${PYTHON[@]}" -c '
import sys, json
c = json.loads(sys.stdin.buffer.read())["tool_input"]["command"]
assert isinstance(c, str)
c = c.replace("\\\r\n", " ").replace("\\\n", " ").replace("`\r\n", " ").replace("`\n", " ")  # line continuations
sys.stdout.buffer.write(c.encode("utf-8"))
' 2>/dev/null) || deny "the hook input could not be parsed (failing closed)."

# --force-with-lease is the one allowed way to force; remove it so the force rules do not see it.
cmd=$(printf '%s' "$raw" | sed -E 's/--force-(with-lease|if-includes)[^[:space:]"]*//g')
has() { printf '%s' "$cmd" | grep -Eq -- "$1"; }

# 1. Force-push in every spelling: --force, -f (alone or combined, e.g. -fu), +refspec.
has 'git[^|;&]*[[:space:]]push[^|;&]*(--force|[[:space:]]-[A-Za-z]*f[A-Za-z]*([[:space:]"'"'"']|$)|[[:space:]]\+[A-Za-z])' \
  && deny "force-push rewrites shared history (only --force-with-lease, with explicit approval)."
# 2. reset --hard throws away uncommitted work.
has 'git[^|;&]*[[:space:]]reset[^|;&]*--hard' && deny "git reset --hard discards uncommitted work."
# 3. clean with any f flag (or --force) deletes untracked files for good.
has 'git[^|;&]*[[:space:]]clean[^|;&]*([[:space:]]-[A-Za-z]*f|--force)' && deny "git clean -f permanently deletes untracked files."
# 4. Discarding the whole working tree: checkout -- . / checkout . / restore .
has 'git[^|;&]*[[:space:]]checkout[^|;&]*[[:space:]](--[[:space:]]+)?\.([[:space:]"'"'"']|$)' && deny "git checkout -- . discards uncommitted work."
has 'git[^|;&]*[[:space:]]restore[^|;&]*[[:space:]]\.([[:space:]"'"'"']|$)' && deny "git restore . discards uncommitted work."
# 5. --no-verify skips the repository's own checks.
has '--no-verify' && deny "--no-verify skips the repository's own checks."
# 6. No pull request merges from the agent, in any form; --admin bypasses branch protection.
has 'gh[[:space:]]+pr[[:space:]]+merge' && deny "pull requests are merged by people on GitHub, not by the agent."
has 'gh[^|;&]*--admin' && deny "--admin bypasses branch protection."

if has 'git[^|;&]*[[:space:]]push'; then
  # 7. Pushes that touch a protected branch (origin dev, HEAD:main, refs/heads/main), or everything at once.
  for p in $PROTECTED; do
    has "git[^|;&]*[[:space:]]push[^|;&]*([[:space:]:+]|refs/heads/)$p([[:space:]\"';)]|\$)" \
      && deny "direct push to protected branch $p. Changes reach it through a pull request."
  done
  has 'git[^|;&]*[[:space:]]push[^|;&]*(--all|--mirror)' && deny "git push --all or --mirror would also push protected branches."
  # 8. Deleting a remote branch: --delete, -d, or a :branch refspec.
  has 'git[^|;&]*[[:space:]]push[^|;&]*([[:space:]]--delete|[[:space:]]-d([[:space:]]|$)|[[:space:]]:[A-Za-z0-9._/-])' \
    && deny "deleting a remote branch is not allowed."
fi

# 7b. Where does this push really go? Resolved by guard-push.py from the target repository (git -C, cd, GIT_DIR, bash -c),
#     so `git push origin HEAD`, a bare `git push` and a push from another folder are judged on the branch they would update.
#     Any git command is sent to it, because an alias (git p) can hide the word push.
if has '(^|[^[:alnum:]_-])git([^[:alnum:]_-]|$)|(^|[^[:alnum:]_-])push([^[:alnum:]_-]|$)'; then
  push_check="$here/guard-push.py"
  [ -f "$push_check" ] || deny "guard-push.py is missing, so where a push goes cannot be checked."
  # A native Windows Python cannot open a Git Bash path such as /d/a/x/guard-push.py: give it C:/... instead.
  command -v cygpath >/dev/null 2>&1 && push_check=$(cygpath -m "$push_check")
  errfile=$(mktemp 2>/dev/null) || errfile=/dev/null
  verdict=$(printf '%s' "$input" | GUARD_PROTECTED="$PROTECTED" "${PYTHON[@]}" "$push_check" 2>"$errfile"); rc=$?
  if [ "$rc" -ne 0 ]; then
    why=$(tr '"\\\r\n' "'/  " < "$errfile" 2>/dev/null); [ "$errfile" = /dev/null ] || rm -f "$errfile" 2>/dev/null
    deny "the push check failed to run (failing closed): ${why:0:200}"
  fi
  [ "$errfile" = /dev/null ] || rm -f "$errfile" 2>/dev/null
  if [ -n "$verdict" ]; then
    verdict=$(printf '%s' "$verdict" | tr '"\\\r\n' "'/  ")   # the reason goes into JSON: no quotes, backslashes or line breaks
    deny "$verdict"
  fi
fi

# 9. Secret files named in any shell command. Example files are allowed, so drop *.example* words first.
open=$(printf '%s' "$cmd" | sed -E "s/[^[:space:]\"'=]*\.example[^[:space:]\"']*//g")
D="(^|[[:space:]/\\\\\"'=<>:])"      # what may come before a file name
E="([[:space:]\"';|&<>)]|\$)"        # what may come after it
for pat in "${D}\.env(\.[A-Za-z0-9_-]+)*${E}" \
           "${D}(secret|smtp)[A-Za-z0-9_.-]*\.json${E}" \
           "[A-Za-z0-9_-]\.(pem|key)${E}" \
           "infra[/\\\\]secrets[/\\\\]"; do
  printf '%s' "$open" | grep -Eq -- "$pat" && deny "this command names a secret file (.env, secret or smtp json, .pem, .key, infra/secrets)."
done

# 10. Live-system tools as commands: aws, cdk, sam, ces-restore (also after | ; & ( or sudo/npx/VAR=x, and via bash -c).
tools='(aws|cdk|sam|ces-restore)(\.exe|\.cmd)?'
has '(^|[|;&(`])[[:space:]]*((sudo|npx|env|time|command|exec|then|do|else|xargs)[[:space:]]+)*([A-Za-z_][A-Za-z0-9_]*=[^[:space:]]*[[:space:]]+)*'"$tools"'([[:space:]]|$)' \
  && deny "aws, cdk, sam and ces-restore touch live systems and are not allowed."
has '(bash|sh|zsh|pwsh|powershell)(\.exe)?[[:space:]]+(-[A-Za-z]+[[:space:]]+)*["'"'"']?[[:space:]]*'"$tools"'[[:space:]]' \
  && deny "aws, cdk, sam and ces-restore touch live systems and are not allowed."

exit 0
