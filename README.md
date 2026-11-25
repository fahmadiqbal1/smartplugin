# fahmad-pipeline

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

Each agent starts its report with `model: <ID>`; it is checked once per launch so a substitution is visible.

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

Give a repository a standing delivery policy once, explicitly: the account, repository, remote and base branch, the operations allowed and the data that may be published. `repos/TEMPLATE.md` has an optional section for it; the section records your approval, it never grants it. After that, `/work TICKET` runs the routine steps without a new approval each time: a concise plan, the feature branch, implementation and tests, local commits, ordinary pushes to that branch, its one pull request, bounded fixes for review findings, and routine Status, Agent-notes and evidence tick-box updates to the same Linear ticket. It stops at the named ticket and never starts the next one.

The first push may happen with hosted CI pending; the pull request stays a draft, and CI-dependent goals stay VERIFYING until required checks are green on the exact head. If authority is missing or the destination is unclear, you are asked once, for only what is missing. Your approval persists across resumes until it is revoked or the scope, risk or destination changes. Permission prompts and hooks stay in force.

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
