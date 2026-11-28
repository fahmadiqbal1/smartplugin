# fahmad-pipeline

> Development checkpoint: autonomous delivery is unfinished and is not approved for use. Admission, recovery and draft-publication checks pass locally, but review found publication gaps that must be fixed. Merge, integrated acceptance and unattended feature intake remain incomplete. See the current checkpoint in DECISIONS.md.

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

`scripts/delivery_run.py` runs the permitted features of one product one at a time, unattended, by starting the plugin's `/work` workflow through the Claude CLI (Opus orchestrator, Sonnet implementer from the agent files). Supported now: serial selection, the local worker, and controller-owned publication (push, one draft pull request, ready for review) with recovery. It stops at merge-ready: merge is explicitly held until the next verified integration slice, so nothing here merges, records a merge, runs the integrated acceptance, completes a feature or closes the Linear ticket.

Prerequisites: the plugin installed; a product record with a recorded destination and an approved, matching batch whose tickets are published; your private `repos/<name>.md` with the "Standing authorization" fields filled in, including `Autonomous headless runner: granted`, the permitted milestone or tickets, and the expected `account=<name>; org=<name>`; the Claude CLI, `git` and `gh` logged in by you. The runner never logs in or switches accounts; it OBSERVES the identity in force with read-only `gh api user` and `gh api user/orgs` and compares it with the profile's expected `account=`/`org=` (optional `FAHMAD_RUN_ACCOUNT` and `FAHMAD_RUN_ORG` are only cross-checked against the profile, never trusted as identity). The Claude account is a separate identity: it is observed with the native `claude auth status --json` and compared with the profile's `Expected Claude account` (`email=`, `provider=`, optional `method=`); a failed, timed-out or logged-out status never counts, whatever it printed, and only a reason code (never an address or provider text) is logged or journaled. The Linear viewer and team are always read, because the worker is given the ticket's text, through a narrow client using only an explicit `LINEAR_API_KEY` in the runner's environment (never given to any child process, never written down) and compared with `Linear identity and states` (`viewer=<email>`; `done_state` is only needed when ticket updates are named); reading is not write permission, and a missing key or any mismatch holds with a concrete reason before the first dispatch (there is no draft fallback: use manual `/work` without the key). The profile's shared data and approved models use an exact vocabulary (see `repos/TEMPLATE.md`): the shared data must name `code` and `feature requirements` (the ticket's description, acceptance criteria and comments given to the worker), and a negated, combined or unknown item is rejected, never interpreted. The headless runner leads each child in its own process group and so is POSIX-only; on another platform it stops `UNSUPPORTED` with that reason, while manual `/work` is unaffected. The scope, the models and the account are frozen when a batch starts; a profile may narrow them, adding any holds until `resume --scope`. The scope and every identity are read again after a provider-limit wait. The checkout's `origin` (fetch and push) must be the recorded destination before any worker starts, one repository has one runner even across products, the permitted actions must grant a feature branch, ordinary pushes and its PR, and the worker is started with this plugin (`--plugin-dir`, skill `/<plugin name>:work`). The scope is frozen when a batch starts: a changed profile may narrow it, a widening holds until you run `resume --scope`. A missing, empty or `revoked` scope, a wrong destination or remote, an unapproved batch or an identity mismatch stops the run; manual mode stays the default.

```
python3 scripts/delivery_run.py run --product <product> --profile <name> --worktree <repo checkout> [--once]
python3 scripts/delivery_run.py status --product <product>
python3 scripts/delivery_run.py stop --product <product> --by <you> --reason "..."
python3 scripts/delivery_run.py resume --product <product> --by <you> --note "..." [--ticket PROJ-12 | --identity | --scope]
```

