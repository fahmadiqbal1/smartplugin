"""Tests for scripts/ledger.py. Run: python -m unittest discover -s tests -v

Domain tests call the real CLI handler; startup tests retain real processes. Each test has an isolated state root.
"""
import contextlib
import importlib.util
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "ledger.py"
REPO = "example-repo"
T = "PROJ-123"
PRW = ["--problem", "Retry fails", "--result", "Retry holds", "--why", "Nightly backups matter"]
REV_A, REV_B, REV_C = "aaaaaaa1", "bbbbbbb2", "ccccccc3"
CMD = "python -m pytest -q"
EV = ["--revision", REV_A, "--command", CMD]


class LedgerCase(unittest.TestCase):
    process_cli = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.state = self.tmp / "state"
        self.env = dict(os.environ, FAHMAD_PIPELINE_STATE=str(self.state))
        self.tdir = self.state / REPO / T
        if not self.process_cli:
            spec = importlib.util.spec_from_file_location("ledger_cli_under_test", SCRIPT)
            self.tool = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(self.tool)

    def run_cli(self, *args):
        if self.process_cli:
            p = subprocess.run([sys.executable, str(SCRIPT), *args], capture_output=True, text=True,
                               env=self.env, encoding="utf-8")
            return p.returncode, p.stdout + p.stderr
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = self.tool.main([os.fsdecode(arg) for arg in args])
            except SystemExit as error:
                code = error.code or 0
        return code, out.getvalue() + err.getvalue()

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
        self.ok("plan-approved", REPO, T, "--version", "1", "--approved-by", "alice")

    def to_verifying(self, gid="G1"):
        self.approve_plan()
        self.ok("move", REPO, T, gid, "IN_PROGRESS")
        self.ok("move", REPO, T, gid, "VERIFYING")

    def make_evidence_file(self, name="out.txt", text="OK"):
        f = self.tmp / name
        f.write_text(text, encoding="utf-8")
        return str(f)

    def evidence(self, gid, idx, result="pass", rev=REV_A):
        f = self.make_evidence_file(f"e{idx}{result}.txt", f"{result} output")
        self.ok("evidence", REPO, T, gid, "--proof", str(idx), "--file", f, "--result", result,
                "--revision", rev, "--command", CMD)

    def verify(self, gid="G1", rev=REV_A):
        self.ok("move", REPO, T, gid, "VERIFIED", "--revision", rev)


