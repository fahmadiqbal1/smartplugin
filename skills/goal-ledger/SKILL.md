---
name: goal-ledger
description: Loaded by /work and the fahmad-pipeline agents (orchestrator, engineer, planners) to read and update a ticket's goal ledger through scripts/ledger.py. Not for general use.
---

# Goal ledger

`ledger.json` plus the generated `ledger.md` are the canonical execution state, and the only source of truth for completion. Logs and evidence files are kept separately and referenced from it. A completion report from any agent is a claim; only evidence files and the state in the ledger count. Never edit `ledger.md` by hand: it is regenerated from `ledger.json`. The schema only gained collections (PR slices, findings, integrated acceptance, reopen history); a ledger written by an older version loads unchanged (see "Older ledgers"). The ledger owns goals, proof, PR slices, findings and completion; `portfolio.py` owns destinations, feature selection, the publication journal and aggregate progress, and neither copies the other's state.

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
- VERIFYING -> IN_PROGRESS is a remediation. Manual plans allow two before BLOCKED; standing plans use the runner's contextual diagnosis/replanning and persistent-failure hold. Counts remain evidence, not an arbitrary ceiling on autonomous repair.
- VERIFIED needs `--revision <the commit the proof ran on>` and, for every Proof line, evidence bound to that same revision (with its command), the latest of those not a fail. Evidence recorded at another revision, or without one, is stale and refused. A goal whose last Proof line is hosted CI stays VERIFYING while its locally verified commit is pushed; it becomes VERIFIED only when CI is recorded green on the exact PR head. At an interim CI checkpoint (`/work` stage 4) a goal blocked by that CI goal stays PENDING; no new state is added. Save the bounded next action, and later the finalization record for a head (head, settled goals, PR-ready state, ticket readback or held/unavailable/not requested), with `next` or `assume`; a new head invalidates that record.
- any -> BLOCKED needs `--reason`. BLOCKED -> READY when unblocked.
- any -> DEFERRED needs `--reason` and `--approved-by` (the lead).
- Clarification: two rounds at most, then record NOT_ACTIONABLE.

## Commands

- `init <repo> <T> --outcome "<text>"`
- `clarity <repo> <T> --verdict CLEAR|NEEDS_CLARIFICATION|NOT_ACTIONABLE --reason "<text>"`
- `assume <repo> <T> --text "<assumption>" --approved-by "<name>"` records a human decision, counted as an approval. `assume <repo> <T> --text "<assumption>" --kind agent --by "<role>"` records an agent's own assumption, shown separately and never counted as a human approval or intervention. Neither record is authority: the ledger stores what was claimed, and authority is the lead's actual statement or the private profile's recorded provenance (`/work`, "Standing delivery policy"). There is no `policy` kind and no `plan-approved --basis`; older records carrying them still load and are shown as labels only
- `add-goal <repo> <T> --id G1 --title "..." --depends G0 --risk Low|Medium|High --proof "<line>" --files "<path>" --owner implementation-engineer` (`--proof` and `--files` repeat; `--problem --result --why` are required; optional `--out-of-scope --regression`)
- `plan-approved <repo> <T> --version N --approved-by "<name>"`
- `move <repo> <T> G1 <STATE> [--reason "..."] [--approved-by "..."] [--revision <sha>]` (`--revision` is required for VERIFIED)
- `evidence <repo> <T> G1 --proof <n> --file <path> --result pass|fail --revision <sha> --command "<exact command>" --by <agent> [--environment "..."]` (n starts at 1; save verbatim command output to a file first)
- `evidence <repo> <T> G1 --proof <n> --reuse evidence/<name> --reason "<why that run also proves this line>"`: the same passing run, of THIS goal, also covers another proof line, at the revision it ran on
- `route <repo> <T> --agent <name> --expected <model> --reported <model> [--source runtime|self-report] [--reason "..."]` (a mismatch is logged as a substitution; give `--reason` on any substitution). `--source runtime` only when the platform itself exposed the identity; an agent's own first report line is `self-report`, which is a claim, never verification
- `deviation <repo> <T> G1 --text "<what differed from the contract>" --approved-by "<name>"` (an approved departure from a contract)
- `commit <repo> <T> G1 <sha> --by <name>`, `next <repo> <T> --action "<text>"`, `status`, `scorecard`

