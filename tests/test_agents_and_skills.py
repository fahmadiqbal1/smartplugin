"""Checks on the /shape agents and skill files. Run: python3 -m unittest tests.test_agents_and_skills -v

These tests read files. The only subprocesses are `git` (existing files untouched),
`scripts/portfolio.py <subcommand> --help` (every named subcommand exists) and the
recovery fixture, run from a temporary copy with the current interpreter.
"""
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
GATE = ROOT / "agents" / "ticket-gate.md"
SHAPER = ROOT / "agents" / "product-shaper.md"
PLANNER = ROOT / "agents" / "goal-planner.md"
SHAPE = ROOT / "skills" / "shape" / "SKILL.md"
LINK = ROOT / "skills" / "shape" / "product-link.md"
ONBOARD = ROOT / "skills" / "onboard" / "SKILL.md"
ACCEPT = ROOT / "skills" / "accept-milestone" / "SKILL.md"
FIXTURES = ROOT / "tests" / "fixtures"
RECOVERY = FIXTURES / "recovery-app"
PORTFOLIO = ROOT / "scripts" / "portfolio.py"
BASE_COMMIT = "157cda3"

UNTOUCHED = [
    "agents/goal-planner.md", "agents/goal-planner-complex.md",
    "agents/implementation-engineer.md", "agents/documentation-steward.md",
    "agents/orchestrator.md",
    "skills/work", "skills/linear-ticket", "skills/goal-ledger", "skills/start-ticket",
    "skills/sync-branch", "skills/open-pr", "skills/review-branch", "skills/compare-branches",
    "hooks", "settings", "rules", "repos/TEMPLATE.md",
    "scripts/ledger.py", "scripts/model-audit.sh", "scripts/find-python.sh",
    "scripts/detect-base.sh", "scripts/branch-overlap.sh", "scripts/pr-threads.sh",
    "install.sh",
]


def read(path):
    return path.read_text(encoding="utf-8")


def frontmatter(path):
    """Return the frontmatter block as {key: value-text}; values keep their raw text."""
    text = read(path)
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        raise AssertionError("%s has no frontmatter" % path)
    end = None
    for i in range(1, len(lines)):
        if lines[i].strip() == "---":
            end = i
            break
    if end is None:
        raise AssertionError("%s frontmatter is not closed" % path)
    fields = {}
    for line in lines[1:end]:
        m = re.match(r"^([A-Za-z][A-Za-z-]*):\s*(.*)$", line)
        if m:
            fields[m.group(1)] = m.group(2).strip()
    return fields


# Every subcommand the spec defines. `portfolio.py <name>` is always counted; a bare
# backticked name (`approve-batch`) is counted only when it is one of these, so
# ordinary code words in backticks are not picked up.
SPEC_NAMES = {
    "init", "bind", "bound", "check-path", "context", "context-save", "brief",
    "approve-brief", "validate", "clarity", "intent", "approve-intent",
    "destination", "check-destination", "approve-batch", "approval-status",
    "lock", "unlock", "plan-creation", "publish-plan", "begin", "done", "unknown",
    "failed", "reconcile", "resolve", "verify-mechanism", "safe-repeat", "journal",
    "update-check", "written", "findings", "ticket", "head", "checks", "accept",
    "signoff", "operational", "outcome", "state", "block", "unblock", "attempt",
    "next", "run-start", "run-end", "runs", "status",
}


def named_in(path):
    text = read(path)
    found = set(re.findall(r"portfolio\.py[\"']?\s+([a-z][a-z-]*)", text))
    for m in re.finditer(r"`([a-z][a-z-]*)(?=[\s`])", text):
        if m.group(1) in SPEC_NAMES:
            found.add(m.group(1))
    return found


class AgentFiles(unittest.TestCase):
    def test_ticket_gate_tools_are_read_only(self):
        self.assertEqual(frontmatter(GATE).get("tools"), "Read, Grep, Glob")

    def test_product_shaper_tools_are_read_only(self):
        self.assertEqual(frontmatter(SHAPER).get("tools"), "Read, Grep, Glob")

    def test_ticket_gate_uses_planner_questions_verbatim(self):
        lines = [ln for ln in read(PLANNER).splitlines() if ln.startswith("The four questions:")]
        self.assertEqual(len(lines), 1, "goal-planner.md should have one 'The four questions:' line")
        self.assertIn(lines[0], read(GATE).splitlines())

    def test_new_agents_report_their_model(self):
        for path in (GATE, SHAPER):
            with self.subTest(agent=path.name):
                self.assertRegex(read(path), r"(?i)first (report )?line[^\n]*`model: ")


