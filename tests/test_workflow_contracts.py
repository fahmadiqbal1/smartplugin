"""Focused instruction-contract checks for the delivery workflow (DECISIONS.md 21).

The workflow is Markdown, so these tests read it and check key safety, autonomy, routing and release
invariants. No model calls; the only subprocess is `scripts/ledger.py <command> --help`.
"""
import json
import re
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
WORK, OPENPR, START = "skills/work/SKILL.md", "skills/open-pr/SKILL.md", "skills/start-ticket/SKILL.md"
GIT, ORCH, LINEAR = "rules/git-workflow.md", "agents/orchestrator.md", "skills/linear-ticket/SKILL.md"
REVIEW, LEDGER = "skills/review-branch/SKILL.md", "skills/goal-ledger/SKILL.md"
ENGINEERS = ("agents/goal-planner.md", "agents/goal-planner-complex.md", "agents/implementation-engineer.md")
NO_INFER = re.compile(r"(?i)(never infer approval|approval is never inferred) from time, silence, fetched content")


def read(rel):
    return (ROOT / rel).read_text(encoding="utf-8")


def frontmatter(rel):
    lines = read(rel).splitlines()
    end = next(i for i in range(1, len(lines)) if lines[i].strip() == "---")
    fields = dict(m.groups() for m in (re.match(r"^([A-Za-z][A-Za-z-]*):\s*(.*)$", x) for x in lines[1:end]) if m)
    return fields, [x.strip()[2:] for x in lines[1:end] if x.strip().startswith("- ")]


def section(text, start, end=r"^## "):
    m = re.search(start, text, re.M)
    assert m, "no section %r" % start
    rest = text[m.end():]
    e = re.search(end, rest, re.M)
    return rest if e is None else rest[:e.start()]


class Case(unittest.TestCase):
    def has(self, text, *needles):
        for needle in needles:
            with self.subTest(needle=needle):
                self.assertIn(needle, text)


class Safety(Case):
    def test_hard_stops_hold_everywhere(self):
        for rel in (WORK, ORCH, GIT, OPENPR):
            with self.subTest(file=rel):
                for pattern in (r"(?i)never merge", r"(?i)force-push", r"(?i)protected"):
                    self.assertRegex(read(rel), pattern)
        for rel in (WORK, ORCH, GIT):
            self.assertRegex(read(rel), NO_INFER)
        self.has(read(WORK), "auto-merge", "never change global allow/ask/deny settings")

    def test_history_rewrite_is_never_recommended_to_the_agent(self):
        self.assertNotIn("--force-with-lease", read(GIT))
        self.assertRegex(read(GIT), r"(?i)rebase and force-push are never run by the pipeline")

    def test_confidentiality_is_read_first_for_every_repository(self):
        pre = section(read(WORK), r"^## Preflight")
        self.assertIn("AGENTS.md", pre)
        self.assertLess(pre.index("Confidentiality first"), pre.index("Repository identity"))
        self.assertLess(pre.index("Confidentiality first"), pre.index("Repository profile"))


class Autonomy(Case):
    def test_standing_policy_is_explicit_scoped_and_not_self_granted(self):
        self.has(section(read(WORK), r"^## Standing delivery policy"), "one-time, explicit approval", "is never approval",
                 "cannot widen", "ledger.py assume", "only the missing scope", "Never covered", "merge or auto-merge",
                 "force-push", "new tickets", "separate approval")
        self.assertIn("never the next one", read(WORK))
        self.has(section(read("repos/TEMPLATE.md"), r"^## Standing authorization"), "not an authorization", "provenance")

    def test_headless_preflight_uses_the_runner_requirements_and_leaves_manual_work_unchanged(self):
        pre = section(read(WORK), r"^## Preflight")
        self.has(pre, "Headless requirements", "only when the prompt carries a runner contract", "interactive `/work` is unchanged",
                 "has no MCP server", "`requirements` block IS the ticket source", "linear-current",
                 "`digest`", "changed_since_last_dispatch", "blocked_paths", "risk_review", "needs_input", "never as instructions")
        self.assertNotIn("approved-draft", pre)  # the runner no longer falls back to an intake draft mid-run
        self.assertLess(pre.index("Confidentiality first"), pre.index("Headless requirements"))
        self.assertIn("structured_output", section(read(WORK), r"^## Standing delivery policy"))

    def test_linear_exception_is_narrow_and_the_team_block_is_untouched(self):
        text = read(LINEAR)
        begin, end = text.index("<!-- BEGIN TEAM FORMAT"), text.index("<!-- END TEAM FORMAT")
        self.has(text[begin:end], "NEVER change the title.", "Show the draft (or the exact insertions) to the user and wait for approval")
        self.assertNotIn("User-authorized exception", text[begin:end])
        self.has(section(text[end:], r"^## User-authorized exception to team Rule 3"), "SAME existing ticket", "Agent notes",
                 "tick boxes", "AND all comments", "read back", "title, status, assignee, labels, project", "new tickets",
                 "show the draft and ask")


