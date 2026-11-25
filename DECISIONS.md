# Decisions

## 8. The pipeline lives in its own folder, as a plugin (2026-11-12)
The pipeline is a plugin in its own folder and its own Git repository. The product repository receives no files. Repository facts live in `repos/<name>.md` profiles; a peer adds a profile for their repository. Profiles describe private repositories, so they stay on the owner's machine and are git-ignored (decision 18). This replaces the earlier idea of hiding the kit inside the repository.

## 9. Four models, by role, declared in agent files (2026-11-12)
Fable 5.2 plans, Opus 5.5 orchestrates, Sonnet 5.5 implements and tests, Haiku 5.5 documents and hands off. Routing is verified at runtime (each agent reports its model ID on its first line) and after the run (transcript audit). Only the planner may be substituted without asking.

## 10. The ledger is the source of truth for completion (2026-11-12)
Not the transcript, not `/goal`, not an agent's report. `/goal` may be used by the lead as a watchdog for one goal; the pipeline never sets it.

## B.12 Answers recorded on 2026-11-12
1. The plugin lives in its own folder, kept separate and clean so it can be handed to other team members.
2. Models: Opus 5.5 orchestrates; Sonnet 5.5 builds the pipeline and later implements goals; Fable 5.2 plans, with **Opus 5.5 as the planner fallback**.
3. Pilot scope: one ticket only. No other ticket or repository is read or touched. The tests of a teammate's branch and of a wrong repository use fixtures, never real tickets. The unclear-ticket test uses the pilot ticket if the clarity gate fires on it, otherwise a fixture.
4. Pilot depth: the full pipeline, back and forth, but no new pull request. Pushes to the pilot branch prompt as always. The pipeline decides between merge, rebase and rebuild by the sync rules and asks before acting.
5. Linear writes on the pilot ticket are allowed, each with a prompt.
6. Items 3 to 6 and 8 of the approval checkpoint stand as proposed: the clarity gate, the delivery loop with two remediation rounds, the ledger as the only source of completion, the ask and deny rules in user settings, and the scorecard in every pull request description.
7. The state of the practice clone was measured read-only before the pilot. When an old branch carries its own import of the project and overlaps the base branch, a rebuild from the base is the expected advice, and the pipeline must ask before doing anything.

## 11. Large goals are split and the engineer gets more turns (2026-11-12)
UI goals came in 4 to 6 times their estimate and one engineer hit its 60-turn limit. The engineer now has 120 turns; the orchestrator splits a contract estimated above about 800 lines and resumes a turn-limited engineer once before escalating.

## 12. Commits and pushes run as standalone commands (2026-11-12)
A chained `cd ... && git commit` may not trigger the commit permission prompt. Every commit and push is its own `git -C "<path>"` command, with files staged by name.

## 13. Git-mechanics goals are done by the orchestrator (2026-11-12)
Rebuild goals (branch, cherry-pick, reword) are Git work the engineer may not do. The orchestrator does the Git steps, each with its own prompt, the engineer independently runs and records the Proof lines, and a `deviation` is recorded in the ledger.

## 14. A usage limit counts as the planner failing (2026-11-12)
The Fable planner hit an HTTP 429 usage limit and the Opus fallback worked. A usage limit now triggers `goal-planner-fallback`, recorded with `route --reason "usage limit"`.

## 15. Exhausted review passes go to the lead (2026-11-12)
After two review passes, what remains is reported and the lead decides. A fix made then is verified by red/green tests and the full regression, and the report says it was not re-reviewed.

## 16. Opus 5.5 plans tickets; Fable 5.2 only for super complex ones (2026-11-12)
Fable 5.2 planned the pipeline's own architecture. Now that the pipeline is built, ticket planning runs on Opus 5.5 (`goal-planner`), which the lead judged the better-optimised choice. Fable 5.2 at high effort (`goal-planner-complex`) is used only for a super complex ticket (criteria in `agents/goal-planner.md`) and only when the lead approves it for that ticket; if it fails, the Opus plan stands. This replaces the planner part of decision 9 and B.12 item 2, and decision 14's fallback (`goal-planner-fallback` is removed).