class SkillFiles(unittest.TestCase):
    def test_shape_is_user_invoked_only(self):
        self.assertEqual(frontmatter(SHAPE).get("disable-model-invocation"), "true")

    def test_onboard_and_accept_are_user_invoked_only(self):
        for name, path in (("onboard", ONBOARD), ("accept-milestone", ACCEPT)):
            with self.subTest(skill=name):
                self.assertTrue(path.is_file(), "%s is missing" % path)
                fm = frontmatter(path)
                self.assertEqual(fm.get("name"), name)
                self.assertEqual(fm.get("disable-model-invocation"), "true")
                self.assertTrue(fm.get("description"), "no description")
                self.assertTrue(fm.get("argument-hint"), "no argument-hint")

    def test_product_link_is_not_a_skill(self):
        self.assertTrue(LINK.is_file(), "skills/shape/product-link.md is missing")
        self.assertFalse(read(LINK).lstrip().startswith("---"), "product-link.md must have no frontmatter")
        self.assertFalse((ROOT / "skills" / "product-link").exists())

    def test_skill_commands_exist_in_portfolio(self):
        names = set()
        for path in (SHAPE, LINK, ONBOARD, ACCEPT):
            names |= named_in(path)
        names = sorted(names)
        print("\nportfolio.py subcommands named by the skill files: %s" % ", ".join(names))
        self.assertTrue(names, "no subcommands found")
        self.assertTrue(PORTFOLIO.is_file(), "scripts/portfolio.py does not exist yet")
        failures = []
        for name in names:
            p = subprocess.run([sys.executable, str(PORTFOLIO), name, "--help"],
                               capture_output=True, text=True, encoding="utf-8")
            if p.returncode != 0:
                failures.append("%s (exit %d)" % (name, p.returncode))
        self.assertEqual(failures, [], "subcommands not accepted: %s" % ", ".join(failures))


class RecoveryFixture(unittest.TestCase):
    def test_recovery_fixture_has_one_working_one_broken_one_missing(self):
        with tempfile.TemporaryDirectory() as tmp:
            work = Path(tmp) / "recovery-app"
            shutil.copytree(RECOVERY, work, ignore=shutil.ignore_patterns("__pycache__"))
            p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", ".",
                                "-p", "check_notes.py", "-v"],
                               cwd=str(work), capture_output=True, text=True, encoding="utf-8")
            out = p.stdout + p.stderr
            self.assertRegex(out, r"test_add\w* \([^)]*\) \.\.\. ok", out)
            self.assertRegex(out, r"test_list\w* \([^)]*\) \.\.\. FAIL", out)
            self.assertNotEqual(p.returncode, 0, "the fixture's own checks should fail")
            self.assertNotIn("search", out.lower(), "the fixture must have no test for search")
            source = read(work / "notes.py")
            self.assertNotRegex(source, r"(?i)def\s+\w*search", "notes.py must not implement search")
            env = {"NOTES_FILE": str(Path(tmp) / "n.json")}
            helped = subprocess.run([sys.executable, str(work / "notes.py"), "--help"],
                                    cwd=str(work), capture_output=True, text=True, env=env)
            self.assertNotIn("search", helped.stdout.lower())
            tried = subprocess.run([sys.executable, str(work / "notes.py"), "search", "x"],
                                   cwd=str(work), capture_output=True, text=True, env=env)
            self.assertNotEqual(tried.returncode, 0, "the search command must not exist")

    def test_fixture_is_not_discovered(self):
        self.assertTrue(FIXTURES.is_dir(), "tests/fixtures is missing")
        files = [p for p in FIXTURES.rglob("*") if p.is_file() and "__pycache__" not in p.parts]
        self.assertTrue(files, "no fixture files")
        for p in files:
            with self.subTest(file=str(p.relative_to(ROOT))):
                self.assertFalse(re.match(r"^test_.*\.py$", p.name), "matches test_*.py")
                self.assertNotEqual(p.name, "__init__.py")


class ExistingFiles(unittest.TestCase):
    def test_existing_files_untouched(self):
        if shutil.which("git") is None:
            self.skipTest("git is not available")
        probe = subprocess.run(["git", "-C", str(ROOT), "cat-file", "-e", BASE_COMMIT + "^{commit}"],
                               capture_output=True, text=True)
        if probe.returncode != 0:
            self.skipTest("commit %s is not known here" % BASE_COMMIT)
        p = subprocess.run(["git", "-C", str(ROOT), "diff", "--quiet", BASE_COMMIT, "--"] + UNTOUCHED,
                           capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, "existing files changed since %s" % BASE_COMMIT)


if __name__ == "__main__":
    unittest.main()
