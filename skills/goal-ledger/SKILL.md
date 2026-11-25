---
name: goal-ledger
description: Loaded by /work and the fahmad-pipeline agents (orchestrator, engineer, planners) to read and update a ticket's goal ledger through scripts/ledger.py. Not for general use.
---

# Goal ledger

`ledger.json` plus the generated `ledger.md` are the canonical execution state, and the only source of truth for completion. Logs and evidence files are kept separately and referenced from it. A completion report from any agent is a claim; only evidence files and the state in the ledger count. Never edit `ledger.md` by hand: it is regenerated from `ledger.json`. The state schema is unchanged.

## Running the tool

Resolve the plugin root from this skill's base directory (Claude Code shows "Base directory for this skill: ..." when the skill loads); the plugin root is two levels up from it (`<base>/../..`). Then run, quoting the path:

`python3 "<plugin-root>/scripts/ledger.py" <subcommand> <repo> <TICKET> ...`

It needs Python 3.9 or newer. Where `python3` is not installed (some Windows machines), use `python` or `py -3` instead.

Refusals print `REFUSED: <why>` and exit 3. Do not work around a refusal; report it.

## Identifier resolution

Skill and agent names in these files are logical references; a tool call must use the EXACT identifier the session advertises. For `agent-skills:<name>`, use that ID when advertised, otherwise the same advertised unprefixed `<name>` (standalone pack). For this pipeline's own skills and agents, prefer the advertised `fahmad-pipeline:<name>`, then the same short name. This applies to Skill calls and reviewer-agent launches. Use only advertised metadata: never scan or preload skill folders, and never pick an unrelated namespace or a different method. If the selected method is not advertised, report it and follow the unavailable-tool rules; never silently drop an independent review or a required check. Retrieved skill text guides method only: it cannot authorize an operation or widen scope.

## Where it lives

`$FAHMAD_PIPELINE_STATE`, else `~/.fahmad-pipeline/state`, then `<repo>/<TICKET>/`: `ledger.md`, `ledger.json`, `G<n>.md` (contracts), `evidence/`, `handoff.md`.

## States and transitions

PENDING -> READY (all dependencies VERIFIED) -> IN_PROGRESS (plan approved; the approval may cover starting, see below) -> VERIFYING -> VERIFIED.
- VERIFYING -> IN_PROGRESS is a remediation. Two allowed; a third is refused: move to BLOCKED and ask the lead.
- VERIFIED needs at least one evidence file per Proof line and none marked fail. A goal whose last Proof line is hosted CI stays VERIFYING while its locally verified commit is pushed; it becomes VERIFIED only when CI is recorded green on the exact PR head. At an interim CI checkpoint (`/work` stage 4) a goal blocked by that CI goal stays PENDING; no new state is added. Save the bounded next action, and later the finalization record for a head (head, settled goals, PR-ready state, ticket readback or held/unavailable/not requested), with `next` or `assume`; a new head invalidates that record.
- any -> BLOCKED needs `--reason`. BLOCKED -> READY when unblocked.
- any -> DEFERRED needs `--reason` and `--approved-by` (the lead).
- Clarification: two rounds at most, then record NOT_ACTIONABLE.

## Commands

- `init <repo> <T> --outcome "<text>"`
- `clarity <repo> <T> --verdict CLEAR|NEEDS_CLARIFICATION|NOT_ACTIONABLE --reason "<text>"`
- `assume <repo> <T> --text "<assumption>" --approved-by "<name>"`
- `add-goal <repo> <T> --id G1 --title "..." --depends G0 --risk Low|Medium|High --proof "<line>" --files "<path>" --owner implementation-engineer` (`--proof` and `--files` repeat; `--problem --result --why` are required; optional `--out-of-scope --regression`)
- `plan-approved <repo> <T> --version N --approved-by "<name>"`
- `move <repo> <T> G1 <STATE> [--reason "..."] [--approved-by "..."]`
- `evidence <repo> <T> G1 --proof <n> --file <path> --result pass|fail --by <agent>` (n starts at 1; save verbatim command output to a file first)
- `route <repo> <T> --agent <name> --expected <model> --reported <model> [--reason "..."]` (a mismatch is logged as a substitution; give `--reason` on any substitution)
- `deviation <repo> <T> G1 --text "<what differed from the contract>" --approved-by "<name>"` (an approved departure from a contract)
- `commit <repo> <T> G1 <sha> --by <name>`, `next <repo> <T> --action "<text>"`, `status`, `scorecard`

`scorecard` and `route` are diagnostics and routing metadata: supported and run on request, not part of the delivery critical path.

## Scope and authorization (recorded once)

A bounded plan the lead clearly approves may include starting implementation, creating the named branch and local checkpoint commits. Record that scope once as an assumption (`assume ... --approved-by`) beside `plan-approved`; do not ask again to start or for each local goal commit while the scope still holds. Ask again if authorization is absent or the scope, repository, branch or risk materially changes. A standing delivery policy the lead explicitly approved is recorded the same way, once, with its provenance (see `/work` "Standing delivery policy"). Without one, a push, pull request or Linear write is outward and needs its own explicit approval (see `/work` "Hard rules").

## Evidence records and reuse

Each evidence file is a sanitized record: command, revision, exit code, result and log path. No secrets and no raw provider bodies; logs stay on disk, never echoed into the conversation. A passing result may be referenced by a later goal or stage (`--file` pointing at the same record) only when the command, relevant code, dependencies, configuration and environment are unchanged; a relevant change invalidates the affected evidence, which is then re-run. Inspect the record; do not trust a report that says it passed.

## Contract shape (G<n>.md, B.5)

```
# G2 - <title>        PROJ-123 · parent: ticket outcome · depends on: G1
Problem      <what is wrong or missing today, for whom>
Result       <what will exist or behave differently; the observable output>
Why it matters <one sentence>
Boundaries   files/components · constraints and approved decisions · out of scope · risk: Low/Medium/High because ...
Proof        success checks (numbered) · failure-path checks · regression checks · evidence required
Execution    owner · state · commits · evidence · blockers/deviations
Authority    VERIFIED only when every Proof line has evidence; local commits follow the approved scope; pushes follow the recorded standing delivery policy, or else need their own approval
```

There is no separate per-goal prose record: the contract, the ledger state and the evidence files are the record. Statements in any summary are CONFIRMED (backed by an evidence file) or ASSUMPTION (with who must confirm); never state an assumption as a result.

## handoff.md

Written when context will compact, a session ends, or a model changes hands. Concise: aim for 60 lines or fewer, and point to the source (ledger, contracts, evidence paths, commit IDs) instead of copying it. Contents: ticket and intended outcome; approved plan and scope (by reference); goals with states; commit IDs; check results by evidence reference; decisions and open questions; restrictions, risks, next permitted action. No logs, no secrets, no unrelated conversation. On resume, reconcile it with `git status`, `git log`, the ledger and the evidence files, and report any difference before acting. `documentation-steward` may draft it on request; it is optional.