Feature delivery (PR slices, findings, completion; see "Feature delivery" below):
- `add-slice <repo> <T> --id P1 --title "..." --goals G1,G2`, `slice-pr <repo> <T> P1 --pr <n> --branch <name> --head <sha> --base <sha> --ticket-ref linking|none`, `slice-review <repo> <T> P1 --from <sha> --to <sha> --reviewer <name> --result pass|fail|incomplete --evidence <file>`, `slice-check <repo> <T> P1 [--require-reviewer <name>]` (read-only), `slice-merged <repo> <T> P1 --merge-sha <sha> --evidence <file>`, `slice-drop <repo> <T> P1 --reason "..."`
- `linear-integration <repo> <T> --autoclose closing-words|any-linked|off|unknown --evidence <file> --checked-by <name>`
- `finding <repo> <T> --id F1 --severity critical|required|optional|nit --summary "..." --source "..." [--slice P1]`, `finding-close <repo> <T> F1 --as fixed|rejected|unrelated --reason "..." --evidence <file> [--revision <sha>]`
- `integrated <repo> <T> --revision <sha> --includes <merge sha or fix revision> [--includes ...] --command "..." --result pass|fail --evidence <file>`, `complete <repo> <T>`, `reopen <repo> <T> --reason "..." --approved-by "<human>"`

`scorecard` and `route` are diagnostics and routing metadata: supported and run on request, not part of the delivery critical path. `scorecard` counts human interventions from records that carry provenance; agent assumptions and anything recorded before provenance tracking are reported separately, never as verified human interventions.

## Scope and authorization (recorded once)

A bounded plan the lead clearly approves may include starting implementation, creating the named branch and local checkpoint commits. Record that scope once as an assumption (`assume ... --approved-by`) beside `plan-approved`; do not ask again to start or for each local goal commit while the scope still holds. Ask again if authorization is absent or the scope, repository, branch or risk materially changes. A standing delivery policy the lead explicitly approved is recorded the same way, once, with its provenance (see `/work` "Standing delivery policy"). Without one, a push, pull request or Linear write is outward and needs its own explicit approval (see `/work` "Hard rules").

## Evidence records and reuse

Each evidence file is a sanitized record: command, revision, exit code, result and log path. No secrets and no raw provider bodies; logs stay on disk, never echoed into the conversation. Every new evidence entry is bound to the revision and exact command it ran with.

Reuse is deliberately narrow. `--reuse` lets one passing run of THIS goal also cover a second proof line, at the revision that run used; it refuses another goal's evidence, another revision, a failing run and legacy unbound evidence, and a typed `--reason` never relabels old evidence as current. There is no cross-revision reuse: the ledger cannot establish that "nothing relevant changed" (it has no Git access, and a model's statement is not a fact), so after any new commit the proof is run again and recorded at the new revision. The same output file may back several goals only by recording each with its own `--file`, `--revision` and `--command`. Inspect the record; do not trust a report that says it passed.

## Feature delivery

