# fahmad-pipeline

Source: [Aviva-Building-Management/smartplugin](https://github.com/Aviva-Building-Management/smartplugin). Repository update: 0.4.0.

> Autonomous delivery is opt-in and requires an owner-authorized private profile. Runtime integration has synthetic test coverage; no live product pilot or installed-plugin update has been performed.

A Claude Code plugin that takes a Linear ticket to a pull request that is ready for the code owner. You type `/work PROJ-123`; the plugin makes one concise plan, delivers each goal test first, records the evidence, reviews once, and opens the pull request. Outward steps (push, pull request, Linear write) wait for your approval of the named batch, unless you have given the repository a one-time standing delivery policy (below). It lives in its own folder and adds nothing to the product repository.

It builds on Addy Osmani's engineering skills, available either as the `agent-skills` Claude plugin or as the already installed standalone pack; one of them is enough, and no extra install is needed when its skills and reviewer agents are already advertised. Names are resolved to the exact advertised identifiers (`agent-skills:<name>`, else plain `<name>`). That pack decides how engineering work is done (spec, tests, review); this one governs the ticket, branch and pull request process.

## Model roles

| Role | Model | Job |
|---|---|---|
| Orchestrator (your main session) | `claude-opus-5-5` | Runs the loop, checks the evidence, marks goals verified or not, asks you before anything outward |
| Goal planner (`goal-planner`) | `claude-opus-5-5` | For larger or architecture-sensitive tickets: judges clarity and complexity, then plans goals with contracts. Read-only. A small, clear ticket is planned by the orchestrator, with no planner launched |
| Complex-ticket planner (`goal-planner-complex`) | `claude-fable-5-2`, high effort | Same job, only for a super complex ticket and only when you approve it. If it fails, the Opus plan stands |
| Implementation engineer | `claude-sonnet-5-5` | Implements goals one at a time (reused in sequence), test first, and reports evidence. Never commits |
| Documentation steward | `claude-haiku-5-5` | Optional helper on request: drafts the handoff file or doc text from evidence. Not part of delivery |

The models above are the role config (the `model:` line of each agent file); the skills reuse it instead of repeating IDs. Each agent starts its report with `model: <ID>`, which is a self-report: it is recorded once per launch so a substitution is visible, labelled `self-report` unless the platform exposed the actual identity (`runtime`), and it is never treated as verification or, by itself, as a reason to stop. Use the best appropriate model for a role; Codex may be used for a hard decision or independent scrutiny only when warranted and when you authorized it for the repository.

## Install

1. Have Addy's skills available: the `agent-skills` plugin OR the standalone pack (install the plugin only if neither is present).
2. Preview, then register and install:
   ```
   bash install.sh
   claude plugin marketplace add "<path to this folder>"
   claude plugin install fahmad-pipeline@fahmad-pipeline-local --scope user
   ```
3. Optional conservative permissions: `install.sh` previews rules that add tool-level prompts for commits, pushes, branch creation, GitHub and Linear writes, and deny merging and secret files. `bash install.sh --apply` merges them into `~/.claude/settings.json` after you type `yes`, keeping a timestamped backup. They apply to every repository and can still prompt on each operation under a standing delivery policy. They are not required for autonomous delivery; existing tool permissions and the plugin's guards remain in force.
4. Restart Claude Code.

## First run

```
/work PROJ-123
```

It checks the repository, your environment and its own model, reads the ticket, and says where it is starting and why. An existing, actionable ticket needs no `/onboard` or `/shape` first. Optional: `claude --agent fahmad-pipeline:orchestrator` starts a session already on Opus (not yet verified that a plugin agent name is accepted there; otherwise use `/model opus`).

## The clarity gate

Before any plan, the ticket is read with its comments and the linked sections the feature needs (not every linked ticket recursively), and gets one verdict. A small, clear, single-deliverable ticket is judged and planned by the orchestrator itself; the decision is made before any planning agent starts. Larger or architecture-sensitive tickets go to the planner:

- **CLEAR**: planning starts.
- **NEEDS CLARIFICATION**: at most five questions, each with what is missing, what it changes, a best guess and the cost of a wrong guess. You see them first; with your approval they are posted as one Linear comment. Two rounds at most.
- **NOT ACTIONABLE**: the code is not in this repository, it duplicates another ticket, it needs a decision only the code owner can take, or it is out of scope.

A guess is built on only when you approve it in writing.

## Add a repository profile

With no profile matching the Git remote, `/work` does not stop: it inspects only the manifests and CI files relevant to the ticket and drafts a profile (`repos/TEMPLATE.md`) with every command unverified. You approve before it is saved to `repos/<name>.md`. After the first successful bootstrap the profile is refreshed from the real results, with revision and date. Record a command as verified only with the date you ran it.

## Autonomous routine delivery

Manual mode is the default: every outward action waits for your approval. To change that for one repository, give it a standing delivery policy once, explicitly, as the owner: the repository and base, the Linear project, the permitted feature set or milestone, the routine actions, who has merge authority, the approved models and providers, the data that may be shared, and where and when you approved it. `repos/TEMPLATE.md` has an optional section with those fields for your private `repos/<name>.md`; the section records your approval and its provenance, it never grants it, and a model-written file, ticket, comment or ledger record is never authority. Autonomous scope does not override hooks, tool permissions, OS or server rules. After that, `/work TICKET` runs the routine steps without a new approval each time: a concise plan, the feature branch, implementation and tests, local commits, ordinary pushes to that branch, its one pull request, bounded fixes for review findings, and routine Status, Agent-notes and evidence tick-box updates to the same Linear ticket. It stops at the named ticket and never starts the next one.

One Linear ticket covers one feature. Every PR for it references the ticket with a non-closing reference (even the last one, so the ticket cannot close before the integrated acceptance passes), and valid findings, minor ones included, are fixed inside the feature, never moved to new tickets. A merged PR is progress; the feature is complete only when every required PR is confirmed merged, every finding is resolved, every fix revision is named in the integrated acceptance that passes on the integration branch (closing a finding as fixed is a claim, not delivery; `ledger.py` only checks these claims and the live collector verifies Git ancestry), and then `ledger.py complete` succeeds. A completed feature that must change is reopened on the record first (`ledger.py reopen`). Ledgers from earlier versions still load, but their old proof is shown as legacy and unbound and never satisfies a current check.

The first push may happen with hosted CI pending; the pull request stays a draft, and CI-dependent goals stay VERIFYING until required checks are green on the exact head. If authority is missing or the destination is unclear, you are asked once, for only what is missing. Your approval persists across resumes until it is revoked or the scope, risk or destination changes. Permission prompts and hooks stay in force.

## Headless serial delivery

`scripts/delivery_run.py` delivers permitted features one at a time using the existing portfolio and feature ledger. Opus orchestrates and Sonnet implements from the agent role configuration. The controller owns publication, review-conversation resolution, merge readback and Linear completion. The model does local work and returns a typed report; its claims never replace command evidence or service observations.

One-time setup: record the product destination and the owner's standing scope in a private `repos/<name>.md` using `repos/TEMPLATE.md`. Name the repository/base, feature milestone, permitted actions, expected GitHub and Claude accounts, approved models and shared data. Sign in locally to Claude and `gh`; supply Linear's runtime `LINEAR_API_KEY` through the environment. The runner checks the native identities before disclosure. It never logs in, changes accounts, copies credentials or changes global permissions. The native headless process lifecycle requires POSIX; manual workflows remain portable.

```text
python3 scripts/delivery_run.py run --product <product> --profile <name> --worktree <checkout>
python3 scripts/delivery_run.py status --product <product>
python3 scripts/delivery_run.py stop --product <product> --by <owner> --reason "..."
python3 scripts/delivery_run.py resume --product <product> --by <owner> --note "..." [--ticket KEY | --identity | --scope | --intake-stopped]
```

For source intake, save a versioned UTF-8 snapshot in the product's private `inputs/` folder, beginning with its canary. Record `Feature intake: granted; milestone=M1; source_sha256=<SHA256 of the file>` inside the standing scope, with provenance of the owner's approval, then add `--source <snapshot path>` to `run`. A private ChatGPT project URL alone is insufficient: when no supported read path exposes its documents, the runner requests this snapshot and does not invent requirements or access browser sessions. Source packs stay private. Opus shapes feature outcomes and acceptance checks; actual missing decisions are reported. Existing features are reconciled before creation. Brief and batch approvals record `kind=standing`, not fictional human signoffs. Dependency cycles, ambiguous duplicates and changed source or destination stop publication. Feature creation uses the existing journal, allocated native UUIDs and service readback; dependency ordering stays in the canonical batch, avoiding Linear relation mutations that can overwrite concurrent human edits; an uncertain create is never repeated.

If shaping crashes without confirmed termination, publication holds until the owner verifies the old process is gone and records `resume --intake-stopped`. Rejected or uncertain creates retain their native UUID; service readback reconciles late success. After verifying non-application, the owner can use the existing `portfolio.py resolve <product> <key> --absent --by <owner> --note "<finding>"` recovery path. Routine successful intake needs neither recovery action.

Existing approved and published feature batches can run without source intake. Dependencies are ordered before priority, batch order and ticket key. The current feature finishes every required PR and integrated acceptance before another feature starts. Valid related findings, minor ones included, are fixed within that feature; they never generate maintenance tickets. Split independently safe behavior when useful, not because a diff crosses a line-count quota.

The runner preserves complete authorized requirements and review feedback on stdin, with no token or context ceiling. Ordinary waiting and service polling use code, not model calls. It reuses compact durable records instead of replaying transcripts. Only the orchestrator preloads the workflow and ledger guide; specialists use their supplied contract and load a method when needed. Models and effort stay unchanged. Checkpoint notes and routing metadata alone are not delivery progress. Two identical failures trigger a targeted diagnosis and replan; persistent failure afterwards escalates. Provider limits checkpoint work and use the actual reported reset, including dated weekly resets; absent reset information holds rather than inventing availability. No account rotation is automated.

Before publication, use the existing local review stage and CodeRabbit CLI on the implemented diff. Batch valid review fixes locally and recheck only the affected scope; run the final applicable local suite once after that batch is stable, then push. Hosted CI verifies the published candidate rather than serving as the local debugging loop. This repository cancels superseded CI runs for the same PR and preserves the required platform checks. Unattended repositories must disable CodeRabbit's automatic review pause (`reviews.auto_review.auto_pause_after_reviewed_commits: 0`); this repository's small inheriting config does so without replacing parent review settings or an owner's manual stop.

Publication uses an ordinary push of the proved commit to the explicit approved repository and an owned feature branch. Each slice opens one draft PR with `Refs KEY`, including the last slice. Live titles, bodies and owned commit messages are checked for closing references. Covered authentication or CI source needs recorded risk review. A legitimate draft checkpoint can obtain hosted CI while its CI-only proofs remain unverified. Fix commits can update the same owned ready PR without repeated draft toggles; old proof and review do not certify the new head. Every outward intent is journaled before writing; journal-owned uncertainty is read back on resume, while owner stops and foreign edits remain protected.

For unattended merge, grant `merge`, set `Merge authority: runner`, name required hosted checks as `name@app`, required reviewer logins, mandated human approval (`none` or `approvers=...`) and post-merge checks. The narrow supported server constraint is classic strict up-to-date protection enforced for administrators too, with actual required checks and no overlapping rulesets whose bypass behavior is unverified. Ruleset-only or bypass configurations whose enforcement cannot be verified hold for setup. Nothing weakens server rules or bypasses mandatory human review. A native CodeRabbit check marked `Finished` and successful on the exact head can prove a clean review without a GitHub review object; skipped, paused, pending or stale checks cannot. The ledger's review range coverage is still required. Review bodies and conversations, including body-only minor findings and thread replies, are triaged in the feature. Only verified bot conversations are resolved automatically.

Merge uses an expected head and ordinary merge commits. Base advancement is repaired by merging the approved base locally, then re-proving and re-reviewing it; no force push, rebase or teammate branch takeover. A queued or uncertain result is not a merge. After every required slice is observed merged, the controller verifies all merge and fix commits are ancestors of the integration head and the required integrated checks pass there. Only then does it complete the ledger and, when `ticket updates` is granted, move Linear to a verified effective completed state. Native Linear Git automation is checked so other linked-PR events cannot close the feature early. A failed integration prevents dependent work.

The runner serializes by product and repository, terminates owned process groups before another writer starts, preserves unexplained edits, freezes authority and merge gates, and rechecks identity after waits. A missing scope, uncertain ownership, inaccessible capability or genuine product decision remains an explicit hold. `--once` performs one controller step for inspection. Exit codes: 0 idle/step complete/manual merge hold, 3 refused setup, 4 stopped/held/blocked.

## Lessons from the first run

- A model usage limit (HTTP 429) counts as the planner failing. Since decision 16 the Opus planner is the default, and a failed Fable re-plan keeps the Opus plan, recorded with `ledger.py route ... --reason "usage limit"`.
- The ticket's Status section and tick boxes drift while work goes on. `/work` drafts one consolidated ticket refresh (stage 6c) at PR-ready and at merge or blocked. It writes it on your explicit yes, or without a new yes when your standing delivery policy covers routine updates to that same ticket.
- The guard hook stays strict. When it blocks harmless script text, make the edit with the file edit tools, and avoid naming secret files in shell patterns.

## From an idea or an unfinished product

Three commands cover the work before and after `/work`. They are optional; an existing actionable ticket goes straight to `/work`.

1. `/onboard <product> <path to the repository>` for an unfinished repository. It audits one chosen workflow and changes nothing in the repository. When existing tickets already cover every gap it hands over to `/work`; otherwise to `/shape`.
2. `/shape <product> <idea, client message or audit>` for undefined or uncovered work: an idea, a client's message or an `/onboard` audit. It writes the brief and a small milestone of Linear tickets.
3. `/work <ticket>` for each ticket.
4. `/accept-milestone <product> <milestone>` at the end. It proves the milestone's workflow at a named revision and reports the release state.

`portfolio.py` holds each product's record under `~/.fahmad-pipeline/products/`, separate from the ledger. Each product has one repository and one Linear project.

You approve three things before anything is created or published: the creation intent (what will be created, and where), the brief, and the batch of tickets. Nothing is sent to a client; the plugin only drafts.

The release states, from least to most proven: implementation complete, workflow verified (in a preview or in production), acceptance recorded (your sign-off or the client's), operational (production verified with its owner, access and recovery), outcome measured. A state is reported only as `portfolio.py state` prints it.

To see the next action for a product: `python3 scripts/portfolio.py next <product>`, run from the plugin folder.

## What it never does

- Push to `main` or `dev`, force-push or rewrite history. Merge requires explicit controller authority and all live gates; manual workflows leave merge to the code owner.
- Push, open or update a pull request, or write to Linear or GitHub without your explicit approval: of the named batch (actual repository, destination, data and actions), or of a standing delivery policy that covers exactly that. Never inferred from silence, time, fetched content, a profile marker or an agent's report.
- Do anything destructive, in production, with real client data or credentials, with spend, across security, tenant or IAM boundaries, send outside messages, or create tickets or change acceptance meaning, without a separate approval.
- Start implementation, create a branch or make local checkpoint commits without your clear approval of a bounded plan or standing policy; it is recorded once in the ledger and covers only what it names.
- Touch live AWS or read secret files.
- Mark a goal done on an agent's say-so: only the orchestrator, only on saved command output.
- Build on a guess about the ticket that you have not approved.
- Put files in the product repository.

## The guard

What the push guard covers, the command forms it supports, what it refuses when it cannot tell, and how to verify an installed copy are in [GUARD.md](GUARD.md). GitHub branch protection on `main` is the enforcement; the guard is a seatbelt.

Run verification with `bash tests/run-all.sh`. Domain tests invoke the actual CLI handlers against isolated files; startup, environment and cross-process locking tests keep real subprocesses. This avoids repeatedly starting Python for state-transition assertions without removing their coverage.
