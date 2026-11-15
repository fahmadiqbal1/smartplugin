#!/usr/bin/env bash
# test-guard-repos.sh - tests guard-git.sh against REAL temporary repositories, because whether a push is safe
# depends on the branch it would update, in the repository it runs in.
# The commands below are only fed to the hook as JSON; nothing is pushed and nothing is executed.
# Also runs the hook with a PATH that holds only python3 (or only python, or no Python) to prove interpreter selection.
export MSYS_NO_PATHCONV=1
set -u
here="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# GUARD_HOOK=<path to guard-git.sh> runs this whole suite against another copy of the hook, for example the installed
# plugin: GUARD_HOOK="<installPath>/hooks/guard-git.sh" bash tests/test-guard-repos.sh
HOOK="${GUARD_HOOK:-$here/../hooks/guard-git.sh}"
HOOKDIR="$(cd "$(dirname "$HOOK")" && pwd)"
. "$here/../scripts/find-python.sh"
find_python || { echo "$PYTHON_MISSING_MSG"; exit 69; }

P() { cygpath -m "$1" 2>/dev/null || printf '%s' "$1"; }    # Git Bash path -> native path (identity elsewhere)
tmp=$(mktemp -d); trap 'rm -rf "$tmp"' EXIT                  # $tmp is for bash (PATH entries, rm); ntmp is for git and Python
ntmp=$(P "$tmp")
: > "$tmp/gitconfig"
export GIT_CONFIG_GLOBAL="$ntmp/gitconfig" GIT_CONFIG_NOSYSTEM=1 GIT_TERMINAL_PROMPT=0
# A caller's repository-location variables would make `git -C <fixture>` act on the caller's repository instead.
unset GIT_DIR GIT_WORK_TREE GIT_INDEX_FILE GIT_OBJECT_DIRECTORY GIT_COMMON_DIR GIT_NAMESPACE GIT_CEILING_DIRECTORIES GIT_PREFIX

mkrepo() {   # name branch -> prints the repository's native path. MSYS_NO_PATHCONV is set, so git.exe must be given native paths.
  local d="$ntmp/$1"; git init -q "$d"
  git -C "$d" symbolic-ref HEAD "refs/heads/$2"
  git -C "$d" -c user.name=t -c user.email=t@example.com commit -q --allow-empty -m init
  printf '%s' "$d"
}
MAIN=$(mkrepo main-repo main)
FEAT=$(mkrepo feat-repo feature/x)
DEV=$(mkrepo dev-repo dev)
TRACK=$(mkrepo track-repo feature/t)      # feature branch that tracks origin/main, default push.default
git -C "$TRACK" config branch.feature/t.remote origin; git -C "$TRACK" config branch.feature/t.merge refs/heads/main
UP=$(mkrepo up-repo feature/u)            # same, but push.default=upstream would push to main
git -C "$UP" config branch.feature/u.remote origin; git -C "$UP" config branch.feature/u.merge refs/heads/main
git -C "$UP" config push.default upstream
UPLO=$(mkrepo uplo-repo feature/ul)       # tracks a local-only branch, and push.default=upstream would push there
git -C "$UPLO" config branch.feature/ul.remote origin; git -C "$UPLO" config branch.feature/ul.merge refs/heads/private-history
git -C "$UPLO" config push.default upstream; git -C "$UPLO" config --add pipeline.localonly private-history
CFG=$(mkrepo cfg-repo feature/c)          # a configured push refspec that targets main
git -C "$CFG" config remote.origin.push HEAD:refs/heads/main
MAPPED=$(mkrepo mapped-repo feature/q)    # remote.origin.push maps this branch to a protected one (git applies it to source-only refspecs too)
git -C "$MAPPED" config remote.origin.push refs/heads/feature/q:refs/heads/dev
MIRROR=$(mkrepo mirror-repo feature/r); git -C "$MIRROR" config remote.origin.mirror true   # a plain push to it mirrors every ref
MIRROR2=$(mkrepo mirror2-repo feature/r2); git -C "$MIRROR2" config remote.origin.url ../x   # a different remote is not affected
git -C "$MIRROR2" config remote.backup.mirror true
MIRRORN=$(mkrepo mirrorn-repo feature/r3); git -C "$MIRRORN" config remote.origin.mirror 2      # any nonzero integer is true for git
MIRRORE=$(mkrepo mirrore-repo feature/r4); git -C "$MIRRORE" config remote.origin.mirror ""     # an empty value is false
MIRRORB=$(mkrepo mirrorb-repo feature/r5); git -C "$MIRRORB" config remote.origin.mirror maybe # git rejects this: do not guess
MIRRORL=$(mkrepo mirrorl-repo feature/r6); git -C "$MIRRORL" config --add remote.origin.mirror true; git -C "$MIRRORL" config --add remote.origin.mirror false   # the last value wins
MATCH=$(mkrepo match-repo feature/m); git -C "$MATCH" config push.default matching
LOCAL=$(mkrepo local-repo feature/l)      # private-history is a local-only branch here
git -C "$LOCAL" branch private-history; git -C "$LOCAL" config --add pipeline.localonly private-history
LOCALON=$(mkrepo localon-repo private-history); git -C "$LOCALON" config --add pipeline.localonly private-history
ALIAS=$(mkrepo alias-repo main); git -C "$ALIAS" config alias.p push
ALIASF=$(mkrepo aliasf-repo feature/a); git -C "$ALIASF" config alias.p push
DET=$(mkrepo det-repo feature/d); git -C "$DET" checkout -q --detach
NOREPO=$(P "$(mktemp -d "$tmp/norepo.XXXXXX")")

