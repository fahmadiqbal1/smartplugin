# The push guard: what it covers, and where it stops

`hooks/guard-git.sh` (with `hooks/guard-push.py`) reads each Bash or PowerShell command **as text** before it runs and
refuses the ones that could publish to a protected branch, destroy work, or touch secrets. It is a seatbelt, not a
vault. **GitHub branch protection on `main`, with required checks and resolved conversations, is the enforcement.**
Keep both. Protecting `main` does not stop another branch from being published, which is why the optional
`pipeline.localonly` setting exists as an extra precaution for a branch that must never leave a machine.

## What it enforces

- No push to a protected branch (`main`, `dev` by default), by name or by resolving `HEAD`, `@`, a bare `git push`,
  a configured push refspec, `push.default`, a tracking branch, an alias, or `remote.<name>.mirror`.
- No bulk or destructive push: `--all`, `--mirror`, `--branches`, `--prune`, `--delete`, `-d`, `:` and `:<branch>`,
  force except `--force-with-lease`. These are refused even with `--dry-run`.
- No `--no-verify`, `gh pr merge`, `gh ... --admin`, secret files (`.env`, `secret*.json`, `*.pem`, ...), or
  live-AWS tools (`aws`, `cdk`, `sam`).
- No push of a branch listed in the clone's `pipeline.localonly` setting.

## Command forms it understands (these are supported)

| Form | Example |
|---|---|
| Plain and chained commands | `git push -u origin feature/x`, `a && b`, `a; b`, `a \| b` |
| A repository named for one command | `git -C "<path>" push ...`, `git --git-dir=<dir> push ...`, `GIT_DIR=<dir> git push ...` |
| A folder change earlier on the line | `cd <path> && git push ...` (not in a pipeline, subshell or background) |
| Wrappers | `sudo`, `env`, `time`, `nice -n 0`, `command`, `exec`, `xargs` |
| Nested shells | `bash -c '...'`, `eval "..."`, `$(...)`, backticks, unquoted heredoc bodies |
| Line continuations and comments | `\` at the end of a bash line, a backtick at the end of a PowerShell line, `# ...` |
| Settings given on the command | `git -c key=value push ...` |
| Windows paths | `/c/Users/x` and `C:/Users/x` |

The ordinary `/work` operations (status, fetch, diff, log, switch, merge-tree, worktree, commit, `push -u origin <branch>`,
`push --force-with-lease`, `gh pr create`) are tested to pass on a feature branch.

## What it refuses because it cannot tell (ambiguous means refused)

- A repository or branch that depends on a variable or a command's output: `cd "$DIR" && git push ...`, `git push origin $BRANCH`.
- A push whose meaning an earlier command on the same line may change: `git switch x && git push origin HEAD`,
  `git config ... && git push`. Run them as separate commands, as `/work` does.
- Settings injected from the environment (`GIT_CONFIG_*`, `--config-env`), a git alias it cannot read, a mirror
  setting that is not a valid boolean, an unparsable quote, `git` that cannot be run.
- If the checker is missing or crashes, everything involving `git` is refused.

## What it does not cover

Pushes made by something other than a Bash or PowerShell command on that machine: a script or program that runs git
internally (`make`, `npm run`, `python -c`), another git client or editor, the GitHub web UI or API, `gh api`,
another machine, and shells that are not bash or PowerShell. Anything that sets `GIT_*` variables outside the command
line. These are the reason branch protection stays on.

## The rule for further guard work

1. A guard change starts with a failing test in `tests/test-guard-repos.sh` that shows the bypass or the wrongly blocked
   operation. No test, no rule.
2. If a case needs a real shell interpreter to decide (arbitrary expansions, functions, `source`), do not write a parser
   for it: refuse it conservatively and list it above.
3. Review findings about shell constructions outside the supported table are recorded here as "not covered", not chased.
4. A rule that blocks an ordinary `/work` operation is a defect; the "ordinary /work operations" tests must keep passing.

## After a merge: verify the installed copy, not the repository

Green CI proves the repository, not the plugin Claude loads: an installed plugin is a cached copy of the revision it was
installed from, recorded in `installed_plugins.json`. After merging:

1. Note the merged commit (`git rev-parse HEAD` on `main`) and the exact revision to roll back to.
2. Update or reinstall the plugin, then restart Claude Code (`install.sh` prints the commands).
3. Confirm what is loaded. `~/.claude/plugins/installed_plugins.json` shows the `installPath`, `version` and
   `gitCommitSha` for `fahmad-pipeline@fahmad-pipeline-local`; they must match step 1. That file is not proof of which
   copy runs: the cache can hold an old revision while Claude executes the hook from the marketplace folder (this was
   seen on 2026-11-15). So also run the **push-guard canary** through Claude Code:
   `git -C /nonexistent-canary-dir push origin canary-branch`
   It is harmless either way. The current guard refuses it ("the repository this push runs in cannot be determined");
   an older guard lets it run and git answers "cannot change to ...". Expect the refusal. Together with the existing
   `/work` secret-file canary (`cat .env.pipeline-canary-does-not-exist`), it shows the loaded guard is the new one.
4. Run the guard suite against the installed hook, using local fixtures only (nothing is pushed):
   `GUARD_HOOK="<installPath>/hooks/guard-git.sh" bash tests/test-guard-repos.sh`
5. Check Python selection with the installed scripts: `bash "<installPath>/scripts/model-audit.sh"` must print its usage
   (exit 64), not "python: command not found".
6. Start a `/work` run on a throwaway ticket or fixture and confirm the handoff still reaches the ledger
   (`python3 scripts/ledger.py status <repo> <ticket>`).
7. Record the verified commit as the baseline for the next revision, with the rollback revision beside it.
