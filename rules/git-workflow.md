# Git workflow rules

Addy's `agent-skills:git-workflow-and-versioning` applies to commits, branches and pull requests. The branch model (base branch, prefixes, ticket key pattern, commit style, size targets) comes from the repository profile in the plugin's `repos/` folder. This file adds the team's process on top.

## Finding the right branch
- A ticket's branch is found by the search order in the `start-ticket` skill (ticket link, Status line, Linear's stored name, name search, pull requests). Only branches that exist on GitHub count. More than one match, or none: ask.
- A branch's base comes from `scripts/detect-base.sh <branch>`. `VERDICT: CLEAR` may be used. `VERDICT: AMBIGUOUS` means ask the lead; never pick.
- Before switching branches, check for uncommitted changes. If there are any, stop and ask. Never stash, reset or discard them on your own.
- Update a branch with `git pull --ff-only`. If that fails, the branch has diverged: report it and ask.

## Merge, rebase or rebuild
The agent gathers facts read-only, recommends one option with reasons, states what the other two cost, and waits for approval. It never picks silently.

| Option | Recommended when | Cost |
|---|---|---|
| **Merge the base in** (default) | The branch is pushed, has an open pull request, or anyone else works on it, and conflicts are few or none | One merge commit. Review threads stay valid. No force-push |
| **Rebase onto the base** | The branch is local only, or it is the lead's own pushed branch, nobody else uses it, and a straight history is wanted | Rewrites history. A pushed branch needs `git push --force-with-lease`, approved separately every time. Never on a teammate's branch |
| **Rebuild** (a fresh branch from the latest base, work re-applied commit by commit) | The branch is too stale or tangled to trust: wrong base (for example its own separate import of the project), conflicts in most touched files, unrelated commits mixed in, or it must be split to get under the size target | A new branch (always asks) and usually a new pull request. Old review threads do not move, so list them in the new description and the ticket. The old branch stays untouched until the lead decides. On a teammate's branch, only advise the author |

Not sure who else uses the branch: merge.

A teammate's branch is never rebased, force-pushed or rebuilt by us. Fixes for it are proposed, or pushed as ordinary new commits after approval.

## Two branches that touch the same files
- Pushed is not merged. A teammate's pushed branch is not part of the base until its pull request merges.
- Never merge one feature branch into another to "get ahead" unless the lead approves a deliberate dependency.
- Conflicts are resolved on a trial branch in a separate worktree first (outside any cloud-synced folder such as OneDrive, for example under `<home>/claude-worktrees/<repo>/`), so both real branches stay untouched until the lead approves a plan.

## Merge order
Recommend the order using these, strongest first:
1. A branch that the other depends on merges first.
2. Shared foundations (schema, migrations, shared types, config) before features that use them.
3. The smaller, lower-risk, already-reviewed branch before the larger one.
4. Then the second branch is updated from the new base, re-tested, and re-reviewed where the two overlapped.

## Conflict resolution standard
- Understand what each side intended before choosing. Keep both intentions when they are compatible.
- Never resolve by simply taking one whole side unless you can say why the other side's change is not needed.
- After resolving: run the checks, and list each resolved file with one plain sentence on what was kept from each side.
- If the two changes disagree on behaviour (not just on text), stop. That is a product decision for the lead.