fail=0
check() { if [ "$2" = "$3" ]; then echo "PASS $1"; else echo "FAIL $1"; echo "  expected: $3"; echo "  actual:   $2"; fail=1; fi; }

json() { "${PYTHON[@]}" -c 'import sys,json; print(json.dumps({"tool_name":"Bash","cwd":sys.argv[1],"tool_input":{"command":sys.argv[2]}}))' "$1" "$2" 2>/dev/null; }
verdict() {   # cwd command [PATH override]  -> ALLOW | DENY: <reason>
  local out
  out=$(json "$1" "$2" | { if [ -n "${3:-}" ]; then PATH="$3" "$BASH" "$HOOK"; else "$BASH" "$HOOK"; fi; })
  if [ -z "$out" ]; then echo ALLOW; elif printf '%s' "$out" | grep -q '"permissionDecision":"deny"'; then
    echo "DENY: $(printf '%s' "$out" | sed -E 's/.*BLOCKED by guard-git.sh: //; s/ Stop and ask the user.*//')"
  else echo "UNEXPECTED: $out"; fi
}
expect() {    # label ALLOW|DENY cwd command [reason-must-contain]
  local v; v=$(verdict "$3" "$4")
  case "$2" in
    ALLOW) check "$1" "$v" "ALLOW" ;;
    DENY)  if [ "${v%%:*}" = "DENY" ] && { [ -z "${5:-}" ] || printf '%s' "$v" | grep -qF -- "$5"; }; then echo "PASS $1"
           else echo "FAIL $1"; echo "  expected: DENY${5:+ containing: $5}"; echo "  actual:   $v"; fail=1; fi ;;
  esac
}

echo "== standing on a protected branch"
expect "main: push origin HEAD is denied (the HEAD bypass)"   DENY  "$MAIN" "git push origin HEAD" "protected branch main"
expect "main: push -u origin HEAD is denied"                  DENY  "$MAIN" "git push -u origin HEAD" "protected branch main"
expect "main: bare git push is denied"                        DENY  "$MAIN" "git push" "protected branch main"
expect "main: git push origin (no refspec) is denied"         DENY  "$MAIN" "git push origin" "protected branch main"
expect "main: push origin @ is denied"                        DENY  "$MAIN" "git push origin @" "protected branch main"
expect "dev: push origin HEAD is denied"                      DENY  "$DEV"  "git push origin HEAD" "protected branch dev"
expect "main: push origin HEAD:refs/heads/main is denied"     DENY  "$MAIN" "git push origin HEAD:refs/heads/main"
expect "main: --dry-run pushes nothing, so it is allowed"     ALLOW "$MAIN" "git push --dry-run origin HEAD"
expect "main: git push -n is a dry run too"                   ALLOW "$MAIN" "git push -n origin HEAD"
expect "main: an explicit feature branch is allowed"          ALLOW "$MAIN" "git push -u origin feature/y"
expect "main: status is allowed"                              ALLOW "$MAIN" "git status"
expect "main: a push in a pipe is still judged"               DENY  "$MAIN" "git push origin HEAD 2>&1 | tail -3" "protected branch main"
expect "main: sudo does not hide the push"                    DENY  "$MAIN" "sudo git push origin HEAD"
expect "main: bash -c does not hide the push"                 DENY  "$MAIN" "bash -c 'git push origin HEAD'"
expect "main: eval does not hide the push"                    DENY  "$MAIN" "eval \"git push origin HEAD\""
expect "main: a command substitution does not hide the push"  DENY  "$MAIN" "echo \$(git push origin HEAD)"
expect "main: a push after another command is judged"         DENY  "$MAIN" "git fetch origin && git push -u origin HEAD"

