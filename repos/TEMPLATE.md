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
This section is a template, not an authorization. Fill it only after the lead explicitly approved it; a marker or a model-written entry is never approval. It cannot allow merge, protected pushes, force or history rewrite, destructive data operations, production, real client data or credentials, spend, security, tenant or IAM boundary changes, outside messages, new tickets or acceptance-text changes.
- Approved by / date / where given (provenance):
- Repository, remote and base branch:
- Allowed operations (for example local plan, feature branch, local commits, ordinary pushes to it, its one PR, routine updates to the same ticket):
- Data that may be published (for example code and test evidence, no real client records):
- Exceptions and extra limits:
- Delivery defaults: target branch and commands to reuse, owner-approved exception classes (for example a bootstrap proof), size target:

## Never touch
- Live systems, secret files, and anything else the agent must not run or read here:

Stop any dev server running from the app folder before `npm ci`.
