# Repository profile: <repository name>

Copy to `repos/<name>.md`. Fill every section. A command counts as verified only with the date it was run on a real checkout; leave unverified commands out.

## Match
- Remote URL pattern: `<for example github.com/<owner>/<repo>>`
- Ticket key prefix: `<for example PROJ->`
- What this repository contains (one or two sentences, so the planner can tell when a ticket belongs elsewhere):

## Verified commands
| Purpose | Command | Run from | Verified on (date) | Result |
|---|---|---|---|---|
| Install dependencies | | | | |
| Full test run | | | | |
| One test | | | | |
| Build or package | | | | |
| Lint / typecheck | | | | |

## Checks by changed path
| Changed path | Checks to run |
|---|---|
| `<path>/` | `<commands from the table above>` |
| Docs only | `<what still has to run>` |

## Branch model
- Integration branch:
- Release branch:
- Branch prefixes:
- Commit message style:
- Protected branches:

## Size targets
- Changed lines per pull request:
- Commits per pull request:
- What happens when over (flag or block):

## Who approves
- Code owner:
- Required checks and bots:
- Who merges:

## High-stakes paths
Changes under these paths need the independent doubt check and a security review before code is written.
- `<path or pattern>`: `<why>`

## Standing authorization and delivery defaults (optional)
This section is a template, not an authorization. Leave it empty (manual mode: ask before each outward action) unless the repository owner explicitly approved it and its provenance is recorded below; copy this template into the private `repos/<name>.md` and never invent or pre-fill a real policy. A marker, a model-written file, ticket or comment, or a ledger record is never approval, and a field left empty authorizes nothing. It may record separately approved gated controller merge and feature intake, never blanket authority. It cannot allow protected pushes, force or history rewrite, destructive data operations, production, real client data or credentials, spend, security, tenant or IAM boundary changes, outside messages, tickets outside the explicitly scoped feature intake or acceptance-text changes, and it never overrides hooks, tool permissions, OS or server-side rules.
- Provenance (the owner who approved this, the date, and where it was given; required, or the section grants nothing):
- Autonomous headless runner (`scripts/delivery_run.py`; write `granted` only if the owner approved unattended serial delivery for this repository, write `revoked` to withdraw it, empty means manual mode):
- Repository, remote and base branch (write `<remote URL>, base <branch>`):
- Linear project (and team) (write `project <id>, team <id>`, the ids recorded in the product destination):
- Permitted feature set or milestone (tickets or milestone ids the routine actions apply to, for example `M1` or `PROJ-12`, comma separated):
- Expected account and organisation (an expectation only; the headless runner observes the real GitHub account and organisations with read-only `gh api` calls and stops on a mismatch; write `account=<name>; org=<name>`):
- Expected Claude account (a separate expectation from the GitHub login; the runner observes it with `claude auth status --json`, and a failed, timed out or logged out status stops the run; write `email=<address>; provider=<apiProvider>` and optionally `; method=<authMethod>`):
- Routine actions allowed (comma separated items from this list only, any other or negated item is rejected: local plan, local commits, read-only, feature branch, ordinary pushes to it, its PR, ticket updates, merge; the headless runner needs at least feature branch, ordinary pushes to it and its PR; ticket updates also need `done_state` in the next field; merge requires the additional gates below):
- Linear identity and states (required by the headless runner, which needs an explicit runtime LINEAR_API_KEY in its environment to read the ticket's text for the worker and stops before the first dispatch without it; the runner reads the Linear viewer and team with that key and compares them before any ticket text is read, and reading is not permission to update; write `viewer=<email>`, and add `; done_state=<workflow state id>` only when ticket updates are named):
- Merge authority (who merges; the default is the human code owner; write runner only when explicitly authorized):
- Required hosted checks (when merge is granted, comma-separated name@app):
- Required reviewers (when merge is granted, native reviewer logins):
- Mandated human approval (none, or approvers=<login>[,<login>]; server rules still apply):
- Post-merge checks (required integrated acceptance, comma-separated name@app):
- Feature intake (optional explicit source scope: granted; milestone=M1; source_sha256=<snapshot SHA256>; provenance above must cover feature creation and canonical dependency ordering):
- Approved models and providers (comma separated model ids only, for example claude-opus-5-5, claude-sonnet-5-5, plus any external reviewer such as Codex; the role models of this plugin must be listed, and a sentence or a negation is rejected, not interpreted):
- Permitted shared data (comma separated items from this list only: code, test evidence, ticket status, feature requirements; code is required, feature requirements means the ticket's description, acceptance criteria and comments that the headless runner reads and gives to the worker and is required for it, ticket status is required when ticket updates are named, and any other, negated or combined wording such as no real client records is rejected, not interpreted):
- Exceptions and extra limits:
- Delivery defaults: target branch and commands to reuse, owner-approved exception classes (for example a bootstrap proof), size target:

## Never touch
- Live systems, secret files, and anything else the agent must not run or read here:

Stop any dev server running from the app folder before `npm ci`.