echo "== ordinary /work operations still pass (the commands the skills and agents actually use)"
# From skills/*, agents/* and rules/*: a guard that blocked these would pass every denial test and still break the workflow.
for c in "git status -sb" "git fetch origin" "git fetch origin --prune" "git pull --ff-only" "git diff --stat dev...HEAD" \
         "git diff --name-only dev...feature/x" "git log dev..HEAD --oneline" "git log dev..feature/x --format=%an | sort -u" \
         "git branch -r --list '*proj-123*'" "git remote get-url origin" "git show HEAD:README.md" \
         "git merge-tree --write-tree --name-only feature/x dev" "git merge --abort" "git rebase --abort" \
         "git switch feature/other" "git switch -c feature/new origin/dev" \
         "git worktree add \"\$HOME/claude-worktrees/repo/trial-merge\" -b trial/A-B dev" \
         "gh pr create --base dev --title x --body-file body.md" "gh pr view" "gh pr checks" \
         "gh pr list --search PROJ-123 --state all" "python3 scripts/ledger.py status example-repo PROJ-123" \
         "git -C \"$FEAT\" add src/a.py" "git -C \"$FEAT\" commit -m 'Add a (PROJ-123)'" \
         "git -C \"$FEAT\" push -u origin feature/x" "git -C \"$FEAT\" push origin HEAD" \
         "git -C \"$FEAT\" push --force-with-lease origin feature/x" "git -C \"$FEAT\" push --force-with-lease" \
         "git push --force-with-lease --force-if-includes origin feature/x" "git push -u origin feature/x"; do
  expect "feature branch allows: $c" ALLOW "$FEAT" "$c"
done
expect "protected-branch checkout still allows read-only git" ALLOW "$MAIN" "git status && git fetch origin && git log --oneline -3"
expect "protected-branch checkout still allows creating a feature branch" ALLOW "$MAIN" "git switch -c feature/new"
expect "protected-branch checkout allows pushing a named feature branch" ALLOW "$MAIN" "git push -u origin feature/new"
expect "the same ordinary pushes in the target repo, chosen with -C from a protected checkout" ALLOW "$MAIN" "git -C \"$FEAT\" push -u origin feature/x"
expect "a bare force-with-lease push on a protected branch is denied" DENY "$MAIN" "git push --force-with-lease" "protected branch main"
expect "merging a pull request is the owner's, never the agent's" DENY "$FEAT" "gh pr merge 12 --squash" "merged by people"

echo "== standing on a feature branch"
expect "feature: push origin HEAD is allowed"                 ALLOW "$FEAT" "git push origin HEAD"
expect "feature: push -u origin HEAD is allowed"              ALLOW "$FEAT" "git push -u origin HEAD"
expect "feature: bare git push is allowed"                    ALLOW "$FEAT" "git push"
expect "feature: HEAD:main is denied"                         DENY  "$FEAT" "git push origin HEAD:main"
expect "feature: HEAD:refs/heads/dev is denied"               DENY  "$FEAT" "git push origin HEAD:refs/heads/dev"
expect "feature: pushing the local main branch is denied"     DENY  "$FEAT" "git push origin main"
expect "feature: a branch named like main-menu is allowed"    ALLOW "$FEAT" "git push origin feature/main-menu"
expect "feature: a wildcard refspec is denied"                DENY  "$FEAT" "git push origin 'refs/heads/*:refs/heads/*'" "wildcard"
expect "feature: a variable as the branch is denied"          DENY  "$FEAT" 'git push origin $BRANCH' "variable"
expect "feature: heredoc text mentioning git push is not a push" ALLOW "$FEAT" $'git commit -F - <<\'EOF\'\nDon\'t forget that git push needs care\nEOF'
expect "feature: an unbalanced quote around a push is denied" DENY  "$FEAT" "git push origin 'HEAD" "could not be parsed"

