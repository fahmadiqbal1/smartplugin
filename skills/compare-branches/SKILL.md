---
name: compare-branches
description: Compare two branches that may collide, predict conflicts, try a resolution in a separate worktree, and advise the merge order. Used when two people's open work touches the same files.
argument-hint: "<branchA> <branchB>"
---

Branches: $ARGUMENTS

Follow `rules/git-workflow.md`. The two real branches are never modified. The plugin root is two levels above this skill's base directory; call scripts as `bash "<plugin root>/scripts/<name>.sh"`.

1. `git fetch origin --prune`. Run `detect-base.sh` on each branch. Both CLEAR with the same base: continue. Different bases or any AMBIGUOUS: STOP, show both, ask which base to compare against.
2. Run `branch-overlap.sh <A> <B> <base>` and read the RESULT line.
3. For every file both changed (even if Git says clean), read each side's diff (`git diff <base>...<A> -- <file>`, same for B). Classify: separate areas; same area, compatible; same area, contradictory (a decision for the lead); hidden interaction (merges cleanly but one side relies on what the other changed).
4. If RESULT is CONFLICT or a hidden interaction exists, build a trial resolution. Ask first. Worktrees go **outside any cloud-synced folder** (OneDrive, Dropbox) to avoid sync locks, for example under `<home>/claude-worktrees/<repo>/`:
   `git worktree add "<home>/claude-worktrees/<repo>/trial-merge" -b trial/<A-key>-<B-key> <base>`
   Merge A, then B, resolving to the standard in the rules; run the profile's checks there; repeat in the other order only if order plausibly matters. Keep the trial branch local, never push it.
5. Recommend the merge order using the rules' "Merge order" list; name the reason that decided it.
6. Report, plain language first: verdict (CLEAR / OVERLAP / CONFLICT / STALE); a table of file, what A did, what B did, classification, proposed resolution; the order and what the second author must do after the first merges; decisions only the lead can make; test evidence or "not tested" and why; ways to apply it (send notes to the authors; run `sync-branch` on the second branch after the first merges; with approval push the resolution as a new commit).
7. When done, offer to remove the trial worktree and branch.

No push, pull request change, or GitHub or Linear comment in this skill.