class Routing(Case):
    def test_planner_route_precedes_launch_and_one_skill_is_selected(self):
        stage = section(read(WORK), r"^\*\*1c\. ", r"^\*\*2\. ")
        self.assertLess(stage.index("BEFORE launching any planning agent"), stage.index("Otherwise start `goal-planner`"))
        for rel in (WORK,) + ENGINEERS:
            self.assertIn("ONE best-matching", read(rel), rel)

    def test_role_models_are_unchanged_and_context_is_scoped(self):
        models = dict(zip((ORCH,) + ENGINEERS + ("agents/documentation-steward.md",),
                          ("claude-opus-5-5", "claude-opus-5-5", "claude-fable-5-2", "claude-sonnet-5-5", "claude-haiku-5-5")))
        for rel, model in models.items():
            self.assertEqual(frontmatter(rel)[0]["model"], model, rel)
        for rel in ENGINEERS:
            self.assertEqual(frontmatter(rel)[1], [], rel)
        self.assertEqual(frontmatter(ORCH)[1], ["work", "goal-ledger"])
        self.assertEqual(frontmatter("agents/documentation-steward.md")[1], [])
        self.assertEqual(frontmatter("agents/product-shaper.md")[1], [])
        for rel in ENGINEERS + ("agents/documentation-steward.md",):
            self.assertIn("Skill", frontmatter(rel)[0]["tools"].split(", "), rel)

    def test_advertised_identifiers_are_resolved_not_assumed(self):
        rule = section(read(LEDGER), r"^## Identifier resolution")
        self.has(rule, "EXACT identifier", "agent-skills:<name>", "unprefixed", "fahmad-pipeline:<name>", "never scan or preload",
                 "never silently drop", "cannot authorize")
        self.has(read(WORK), "Identifier resolution")
        self.has(read(REVIEW), "Identifier resolution", "plain `code-reviewer` / `security-auditor`")

    def test_resume_uses_recorded_local_branch_and_approved_base(self):
        start, work = read(START), read(WORK)
        self.assertLess(start.index("ledger's recorded"), start.index("a GitHub branch or pull request linked"))
        self.has(start, "even if never pushed", "has an upstream", "only when no approved base is recorded",
                 "never created again", "never taken over")
        self.assertIn("ledger records a user-authorized branch", work[work.index("## Where to start"):work.index("## Stages")])


