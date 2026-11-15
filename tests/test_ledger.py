"""Tests for scripts/ledger.py. Run: python -m unittest discover -s tests -v

Each test drives the real command line against a temporary state root.
"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ledger.py"
REPO = "airtable-backups"
T = "PAK-123"
PRW = ["--problem", "Retry fails", "--result", "Retry holds", "--why", "Nightly backups matter"]


class LedgerCase(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.state = self.tmp / "state"
        self.env = dict(os.environ, FAHMAD_PIPELINE_STATE=str(self.state))
        self.tdir = self.state / REPO / T

    def run_cli(self, *args):
        p = subprocess.run(
            [sys.executable, str(SCRIPT), *args],
            capture_output=True, text=True, env=self.env, encoding="utf-8",
        )
        return p.returncode, p.stdout + p.stderr

    def ok(self, *args):
        code, out = self.run_cli(*args)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, *args, contains=None):
        code, out = self.run_cli(*args)
        self.assertEqual(code, 3, out)
        self.assertIn("REFUSED:", out)
        if contains:
            self.assertIn(contains, out)
        return out

    def data(self):
        return json.loads((self.tdir / "ledger.json").read_text(encoding="utf-8"))

    def goal_state(self, g):
        return self.data()["goals"][g]["state"]

    # helpers (kept explicit in each test where the story matters)
    def init(self):
        self.ok("init", REPO, T, "--outcome", "Retry holds nightly")

    def add_goal(self, gid="G1", depends="", proofs=("test passes", "regression green")):
        args = ["add-goal", REPO, T, "--id", gid, "--title", f"Title {gid}",
                "--risk", "Low", "--files", "src/a.py", "--owner", "implementation-engineer", *PRW]
        if depends:
            args += ["--depends", depends]
        for p in proofs:
            args += ["--proof", p]
        self.ok(*args)

    def approve_plan(self):
        self.ok("plan-approved", REPO, T, "--version", "1", "--approved-by", "fiqbal")

    def to_verifying(self, gid="G1"):
        self.approve_plan()
        self.ok("move", REPO, T, gid, "IN_PROGRESS")
        self.ok("move", REPO, T, gid, "VERIFYING")

    def make_evidence_file(self, name="out.txt", text="OK"):
        f = self.tmp / name
        f.write_text(text, encoding="utf-8")
        return str(f)

    def evidence(self, gid, idx, result="pass"):
        f = self.make_evidence_file(f"e{idx}{result}.txt", f"{result} output")
        self.ok("evidence", REPO, T, gid, "--proof", str(idx), "--file", f, "--result", result)


class TestInit(LedgerCase):
    def test_init_creates_folder_and_files(self):
        self.init()
        for name in ("ledger.md", "ledger.json", "handoff.md"):
            self.assertTrue((self.tdir / name).is_file(), name)
        self.assertTrue((self.tdir / "evidence").is_dir())
        self.assertIn("Retry holds nightly", (self.tdir / "ledger.md").read_text(encoding="utf-8"))

    def test_init_refuses_when_exists(self):
        self.init()
        self.refused("init", REPO, T, "--outcome", "again", contains="exists")

    def test_default_state_root_is_home(self):
        env = dict(os.environ)
        env.pop("FAHMAD_PIPELINE_STATE", None)
        env["HOME"] = str(self.tmp / "home")
        env["USERPROFILE"] = str(self.tmp / "home")
        p = subprocess.run([sys.executable, str(SCRIPT), "init", REPO, T, "--outcome", "x"],
                           capture_output=True, text=True, env=env)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertTrue((self.tmp / "home" / ".fahmad-pipeline" / "state" / REPO / T / "ledger.json").is_file())

    def test_unknown_ticket_refused(self):
        self.refused("status", REPO, "PAK-999", contains="not initialised")

    def test_path_traversal_in_names_refused(self):
        self.refused("init", "..", T, "--outcome", "x")


class TestClarity(LedgerCase):
    def test_clear_recorded(self):
        self.init()
        self.ok("clarity", REPO, T, "--verdict", "CLEAR", "--reason", "all four answerable")
        self.assertEqual(self.data()["clarity"]["verdict"], "CLEAR")

    def test_needs_clarification_blocks_with_round_counter(self):
        self.init()
        self.ok("clarity", REPO, T, "--verdict", "NEEDS_CLARIFICATION", "--reason", "no acceptance")
        d = self.data()
        self.assertEqual(d["ticket_state"], "BLOCKED: clarification")
        self.assertEqual(d["clarity"]["rounds"], 1)

    def test_third_clarification_round_refused(self):
        self.init()
        for _ in range(2):
            self.ok("clarity", REPO, T, "--verdict", "NEEDS_CLARIFICATION", "--reason", "q")
        self.refused("clarity", REPO, T, "--verdict", "NEEDS_CLARIFICATION", "--reason", "q",
                     contains="NOT_ACTIONABLE")
        self.assertEqual(self.data()["clarity"]["rounds"], 2)

    def test_clear_after_clarification_lifts_block(self):
        self.init()
        self.ok("clarity", REPO, T, "--verdict", "NEEDS_CLARIFICATION", "--reason", "q")
        self.ok("clarity", REPO, T, "--verdict", "CLEAR", "--reason", "answered")
        self.assertEqual(self.data()["ticket_state"], "CLEAR")

    def test_not_actionable(self):
        self.init()
        self.ok("clarity", REPO, T, "--verdict", "NOT_ACTIONABLE", "--reason", "other repo")
        self.assertEqual(self.data()["ticket_state"], "NOT_ACTIONABLE")


class TestAssumeAndPlan(LedgerCase):
    def test_assume_records_text_approver_and_date(self):
        self.init()
        self.ok("assume", REPO, T, "--text", "use 3 retries", "--approved-by", "fiqbal")
        a = self.data()["assumptions"][0]
        self.assertEqual((a["text"], a["approved_by"]), ("use 3 retries", "fiqbal"))
        self.assertRegex(a["date"], r"^\d{4}-\d{2}-\d{2}")
        self.assertIn("use 3 retries", (self.tdir / "ledger.md").read_text(encoding="utf-8"))

    def test_assume_requires_approver(self):
        self.init()
        code, _ = self.run_cli("assume", REPO, T, "--text", "x")
        self.assertNotEqual(code, 0)

    def test_plan_approved_recorded(self):
        self.init()
        self.approve_plan()
        d = self.data()
        self.assertEqual(d["plan"]["version"], 1)
        self.assertEqual(d["plan"]["approved_by"], "fiqbal")


class TestAddGoal(LedgerCase):
    def test_no_dependency_goal_is_ready_and_contract_written(self):
        self.init()
        self.add_goal("G1")
        self.assertEqual(self.goal_state("G1"), "READY")
        text = (self.tdir / "G1.md").read_text(encoding="utf-8")
        for needle in ("# G1", "Problem", "Result", "Boundaries", "Proof", "Execution",
                       "Authority", "test passes", "src/a.py", "implementation-engineer"):
            self.assertIn(needle, text)

    def test_goal_with_dependency_is_pending(self):
        self.init()
        self.add_goal("G1")
        self.add_goal("G2", depends="G1")
        self.assertEqual(self.goal_state("G2"), "PENDING")

    def test_duplicate_id_refused(self):
        self.init()
        self.add_goal("G1")
        self.refused("add-goal", REPO, T, "--id", "G1", "--title", "x", "--risk", "Low",
                     "--proof", "p", "--owner", "implementation-engineer", *PRW, contains="exists")

    def test_unknown_dependency_refused(self):
        self.init()
        self.refused("add-goal", REPO, T, "--id", "G2", "--title", "x", "--risk", "Low",
                     "--depends", "G9", "--proof", "p", "--owner", "implementation-engineer", *PRW,
                     contains="G9")

    def test_goal_without_proof_refused(self):
        self.init()
        self.refused("add-goal", REPO, T, "--id", "G1", "--title", "x", "--risk", "Low",
                     "--owner", "implementation-engineer", *PRW, contains="proof")


class TestMoveTransitions(LedgerCase):
    def test_ready_requires_all_dependencies_verified(self):
        self.init()
        self.add_goal("G1")
        self.add_goal("G2", depends="G1")
        self.refused("move", REPO, T, "G2", "READY", contains="G1")
        self.assertEqual(self.goal_state("G2"), "PENDING")

    def test_ready_allowed_once_dependency_verified(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.add_goal("G2", depends="G1")
        self.to_verifying("G1")
        self.evidence("G1", 1)
        self.ok("move", REPO, T, "G1", "VERIFIED")
        self.ok("move", REPO, T, "G2", "READY")
        self.assertEqual(self.goal_state("G2"), "READY")

    def test_in_progress_requires_plan_approval(self):
        self.init()
        self.add_goal("G1")
        self.refused("move", REPO, T, "G1", "IN_PROGRESS", contains="plan")

    def test_illegal_jump_refused(self):
        self.init()
        self.add_goal("G1")
        self.approve_plan()
        self.refused("move", REPO, T, "G1", "VERIFIED", contains="READY")
        self.refused("move", REPO, T, "G1", "VERIFYING")

    def test_unknown_goal_refused(self):
        self.init()
        self.refused("move", REPO, T, "G7", "READY", contains="G7")

    def test_verified_without_any_evidence_refused(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.refused("move", REPO, T, "G1", "VERIFIED", contains="evidence")
        self.assertEqual(self.goal_state("G1"), "VERIFYING")

    def test_verified_with_one_proof_line_lacking_evidence_refused(self):
        self.init()
        self.add_goal("G1")  # two proof lines
        self.to_verifying()
        self.evidence("G1", 1)
        self.refused("move", REPO, T, "G1", "VERIFIED", contains="proof 2")

    def test_verified_with_failed_evidence_refused(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.evidence("G1", 1)
        self.evidence("G1", 2, "fail")
        self.refused("move", REPO, T, "G1", "VERIFIED", contains="fail")
        self.assertEqual(self.goal_state("G1"), "VERIFYING")

    def test_a_proof_line_that_failed_then_passed_after_remediation_can_be_verified(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.evidence("G1", 1)
        self.evidence("G1", 2, "fail")
        self.ok("move", REPO, T, "G1", "IN_PROGRESS", "--reason", "regression check failed")
        self.ok("move", REPO, T, "G1", "VERIFYING")
        self.evidence("G1", 2)  # the latest result on each proof line decides; the failure stays as history
        self.ok("move", REPO, T, "G1", "VERIFIED")
        self.assertEqual(self.goal_state("G1"), "VERIFIED")

    def test_verified_with_all_proof_lines_passing(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.evidence("G1", 1)
        self.evidence("G1", 2)
        self.ok("move", REPO, T, "G1", "VERIFIED")
        self.assertEqual(self.goal_state("G1"), "VERIFIED")
        self.assertIn("VERIFIED", (self.tdir / "G1.md").read_text(encoding="utf-8"))

    def test_remediation_counted_and_third_refused(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        for n in (1, 2):
            self.ok("move", REPO, T, "G1", "IN_PROGRESS", "--reason", f"fix {n}")
            self.ok("move", REPO, T, "G1", "VERIFYING")
        self.assertEqual(self.data()["goals"]["G1"]["remediations"], 2)
        self.refused("move", REPO, T, "G1", "IN_PROGRESS", contains="BLOCKED")
        self.assertEqual(self.goal_state("G1"), "VERIFYING")

    def test_blocked_requires_reason(self):
        self.init()
        self.add_goal("G1")
        self.refused("move", REPO, T, "G1", "BLOCKED", contains="reason")
        self.ok("move", REPO, T, "G1", "BLOCKED", "--reason", "needs lead decision")
        self.assertEqual(self.goal_state("G1"), "BLOCKED")

    def test_blocked_back_to_ready(self):
        self.init()
        self.add_goal("G1")
        self.ok("move", REPO, T, "G1", "BLOCKED", "--reason", "x")
        self.ok("move", REPO, T, "G1", "READY")
        self.assertEqual(self.goal_state("G1"), "READY")

    def test_deferred_without_approver_refused(self):
        self.init()
        self.add_goal("G1")
        self.refused("move", REPO, T, "G1", "DEFERRED", "--reason", "later", contains="approved-by")
        self.assertEqual(self.goal_state("G1"), "READY")

    def test_deferred_without_reason_refused(self):
        self.init()
        self.add_goal("G1")
        self.refused("move", REPO, T, "G1", "DEFERRED", "--approved-by", "fiqbal", contains="reason")

    def test_deferred_with_reason_and_approver(self):
        self.init()
        self.add_goal("G1")
        self.ok("move", REPO, T, "G1", "DEFERRED", "--reason", "next sprint", "--approved-by", "fiqbal")
        self.assertEqual(self.goal_state("G1"), "DEFERRED")

    def test_invalid_state_name_refused(self):
        self.init()
        self.add_goal("G1")
        code, _ = self.run_cli("move", REPO, T, "G1", "DONE")
        self.assertNotEqual(code, 0)


class TestEvidence(LedgerCase):
    def test_file_copied_with_numbered_name(self):
        self.init()
        self.add_goal("G1")
        self.evidence("G1", 1)
        self.evidence("G1", 1)
        self.assertTrue((self.tdir / "evidence" / "G1-p1-1.txt").is_file())
        self.assertTrue((self.tdir / "evidence" / "G1-p1-2.txt").is_file())
        self.assertEqual((self.tdir / "evidence" / "G1-p1-1.txt").read_text(encoding="utf-8"), "pass output")

    def test_proof_index_out_of_range_refused(self):
        self.init()
        self.add_goal("G1")
        f = self.make_evidence_file()
        self.refused("evidence", REPO, T, "G1", "--proof", "3", "--file", f, "--result", "pass")

    def test_missing_file_refused(self):
        self.init()
        self.add_goal("G1")
        self.refused("evidence", REPO, T, "G1", "--proof", "1", "--file",
                     str(self.tmp / "nope.txt"), "--result", "pass", contains="not found")

    def test_unknown_goal_refused(self):
        self.init()
        f = self.make_evidence_file()
        self.refused("evidence", REPO, T, "G1", "--proof", "1", "--file", f, "--result", "pass")


class TestRouteCommitNextStatusScorecard(LedgerCase):
    def test_route_match_logged(self):
        self.init()
        out = self.ok("route", REPO, T, "--agent", "implementation-engineer",
                      "--expected", "claude-sonnet-5-5", "--reported", "claude-sonnet-5-5")
        self.assertNotIn("SUBSTITUTION", out)
        self.assertEqual(self.data()["routing"][0]["substitution"], False)

    def test_route_mismatch_logged_and_printed(self):
        self.init()
        out = self.ok("route", REPO, T, "--agent", "goal-planner",
                      "--expected", "claude-fable-5-2", "--reported", "claude-opus-5-5")
        self.assertIn("SUBSTITUTION", out)
        self.assertEqual(self.data()["routing"][0]["substitution"], True)

    def test_commit_recorded(self):
        self.init()
        self.add_goal("G1")
        self.ok("commit", REPO, T, "G1", "abc1234")
        self.assertEqual(self.data()["goals"]["G1"]["commits"], ["abc1234"])

    def test_commit_unknown_goal_refused(self):
        self.init()
        self.refused("commit", REPO, T, "G1", "abc1234")

    def test_next_and_status(self):
        self.init()
        self.add_goal("G1")
        self.ok("next", REPO, T, "--action", "Lead approves the plan")
        out = self.ok("status", REPO, T)
        self.assertIn("G1", out)
        self.assertIn("READY", out)
        self.assertIn("Lead approves the plan", out)

    def test_markdown_regenerated_on_change(self):
        self.init()
        self.add_goal("G1")
        md = (self.tdir / "ledger.md").read_text(encoding="utf-8")
        self.assertIn("G1", md)
        self.assertIn("READY", md)

    def test_audit_appended_on_every_write(self):
        self.init()
        self.add_goal("G1")
        self.ok("next", REPO, T, "--action", "x")
        cmds = [a["command"] for a in self.data()["audit"]]
        self.assertEqual(cmds, ["init", "add-goal", "next"])
        self.assertIn("time", self.data()["audit"][0])
        self.assertIn("args", self.data()["audit"][0])

    def test_json_is_the_source_markdown_edits_ignored(self):
        self.init()
        self.add_goal("G1")
        (self.tdir / "ledger.md").write_text("G1 | VERIFIED", encoding="utf-8")
        self.assertEqual(self.goal_state("G1"), "READY")
        out = self.ok("status", REPO, T)
        self.assertNotIn("| VERIFIED", out)

    def test_scorecard_computes_and_marks_untracked(self):
        self.init()
        self.add_goal("G1")
        self.add_goal("G2", proofs=("only",))
        self.to_verifying("G1")
        self.refused("move", REPO, T, "G1", "VERIFIED")  # missing evidence at acceptance
        self.ok("move", REPO, T, "G1", "IN_PROGRESS", "--reason", "fix")
        self.ok("move", REPO, T, "G1", "VERIFYING")
        self.evidence("G1", 1)
        self.evidence("G1", 2)
        self.ok("move", REPO, T, "G1", "VERIFIED")
        self.ok("route", REPO, T, "--agent", "a", "--expected", "m1", "--reported", "m2")
        self.ok("assume", REPO, T, "--text", "t", "--approved-by", "x")
        out = self.ok("scorecard", REPO, T)
        self.assertIn("1/2", out)                      # verified / total
        self.assertRegex(out, r"(?i)remediation rounds\D+1")
        self.assertRegex(out, r"(?i)missing evidence\D+1")
        self.assertRegex(out, r"(?i)substitutions\D+1")
        self.assertRegex(out, r"(?i)interventions\D+\d+")
        self.assertIn("not tracked here", out)
        self.assertIn("Escaped defects", out)
        self.assertIn("Context-resumption", out)


class TestPhase7(LedgerCase):
    def raw_goal(self):
        return ["add-goal", REPO, T, "--id", "G1", "--title", "x", "--risk", "Low",
                "--proof", "p", "--owner", "implementation-engineer"]

    def test_add_goal_requires_problem_result_why(self):
        self.init()
        full = {"--problem": "P text", "--result": "R text", "--why": "W text"}
        for missing in full:
            args = self.raw_goal()
            for k, v in full.items():
                if k != missing:
                    args += [k, v]
            self.refused(*args, contains=missing.lstrip("-"))
        args = self.raw_goal() + ["--problem", "  ", "--result", "R", "--why", "W"]
        self.refused(*args, contains="problem")

    def test_contract_shows_problem_result_why_not_tbd(self):
        self.init()
        self.add_goal("G1")
        text = (self.tdir / "G1.md").read_text(encoding="utf-8")
        self.assertIn("Retry fails", text)
        self.assertIn("Retry holds", text)
        self.assertIn("Nightly backups matter", text)
        self.assertNotRegex(text, r"(Problem|Result|Why it matters)\s+TBD")

    def test_evidence_by_recorded_and_shown_in_status(self):
        self.init()
        self.add_goal("G1")
        f = self.make_evidence_file()
        self.ok("evidence", REPO, T, "G1", "--proof", "1", "--file", f, "--result", "pass",
                "--by", "implementation-engineer")
        self.assertEqual(self.data()["goals"]["G1"]["evidence"][0]["by"], "implementation-engineer")
        self.assertIn("implementation-engineer", self.ok("status", REPO, T))

    def test_evidence_without_by_defaults_unknown(self):
        self.init()
        self.add_goal("G1")
        self.ok("evidence", REPO, T, "G1", "--proof", "1", "--file", self.make_evidence_file(),
                "--result", "pass")
        self.assertEqual(self.data()["goals"]["G1"]["evidence"][0]["by"], "unknown")

    def test_commit_by_recorded_and_defaults_unknown(self):
        self.init()
        self.add_goal("G1")
        self.ok("commit", REPO, T, "G1", "abc1234", "--by", "fiqbal")
        self.ok("commit", REPO, T, "G1", "def5678")
        g = self.data()["goals"]["G1"]
        self.assertEqual(g["commits"], ["abc1234", "def5678"])
        self.assertEqual(g["commit_by"], {"abc1234": "fiqbal", "def5678": "unknown"})

    def test_route_reason_stored_shown_and_in_scorecard(self):
        self.init()
        out = self.ok("route", REPO, T, "--agent", "goal-planner", "--expected", "m1",
                      "--reported", "m2", "--reason", "fable unavailable")
        self.assertIn("SUBSTITUTION", out)
        self.assertIn("fable unavailable", out)
        self.assertEqual(self.data()["routing"][0]["reason"], "fable unavailable")
        self.assertIn("fable unavailable", (self.tdir / "ledger.md").read_text(encoding="utf-8"))
        sc = self.ok("scorecard", REPO, T)
        self.assertIn("goal-planner", sc)
        self.assertIn("fable unavailable", sc)

    def test_deviation_requires_approver(self):
        self.init()
        self.add_goal("G1")
        self.refused("deviation", REPO, T, "G1", "--text", "used X instead")

    def test_deviation_recorded_and_shown_everywhere(self):
        self.init()
        self.add_goal("G1")
        self.ok("deviation", REPO, T, "G1", "--text", "used X instead of Y", "--approved-by", "fiqbal")
        dev = self.data()["goals"]["G1"]["deviations"][0]
        self.assertEqual(dev["text"], "used X instead of Y")
        self.assertEqual(dev["approved_by"], "fiqbal")
        self.assertRegex(dev["date"], r"^\d{4}-\d{2}-\d{2}$")
        self.assertIn("used X instead of Y", (self.tdir / "G1.md").read_text(encoding="utf-8"))
        self.assertIn("used X instead of Y", (self.tdir / "ledger.md").read_text(encoding="utf-8"))
        self.assertIn("used X instead of Y", self.ok("status", REPO, T))
        self.assertRegex(self.ok("scorecard", REPO, T), r"(?i)deviations\D+1")

    def test_deviation_unknown_goal_refused(self):
        self.init()
        self.refused("deviation", REPO, T, "G9", "--text", "t", "--approved-by", "x")

    def test_scorecard_evidence_by_producer(self):
        self.init()
        self.add_goal("G1")
        for by in ("engineer", "engineer", "fiqbal"):
            self.ok("evidence", REPO, T, "G1", "--proof", "1", "--file", self.make_evidence_file(),
                    "--result", "pass", "--by", by)
        sc = self.ok("scorecard", REPO, T)
        self.assertRegex(sc, r"engineer\D+2")
        self.assertRegex(sc, r"fiqbal\D+1")

    def test_old_format_ledger_loads_and_accepts_new_commands(self):
        d = self.tdir
        (d / "evidence").mkdir(parents=True)
        old = {
            "repo": REPO, "ticket": T, "outcome": "Old", "created": "2026-01-01T00:00:00+00:00",
            "ticket_state": "CLEAR",
            "clarity": {"verdict": "CLEAR", "reason": "r", "rounds": 0},
            "plan": {"version": 1, "approved_by": "fiqbal", "approved_date": "2026-01-01"},
            "assumptions": [],
            "goals": {"G1": {
                "title": "Old goal", "depends": [], "risk": "Low", "proof": ["a", "b"],
                "files": [], "owner": "e", "out_of_scope": "", "regression": [],
                "state": "READY", "commits": ["abc"], "evidence": [
                    {"proof": 1, "file": "evidence/G1-p1-1.txt", "result": "pass", "time": "t"}],
                "remediations": 0, "reason": None, "last_checkpoint": "t"}},
            "routing": [{"time": "t", "agent": "a", "expected": "m1", "reported": "m2",
                         "substitution": True}],
            "next_action": "", "stops": 0, "approvals": 1, "questions_answered": 0,
            "acceptance_rejections": [], "audit": [],
        }
        (d / "ledger.json").write_text(json.dumps(old), encoding="utf-8")
        self.assertIn("Old goal", self.ok("status", REPO, T))
        sc = self.ok("scorecard", REPO, T)
        self.assertIn("unknown", sc)
        self.ok("evidence", REPO, T, "G1", "--proof", "2", "--file", self.make_evidence_file(),
                "--result", "pass", "--by", "someone")
        self.ok("deviation", REPO, T, "G1", "--text", "changed", "--approved-by", "fiqbal")
        self.ok("commit", REPO, T, "G1", "zzz", "--by", "fiqbal")
        self.ok("route", REPO, T, "--agent", "a", "--expected", "x", "--reported", "y")
        self.assertIn("changed", self.ok("status", REPO, T))
        self.assertIn("G1", (d / "G1.md").read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main()