class TestInit(LedgerCase):
    process_cli = True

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
        self.refused("status", REPO, "PROJ-999", contains="not initialised")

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
        self.ok("assume", REPO, T, "--text", "use 3 retries", "--approved-by", "alice")
        a = self.data()["assumptions"][0]
        self.assertEqual((a["text"], a["approved_by"]), ("use 3 retries", "alice"))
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
        self.assertEqual(d["plan"]["approved_by"], "alice")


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
        self.verify("G1")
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
        self.refused("move", REPO, T, "G1", "VERIFIED", "--revision", REV_A, contains="evidence")
        self.assertEqual(self.goal_state("G1"), "VERIFYING")

    def test_verified_with_one_proof_line_lacking_evidence_refused(self):
        self.init()
        self.add_goal("G1")  # two proof lines
        self.to_verifying()
        self.evidence("G1", 1)
        self.refused("move", REPO, T, "G1", "VERIFIED", "--revision", REV_A, contains="proof 2")

    def test_verified_with_failed_evidence_refused(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.evidence("G1", 1)
        self.evidence("G1", 2, "fail")
        self.refused("move", REPO, T, "G1", "VERIFIED", "--revision", REV_A, contains="fail")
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
        self.verify("G1")
        self.assertEqual(self.goal_state("G1"), "VERIFIED")

    def test_verified_with_all_proof_lines_passing(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.evidence("G1", 1)
        self.evidence("G1", 2)
        self.verify("G1")
        self.assertEqual(self.goal_state("G1"), "VERIFIED")
        text = (self.tdir / "G1.md").read_text(encoding="utf-8")
        self.assertIn("VERIFIED", text)
        self.assertIn(f"verified at {REV_A}", text)
        self.assertEqual(self.data()["goals"]["G1"]["verified_revision"], REV_A)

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
        self.refused("move", REPO, T, "G1", "DEFERRED", "--approved-by", "alice", contains="reason")

    def test_deferred_with_reason_and_approver(self):
        self.init()
        self.add_goal("G1")
        self.ok("move", REPO, T, "G1", "DEFERRED", "--reason", "next sprint", "--approved-by", "alice")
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
        self.refused("evidence", REPO, T, "G1", "--proof", "3", "--file", f, "--result", "pass", *EV,
                     contains="out of range")

    def test_missing_file_refused(self):
        self.init()
        self.add_goal("G1")
        self.refused("evidence", REPO, T, "G1", "--proof", "1", "--file",
                     str(self.tmp / "nope.txt"), "--result", "pass", *EV, contains="not found")

    def test_unknown_goal_refused(self):
        self.init()
        f = self.make_evidence_file()
        self.refused("evidence", REPO, T, "G1", "--proof", "1", "--file", f, "--result", "pass", *EV)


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
        self.refused("move", REPO, T, "G1", "VERIFIED", "--revision", REV_A)  # missing evidence at acceptance
        self.ok("move", REPO, T, "G1", "IN_PROGRESS", "--reason", "fix")
        self.ok("move", REPO, T, "G1", "VERIFYING")
        self.evidence("G1", 1)
        self.evidence("G1", 2)
        self.verify("G1")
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
        self.ok("evidence", REPO, T, "G1", "--proof", "1", "--file", f, "--result", "pass", *EV,
                "--by", "implementation-engineer")
        self.assertEqual(self.data()["goals"]["G1"]["evidence"][0]["by"], "implementation-engineer")
        self.assertIn("implementation-engineer", self.ok("status", REPO, T))

    def test_evidence_without_by_defaults_unknown(self):
        self.init()
        self.add_goal("G1")
        self.ok("evidence", REPO, T, "G1", "--proof", "1", "--file", self.make_evidence_file(),
                "--result", "pass", *EV)
        self.assertEqual(self.data()["goals"]["G1"]["evidence"][0]["by"], "unknown")

    def test_commit_by_recorded_and_defaults_unknown(self):
        self.init()
        self.add_goal("G1")
        self.ok("commit", REPO, T, "G1", "abc1234", "--by", "alice")
        self.ok("commit", REPO, T, "G1", "def5678")
        g = self.data()["goals"]["G1"]
        self.assertEqual(g["commits"], ["abc1234", "def5678"])
        self.assertEqual(g["commit_by"], {"abc1234": "alice", "def5678": "unknown"})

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
        self.ok("deviation", REPO, T, "G1", "--text", "used X instead of Y", "--approved-by", "alice")
        dev = self.data()["goals"]["G1"]["deviations"][0]
        self.assertEqual(dev["text"], "used X instead of Y")
        self.assertEqual(dev["approved_by"], "alice")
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
        for by in ("engineer", "engineer", "alice"):
            self.ok("evidence", REPO, T, "G1", "--proof", "1", "--file", self.make_evidence_file(),
                    "--result", "pass", *EV, "--by", by)
        sc = self.ok("scorecard", REPO, T)
        self.assertRegex(sc, r"engineer\D+2")
        self.assertRegex(sc, r"alice\D+1")

    def test_old_format_ledger_loads_and_accepts_new_commands(self):
        d = self.tdir
        (d / "evidence").mkdir(parents=True)
        old = {
            "repo": REPO, "ticket": T, "outcome": "Old", "created": "2026-01-01T00:00:00+00:00",
            "ticket_state": "CLEAR",
            "clarity": {"verdict": "CLEAR", "reason": "r", "rounds": 0},
            "plan": {"version": 1, "approved_by": "alice", "approved_date": "2026-01-01"},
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
                "--result", "pass", *EV, "--by", "someone")
        ev = json.loads((d / "ledger.json").read_text(encoding="utf-8"))["goals"]["G1"]["evidence"]
        self.assertEqual(ev[1]["revision"], REV_A)
        self.assertNotIn("revision", ev[0])  # the historical entry stays unbound
        self.ok("deviation", REPO, T, "G1", "--text", "changed", "--approved-by", "alice")
        self.ok("commit", REPO, T, "G1", "zzz", "--by", "alice")
        self.ok("route", REPO, T, "--agent", "a", "--expected", "x", "--reported", "y")
        self.assertIn("changed", self.ok("status", REPO, T))
        self.assertIn("G1", (d / "G1.md").read_text(encoding="utf-8"))


BASE = "dddddddd"
MERGE1, MERGE2, MAIN = "eeeeeee1", "eeeeeee2", "fffffff1"
BRANCH = "feat/proj-123-retry"


class DeliveryCase(LedgerCase):
    """Helpers for the PR slice, review, finding and completion tests (all synthetic, no Git or network)."""

    def prove(self, gid="G1", rev=REV_A, proofs=1):
        if not self.data()["plan"]["approved_by"]:
            self.approve_plan()
        self.ok("move", REPO, T, gid, "IN_PROGRESS")
        self.ok("move", REPO, T, gid, "VERIFYING")
        for i in range(1, proofs + 1):
            self.evidence(gid, i, rev=rev)
        self.verify(gid, rev)

    def record_integration(self, autoclose="off"):
        self.ok("linear-integration", REPO, T, "--autoclose", autoclose, "--checked-by", "alice",
                "--evidence", self.make_evidence_file("linear.txt", "checked by reading the workspace settings"))

    def open_slice(self, sid="P1", goals="G1", pr=1, head=REV_A):
        if not self.data().get("linear_integration"):
            self.record_integration()
        if sid not in self.data().get("slices", {}):
            self.ok("add-slice", REPO, T, "--id", sid, "--title", f"Slice {sid}", "--goals", goals)
        self.ok("slice-pr", REPO, T, sid, "--pr", str(pr), "--branch", BRANCH, "--head", head,
                "--base", BASE, "--ticket-ref", "linking")

    def review(self, frm, to, reviewer="r1", result="pass", sid="P1"):
        self.ok("slice-review", REPO, T, sid, "--from", frm, "--to", to, "--reviewer", reviewer,
                "--result", result, "--evidence", self.make_evidence_file(f"rv-{reviewer}.txt", result))

    def merge(self, sid, sha):
        self.ok("slice-merged", REPO, T, sid, "--merge-sha", sha,
                "--evidence", self.make_evidence_file("merge.txt", "merge read back from the server"))

    def integrated(self, includes, result="pass"):
        args = ["integrated", REPO, T, "--revision", MAIN, "--command", CMD, "--result", result,
                "--evidence", self.make_evidence_file("integrated.txt", result)]
        for sha in includes:
            args += ["--includes", sha]
        self.ok(*args)

    def one_slice_feature_until_integrated(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.prove("G1")
        self.open_slice()
        self.review(BASE, REV_A)
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])

    def slice_ready_at_head_a(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.prove("G1")
        self.open_slice()


class TestEvidenceIsBoundToItsRun(DeliveryCase):
    def test_another_goals_proof_cannot_be_borrowed_at_another_revision(self):
        # The reproduced gap: G2 was never tested, yet "reuse + a typed reason" verified it.
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.add_goal("G2", proofs=("p1",))
        self.approve_plan()
        for gid in ("G1", "G2"):
            self.ok("move", REPO, T, gid, "IN_PROGRESS")
            self.ok("move", REPO, T, gid, "VERIFYING")
        self.evidence("G1", 1, rev=REV_A)
        self.refused("evidence", REPO, T, "G2", "--proof", "1", "--reuse", "evidence/G1-p1-1.txt",
                     "--revision", REV_B, "--reason", "claim unchanged", contains="another goal")
        self.assertEqual(self.data()["goals"]["G2"]["evidence"], [])
        self.refused("move", REPO, T, "G2", "VERIFIED", "--revision", REV_B, contains="no evidence")
        self.assertEqual(self.goal_state("G2"), "VERIFYING")

    def test_same_goal_proof_cannot_be_carried_to_another_revision(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.evidence("G1", 1, rev=REV_A)
        self.refused("evidence", REPO, T, "G1", "--proof", "2", "--reuse", "evidence/G1-p1-1.txt",
                     "--revision", REV_B, "--reason", "nothing relevant changed", contains="differs")
        self.assertEqual([e["proof"] for e in self.data()["goals"]["G1"]["evidence"]], [1])
        self.evidence("G1", 2, rev=REV_A)
        self.refused("move", REPO, T, "G1", "VERIFIED", "--revision", REV_B, contains="proof 1")

    def test_one_run_may_cover_a_second_proof_line_of_the_same_goal_at_its_own_revision(self):
        self.init()
        self.add_goal("G1")  # two proof lines, one pytest run proves both
        self.to_verifying()
        self.evidence("G1", 1, rev=REV_A)
        self.refused("evidence", REPO, T, "G1", "--proof", "2", "--reuse", "evidence/G1-p1-1.txt",
                     contains="reason")
        self.ok("evidence", REPO, T, "G1", "--proof", "2", "--reuse", "evidence/G1-p1-1.txt",
                "--reason", "the one pytest run covers the regression line too")
        entry = self.data()["goals"]["G1"]["evidence"][1]
        self.assertEqual((entry["revision"], entry["command"], entry["reused_from"]),
                         (REV_A, CMD, "evidence/G1-p1-1.txt"))
        self.verify("G1", REV_A)
        self.assertEqual(self.goal_state("G1"), "VERIFIED")

    def test_failing_run_cannot_be_reused(self):
        self.init()
        self.add_goal("G1")
        self.to_verifying()
        self.evidence("G1", 1, "fail", rev=REV_A)
        self.refused("evidence", REPO, T, "G1", "--proof", "2", "--reuse", "evidence/G1-p1-1.txt",
                     "--reason", "same run", contains="fail")

    def test_new_evidence_needs_revision_and_command(self):
        self.init()
        self.add_goal("G1")
        f = self.make_evidence_file()
        code, _ = self.run_cli("evidence", REPO, T, "G1", "--proof", "1", "--file", f, "--result", "pass")
        self.assertEqual(code, 3)
        self.refused("evidence", REPO, T, "G1", "--proof", "1", "--file", f, "--result", "pass",
                     "--revision", REV_A, "--command", "  ", contains="--command")


class TestReviewBeforeThePullRequest(DeliveryCase):
    """A review of the LOCAL head is recorded before any PR exists (no fake PR) and validated against the PR head."""

    def local_slice(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.prove("G1")
        self.record_integration()
        self.ok("add-slice", REPO, T, "--id", "P1", "--title", "Slice P1", "--goals", "G1")

    def test_a_review_of_the_local_range_is_recorded_with_no_pr_and_validated_once_the_pr_names_a_head(self):
        self.local_slice()
        self.review(BASE, REV_A)
        s = self.data()["slices"]["P1"]
        self.assertEqual((s["pr"], s["head"], [(r["from"], r["to"], r["result"]) for r in s["reviews"]]),
                         (None, None, [(BASE, REV_A, "pass")]))
        self.refused("slice-check", REPO, T, "P1", contains="no PR recorded")  # a review is not a PR
        self.open_slice()  # the PR is opened at the reviewed head: the earlier review now covers it
        self.assertIn("READY", self.ok("slice-check", REPO, T, "P1"))

    def test_a_review_recorded_before_the_pr_never_covers_a_head_it_did_not_review(self):
        self.local_slice()
        self.review(BASE, REV_A)
        self.evidence("G1", 1, rev=REV_B)  # the goal is proved at the new head too, so only the review is missing
        self.open_slice(head=REV_B)
        self.refused("slice-check", REPO, T, "P1", contains="no passing review chain covers base")
        self.review(REV_A, REV_B)  # an incremental review that chains from the reviewed head
        self.assertIn("READY", self.ok("slice-check", REPO, T, "P1"))

    def test_a_failing_local_review_of_the_head_is_not_hidden_by_a_pass_of_another_reviewer(self):
        self.local_slice()
        self.review(BASE, REV_A, reviewer="r1")
        self.review(BASE, REV_A, reviewer="r2", result="fail")
        self.open_slice()
        self.refused("slice-check", REPO, T, "P1", contains="by r2 is fail")

    def test_a_review_of_an_unknown_slice_is_still_refused(self):
        self.local_slice()
        self.refused("slice-review", REPO, T, "P9", "--from", BASE, "--to", REV_A, "--reviewer", "r1", "--result", "pass",
                     "--evidence", self.make_evidence_file("rv.txt"), contains="unknown PR slice")


class TestTicketReference(DeliveryCase):
    def one_slice(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.ok("add-slice", REPO, T, "--id", "P1", "--title", "Only slice", "--goals", "G1")

    def pr(self, ref="linking", branch=BRANCH):
        return ("slice-pr", REPO, T, "P1", "--pr", "1", "--branch", branch, "--head", REV_A,
                "--base", BASE, "--ticket-ref", ref)

    def test_closing_reference_is_refused_even_for_the_only_slice(self):
        # The reproduced gap: the last (here the only) PR was allowed to close the ticket early.
        self.one_slice()
        self.record_integration("off")
        out = self.refused(*self.pr("closing"), contains="closing")
        self.assertIn("integrated acceptance", out)
        s = self.data()["slices"]["P1"]
        self.assertEqual((s["state"], s["pr"]), ("PLANNED", None))

    def test_linking_pr_needs_the_verified_integration_behaviour_and_never_advises_hiding_the_key(self):
        self.one_slice()
        out = self.refused(*self.pr("linking"), contains="Never strip the ticket key")
        self.assertNotIn("keep the ticket key out", out)
        self.assertEqual(self.data()["slices"]["P1"]["pr"], None)
        for unsafe in ("any-linked", "unknown"):
            self.record_integration(unsafe)
            self.refused(*self.pr("linking"), contains=unsafe)
        self.record_integration("closing-words")
        self.ok(*self.pr("linking"))
        self.assertEqual(self.data()["slices"]["P1"]["ticket_ref"], "linking")

    def test_no_reference_is_accepted_without_the_key_in_the_branch(self):
        self.one_slice()
        self.ok(*self.pr("none", branch="feat/retry-nightly"))
        self.refused("slice-pr", REPO, T, "P1", "--pr", "1", "--branch", BRANCH, "--head", REV_B,
                     "--base", BASE, "--ticket-ref", "none", contains="Linear may close")


class TestReviewCoverage(DeliveryCase):
    def test_a_new_head_makes_the_earlier_review_stale(self):
        self.slice_ready_at_head_a()
        self.review(BASE, REV_A)
        self.assertEqual(self.ok("slice-check", REPO, T, "P1").strip(), "READY")
        self.ok("slice-pr", REPO, T, "P1", "--pr", "1", "--branch", BRANCH, "--head", REV_B,
                "--base", BASE, "--ticket-ref", "linking")
        self.assertEqual(self.data()["slices"]["P1"]["head_history"][0]["head"], REV_A)
        self.refused("slice-check", REPO, T, "P1", contains="no passing review")
        self.assertIn("reviewed through head: no", self.ok("status", REPO, T))
        self.review(REV_A, REV_B)
        self.refused("slice-check", REPO, T, "P1", contains="not at this head")  # the goal proof is stale too
        self.evidence("G1", 1, rev=REV_B)
        self.assertEqual(self.ok("slice-check", REPO, T, "P1").strip(), "READY")

    def test_a_review_chain_with_a_gap_does_not_cover_the_head(self):
        self.slice_ready_at_head_a()
        self.ok("slice-pr", REPO, T, "P1", "--pr", "1", "--branch", BRANCH, "--head", REV_B,
                "--base", BASE, "--ticket-ref", "linking")
        self.evidence("G1", 1, rev=REV_B)
        self.review(REV_A, REV_B)  # starts at a commit nobody reviewed from the base
        self.refused("slice-check", REPO, T, "P1", contains="no passing review")

    def test_a_failing_review_is_not_erased_by_another_reviewers_pass(self):
        self.slice_ready_at_head_a()
        self.review(BASE, REV_A, "r1", "fail")
        self.review(BASE, REV_A, "r2", "pass")
        self.refused("slice-check", REPO, T, "P1", "--require-reviewer", "r1",
                     contains="no passing review by r1")
        out = self.refused("slice-check", REPO, T, "P1", contains="by r1 is fail")
        self.assertIn("does not replace it", out)
        self.assertIn("reviewed through head: no", self.ok("status", REPO, T))
        self.review(BASE, REV_A, "r1", "pass")  # the same reviewer may later pass the same head
        self.ok("slice-check", REPO, T, "P1", "--require-reviewer", "r1", "--require-reviewer", "r2")

    def test_a_later_incomplete_review_withdraws_the_same_reviewers_earlier_pass(self):
        self.slice_ready_at_head_a()
        self.review(BASE, REV_A, "r1", "pass")
        self.review(BASE, REV_A, "r2", "pass")
        self.ok("slice-check", REPO, T, "P1", "--require-reviewer", "r1", "--require-reviewer", "r2")
        self.review(BASE, REV_A, "r1", "incomplete")  # the re-run errored or was skipped
        self.refused("slice-check", REPO, T, "P1", "--require-reviewer", "r1", contains="by r1")
        self.refused("slice-check", REPO, T, "P1", contains="r1 is incomplete")
        self.assertIn("reviewed through head: no", self.ok("status", REPO, T))


class TestFeatureCompletion(DeliveryCase):
    def test_one_merged_pr_of_two_is_partial_progress(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.add_goal("G2", proofs=("p1",))
        self.prove("G1")
        self.prove("G2")
        self.open_slice("P1", "G1", 1)
        self.open_slice("P2", "G2", 2)
        self.review(BASE, REV_A, sid="P1")
        self.review(BASE, REV_A, sid="P2")
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])
        self.refused("complete", REPO, T, contains="P2 is OPEN, not MERGED")
        self.assertIn("Feature: open (1/2 PR slices merged)", self.ok("status", REPO, T))
        self.merge("P2", MERGE2)
        self.refused("complete", REPO, T, contains="does not include P2")  # acceptance predates the second merge
        self.integrated([MERGE1, MERGE2], "fail")
        self.refused("complete", REPO, T, contains="is fail")
        self.integrated([MERGE1, MERGE2])
        self.ok("complete", REPO, T)
        self.assertEqual(self.data()["ticket_state"], "COMPLETE")

    def test_integrated_acceptance_is_required(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.prove("G1")
        self.open_slice()
        self.merge("P1", MERGE1)
        self.refused("complete", REPO, T, contains="no integrated acceptance")

    def test_a_minor_finding_stays_in_the_feature_and_blocks_completion_until_fixed(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.prove("G1")
        self.open_slice()
        self.review(BASE, REV_A)
        out = self.ok("finding", REPO, T, "--id", "F1", "--severity", "nit", "--slice", "P1",
                      "--summary", "error message has a typo", "--source", "review r1")
        self.assertIn("never moved to a new ticket", out)
        self.refused("slice-check", REPO, T, "P1", contains="open finding F1")
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])
        self.refused("complete", REPO, T, contains="F1")
        proof = self.make_evidence_file("fix.txt", "typo test passes")
        self.refused("finding-close", REPO, T, "F1", "--as", "unrelated", "--reason", "not ours",
                     contains="evidence")
        self.refused("finding-close", REPO, T, "F1", "--as", "fixed", "--reason", "fixed",
                     "--evidence", proof, contains="--revision")
        self.refused("complete", REPO, T, contains="F1")
        self.ok("finding-close", REPO, T, "F1", "--as", "fixed", "--reason", "typo corrected",
                "--revision", REV_B, "--evidence", proof)
        # Resolved text is not delivery: REV_B was never merged or named by any acceptance, so completion
        # stays refused (the unsafe success this test used to assert).
        self.refused("complete", REPO, T, contains="fix for finding F1")
        self.assertNotEqual(self.data()["ticket_state"], "COMPLETE")
        self.assertEqual(sorted(p.name for p in (self.state / REPO).iterdir()), [T])  # no other ticket

    def test_an_unmerged_fix_is_refused_even_with_an_old_passing_receipt(self):
        self.one_slice_feature_until_integrated()  # the receipt names only MERGE1
        self.ok("finding", REPO, T, "--id", "F1", "--severity", "nit", "--slice", "P1",
                "--summary", "typo", "--source", "review r1")
        self.ok("finding-close", REPO, T, "F1", "--as", "fixed", "--reason", "typo corrected",
                "--revision", REV_B, "--evidence", self.make_evidence_file("fix.txt", "typo test passes"))
        out = self.refused("complete", REPO, T, contains="fix for finding F1 (bbbbbbb2)")
        self.assertIn("new integrated acceptance", out)
        self.integrated([MERGE1], "pass")  # a refreshed receipt that still omits the fix does not help
        self.refused("complete", REPO, T, contains="fix for finding F1")
        self.assertNotEqual(self.data()["ticket_state"], "COMPLETE")

    def test_a_delivered_fix_under_the_same_feature_completes_after_a_new_acceptance_names_it(self):
        self.init()
        self.add_goal("G1", proofs=("p1",))
        self.prove("G1")
        self.open_slice()
        self.review(BASE, REV_A)
        self.ok("finding", REPO, T, "--id", "F1", "--severity", "nit", "--slice", "P1",
                "--summary", "error message has a typo", "--source", "review r1")
        # the correction is pushed to the same PR (same slice, same ticket), re-proved and re-reviewed
        self.ok("slice-pr", REPO, T, "P1", "--pr", "1", "--branch", BRANCH, "--head", REV_B,
                "--base", BASE, "--ticket-ref", "linking")
        self.evidence("G1", 1, rev=REV_B)
        self.review(REV_A, REV_B)
        self.ok("finding-close", REPO, T, "F1", "--as", "fixed", "--reason", "typo corrected",
                "--revision", REV_B, "--evidence", self.make_evidence_file("fix.txt", "typo test passes"))
        self.assertEqual(self.ok("slice-check", REPO, T, "P1").strip(), "READY")
        self.merge("P1", MERGE1)
        self.refused("complete", REPO, T, contains="no integrated acceptance")
        self.integrated([MERGE1, REV_B])
        self.ok("complete", REPO, T)
        self.assertEqual(self.data()["ticket_state"], "COMPLETE")
        self.assertEqual(sorted(p.name for p in (self.state / REPO).iterdir()), [T])

    def test_a_later_fix_makes_the_earlier_acceptance_stale(self):
        self.one_slice_feature_until_integrated()
        proof = self.make_evidence_file("fix.txt", "fix test passes")
        for fid, rev in (("F1", REV_B), ("F2", REV_C)):
            self.ok("finding", REPO, T, "--id", fid, "--severity", "optional", "--summary", f"issue {fid}",
                    "--source", "review r1")
            self.ok("finding-close", REPO, T, fid, "--as", "fixed", "--reason", "fixed", "--revision", rev,
                    "--evidence", proof)
        self.integrated([MERGE1, REV_B])
        self.refused("complete", REPO, T, contains="fix for finding F2")
        self.integrated([MERGE1, REV_B, REV_C.upper()])  # a sha is compared case-insensitively
        self.ok("complete", REPO, T)

    def test_a_fixed_finding_without_a_fix_revision_never_passes_until_bound_to_one(self):
        self.one_slice_feature_until_integrated()
        d = self.data()
        d["findings"] = {"F1": {"severity": "nit", "summary": "old", "source": "older record", "slice": None,
                                "status": "closed", "created": "t",
                                "closed": {"as": "fixed", "reason": "done", "revision": None,
                                           "evidence": None, "time": "t"}}}
        (self.tdir / "ledger.json").write_text(json.dumps(d), encoding="utf-8")
        self.refused("complete", REPO, T, contains="without a fix revision")
        self.refused("finding-close", REPO, T, "F1", "--as", "rejected", "--reason", "x",
                     "--evidence", self.make_evidence_file("x.txt", "x"), contains="already closed")
        self.ok("finding-close", REPO, T, "F1", "--as", "fixed", "--reason", "bound to its commit",
                "--revision", REV_B, "--evidence", self.make_evidence_file("fix.txt", "fix test passes"))
        self.assertIn("replaces", self.data()["findings"]["F1"]["closed"])
        self.refused("complete", REPO, T, contains="fix for finding F1")
        self.integrated([MERGE1, REV_B])
        self.ok("complete", REPO, T)
        self.refused("finding-close", REPO, T, "F1", "--as", "fixed", "--reason", "again", "--revision", REV_C,
                     "--evidence", self.make_evidence_file("y.txt", "y"), contains="COMPLETE")

    def test_a_false_positive_is_rejected_only_with_evidence(self):
        self.one_slice_feature_until_integrated()
        self.ok("finding", REPO, T, "--id", "F1", "--severity", "required", "--summary", "claims a race",
                "--source", "review r2")
        self.refused("finding-close", REPO, T, "F1", "--as", "rejected", "--reason", "no race", contains="evidence")
        self.ok("finding-close", REPO, T, "F1", "--as", "rejected", "--reason", "single writer, see test",
                "--evidence", self.make_evidence_file("why.txt", "the lock is held by one writer"))
        self.ok("complete", REPO, T)

    def test_a_complete_feature_is_frozen_until_reopened_on_the_record(self):
        self.one_slice_feature_until_integrated()
        self.ok("complete", REPO, T)
        self.refused("reopen", REPO, T, "--reason", "x", "--approved-by", " ", contains="approved-by")
        for args in (
            ("add-goal", "--id", "G2", "--title", "x", "--risk", "Low", "--proof", "p", "--owner", "e", *PRW),
            ("add-slice", "--id", "P2", "--title", "x", "--goals", "G1"),
            ("slice-pr", "P1", "--pr", "1", "--branch", BRANCH, "--head", REV_B, "--base", BASE,
             "--ticket-ref", "linking"),
            ("finding", "--id", "F1", "--severity", "nit", "--summary", "s", "--source", "s"),
            ("integrated", "--revision", MAIN, "--command", CMD, "--result", "fail",
             "--evidence", self.make_evidence_file()),
            ("clarity", "--verdict", "CLEAR", "--reason", "r"),
            ("evidence", "G1", "--proof", "1", "--file", self.make_evidence_file(), "--result", "fail", *EV),
        ):
            with self.subTest(command=args[0]):
                self.refused(args[0], REPO, T, *args[1:], contains="COMPLETE")
        self.assertEqual(self.data()["ticket_state"], "COMPLETE")
        self.ok("next", REPO, T, "--action", "owner reviews the release")  # notes stay possible
        self.ok("reopen", REPO, T, "--reason", "a late requirement changed", "--approved-by", "alice")
        d = self.data()
        self.assertEqual((d["ticket_state"], d["reopened"][0]["approved_by"]), ("CLEAR", "alice"))
        self.assertEqual(d["reopened"][0]["completed"]["revision"], MAIN)
        self.add_goal("G2", proofs=("p",))
        self.refused("complete", REPO, T, contains="G2")
        self.refused("reopen", REPO, T, "--reason", "again", "--approved-by", "alice", contains="COMPLETE")


class TestOlderLedgers(DeliveryCase):
    def write_legacy(self, goal_state="VERIFIED", plan_by="alice", plan_basis=None, assumptions=None):
        (self.tdir / "evidence").mkdir(parents=True)
        plan = {"version": 1, "approved_by": plan_by, "approved_date": "2026-01-01"}
        if plan_basis:
            plan["basis"] = plan_basis
        if assumptions is None:  # an agent's own call, stored the old way as if a human approved it
            assumptions = [{"text": "agent chose 3 retries", "approved_by": "orchestrator", "date": "2026-01-01"}]
        old = {
            "repo": REPO, "ticket": T, "outcome": "Old", "created": "2026-01-01T00:00:00+00:00",
            "ticket_state": "CLEAR",
            "clarity": {"verdict": "CLEAR", "reason": "r", "rounds": 0}, "plan": plan,
            "assumptions": assumptions,
            "goals": {"G1": {
                "title": "Old goal", "depends": [], "risk": "Low", "proof": ["a", "b"], "files": [],
                "owner": "e", "out_of_scope": "", "regression": [], "state": goal_state, "commits": ["abc"],
                "evidence": [{"proof": 1, "file": "evidence/G1-p1-1.txt", "result": "pass", "time": "t"}],
                "remediations": 0, "reason": None, "last_checkpoint": "t"}},
            "routing": [], "next_action": "", "stops": 1, "approvals": 1, "questions_answered": 0,
            "acceptance_rejections": [], "audit": [],
        }
        (self.tdir / "ledger.json").write_text(json.dumps(old), encoding="utf-8")

    def test_unbound_historical_proof_loads_and_is_labelled_legacy(self):
        self.write_legacy()
        out = self.ok("status", REPO, T)
        self.assertIn("legacy, unbound", out)
        self.assertIn("0/2", out)  # an unbound pass is not counted as proven
        self.ok("next", REPO, T, "--action", "re-prove G1")
        self.assertIn("older record: approver recorded, not verified",
                      (self.tdir / "ledger.md").read_text(encoding="utf-8"))
        self.assertNotIn("revision", self.data()["goals"]["G1"]["evidence"][0])

    def test_unbound_historical_proof_cannot_satisfy_a_slice_or_completion(self):
        self.write_legacy()
        self.open_slice()
        self.refused("slice-check", REPO, T, "P1", contains="stale evidence")
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])
        self.refused("complete", REPO, T, contains="legacy")
        self.assertEqual(self.data()["ticket_state"], "CLEAR")

    def test_unbound_historical_proof_cannot_be_reused(self):
        self.write_legacy(goal_state="VERIFYING")
        self.refused("evidence", REPO, T, "G1", "--proof", "2", "--reuse", "evidence/G1-p1-1.txt",
                     "--reason", "same run", contains="legacy")

    def test_a_legacy_goal_can_be_reproved_and_then_complete(self):
        self.write_legacy()
        self.ok("move", REPO, T, "G1", "BLOCKED", "--reason", "re-prove: old proof is unbound")
        self.ok("move", REPO, T, "G1", "READY")
        self.ok("move", REPO, T, "G1", "IN_PROGRESS")
        self.ok("move", REPO, T, "G1", "VERIFYING")
        self.evidence("G1", 1)
        self.evidence("G1", 2)
        self.verify("G1")
        self.open_slice()
        self.review(BASE, REV_A)
        self.ok("slice-check", REPO, T, "P1")
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])
        self.ok("complete", REPO, T)

    def test_counters_recorded_before_provenance_are_legacy_not_human_interventions(self):
        self.write_legacy()
        out = self.ok("scorecard", REPO, T)
        self.assertRegex(out, r"Human interventions: 0 ")
        self.assertRegex(out, r"Legacy interventions[^\n]*: 2 ")
        self.ok("assume", REPO, T, "--text", "use 3 retries", "--approved-by", "alice")
        out = self.ok("scorecard", REPO, T)
        self.assertRegex(out, r"Human interventions: 1 ")
        self.assertRegex(out, r"Legacy interventions[^\n]*: 2 ")

    def test_an_older_policy_record_loads_but_grants_no_authority(self):
        self.write_legacy(goal_state="READY", plan_by=None, assumptions=[
            {"text": "standing delivery policy: everything", "kind": "policy", "approved_by": "a model",
             "date": "2026-01-01"}])
        self.refused("move", REPO, T, "G1", "IN_PROGRESS", contains="plan not approved")
        self.ok("next", REPO, T, "--action", "ask the owner")
        self.assertIn("grants no authority", (self.tdir / "ledger.md").read_text(encoding="utf-8"))

    def test_an_older_policy_basis_plan_loads_and_is_shown_as_a_label(self):
        self.write_legacy(goal_state="READY", plan_basis="policy")
        self.ok("next", REPO, T, "--action", "x")
        self.assertIn("not verified authority", (self.tdir / "ledger.md").read_text(encoding="utf-8"))