echo "== the repository the command targets, not the hook's folder"
expect "from feature, git -C <main repo> push origin HEAD is denied" DENY  "$FEAT" "git -C \"$MAIN\" push origin HEAD" "protected branch main"
expect "from main, git -C <feature repo> push origin HEAD is allowed" ALLOW "$MAIN" "git -C \"$FEAT\" push origin HEAD"
expect "from feature, cd <main repo> && push is denied"       DENY  "$FEAT" "cd \"$MAIN\" && git push origin HEAD" "protected branch main"
expect "from main, cd <feature repo> && push is allowed"      ALLOW "$MAIN" "cd \"$FEAT\" && git push origin HEAD"
expect "a subshell cd does not leak out of the subshell"      DENY  "$MAIN" "(cd \"$FEAT\"; true); git push origin HEAD" "protected branch main"
expect "from feature, --git-dir=<main repo> is denied"        DENY  "$FEAT" "git --git-dir=\"$MAIN/.git\" push origin HEAD" "protected branch main"
expect "from feature, GIT_DIR=<main repo> is denied"          DENY  "$FEAT" "GIT_DIR=\"$MAIN/.git\" git push origin HEAD" "protected branch main"
expect "from feature, bash -c with cd <main repo> is denied"  DENY  "$FEAT" "bash -c 'cd \"$MAIN\" && git push origin HEAD'" "protected branch main"
expect "cd to a variable, then a HEAD push, is denied"        DENY  "$FEAT" 'cd "$TARGET" && git push origin HEAD' "cannot be determined"
expect "cd to a variable, then even an explicit feature push, is denied (its local-only list is unknown)" DENY "$FEAT" 'cd "$TARGET" && git push origin feature/z' "cannot be determined"
expect "cd to a variable, then -C <feature repo>, is allowed again" ALLOW "$MAIN" "cd \"\$TARGET\" && git -C \"$FEAT\" push origin HEAD"
expect "a pipeline runs cd in a subshell: its directory does not apply later" DENY "$MAIN" "cd \"$FEAT\" | cat; git push origin HEAD" "protected branch main"
expect "a background cd does not apply later either"          DENY  "$MAIN" "cd \"$FEAT\" & git push origin HEAD" "protected branch main"
expect "the right side of a pipe is a subshell too"           DENY  "$MAIN" "true | cd \"$FEAT\"; git push origin HEAD" "protected branch main"
expect "a plain cd does apply"                                ALLOW "$MAIN" "cd \"$FEAT\"; git push origin HEAD"
expect "env GIT_DIR=<main repo> does not hide the repository" DENY  "$FEAT" "env GIT_DIR=\"$MAIN/.git\" git push origin HEAD" "protected branch main"
expect "GIT_CONFIG_* variables inject settings: denied"       DENY  "$FEAT" "GIT_CONFIG_COUNT=1 GIT_CONFIG_KEY_0=remote.origin.push GIT_CONFIG_VALUE_0=HEAD:refs/heads/dev git push origin" "GIT_CONFIG"
expect "cd to a variable, then an absolute -C resolves again" DENY  "$FEAT" "cd \"\$TARGET\" && git -C \"$MAIN\" push origin HEAD" "protected branch main"
expect "not a repository: git itself will refuse, so allow"   ALLOW "$NOREPO" "git push origin HEAD"

