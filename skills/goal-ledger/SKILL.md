---
name: goal-ledger
description: Loaded by /work and the fahmad-pipeline agents (orchestrator, engineer, steward) to read and update a ticket's goal ledger through scripts/ledger.py. Not for general use.
---

# Goal ledger

The ledger is the only source of truth for completion. A completion report from any agent is a claim; only evidence files and the state in the ledger count. Never edit `ledger.md` by hand: it is regenerated from `ledger.json`.

## Running the tool

Resolve the plugin root from this skill's base directory (Claude Code shows "Base directory for this skill: ..." when the skill loads); the plugin root is two levels up from it (`<base>/../..`). Then run, quoting the path:

`python3 "<plugin-root>/scripts/ledger.py" <subcommand> <repo> <TICKET> ...`

It needs Python 3.9 or newer. Where `python3` is not installed (some Windows machines), use `python` or `py -3` instead.

Refusals print `REFUSED: <why>` and exit 3. Do not work around a refusal; report it.

## Where it lives

`$FAHMAD_PIPELINE_STATE`, else `~/.fahmad-pipeline/state`, then `<repo>/<TICKET>/`: `ledger.md`, `ledger.json`, `G<n>.md` (contracts), `evidence/`, `handoff.md`.

## States and transitions

PENDING -> READY (all dependencies VERIFIED) -> IN_PROGRESS (plan approved) -> VERIFYING -> VERIFIED.
- VERIFYING -> IN_PROGRESS is a remediation. Two allowed; a third is refused: move to BLOCKED and ask the lead.
- VERIFIED needs at least one evidence file per Proof line and none marked fail.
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

## Contract shape (G<n>.md, B.5)

```
# G2 - <title>        PROJ-123 · parent: ticket outcome · depends on: G1
Problem      <what is wrong or missing today, for whom>
Result       <what will exist or behave differently; the observable output>
Why it matters <one sentence>
Boundaries   files/components · constraints and approved decisions · out of scope · risk: Low/Medium/High because ...
Proof        success checks (numbered) · failure-path checks · regression checks · evidence required
Execution    owner · state · commits · evidence · blockers/deviations
Authority    VERIFIED only when every Proof line has evidence; the lead approves commits and pushes
```

## Goal record (written by the steward from evidence files, not memory)

- **Goal**: id, title, contract version.
- **Built**: what changed, files and commits.
- **Proof**: each Proof line with its evidence file and result.
- **Regression**: commands run and outcomes, verbatim.
- **Decision**: choices made and who approved them.
- **Next**: the next permitted action.

Mark each statement CONFIRMED (backed by an evidence file) or ASSUMPTION (not yet confirmed, with who must confirm). Never state an assumption as a result.

## handoff.md (B.9.1)

Written when context will compact, a session ends, or a model changes hands: ticket and intended outcome; architecture and source pointers; approved plan and contracts (by reference); goals done and outstanding with states; files changed and commit IDs; tests run with actual results; decisions and open questions; restrictions, risks, next permitted action. No logs, no secrets, no unrelated conversation. On resume, reconcile it with `git status`, `git log`, the ledger and the evidence files, and report any difference before acting.