class TestAuthorityAndInterventions(LedgerCase):
    def test_no_new_policy_record_or_policy_basis_can_be_written(self):
        self.init()
        for args in (("assume", "--text", "standing delivery policy: all", "--kind", "policy",
                      "--approved-by", "model"),
                     ("plan-approved", "--version", "1", "--approved-by", "model", "--basis", "policy")):
            code, _ = self.run_cli(args[0], REPO, T, *args[1:])
            self.assertNotEqual(code, 0, args)
        self.assertEqual(self.data()["assumptions"], [])
        self.assertIsNone(self.data()["plan"]["approved_by"])

    def test_agent_assumptions_are_not_human_interventions(self):
        self.init()
        self.ok("assume", REPO, T, "--text", "retry three times", "--kind", "agent", "--by", "orchestrator")
        d = self.data()
        self.assertEqual((d["approvals"], d["assumptions"][0]["kind"]), (0, "agent"))
        out = self.ok("scorecard", REPO, T)
        self.assertRegex(out, r"Human interventions: 0 ")
        self.assertIn("Agent assumptions (not counted as approvals): 1", out)
        md = (self.tdir / "ledger.md").read_text(encoding="utf-8")
        self.assertLess(md.index("Agent assumptions (not human approvals)"), md.index("retry three times"))
        self.refused("assume", REPO, T, "--text", "x", "--kind", "agent", "--by", "o",
                     "--approved-by", "alice", contains="not a human approval")
        self.refused("assume", REPO, T, "--text", "x", "--kind", "agent", contains="--by")
        self.ok("assume", REPO, T, "--text", "use TLS", "--approved-by", "alice")
        self.assertRegex(self.ok("scorecard", REPO, T), r"Human interventions: 1 ")


