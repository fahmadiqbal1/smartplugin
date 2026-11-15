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

## Never touch
- Live systems, secret files, and anything else the agent must not run or read here:

Stop any dev server running from the app folder before `npm ci`.
