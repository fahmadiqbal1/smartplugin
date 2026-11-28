# Changelog

## 0.4.0 (2026-11-28)

- Reduce unnecessary specialist skill preloads and repeated CLI-test interpreter startup. Preserve models, behavior assertions and real process/concurrency coverage; checkpoint-note churn no longer counts as delivery progress.
- Add opt-in serial delivery from a versioned source snapshot or an existing feature batch, reusing the portfolio journal and feature ledger. One Linear ticket per feature; internal goals, multiple PRs and related minor findings remain there.
- Bind local evidence and review coverage to revisions. Require every slice merged, every fix included and passing integrated acceptance before feature completion. Historical unbound evidence remains readable as legacy.
- Add native identity, destination and scoped data checks; complete requirements and feedback travel on stdin without token caps. Keep one writer, preserve foreign edits, checkpoint quota interruptions, and diagnose repeated failures before escalation.
- Journal and read back feature creation, ordinary branch pushes, draft PR creation, readiness, verified bot conversation resolution, merge and narrow Linear completion. Uncertain writes are reconciled rather than blindly repeated.
- Gate merge on current checks from expected apps, actual completed review, range coverage, resolved findings and applicable strict server protection. Repair ordinary base advancement without rewriting history. Validate effective Linear states and Git automation.
- Preserve manual defaults, existing records and installed configuration. Native headless execution is POSIX-only. No new database, orchestration service, dependency, automatic account rotation or global permission changes.

## 0.3.5 (2026-11-25)

Finalization corrections only; no runtime, schema, guard, CI, model, tool or permission change.

- `open-pr`: before returning an existing draft or interim PR to ready, its description is refreshed once with the final scope, testing and sanitized exact-head CI evidence (unrelated sections and the template preserved, no write when already current).
- `open-pr`: after any authority wait and before ready, ticket update and finalization, the remote PR head is re-read and compared with the SHA whose checks passed; a change returns to CI gating. Ready uses the explicit PR number.

## 0.3.4 (2026-11-25)

Clarification only; no runtime, schema, guard, CI, model, tool or permission change.

- `open-pr`: a standing policy must match the whole named batch (push, PR create or update, draft or ready transition); only the authorized subset runs. Before `gh pr ready`, the transition must be covered by the standing PR-lifecycle policy or prior approval, else only that authority is asked.

## 0.3.3 (2026-11-25)

Routing fixes; no runtime, schema, guard, CI, model, tool or permission change.

- `/onboard` and `/shape`: direct `/work` handover needs a defined outcome and actionable covering issues; closed or non-actionable coverage gets one consolidated owner decision (reopen or approve new coverage), never a silent reopen or duplicate.
- `open-pr`: the PR-ready Linear update waits for exact-head green checks and all deliverables, then is built fresh, written once and read back.
- `/work` resume: failed CI goes to remediation; green CI with no finalization record goes to one reconciliation row, even if all goals and actions are done.

## 0.3.2 (2026-11-25)

Installation-compatibility fix; no runtime, schema, guard, CI, model, tool or permission change.

- Skill and agent names are logical references resolved to the exact advertised identifier: `agent-skills:<name>` if advertised, else the same plain `<name>` (standalone pack); pipeline-owned names prefer `fahmad-pipeline:<name>`. Applies to Skill calls and reviewer launches in `goal-ledger`, `/work` and `review-branch`; a missing method is reported, never silently dropped.
- README accepts either the `agent-skills` plugin or the standalone pack.

## 0.3.1 (2026-11-25)

- Restore on-demand skill access by including `Skill` in the engineer, planner and optional steward tool lists; keep other role permissions unchanged.

Bug fixes to the 0.3.0 delivery workflow; no runtime, schema, guard or CI change.

- Interim CI checkpoint: a reviewed, locally verified diff may be published as a draft PR while remaining goals wait only for hosted CI or are blocked by that CI goal; no goal is verified early. After CI is green, `/work` resumes the dependents instead of finalizing.
- Resume finalization: green CI with unfinished goals, draft PR or PR-ready ticket update routes back to 2b or 6/6c/7; waiting for the owner needs a finalization record for the current head.
- Ticket readback compares with the expected result of the authorized patch (intended ticks and dates allowed, unrelated content unchanged); the verbatim team text is untouched.
- A mixed `/onboard` audit maps every covered row to `cover=issue` with its key and creates no ticket for it.
- `open-pr` runs the full applicable local suite when no valid saved result exists; a ready PR returns to draft before a push that needs new checks.
- Review, commit summaries, size and progress use the freshly fetched `origin/<base>` (`<base-ref>`); `--base` keeps the short branch name.

## 0.3.0 (2026-11-25)

Lean delivery workflow; quality controls kept. See DECISIONS.md 21.

- `/work` takes an existing actionable ticket directly. With no repository profile it drafts one from minimal manifest and CI inspection instead of stopping, and refreshes it from evidence after a successful bootstrap. `/onboard` hands over to `/work` when existing tickets cover the gaps; `/shape` is for undefined or uncovered work.
- One concise clarity and implementation plan. The small-ticket exception is decided before any planner starts; larger work keeps the independent planner and pre-code specialist scrutiny. Only needed linked sections are read; engineering skills load on demand.
- Authorization reuse is explicit: an approved bounded plan can cover starting, the named branch and local checkpoint commits, recorded once in the ledger. Without a standing policy, push, pull request and Linear writes still need explicit approval of the named batch; merge stays human; no protected pushes or history rewrites.
- Autonomous routine delivery: a one-time, explicit standing delivery policy per repository (recorded once as a ledger assumption; optional section in `repos/TEMPLATE.md`, which describes and never grants) lets `/work TICKET` plan, branch, implement, commit locally, push ordinarily, keep its one PR, fix bounded review findings and update the same Linear ticket's Status, Agent notes and evidence tick boxes without a new approval. It is a user-authorized exception to team Rule 3 for those fields only (exact draft saved, ticket re-read first, readback). Merge or auto-merge, protected or force pushes, destructive data, production, real client data or credentials, spend, security or IAM changes, outside messages, new tickets and acceptance-text changes still need separate approval. Generic delivery defaults replace repeated approvals; `/work` starts only the named ticket.
- First push and draft PR are allowed when local evidence and review pass with hosted CI pending; goals whose last proof is CI stay VERIFYING until required checks are green on the exact head. A recorded local branch resumes before it is published (no re-create, no pull without an upstream), and an approved base is validated rather than re-detected. Preflight reads confidentiality documents first for every repository. Required findings are fixed within scope and only affected remediation is re-reviewed (two rounds, then escalate). Rebase and force-push are never run by the pipeline. One best-matching engineering skill per step.
- Targeted checks while editing, one final full local suite and required CI on the exact PR head; saved results are reused only for identical code, dependencies, configuration, environment and command. Reviewers inspect evidence instead of re-running everything.
- One independent final review (specialist review for high-stakes areas), findings consolidated by root cause, at most two remediation rounds.
- The documentation steward, scorecard and routing audit are on request, not on the delivery path. Handoff is concise. Linear refreshes are consolidated at PR-ready and merge or blocked.
- The ledger state schema is unchanged, as are all ledger and portfolio commands. Restart Claude Code after updating so the new skills and agents load.
- Added a short `tests/test_workflow_contracts.py` (key safety, autonomy, routing and release invariants).

## 0.2.0

Earlier release (see DECISIONS.md 8 to 20).