class TestNativeReviewCorrections(DeliveryCase):
    def test_requirements_assumption_binds_digest_and_current_passing_evidence(self):
        self.prepared()
        digest = "a" * 64
        self.ok("assume", REPO, T, "--kind", "agent", "--by", "reviewer", "--text", "G1 covers clarified case",
                "--requirements-sha256", digest)
        binding = self.data()["assumptions"][-1]["requirements"]
        self.assertEqual(binding["digest"], digest)
        self.assertEqual(binding["proof"]["G1"]["revision"], REV_A)
        self.evidence("G1", 1, result="fail")
        self.refused("assume", REPO, T, "--kind", "agent", "--by", "reviewer", "--text", "not proved",
                     "--requirements-sha256", digest, contains="current passing acceptance")

    def test_requirements_assessment_preserves_pending_goals_and_uses_only_accepted_revision_evidence(self):
        self.prepared()
        self.add_goal("G2", proofs=("later slice after first merge",))
        self.evidence("G1", 1, result="fail", rev=REV_B)
        self.ok("assume", REPO, T, "--kind", "agent", "--by", "reviewer", "--text", "G1 proved; G2 planned later",
                "--requirements-sha256", "b" * 64)
        binding = self.data()["assumptions"][-1]["requirements"]["proof"]
        self.assertEqual(binding["G2"]["state"], "READY")  # still unstarted; no invented proof
        self.assertNotIn("evidence", binding["G2"])
        self.assertTrue(all(e["revision"] == REV_A and e["result"] == "pass" for e in binding["G1"]["evidence"]))

    def prepared(self, head=REV_A):
        self.init()
        self.add_goal(proofs=("p1",))
        self.prove()
        self.open_slice(head=head)

    def test_policy_label_with_an_approver_is_still_not_plan_approval(self):
        self.init()
        self.add_goal()
        self.approve_plan()
        data = self.data()
        data["plan"]["basis"] = "policy"
        (self.tdir / "ledger.json").write_text(json.dumps(data))
        self.refused("move", REPO, T, "G1", "IN_PROGRESS", contains="plan not approved")

    def test_a_live_pr_cannot_be_counted_as_two_slices(self):
        self.prepared()
        self.add_goal("G2")
        self.ok("add-slice", REPO, T, "--id", "P2", "--title", "Part two", "--goals", "G2")
        args = ("slice-pr", REPO, T, "P2", "--pr", "1", "--branch", BRANCH, "--head", REV_A,
                "--base", BASE, "--ticket-ref", "linking")
        self.refused(*args, contains="another live slice")
        self.ok("slice-drop", REPO, T, "P1", "--reason", "replace")
        self.ok(*args)

    def test_equal_base_and_head_requires_a_real_named_review(self):
        self.init()
        self.add_goal(proofs=("p1",))
        self.prove(rev=BASE)
        self.open_slice(head=BASE)
        self.refused("slice-check", REPO, T, "P1", contains="no passing review")
        self.review(BASE, BASE)
        self.ok("slice-check", REPO, T, "P1")
        self.refused("slice-check", REPO, T, "P1", "--require-reviewer", "never-ran", contains="never-ran")

    def test_old_reuse_cannot_override_a_new_failed_target_run(self):
        self.init()
        self.add_goal()
        self.evidence("G1", 1)
        source = self.data()["goals"]["G1"]["evidence"][0]["file"]
        args = ("evidence", REPO, T, "G1", "--proof", "2", "--reuse", source, "--reason", "same command covers both")
        self.ok(*args)
        self.evidence("G1", 2, "fail")
        self.refused(*args, contains="newer run")
        self.assertEqual(self.data()["goals"]["G1"]["evidence"][-1]["result"], "fail")

    def test_complete_needs_review_even_after_a_confirmed_merge(self):
        self.prepared()
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])
        self.refused("complete", REPO, T, contains="standing passing review")
        self.review(BASE, REV_A)
        self.ok("complete", REPO, T)

    def test_completion_checks_delivered_head_instead_of_historical_verification(self):
        self.prepared(head=REV_B)
        self.review(BASE, REV_B)
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])
        self.refused("complete", REPO, T, contains="delivered slice head")
        self.evidence("G1", 1, "fail", rev=REV_B)
        self.refused("complete", REPO, T, contains="delivered slice head")
        self.evidence("G1", 1, rev=REV_B)
        self.ok("complete", REPO, T)
        self.assertEqual(self.data()["goals"]["G1"]["verified_revision"], REV_A)

    def test_readiness_rechecks_changed_linear_mode(self):
        self.prepared()
        self.review(BASE, REV_A)
        self.ok("slice-check", REPO, T, "P1")
        self.record_integration("any-linked")
        self.refused("slice-check", REPO, T, "P1", contains="integration mode")

    def test_automatic_stops_are_not_human_interventions(self):
        self.init()
        self.add_goal()
        self.ok("move", REPO, T, "G1", "BLOCKED", "--reason", "automatic failure")
        out = self.ok("scorecard", REPO, T)
        self.assertIn("Human interventions: 0", out)
        self.assertIn("Automatic/blocking stops (not counted as human interventions): 1", out)

    def test_non_object_root_is_an_explicit_refusal(self):
        self.init()
        (self.tdir / "ledger.json").write_text("null")
        self.refused("status", REPO, T, contains="not a JSON object")

    def test_standing_plan_tracks_remediation_without_fixed_reasoning_ceiling(self):
        self.init()
        self.add_goal()
        self.ok("plan-approved", REPO, T, "--version", "1", "--approved-by", "owner standing scope",
                "--standing-note", "explicit routine delivery scope")
        self.ok("move", REPO, T, "G1", "IN_PROGRESS")
        for _ in range(3):
            self.ok("move", REPO, T, "G1", "VERIFYING")
            self.ok("move", REPO, T, "G1", "IN_PROGRESS")
        self.assertEqual(self.data()["goals"]["G1"]["remediations"], 3)

    def test_concurrent_complete_cannot_overwrite_a_new_finding(self):
        import importlib.util
        import threading
        import contextlib
        from unittest import mock
        self.prepared()
        self.review(BASE, REV_A)
        self.merge("P1", MERGE1)
        self.integrated([MERGE1])
        spec = importlib.util.spec_from_file_location("ledger_race_fixture", SCRIPT)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
        entered, release, complete_done = threading.Event(), threading.Event(), threading.Event()
        attempting = threading.Event()
        original_lock = module.writer_lock
        @contextlib.contextmanager
        def observed_lock(*args):
            if threading.current_thread().name == "completion":
                attempting.set()
            with original_lock(*args):
                yield
        module.writer_lock = observed_lock
        original = module.WRITERS["finding"]
        def finding(*args):
            entered.set()
            self.assertTrue(release.wait(10), "finding writer was not explicitly released")
            return original(*args)
        module.WRITERS["finding"] = finding
        results = {}
        def run_finding():
            results["finding"] = module.main(["finding", REPO, T, "--id", "F1", "--severity", "required",
                                              "--summary", "concurrent defect", "--source", "native review"])
        def complete():
            try:
                results["complete"] = module.main(["complete", REPO, T])
            finally:
                complete_done.set()
        with mock.patch.dict(os.environ, {"FAHMAD_PIPELINE_STATE": str(self.state)}):
            first = threading.Thread(target=run_finding)
            second = threading.Thread(target=complete, name="completion")
            first.start()
            try:
                self.assertTrue(entered.wait(2))
                second.start()
                self.assertTrue(attempting.wait(2))
                self.assertFalse(complete_done.wait(0.1))
            finally:
                release.set()
                first.join(5)
                if second.ident is not None:
                    second.join(5)
        self.assertEqual(results, {"finding": 0, "complete": 3})
        self.assertIn("F1", self.data()["findings"])
        self.assertNotEqual(self.data()["ticket_state"], "COMPLETE")


if __name__ == "__main__":
    unittest.main()