One Linear ticket per feature. The ledger tracks the feature's PR slices (usually one PR; more only when the work honestly splits) and completes it only from recorded facts.
- **Ticket references.** Every feature PR uses a NON-closing ticket reference (`--ticket-ref linking`, for example "Refs <KEY>"), including the last one. `closing` is refused: a closing keyword can close the Linear ticket at merge, before the integrated acceptance on the integration branch has passed. Before relying on any reference, check the real GitHub-Linear behaviour (does a branch or PR that merely links the ticket move or close it?) and record it with `linear-integration`; `slice-pr` refuses a linking PR until it is recorded as `closing-words` or `off`. Never strip the ticket key, rename branches to avoid auto-linking, or change workspace settings yourself; if the integration closes on any linked merge, the owner decides.
- **A slice is ready** (`slice-check`) only with a PR, head and base recorded; every goal VERIFIED or DEFERRED with evidence bound to the current head; no open finding on it; and a passing review chain from the slice base to the CURRENT head. A new head makes earlier reviews stale. A later fail, error or skipped (`incomplete`) review ending at the same commit by the same reviewer withdraws that reviewer's earlier pass, and a pass by a different reviewer never erases it (`--require-reviewer` checks each named reviewer on its own reviews).
- **Merged** is recorded only from a confirmed read-back of the merge (`slice-merged` with evidence), never from an assumed or requested merge.
- **Findings.** A valid, relevant finding at any severity, minor and nit included, is fixed inside this feature, in the current PR or in another PR under the same ticket, and blocks `complete` until closed as `fixed` with the revision and evidence. A false positive or inapplicable finding is closed as `rejected` with evidence. `unrelated` also needs evidence and is reported to the owner. A finding never becomes a new, follow-up or maintenance ticket, and low severity never excuses a real defect.
- **Completion** (`complete`): every live PR slice MERGED (one merged PR of two is partial progress and the feature stays open), every goal VERIFIED with fresh passing evidence at its merged slice head and standing review coverage there (or DEFERRED), no open finding, and the latest integrated acceptance (`integrated`) passing on the integration branch at a revision that contains every required merge sha AND the fix revision of every finding closed as `fixed` (name each in `--includes`). Closing a finding as `fixed` is a claim, not delivery: a fix that was never merged or included is refused, and a later fix needs a new integrated acceptance. A finding closed as fixed with no fix revision (older record) never passes; bind one with `finding-close --as fixed --revision <sha> --evidence <file> --reason "<fix and proof>"`. The ledger only checks these claims (it has no Git access); the live collector verifies ancestry (stage 3), and where merges are squashed the fix revision is the merge commit that carries it. Hosted checks on a PR head never replace it.
- **Reopen.** A COMPLETE feature is frozen: a new goal, slice, finding, changed PR head, new evidence or other acceptance change is refused until `reopen --reason ... --approved-by <human>` records who authorized the change; then prove the new work and run `complete` again.

## Older ledgers

Ledgers written by an earlier version still load and accept every command. Their evidence has no revision or command, so it is shown as legacy, unbound and is stale for every current gate: it cannot VERIFY a goal, make a slice ready or complete a feature merely because the ledger was migrated. A goal VERIFIED before revision binding must be re-proved (BLOCKED, READY, then evidence with `--revision` and `--command`) before its feature can complete. Assumptions and counters recorded before provenance tracking are labelled as older records with an unverified approver and are reported as legacy, not as human interventions.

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

Standing scope: `plan-approved --standing-note "<existing owner scope and provenance>"` records routine plan continuation without counting a new human approval. This label grants no authority.

Canonical revisions: Git-aware callers resolve references with `git rev-parse --verify --end-of-options "${revision}^{commit}"` before recording them. Use full object IDs consistently (40 hexadecimal characters for GitHub) in evidence, PR, review and integration records. Historical abbreviations remain readable; the offline ledger never equates arbitrary SHA prefixes.

Changed-requirements reconciliation: after assessing the current requirement text against ALL feature goals and validating affected acceptance, record `assume <repo> <ticket> --kind agent --by <role> --text "<assessment and evidence rationale>" --requirements-sha256 <requirements.digest>`. This binds that exact digest to the passing evidence of settled goals and the assessed plan/state of unfinished goals. Later slices remain pending until implemented and proved; reconciliation never fabricates their evidence. A next-action edit or unrelated ledger movement does not reconcile acceptance; this assumption grants no new scope.
