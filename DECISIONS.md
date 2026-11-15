# Decisions

## 8. The pipeline lives in its own folder, as a plugin (2026-11-12)
The pipeline is a plugin in `C:\Users\Lenovo\OneDrive - Caliber Engineering Solutions\Desktop\Linear - Github Development Pipeline\`, in its own Git repository. The product repository receives no files. Repository facts live in `repos/<name>.md` profiles; a peer adds a profile for their repository. This replaces the earlier idea of hiding the kit inside the repository.

## 9. Four models, by role, declared in agent files (2026-11-12)
Fable 5.2 plans, Opus 5.5 orchestrates, Sonnet 5.5 implements and tests, Haiku 5.5 documents and hands off. Routing is verified at runtime (each agent reports its model ID on its first line) and after the run (transcript audit). Only the planner may be substituted without asking.

## 10. The ledger is the source of truth for completion (2026-11-12)
Not the transcript, not `/goal`, not an agent's report. `/goal` may be used by the lead as a watchdog for one goal; the pipeline never sets it.

## B.12 Answers recorded on 2026-11-12
1. Folder as in decision 8, local Git repository started the same day (`main`, no remote). Kept separate and clean so it can be handed to other team members.
2. Models: Opus 5.5 orchestrates; Sonnet 5.5 builds the pipeline and later implements goals; Fable 5.2 plans, with **Opus 5.5 as the planner fallback** (not Fable 5.1), because Opus is included in the team plan. Fable 5.2 was measured as available under the Claude.ai team login with no API key.
3. Pilot ticket: PAK-162 only. No other ticket or repository is read or touched. The teammate's-branch test and the wrong-repository test use fixtures, never real tickets. The unclear-ticket test uses PAK-162 if the clarity gate fires on it, otherwise a fixture.
4. Pilot depth: the full pipeline, back and forth, but no new pull request. Pushes to the pilot branch prompt as always. The pipeline decides between merge, rebase and rebuild by the sync rules and asks before acting.
5. Linear writes on PAK-162 are allowed, each with a prompt.
6. Items 3 to 6 and 8 of the approval checkpoint stand as proposed: the clarity gate, the delivery loop with two remediation rounds, the ledger as the only source of completion, the ask and deny rules in user settings, and the scorecard in every pull request description.
7. State of the practice clone was measured read-only on 2026-11-12: the branch is level with its remote, 11 commits ahead of and 6 behind `dev`, with overlapping imported history; a rebuild from `dev` is the expected advice, and the pipeline must ask before doing anything.

## 11. Large goals are split and the engineer gets more turns (2026-11-12)
UI goals came in 4 to 6 times their estimate and one engineer hit its 60-turn limit. The engineer now has 120 turns; the orchestrator splits a contract estimated above about 800 lines and resumes a turn-limited engineer once before escalating.

## 12. Commits and pushes run as standalone commands (2026-11-12)
A chained `cd ... && git commit` may not trigger the commit permission prompt. Every commit and push is its own `git -C "<path>"` command, with files staged by name.

## 13. Git-mechanics goals are done by the orchestrator (2026-11-12)
Rebuild goals (branch, cherry-pick, reword) are Git work the engineer may not do. The orchestrator does the Git steps, each with its own prompt, the engineer independently runs and records the Proof lines, and a `deviation` is recorded in the ledger.

## 14. A usage limit counts as the planner failing (2026-11-12)
The Fable planner hit an HTTP 429 usage limit and the Opus fallback worked. A usage limit now triggers `goal-planner-fallback`, recorded with `route --reason "usage limit"`.

## 15. Exhausted review passes go to the lead (2026-11-12)
After two review passes, what remains is reported and the lead decides. A fix made then is verified by red/green tests and the full regression, and the report says it was not re-reviewed.

## 16. Opus 5.5 plans tickets; Fable 5.2 only for super complex ones (2026-11-12)
Fable 5.2 planned the pipeline's own architecture. Now that the pipeline is built, ticket planning runs on Opus 5.5 (`goal-planner`), which the lead judged the better-optimised choice. Fable 5.2 at high effort (`goal-planner-complex`) is used only for a super complex ticket (criteria in `agents/goal-planner.md`) and only when the lead approves it for that ticket; if it fails, the Opus plan stands. This replaces the planner part of decision 9 and B.12 item 2, and decision 14's fallback (`goal-planner-fallback` is removed).

## 17. The pipeline keeps the Linear ticket up to date (2026-11-12)
On PAK-211 the ticket's Status section and Done-when tick boxes had fallen behind the branch. `/work` stage 6c now drafts a ticket refresh at set points (when stage 1 finds it out of date, after each goal's commit, after an approved decision, before the pull request) and writes it only on the lead's yes. A teammate's commits are never reworded; our changes are our own commits.