echo "== settings that change where a push goes"
expect "a feature branch tracking main: bare push, default settings, allowed (git refuses it)" ALLOW "$TRACK" "git push"
expect "a feature branch tracking main: push origin HEAD goes to the feature name" ALLOW "$TRACK" "git push origin HEAD"
expect "push.default=upstream would push the tracking branch to main" DENY "$UP" "git push" "tracks protected branch main"
expect "a configured push refspec to main is denied"          DENY  "$CFG" "git push" "protected branch main"
expect "push.default=upstream applies the local-only list to the upstream branch" DENY "$UPLO" "git push" "local-only"
expect "push.default=matching is denied"                      DENY  "$MATCH" "git push origin" "matching"
expect "an alias for push on main is denied"                  DENY  "$ALIAS" "git p origin HEAD" "protected branch main"
expect "an alias for push on a feature branch is allowed"     ALLOW "$ALIASF" "git p origin HEAD"
expect "-c alias=push on a protected branch is denied"        DENY  "$MAIN" "git -c alias.q=push q origin HEAD" "protected branch main"
expect "-c alias=push on a feature branch is allowed"         ALLOW "$FEAT" "git -c alias.q=push q origin HEAD"
expect "-c remote.origin.push=HEAD:<protected> is applied"    DENY  "$FEAT" "git -c remote.origin.push=HEAD:refs/heads/dev push origin" "protected branch dev"
expect "an unrelated -c is harmless"                          ALLOW "$FEAT" "git -c core.pager=cat push origin HEAD"
expect "--config-env is denied (settings from the environment)" DENY "$FEAT" "git --config-env=remote.origin.push=X push origin HEAD" "config-env"
expect "a source-only refspec is mapped by remote.origin.push" DENY "$MAPPED" "git push origin refs/heads/feature/q" "protected branch dev"
expect "any source-only refspec sees the configured mapping"  DENY  "$MAPPED" "git push origin feature/q" "protected branch dev"
expect "a bare push uses the configured mapping"              DENY  "$MAPPED" "git push" "protected branch dev"
expect "remote.<name>.mirror makes a bare push a mirror push"  DENY  "$MIRROR" "git push" "mirror"
expect "remote.<name>.mirror applies when the remote is named" DENY  "$MIRROR" "git push origin HEAD" "mirror"
expect "-c remote.<name>.mirror=true is applied"              DENY  "$FEAT" "git -c remote.origin.mirror=true push origin HEAD" "mirror"
expect "a mirror setting on another remote does not matter"   ALLOW "$MIRROR2" "git push origin HEAD"
expect "mirror=2 is true for git, so it is a mirror remote"   DENY  "$MIRRORN" "git push" "mirror"
expect "an empty mirror value is false"                       ALLOW "$MIRRORE" "git push origin HEAD"
expect "a mirror value git rejects is not waved through"      DENY  "$MIRRORB" "git push origin HEAD" "not a valid boolean"
expect "the last mirror value in the files wins (false)"      ALLOW "$MIRRORL" "git push origin HEAD"
expect "a -c override after the files wins (false)"           ALLOW "$MIRROR" "git -c remote.origin.mirror=false push origin HEAD"
expect "a -c override with an integer is true"                DENY  "$FEAT" "git -c remote.origin.mirror=3 push origin HEAD" "mirror"
expect "a later -c override beats an earlier one"             ALLOW "$FEAT" "git -c remote.origin.mirror=true -c remote.origin.mirror=false push origin HEAD"
expect "an unresolved repository may hide an alias for push"  DENY  "$FEAT" 'cd "$REPO"; git publish' "may be an alias"
expect "detached HEAD: push origin HEAD is left to git"       ALLOW "$DET" "git push origin HEAD"
expect "detached HEAD: HEAD:main is still denied"             DENY  "$DET" "git push origin HEAD:main" "protected branch main"

