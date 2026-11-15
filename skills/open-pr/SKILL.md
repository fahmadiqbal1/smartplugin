---
name: open-pr
description: Final checks, then push the branch and open or update its pull request, asking before each outward step. Used by /work stage 7 when reviewed, clean work is ready to go to GitHub. Never merges.
---

The plugin root is two levels above this skill's base directory; call scripts as `bash "<plugin root>/scripts/<name>.sh"`. Load `agent-skills:git-workflow-and-versioning` for commit and pull request practice.

1. `git status -sb`. **Refuse on `main` or `dev`** (or any protected branch the repository profile names). Uncommitted changes: show and ask.
2. `detect-base.sh <branch>`; ask if AMBIGUOUS. Behind its base: recommend `sync-branch` and STOP.
3. Run the repository profile's checks for the changed paths. Any failure: report and STOP. Confirm the definition of clean from `/work` stage 6 is met or list what is unmet.
4. **Show what will leave this machine:** `git log <base>..HEAD --oneline`, `git diff --stat <base>...HEAD`, the target base, and the size against the profile's targets (flag, do not block).
5. `git fetch origin`. A teammate's branch with new remote commits: STOP and report. Ask: "Push <branch> to origin?" Only on yes, `git push -u origin <branch>`.
6. **Pull request.** None yet: draft title and description from `.github/pull_request_template.md` (what changed, why, how tested, risks, ticket key, the scorecard, the summary notes from stage 6b), show it, ask, then `gh pr create --base <base>`. One exists: only the push (a pull request follows its branch, so never create a second); offer to refresh the description.
7. **Linear.** Offer a ticket refresh (`/work` stage 6c; `linear-ticket`, "Status refresh"): Status (branch, pull request, merge state) and the Done-when tick boxes now backed by evidence. Show the exact insertions; write only on yes. The ticket's workflow status is not changed unless asked.
8. Finish with the link, `gh pr checks` results, and what remains for the lead. **Never merge**: the code owner merges in GitHub. Do not reply on review threads.

Run every commit and push as its own standalone command (`git -C "<path>" push ...`), never chained with `cd` or `&&`, and stage files by name. Each yes covers one action only. GitHub CLI not logged in: stop and give the login command.
