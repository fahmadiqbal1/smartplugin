# fahmad-pipeline

A Claude Code plugin that takes a Linear ticket to a pull request that is ready for the code owner. You type `/work PROJ-123`; the plugin plans the ticket as goals, delivers each goal test first, records the evidence, and stops at every approval point. It lives in its own folder and adds nothing to the product repository.

It builds on Addy Osmani's `agent-skills` plugin, which must be installed. That plugin decides how engineering work is done (spec, tests, review); this one governs the ticket, branch and pull request process.

## Model roles

| Role | Model | Job |
|---|---|---|
| Orchestrator (your main session) | `claude-opus-5-5` | Runs the loop, checks the evidence, marks goals verified or not, asks you for every approval |
| Goal planner (`goal-planner`) | `claude-opus-5-5` | Judges whether the ticket is clear and how complex it is, then breaks it into goals with contracts. Read-only |
| Complex-ticket planner (`goal-planner-complex`) | `claude-fable-5-2`, high effort | Same job, only for a super complex ticket and only when you approve it. If it fails, the Opus plan stands |
| Implementation engineer | `claude-sonnet-5-5` | Implements one goal at a time, test first, and reports evidence. Never commits |
| Documentation steward | `claude-haiku-5-5` | Writes goal records and the handoff file from evidence only |

Each agent starts its report with `model: <ID>` so a substitution is visible.

## Install

1. Install Addy's `agent-skills` plugin first.
2. Preview, then register and install:
   ```
   bash install.sh
   claude plugin marketplace add "<path to this folder>"
   claude plugin install fahmad-pipeline@fahmad-pipeline-local --scope user
   ```
3. A plugin cannot ship permission rules, so `install.sh` shows the rules (ask for commit, push, rebase, merge, branch creation, worktrees, `gh pr` writes, Linear writes; deny `gh pr merge` and secret files). `bash install.sh --apply` merges them into `~/.claude/settings.json` after you type `yes`, keeping a timestamped backup. These rules apply to every repository on your machine; they only add prompts.
4. Restart Claude Code.

## First run

```
/work PROJ-123
```

It checks the repository profile, your environment and its own model, reads the ticket, and says where it is starting and why. Optional: `claude --agent fahmad-pipeline:orchestrator` starts a session already on Opus (not yet verified that a plugin agent name is accepted there; otherwise use `/model opus`).

## The clarity gate

Before any plan, the planner reads the ticket, its comments and what it links to, and gives one verdict:

- **CLEAR**: planning starts.
- **NEEDS CLARIFICATION**: at most five questions, each with what is missing, what it changes, a best guess and the cost of a wrong guess. You see them first; with your approval they are posted as one Linear comment. Two rounds at most.
- **NOT ACTIONABLE**: the code is not in this repository, it duplicates another ticket, it needs a decision only the code owner can take, or it is out of scope.

A guess is built on only when you approve it in writing.

## Add a repository profile

`/work` stops if no profile matches the Git remote. Copy `repos/TEMPLATE.md` to `repos/<name>.md` and fill every section. Record a command as verified only with the date you ran it.

## Lessons from the first run

- A model usage limit (HTTP 429) counts as the planner failing. Since decision 16 the Opus planner is the default, and a failed Fable re-plan keeps the Opus plan, recorded with `ledger.py route ... --reason "usage limit"`.
- The ticket's Status section and tick boxes drift while work goes on. `/work` now drafts a ticket refresh (stage 6c) at set points and writes it only on your yes.
- The guard hook stays strict. When it blocks harmless script text, make the edit with the file edit tools, and avoid naming secret files in shell patterns.

## From an idea or an unfinished product

Three new commands cover the work before and after `/work`. Use them in this order:

1. `/onboard <product> <path to the repository>` for an unfinished repository. It audits one chosen workflow and changes nothing in the repository.
2. `/shape <product> <idea, client message or audit>` for an idea, a client's message or an `/onboard` audit. It writes the brief and a small milestone of Linear tickets.
3. `/work <ticket>` for each ticket, unchanged.
4. `/accept-milestone <product> <milestone>` at the end. It proves the milestone's workflow at a named revision and reports the release state.

`portfolio.py` holds each product's record under `~/.fahmad-pipeline/products/`, separate from the ledger. Each product has one repository and one Linear project.

You approve three things before anything is created or published: the creation intent (what will be created, and where), the brief, and the batch of tickets. Nothing is sent to a client; the plugin only drafts.

The release states, from least to most proven: implementation complete, workflow verified (in a preview or in production), acceptance recorded (your sign-off or the client's), operational (production verified with its owner, access and recovery), outcome measured. A state is reported only as `portfolio.py state` prints it.

To see the next action for a product: `python3 scripts/portfolio.py next <product>`, run from the plugin folder.

## What it never does

- Merge a pull request, push to `main` or `dev`, force-push, or rewrite history.
- Commit, push, create a branch, open a pull request or write to Linear or GitHub without a prompt you answer.
- Touch live AWS or read secret files.
- Mark a goal done on an agent's say-so: only the orchestrator, only on saved command output.
- Build on a guess about the ticket that you have not approved.
- Put files in the product repository.

## The guard

What the push guard covers, the command forms it supports, what it refuses when it cannot tell, and how to verify an installed copy are in [GUARD.md](GUARD.md). GitHub branch protection on `main` is the enforcement; the guard is a seatbelt.