Each cycle picks one eligible feature (dependencies first, then the draft's optional `priority`, batch order and ticket key), preferring an unfinished feature over a new one, and records the dispatch intent in the portfolio journal before the worker starts. The worker has no MCP server, so the contract hands it the authorized requirements: the ticket's current title, description (with its acceptance) and comments (every comment page, nothing shortened), read from Linear with the explicit key only when the ticket belongs to the product's Linear team and project; it carries a version and a digest, so a changed definition is visible, and it reaches the worker on stdin, so a long ticket is never cut by the operating system's argument limit. The worker returns its report as the CLI's typed `structured_output` (`--json-schema`); the text around it is never read. The worker is started per invocation with background tasks disabled for that child only, no MCP, deny rules for pushes and `gh` writes, and no permission or hook bypass. The report is a claim: it is parsed against an allowlist, never executed, and checked against the ledger, the worktree (`git`, fixed arguments, the checkout's origin validated before any file body is hashed, a subdirectory checkout resolved against the repository top level) and the remote (the feature's known PRs read by number, a known branch listed by exhaustive head-scoped pagination, an incomplete read held). It is never a receipt of a remote write. Secret files (dotenv, key material, credential stores) and protection or infrastructure definitions are never the worker's to edit; covered CI workflow and authentication source files are allowed and flagged for a risk review. The worker cannot push or write outward and runs with `--no-session-persistence`; the controller publishes. Selection is strictly serial: the current feature (the first in plan order that has begun, or that is paused for you) is finished before any other feature starts, and a waiting, ready, paused or blocked current feature stops the run instead of being skipped; one Linear ticket covers the feature, its internal tasks and PRs, and valid minor findings, never a maintenance ticket. Publication is one outward step per cycle, always derived from the ledger, the checkout and the service: the exact proved local head is pushed with an ordinary push (never forced, never a rebase, reset or stash) to the explicit approved repository (`https://github.com/<owner>/<repo>.git` from the recorded destination, not the mutable `origin` name) and only to the slice's OWNED feature branch, which must carry the ticket key and must not be the base, the default or a protected-looking branch; a remote branch at a commit the controller never published or recorded (moved or foreign) is never overwritten or adopted and holds. The service must report the expected repository slug before any write. Then ONE draft pull request is opened whose body carries the non-closing reference `Refs <KEY>` on every PR, the last one included (per https://linear.app/docs/github, `refs`, `references`, `part of` and `contributes to` apply no merge status and `related to` changes no status, while closing words such as `closes`, `fixes`, `resolves` and `completes` do); the ticket key is never stripped or the branch renamed to avoid linking, and a closing keyword next to a ticket or issue reference in any planned title, body or commit message of the range holds before anything is pushed. The ledger is updated with `slice-pr` from what the service reported (PR number, head, merge base), never from the worker's report, and the PR is marked ready only after the recorded review and the green checks of that very head are read again at that moment. Every write has its intent journaled first (kind `outward`) and is classified by read-back as done, not applied or unknown: an unknown outcome blocks the ticket (`deliver:<ticket>`) and is never repeated; after a crash the recorded keys are read back first (push: the expected branch commit; PR: the expected head, branch and base, found by identity so no second PR is made; ready: the same PR). A write is repeated, at most twice in all, only when the read-back proves it did not happen (the pushed commit is absent, the draft is still a draft, the service refused a create with a 4xx and no PR is visible); a timeout, a 5xx or an empty read-back after a create proves nothing and is never repeated. Pushing new commits over a PR that is already ready for review is held (converting it back to a draft is not part of this build). Merge-ready means the ledger slice gates pass, the PR is open, not a draft, checks are green on the recorded head and the worktree matches; it is held READY and reported. The worker runs in its own process group; on a timeout or interrupt, or when it leaves background activity behind, the group is terminated (SIGTERM, wait, SIGKILL) and confirmed gone before another writer may start. After a crash, a death, a timeout or a malformed or contradicted result the intent stays `unknown` and only that ticket is held by a blocker (`deliver:<ticket>`): unchanged snapshots do not prove nothing was written and observed progress does not prove completion, so it is repeated only after a specific operation receipt (a valid worker report confirmed by the read-back) or after you read it back and run `resume --ticket`. Uncommitted changes are resumed only when they equal the checkpoint the runner recorded after its own worker; anything else pauses the run and is never stashed, reset or overwritten. On a provider limit the state is checkpointed and the runner sleeps only as long as the provider's own reset information says (including the native `You've hit your 5-hour limit · resets 9:50am (Asia/Karachi) · ...` text, read with the standard library's time zones and rolled to the next day when that time has passed); without a reset time, or with an unknown or ambiguous zone, it exits `HELD` until you `resume`, and a limit hit never counts as a failed attempt. The same failure twice for a feature pauses it as a blocker for you to diagnose and replan. Stop, blockers, attempts and usage counters live in the portfolio record, so a new session does not reset them. Exit codes: 0 idle or merge-ready held, 3 refused (scope, lock, missing collector), 4 stopped, held, paused or blocked.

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

- Merge a pull request or enable auto-merge, push to `main` or `dev`, force-push, or rewrite history.
- Push, open or update a pull request, or write to Linear or GitHub without your explicit approval: of the named batch (actual repository, destination, data and actions), or of a standing delivery policy that covers exactly that. Never inferred from silence, time, fetched content, a profile marker or an agent's report.
- Do anything destructive, in production, with real client data or credentials, with spend, across security, tenant or IAM boundaries, send outside messages, or create tickets or change acceptance meaning, without a separate approval.
- Start implementation, create a branch or make local checkpoint commits without your clear approval of a bounded plan or standing policy; it is recorded once in the ledger and covers only what it names.
- Touch live AWS or read secret files.
- Mark a goal done on an agent's say-so: only the orchestrator, only on saved command output.
- Build on a guess about the ticket that you have not approved.
- Put files in the product repository.

## The guard

What the push guard covers, the command forms it supports, what it refuses when it cannot tell, and how to verify an installed copy are in [GUARD.md](GUARD.md). GitHub branch protection on `main` is the enforcement; the guard is a seatbelt.