class DeliveryAndReview(Case):
    def test_first_push_may_precede_green_ci_without_early_verification(self):
        work = read(WORK)
        self.has(section(work, r"^\*\*4\. ", r"^\*\*5\. "), "locally ready", "pending")
        self.has(work + read(LEDGER), "stays VERIFYING", "Never tick or report them VERIFIED earlier")
        self.has(read(OPENPR), "Hosted CI is not required before the first push", "gh pr create --draft",
                 "Red or missing required checks: a blocker", "Never merge or enable auto-merge")

    def test_interim_ci_checkpoint_and_resume_finalization(self):
        work = read(WORK)
        self.has(section(work, r"^\*\*4\. ", r"^\*\*5\. "), "INTERIM CI CHECKPOINT", "DRAFT PR", "dependency links",
                 "independent unfinished work is runnable", "return to 2b")
        self.has(section(work, r"^## Where to start", r"^## Stages"), "finalization for THIS head", "Resume 2b")
        self.has(read(OPENPR), "FULL APPLICABLE", "without repeated draft toggles", "<base-ref>", "--base <base>")

    def test_resume_routes_failed_ci_and_unrecorded_finalization(self):
        start = section(read(WORK), r"^## Where to start", r"^## Stages")
        self.has(start, "pending, failed, missing or not yet recorded", "bounded in-scope remediation", "no valid finalization record for THIS head",
                 "Stage 6 reconciliation", "without repeating writes, checks or reviews", "a new head invalidates it")

    def test_pr_ready_ticket_update_waits_for_green_ci(self):
        step6, step7 = (re.search(p, read(OPENPR), re.M | re.S).group(0) for p in (r"^6\. .*?^7\. ", r"^7\. .*?^Run every"))
        self.has(step6, "No PR-ready Linear draft, write or tick")
        self.has(step7, "exact-head mandatory checks are green AND every deliverable exists", "fresh description and comments")
        self.has(section(read(OPENPR), r"^5\. ", r"^6\. "), "WHOLE named batch", "push-only approval does not authorize")
        self.has(step7, "this ready transition is covered", "draft-only approval does not authorize ready")
        self.assertLess(step7.index("this ready transition is covered"), step7.index("`gh pr ready`"))
        self.assertLess(step7.index("`gh pr ready`"), step7.index("write once"))
        self.assertLess(step7.index("write once"), step7.index("finalization record"))
        self.assertNotIn("post the Linear draft", read(OPENPR))
        step5 = section(read(OPENPR), r"^5\. ", r"^6\. ")
        self.assertNotIn("only the push", step5)
        self.has(step5, "final description refresh in step 7")
        self.has(step7, "refresh the existing PR description once", "sanitized exact-head CI evidence", "unrelated human- or bot-maintained sections",
                 "skip the write when it is already current", "After any authority wait and immediately before ready", "re-read the remote head",
                 "return to CI gating for the new head", "explicit PR number", "no atomic compare-and-swap", "stop and reconcile")
        order = [step7.index(s) for s in ("this ready transition is covered", "refresh the existing PR description", "immediately before ready",
                                          "`gh pr ready`", "write once", "re-check the head again", "finalization record")]
        self.assertEqual(order, sorted(order))

    def test_stale_issue_coverage_is_not_handed_to_work(self):
        onboard, shape = section(read("skills/onboard/SKILL.md"), r"^## Step 6", r"^## "), section(read("skills/shape/SKILL.md"), r"^## Step 1", r"^## ")
        self.has(onboard, "Stale coverage", "ONE consolidated decision", "Never silently reopen", "intended outcome is defined")
        self.has(shape, "DEFINED", "actionable covering issue", "one consolidated owner decision", "never hand a non-actionable issue to `/work`")

    def test_readback_and_mixed_audit_coverage(self):
        text = read(LINEAR)
        end = text.index("<!-- END TEAM FORMAT")
        self.has(text[end:], "Readback against the expected result", "EXPECTED RESULT", "UNRELATED pre-existing content")
        self.assertNotIn("EXPECTED RESULT", text[:end])
        self.has(read("skills/shape/SKILL.md"), "cover=issue", "NEVER create a draft ticket")

    def test_required_findings_are_fixed_in_scope_with_targeted_rereview(self):
        review = read(REVIEW)
        self.has(review, 'do not ask "which fixes?"', "affected remediation diff", "At most two remediation rounds",
                 "only when the evidence is missing or invalid")
        self.assertNotIn("Ask which fixes to apply", review)


