---
name: sync-branch
description: Advise on and carry out bringing a branch up to date with its base (merge, rebase or rebuild), after gathering facts read-only and getting approval. Used by /work stage 3 when a branch is behind its base.
argument-hint: "[branch, defaults to current]"
---

Branch: $ARGUMENTS (empty: current branch)

Follow `rules/git-workflow.md`. The plugin root is two levels above this skill's base directory; call scripts as `bash "<plugin root>/scripts/<name>.sh"`.

1. `git status -sb`. Uncommitted changes: STOP and ask.
2. `git fetch origin --prune`, then `detect-base.sh <branch>`. AMBIGUOUS: STOP and ask which base.
3. Count ahead and behind. Not behind: say "already up to date" and finish.
4. **Gather facts, read-only** (nothing is changed):
   - Predicted conflicts: `git merge-tree --write-tree --name-only <branch> <base>`.
   - Pushed or local only (`git branch -r --list "origin/<branch>"`); open pull request and its review-thread count (`gh pr view`, `pr-threads.sh`); who committed (`git log <base>..<branch> --format=%an | sort -u`); earlier "merge <base>" commits; size of the change.
   - Right base? `detect-base.sh`. A branch that carries its **own separate import of the project** (its own import commits for files the base already imported, so a merge conflicts in files the branch never touched) is the **wrong base** case: recommend **rebuild**.
   - Another open pull request on the same files: `branch-overlap.sh`; offer `compare-branches`.
5. **Recommend one option** with reasons, state what the other two would cost, and STOP for approval. Never pick silently.

| Option | Recommend when | Cost |
|---|---|---|
| Merge the base in (default) | Pushed, has a pull request, or anyone else works on it; few or no conflicts | One merge commit; threads stay valid; no force-push |
| Rebase onto the base | Local only, or the lead's own pushed branch that nobody else uses | Rewrites history; a pushed branch needs `git push --force-with-lease`, approved separately each time; never on a teammate's branch |
| Rebuild (fresh branch from the latest base, work re-applied commit by commit) | Wrong base, conflicts in most touched files, unrelated commits mixed in, or it must be split under 400 lines | New branch (asks) and usually a new pull request; old threads do not move, so list them in the new description and the ticket; old branch untouched until the lead decides; on a teammate's branch only advise the author |

6. **Do it** as approved. Conflicts: read both sides and the commits behind them, keep both intentions when compatible, write one plain sentence per resolved file. If the sides disagree on behaviour, abort (`git merge --abort` or `git rebase --abort`), explain, STOP: that is a product decision.
7. **Prove it.** Run the repository profile's checks for the changed paths and rebuild the package; re-review the files where branch and base overlapped.
8. **Report:** method, conflicts (file and one sentence each), test result, what needs approval next.

Never push here without a separate, explicit yes.