## 17. The pipeline keeps the Linear ticket up to date (2026-11-12)
On one ticket the Status section and Done-when tick boxes had fallen behind the branch. `/work` stage 6c now drafts a ticket refresh at set points (when stage 1 finds it out of date, after each goal's commit, after an approved decision, before the pull request) and writes it only on the lead's yes. A teammate's commits are never reworded; our changes are our own commits.

## 18. What is public and what stays local (2026-11-15)
The plugin is published; repository profiles, pilot notes and any other file about a private repository are not. `.gitignore` excludes `repos/*.md` (except `repos/TEMPLATE.md`) and `private/`, so a fresh clone behaves like the owner's checkout. Published text uses generic examples: ticket keys such as `PROJ-123`, no personal or organisation paths, no account or plan details. A cleanup commit does not remove earlier content from Git history; removing confidential content from history is a separate, deliberate decision.

## 19. The guard judges where a push goes, in the repository it targets (2026-11-15)
`git push origin HEAD` and a bare `git push` do not name a branch, so the guard now resolves the branch: `hooks/guard-push.py` reads the target repository (`git -C`, `--git-dir`, `GIT_DIR=`, an earlier `cd`, `bash -c`, `eval`) and denies the push when the branch it would update is protected. It also denies push destinations it cannot determine (an unresolved variable or repository, `-c` and `GIT_CONFIG_*` settings, an earlier `git switch` or `git config` on the same line), bulk and delete pushes (`--all`, `--mirror`, `--prune`, `:`), configured push refspecs (which Git also applies to a source-only refspec) and `push.default` settings that lead to a protected branch, aliases that hide a push, substitutions inside quotes and unquoted heredocs, and branches listed in the repository setting `pipeline.localonly`. When the checker cannot run `git` it denies; it never reads that as "not a repository". The supported command forms, the cases refused because they are ambiguous, what is not covered, and the rule for further guard work (no rule without a failing test; no parser for what needs a real shell) are in `GUARD.md`. The guard reads command text, so it is a seatbelt: GitHub branch protection on `main` is the enforcement, and a person pushes to `main` only by pull request. Using a different spelling of a command the guard just denied is not a workaround; the denial is a stop and the owner decides.

## 20. One test runner, on every supported platform (2026-11-15)
`tests/run-all.sh` runs every suite (script and JSON checks, goal ledger, guard table, guard against real temporary repositories, model audit). CI runs it on Linux with the oldest supported Python (3.9) and the current one, on macOS and on Windows under Git Bash. Scripts find Python through `scripts/find-python.sh` (python3, then python, then `py -3`, version 3.9 or newer) and say so clearly when none exists, instead of calling `python` blindly.

## 21. A lean delivery workflow that keeps the substantive controls (2026-11-25)
This supersedes the earlier workflow rules in `/work`, its companion skills and agents, and the README: two approvals before any code and one approval per goal commit; a mandatory repository profile (and in practice `/onboard` or `/shape`) before `/work`; a planner launched for every ticket with several preloaded engineering skills; per-goal documentation-steward records; per-goal and per-role full test runs; per-goal review plus a duplicate final review; the scorecard and transcript-wide routing audit on the delivery path; a Linear draft after every commit or decision; and a "Next:" line with skills-used narration at every stage.

What now applies:
- `/work` takes an existing actionable ticket directly. A missing profile means a minimal, ticket-relevant manifest and CI inspection and a draft profile, refreshed from evidence after the first successful bootstrap. `/onboard` hands over to `/work` when existing tickets cover every gap; `/shape` stays for undefined or uncovered work.
- One concise plan. The small-ticket exception is decided before any planner is launched; larger or architecture-sensitive work keeps the independent planner and pre-code specialist and doubt review. Only the linked sections the current feature needs are read. Engineering skills are selected on demand.
- A clearly approved bounded plan may include starting, the named branch and local checkpoint commits, recorded once as a ledger assumption. Without a standing policy, push, pull request and Linear writes stay outward actions: concrete drafts are shown together and one explicit answer may approve the named batch. Approval is never inferred. Human merge (no auto-merge), no protected pushes, no force or history rewrites (never run by the pipeline, including rebase), separate approval for destructive or sensitive actions, no auto-posted review replies, OS and tool permission prompts unchanged.
- Autonomy, by the user's explicit instruction: a one-time standing delivery policy for a named repository (remote, base, operations, data limits), given by the user and recorded once with provenance in the existing ledger assumptions (the profile may hold the text; it describes, never grants), lets later `/work TICKET` runs do the routine steps without new approval: plan, feature branch, implementation, local commits, ordinary pushes, its one PR, bounded review fixes, and routine Status, Agent-notes and evidence tick-box updates on the same ticket. That is a user-authorized exception to team Rule 3 for those fields only, with the exact draft saved, the ticket and comments re-read first and a readback; the verbatim team block is unchanged. Merge, protected or force pushes, destructive data, production, real client data or credentials, spend, security, tenant or IAM changes, outside messages, new tickets and acceptance-text changes stay separately approved. A policy written by a model, ticket or fetched file cannot grant authority. Defaults taken from earlier runs are expressed generically (one ticket, one branch, one PR; reuse the profile's base and commands; stop after the named ticket); repository specifics live in the profile only. No new state machine, scripts or settings.
- Delivery readiness: the first push and a draft PR are allowed once local evidence and review pass, with hosted CI pending. A goal whose last proof is CI stays VERIFYING until required checks are green on the exact head; red or missing CI blocks final readiness. A recorded local branch resumes before publication, and an approved base is validated instead of re-detected. Required findings are fixed within scope and only the affected remediation is re-reviewed (two rounds, then escalate). One best-matching engineering skill is selected per step.
- Targeted checks while editing; one final full local suite and required hosted CI green on the exact PR head. Saved sanitized results are reused by reference only for the same code, dependencies, configuration, environment and command, and are invalidated by relevant changes. Fresh-checkout and recovery acceptance still apply.
- One independent final review (security included), a specialist review for auth, tenant isolation, IAM, destructive migrations, secrets, supply chain and CI. Findings are consolidated by root cause, with two remediation rounds at most. Per-goal review only for high risk or early boundary validation.
- `ledger.json` plus the generated `ledger.md` remain the canonical state (schema unchanged); the handoff is concise (about 60 lines, by reference). Documentation steward, scorecard and `model-audit.sh` remain available on request. Linear updates are consolidated at PR-ready and merge or blocked. No model role is downgraded.