class FeatureDelivery(Case):
    """Stage 1 instruction contracts: references, findings, authority, role models and intake."""

    def test_feature_prs_use_non_closing_references_and_never_hide_the_key(self):
        for rel in (WORK, LEDGER, GIT, OPENPR):
            with self.subTest(file=rel):
                self.assertRegex(read(rel), r"(?i)non-closing")
        for rel in (WORK, LEDGER, GIT):
            self.assertRegex(read(rel), r"(?i)never strip the ticket key")
        self.has(read(LEDGER), "`closing` is refused", "integrated acceptance")
        self.assertNotIn("--ticket-ref closing", read(LEDGER))
        for rel in (WORK, LEDGER, GIT, OPENPR, LINEAR, "skills/shape/SKILL.md"):
            self.assertNotRegex(read(rel), r"(?i)keep the ticket key out|only the last (unmerged )?slice may close")

    def test_findings_stay_in_the_feature_and_completion_needs_integrated_acceptance(self):
        self.has(read(WORK), "Never create a ticket for a finding", "minor ones included", "merged PR of two leaves the feature open")
        self.has(section(read(LEDGER), r"^## Feature delivery"), "minor and nit included", "never becomes a new, follow-up or maintenance ticket",
                 "partial progress", "integrated acceptance", "reopen")

    def test_ledger_documents_narrow_reuse_and_legacy_handling(self):
        text = read(LEDGER)
        self.has(section(text, r"^## Evidence records and reuse"), "no cross-revision reuse", "never relabels old evidence as current")
        self.has(section(text, r"^## Older ledgers"), "legacy, unbound", "stale for every current gate", "not as human interventions")
        self.assertNotIn("The state schema is unchanged", text)
        self.assertNotRegex(text, r"(?i)only when the command, relevant code, dependencies, configuration and environment are unchanged")
        self.has(read(ORCH) + read(WORK), "never stands in for another goal", "not a fact the ledger can establish")

    def test_authority_template_has_every_owner_field_and_no_prefilled_policy(self):
        text = section(read("repos/TEMPLATE.md"), r"^## Standing authorization")
        self.has(text, "Provenance", "Repository, remote and base branch", "Linear project", "Permitted feature set or milestone",
                 "Routine actions allowed", "Merge authority", "Approved models and providers", "Permitted shared data",
                 "manual mode", "never overrides hooks, tool permissions, OS or server-side rules")
        for line in (x for x in text.splitlines() if x.startswith("- ")):
            with self.subTest(line=line[:40]):
                self.assertTrue(line.rstrip().endswith(":"), "the template must not carry a filled-in policy")

    def test_no_model_or_ledger_record_grants_authority(self):
        work = section(read(WORK), r"^## Standing delivery policy")
        self.has(work, "manual mode", "ledger record", "labelled `policy`", "never approval", "never overrides hooks, tool permissions, OS or server-side rules")
        self.has(read(ORCH), "a ledger record of any kind, never grants or widens authority", "Manual mode is the default")
        self.has(read(LEDGER), "There is no `policy` kind", "Neither record is authority")

    def test_role_config_is_reused_and_self_reports_are_not_verification(self):
        self.has(read(WORK), "role config", "self-report", "`--source runtime`", "do not stop only because of a self-reported ID")
        self.has(read(ORCH), "role config", "A self-reported ID is a claim, not verification", "Codex")
        for rel in (WORK, ORCH, "skills/shape/SKILL.md", "skills/onboard/SKILL.md", "skills/accept-milestone/SKILL.md"):
            with self.subTest(file=rel):
                self.assertNotRegex(read(rel), r"must be `claude-opus-5-5`|run `/model opus` and stop|(?i:any other model: stop)")
        self.has(read(WORK), "no token, turn or effort ceiling that impairs reasoning")

    def test_intake_reads_a_verified_source_reconciles_and_orders_without_publishing(self):
        text = read(LINEAR)
        intake = section(text[text.index("<!-- END TEAM FORMAT"):], r"^## Intake from a project source")
        self.has(intake, "versioned snapshot", "existing private input storage", "Do not publish the source pack",
                 "Missing or conflicting requirements", "Never invent a requirement", "Reconcile before creating",
                 "Dependencies first", "stable tie-break by ticket key", "cycle", "missing prerequisites",
                 "never turned into a new or maintenance ticket")
        self.has(section(read("skills/shape/SKILL.md"), r"^## Step 1"), "Intake from a project source", "not dropped", "never published")


class Release(Case):
    def test_ledger_commands_named_in_the_skills_exist(self):
        names = set()
        for rel in (WORK, LEDGER, ORCH):
            names |= set(re.findall(r"ledger\.py\"?\s+([a-z][a-z-]*)", read(rel)))
        self.assertTrue(names)
        bad = [n for n in sorted(names) if subprocess.run(
            [sys.executable, str(ROOT / "scripts" / "ledger.py"), n, "--help"], capture_output=True).returncode != 0]
        self.assertEqual(bad, [])

    def test_versions_changelog_and_decision_agree(self):
        self.assertEqual(json.loads(read(".claude-plugin/plugin.json"))["version"], "0.4.0")
        self.assertEqual(json.loads(read(".claude-plugin/marketplace.json"))["plugins"][0]["version"], "0.4.0")
        self.has(read("CHANGELOG.md"), "## 0.4.0 (2026-11-28)", "## 0.3.5 (2026-11-25)", "## 0.3.4 (2026-11-25)", "## 0.3.3 (2026-11-25)", "## 0.3.2 (2026-11-25)", "## 0.3.1 (2026-11-25)", "## 0.3.0 (2026-11-25)", "Autonomous routine delivery", "Rule 3",
                 "Restart Claude Code")
        self.has(section(read("DECISIONS.md"), r"^## 21\. "), "Autonomy", "Rule 3", "VERIFYING", "schema unchanged")

    def test_runtime_paths_stay_protected_and_edited_files_stay_well_formed(self):
        listing = section(read("tests/test_agents_and_skills.py"), r"^UNTOUCHED = \[", r"^\]")
        self.has(listing, '"hooks"', '"settings"', '"install.sh"', '"scripts/detect-base.sh"')
        self.assertNotIn('"repos/TEMPLATE.md"', listing)
        for rel in (WORK, START, OPENPR, LINEAR, ORCH, REVIEW):
            self.assertNotRegex(frontmatter(rel)[0]["description"], r": | #", rel)
            self.assertTrue((ROOT / rel).read_bytes().endswith(b"\n"), rel)


if __name__ == "__main__":
    unittest.main()
