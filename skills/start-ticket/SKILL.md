---
name: start-ticket
description: Find a Linear ticket's branch, check the working tree, switch to the branch and update it. Used by /work stage 1 when a ticket's branch must be located and entered.
argument-hint: "<TICKET-KEY>"
---

Ticket: $ARGUMENTS

Follow the plugin's `rules/git-workflow.md` and the repository profile. The plugin root is two levels above this skill's base directory (shown as "Base directory for this skill" when it loads). Call scripts as `bash "<plugin root>/scripts/<name>.sh"`. Do the steps in order and stop at every STOP.

1. **Where am I.** `git status -sb` and `git fetch origin --prune`. Report the branch and any uncommitted changes. Uncommitted changes: STOP, list the files, ask. Never stash, reset or discard.
2. **Read the ticket** with the Linear tools (title, status, assignee, description, all comments, attachments, stored branch name), following the `linear-ticket` skill. Linear not connected: say so and ask for the branch name. Do not change the ticket.
3. **Find the branch.** Search in this order and say which source gave the answer: (a) a GitHub branch or pull request linked on the ticket (attachments); (b) a `Branch:` line in the ticket's Status section; (c) the branch name Linear stores; (d) remote branches containing the lowercase key (`git branch -r --list "*proj-123*"`); (e) pull requests that mention the key (`gh pr list --search "PROJ-123" --state all`). A branch counts only if it exists on GitHub. Two sources naming different existing branches: list them and ask.
4. **Decide.** Exactly one branch: continue. None: propose `<prefix>/proj-123-<short-desc>` (or Linear's name) from the latest `origin/<base>` and ask before creating it. Several: list and ask. A teammate's branch (pull request author or commit authors differ from the lead's Git identity) is announced, and new commits only apply.
5. **Switch and update.** Ask, then `git switch <branch>` and `git pull --ff-only`. Refused: the branch has diverged; report and STOP.
6. **Find the base.** `bash "<plugin root>/scripts/detect-base.sh" <branch>`. `VERDICT: CLEAR` may be used; AMBIGUOUS: ask which base.
7. **Brief the lead** in plain language: ticket (key, title, status, assignee); branch (name, base, ahead, behind, source of the match); what is done so far (`git log <base>..HEAD --oneline`, `git diff --stat <base>...HEAD`); whether the work matches the ticket; suggested next step (`sync-branch` if behind, `review-branch` if ready for review).

Make no edits and no commits in this skill.