echo "== command text that hides or fakes a push, or a push option"
expect "a comment cannot fake --dry-run"                      DENY  "$MAIN" "git push origin HEAD # --dry-run" "protected branch main"
expect "a real --dry-run before a comment still counts"       ALLOW "$MAIN" "git push --dry-run origin HEAD # for real"
expect "--no-dry-run cancels -n"                              DENY  "$MAIN" "git push -n --no-dry-run origin HEAD" "protected branch main"
expect "--dry-run after --no-dry-run counts"                  ALLOW "$MAIN" "git push --no-dry-run --dry-run origin HEAD"
expect "the matching refspec ':' is denied"                   DENY  "$FEAT" "git push origin :" "matching refspec"
expect "the forced matching refspec '+:' is denied"           DENY  "$FEAT" "git push origin +:" "matching refspec"
expect "deleting a remote branch by refspec is denied"        DENY  "$FEAT" "git push origin :feature/old" "deleting"
# The wording below is the OUTER hook's own rule (guard-git.sh, rule 7), not the checker's message: it proves the outer hook
# refuses bulk modes before the checker runs, with or without --dry-run, in either order.
expect "--dry-run --all is still denied: the outer hook refuses bulk modes even as a dry run" DENY "$FEAT" "git push --dry-run --all origin" "would also push protected branches"
expect "--all --dry-run is denied too (either order)"         DENY  "$FEAT" "git push --all --dry-run origin" "would also push protected branches"
expect "--mirror --dry-run is denied too"                     DENY  "$FEAT" "git push --mirror --dry-run origin" "would also push protected branches"
expect "--all is denied on a feature branch"                  DENY  "$FEAT" "git push --all origin"
expect "--mirror is denied on a feature branch"               DENY  "$FEAT" "git push --mirror origin"
expect "--prune is denied"                                    DENY  "$FEAT" "git push --prune origin HEAD" "deletes"
expect "a substitution inside double quotes runs the push"    DENY  "$MAIN" 'echo "$(git push origin HEAD)"' "protected branch main"
expect "a substitution inside single quotes is only text"     ALLOW "$MAIN" "echo '\$(git push origin HEAD)'"
expect "a backtick substitution runs the push"                DENY  "$MAIN" "echo \`git push origin HEAD\`" "protected branch main"
expect "an unquoted heredoc runs a substitution in its body"  DENY  "$MAIN" $'cat <<EOF\n$(git push origin HEAD)\nEOF' "protected branch main"
expect "a quoted heredoc body is only text"                   ALLOW "$MAIN" $'cat <<\'EOF\'\n$(git push origin HEAD)\nEOF'
expect "a PowerShell backtick continuation joins the refspec" ALLOW "$MAIN" $'git push origin `\nfeature/topic'
expect "a bash backslash-newline joins words without a space" DENY  "$FEAT" $'git push origin ma\\\nin' "protected branch main"
expect "a heredoc marker inside a comment starts no heredoc"  DENY  "$MAIN" $'# <<EOF\ngit push origin HEAD\nEOF' "protected branch main"
expect "a heredoc marker inside quotes starts no heredoc"     DENY  "$MAIN" $'echo "<<EOF"\ngit push origin HEAD\nEOF' "protected branch main"
expect "a real heredoc after other text still hides its body" ALLOW "$MAIN" $'cat <<EOF > note.txt\ngit push origin HEAD\nEOF'
expect "nice -n 0 does not hide the push"                     DENY  "$MAIN" "nice -n 0 git push origin HEAD" "protected branch main"
expect "sudo -u root does not hide the push"                  DENY  "$MAIN" "sudo -u root git push origin HEAD" "protected branch main"
expect "a wrapper around a harmless command is not a push"    ALLOW "$MAIN" "nice -n 0 git status"
expect "a substitution before a later cd runs in the first directory" DENY "$MAIN" "echo \"\$(git push origin HEAD)\"; cd \"$FEAT\"" "protected branch main"
expect "a substitution after a cd runs in the new directory"  ALLOW "$FEAT" "cd \"$FEAT\"; echo \"\$(git push origin HEAD)\""
expect "a substitution after a cd into the protected repo is denied" DENY "$FEAT" "cd \"$MAIN\"; echo \"\$(git push origin HEAD)\"" "protected branch main"

echo "== earlier commands on the same line that change what a push means"
expect "git switch before a HEAD push: the branch is not known" DENY "$LOCAL" "git switch private-history && git push origin HEAD" "current branch"
expect "git checkout -b before a HEAD push is denied"         DENY  "$FEAT" "git checkout -b feature/new && git push -u origin HEAD" "current branch"
expect "...but naming the branch is fine"                     ALLOW "$FEAT" "git checkout -b feature/new && git push -u origin feature/new"
expect "a subshell's git switch still changes the repository" DENY  "$FEAT" "(git switch other); git push origin HEAD" "current branch"
expect "git config before a push may change its settings"     DENY  "$FEAT" "git config remote.origin.push HEAD:refs/heads/dev && git push origin feature/x" "push settings"
expect "a push on its own line after git switch is judged on its own" ALLOW "$FEAT" "git push origin HEAD"

echo "== local-only branches (pipeline.localonly)"
expect "a local-only branch is never pushed by name"          DENY  "$LOCAL" "git push origin private-history" "local-only"
expect "a local-only branch is never pushed under another name" DENY "$LOCAL" "git push origin private-history:renamed" "local-only"
expect "HEAD on a local-only branch is denied"                DENY  "$LOCALON" "git push origin HEAD" "local-only"
expect "a bare push on a local-only branch is denied"         DENY  "$LOCALON" "git push" "local-only"
expect "other branches in that clone are fine"                ALLOW "$LOCAL" "git push origin HEAD"

echo "== a broken checker fails closed and says why"
mkdir -p "$tmp/broken/hooks" "$tmp/broken/scripts"
cp "$HOOKDIR/guard-git.sh" "$tmp/broken/hooks/"; cp "$HOOKDIR/../scripts/find-python.sh" "$tmp/broken/scripts/"
printf 'import sys\nsys.stderr.write("boom: cannot open the file\\n")\nsys.exit(2)\n' > "$tmp/broken/hooks/guard-push.py"
out=$(json "$FEAT" "git push origin HEAD" | "$BASH" "$tmp/broken/hooks/guard-git.sh")
check "a crashing checker is a deny" "$(printf '%s' "$out" | grep -c '"permissionDecision":"deny"')" "1"
check "the deny names the cause" "$(printf '%s' "$out" | grep -c 'failing closed): boom: cannot open the file')" "1"
rm -f "$tmp/broken/hooks/guard-push.py"
out=$(json "$FEAT" "git push origin HEAD" | "$BASH" "$tmp/broken/hooks/guard-git.sh")
check "a missing checker is a deny" "$(printf '%s' "$out" | grep -c 'guard-push.py is missing')" "1"

echo "== interpreter selection (a PATH holding only what the hook needs)"
GITDIR=""
if command -v cygpath >/dev/null 2>&1; then GITDIR=":$(dirname "$(command -v git)")"; fi   # Windows: see mkbin
mkbin() {     # dir python-name...   (wrappers for the tools the hook needs, plus the named Python commands)
  local d="$1"; shift; mkdir -p "$d"
  local t real
  # On Windows the hook's native Python starts git.exe itself and cannot run a shell-script wrapper, so there the real
  # git directory is added to PATH instead (it holds no Python); git is wrapped everywhere else.
  for t in sed grep tr cat git cygpath mktemp rm; do        # cygpath exists only on Windows; missing tools are skipped
    [ "$t" = git ] && [ -n "$GITDIR" ] && continue
    real=$(command -v "$t") || continue
    printf '#!/bin/sh\nexec "%s" "$@"\n' "$real" > "$d/$t"; chmod +x "$d/$t"
  done
  local name realpy="$(command -v "${PYTHON[0]}")"
  for name in "$@"; do
    printf '#!/bin/sh\nexec "%s" %s "$@"\n' "$realpy" "${PYTHON[*]:1}" > "$d/$name"; chmod +x "$d/$name"
  done
}
mkbin "$tmp/bin-py3" python3
mkbin "$tmp/bin-py" python
mkbin "$tmp/bin-none"
mkbin "$tmp/bin-nogit" python3; rm -f "$tmp/bin-nogit/git"
v=$(verdict "$FEAT" "git push origin HEAD" "$tmp/bin-py3$GITDIR");  check "only python3 on PATH: feature push allowed" "$v" "ALLOW"
v=$(verdict "$MAIN" "git push origin HEAD" "$tmp/bin-py3$GITDIR");  check "only python3 on PATH: main push denied" "${v%%:*}" "DENY"
v=$(verdict "$MAIN" "git push origin HEAD" "$tmp/bin-py$GITDIR");   check "only python on PATH: main push denied" "${v%%:*}" "DENY"
v=$(verdict "$FEAT" "git push origin HEAD" "$tmp/bin-none$GITDIR"); check "no Python on PATH: fails closed" "${v%%:*}" "DENY"
check "no Python on PATH: the reason says what is missing" "$(printf '%s' "$v" | grep -c 'no Python 3.9 or newer')" "1"
v=$(verdict "$MAIN" "git push origin HEAD" "$tmp/bin-nogit"); check "git cannot be run: a push from the protected branch is denied" "${v%%:*}" "DENY"
v=$(verdict "$FEAT" "git push origin HEAD" "$tmp/bin-nogit"); check "git cannot be run: even a feature push is denied (never guess)" "${v%%:*}" "DENY"
check "git cannot be run: the reason says so" "$(printf '%s' "$v" | grep -c 'git could not be run')" "1"

[ $fail -eq 0 ] && echo "ALL GUARD REPO TESTS PASSED" || { echo "GUARD REPO TESTS FAILED"; exit 1; }
