"""Checks on the /shape agents and skill files. Run: python3 -m unittest tests.test_agents_and_skills -v

These tests read files. The only subprocesses are `git` (existing files untouched),
`scripts/portfolio.py <subcommand> --help` (every named subcommand exists) and the
recovery fixture, run from a temporary copy with the current interpreter.
"""
import os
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

# The 0.3.0 lean-workflow change (DECISIONS.md 21) intentionally edits the workflow skills,
# agents and rules/git-workflow.md, so those paths are no longer in this snapshot. The
# protected hooks, settings, runtime scripts and install paths stay.
UNTOUCHED = [
    "skills/sync-branch", "skills/compare-branches",
    "hooks", "settings",
    # scripts/ledger.py is intentionally not listed: the approved feature-scoped delivery change
    # extends the ledger on purpose, and tests/test_ledger.py covers the new behaviour.
    "scripts/model-audit.sh", "scripts/find-python.sh",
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


def part(text, start, end=None):
    """The text from the first match of `start` up to the next match of `end` (or the end)."""
    m = re.search(start, text, re.M)
    if m is None:
        raise AssertionError("no section matching %r" % start)
    rest = text[m.start():]
    if end is None:
        return rest
    e = re.search(end, rest[1:], re.M)
    return rest if e is None else rest[:e.start() + 1]


def before(case, text, first, second):
    case.assertIn(first, text)
    case.assertIn(second, text)
    case.assertLess(text.index(first), text.index(second), "%r must come before %r" % (first, second))


def has_all(case, text, needles):
    for needle in needles:
        with case.subTest(needle=needle):
            case.assertIn(needle, text)


class SkillRules(unittest.TestCase):
    def test_accept_step1_contract(self):
        step = part(read(ACCEPT), r"^## Step 1", r"^## ")
        before(self, step, "portfolio.py head", "portfolio.py journal")
        has_all(self, step, ["baseRefName", "merge-base --is-ancestor", "record what you found"])
        self.assertRegex(step, r"Exit 0[^.]*`--status merged --merge-sha")
        self.assertRegex(step, r"Exit 1[^.]*`--status in_progress` without `--merge-sha`")
        self.assertRegex(step, r"Any other exit[^.]*unverified")

    def test_accept_local_rechecks_the_tracked_files_before_the_walkthrough(self):
        step = part(read(ACCEPT), r"^## Step 3", r"^## ")
        has_all(self, step, ["status --porcelain --untracked-files=no", "rev-parse HEAD"])
        self.assertRegex(step, r"rev-parse HEAD[^.]*equals `<rev>`")
        self.assertRegex(step, r"(?i)either fails, stop")
        before(self, step, "status --porcelain --untracked-files=no", "For every step in `batch.json`")
        before(self, step, "rev-parse HEAD", "For every step in `batch.json`")

    def test_accept_local_is_only_ever_a_preview(self):
        step = part(read(ACCEPT), r"^## Step 3", r"^## ")
        has_all(self, step, ["`local` is always `--env-kind preview`",
                             "A `production` acceptance never runs locally",
                             "equal `<rev>`"])
        before(self, step, "never runs locally", "deployment record")

    def test_accept_deployed_walkthrough_is_pinned_to_the_verified_deployment(self):
        step = part(read(ACCEPT), r"^## Step 3", r"^## ")
        has_all(self, step, ["For a deployed environment, preview or production",
                             "pinned to the deployment whose revision was verified",
                             "immutable deployment URL or id"])
        self.assertRegex(step, r"(?s)offers none[^.]*before each milestone step")
        self.assertRegex(step, r"(?s)before each milestone step[^.]*(before and after the walkthrough"
                               r"|as well as before and after)")
        self.assertRegex(step, r"(?s)differs from `<rev>` or cannot be made, stop[^.]*nothing is recorded")
        before(self, step, "immutable deployment URL or id", "For every step in `batch.json`")

    def test_accept_local_rechecks_after_each_step_and_after_the_walkthrough(self):
        step = part(read(ACCEPT), r"^## Step 3", r"^## ")
        self.assertRegex(step, r"(?s)after each milestone step's check and after the walkthrough")
        self.assertRegex(step, r"(?s)same two commands.{0,200}after each")
        self.assertRegex(step, r"(?s)after the walkthrough[^.]*\.[^.]*either fails[^.]*stop[^.]*nothing is recorded")

    def test_accept_local_uses_a_fresh_checkout_and_its_own_app(self):
        text = read(ACCEPT)
        steps = part(text, r"^## Step 2", r"^## Step 4")
        has_all(self, steps, ["fresh checkout created for this run at `<rev>`",
                              "scratch folder outside `<repo>`",
                              "never the owner's clone",
                              "the profile's install"])
        step3 = part(text, r"^## Step 3", r"^## ")
        has_all(self, step3, ["Start the app under test from `<checkout>`",
                              "run's evidence stays outside `<checkout>`"])
        self.assertRegex(step3, r"(?s)already serves the address[^.]*stop and tell the lead[^.]*never reuse it")
        before(self, step3, "already serves the address", "For every step in `batch.json`")
        before(self, step3, "Start the app under test from `<checkout>`", "For every step in `batch.json`")

    def test_accept_checks_run_in_a_fresh_checkout_for_every_run(self):
        step = part(read(ACCEPT), r"^## Step 2", r"^## ")
        has_all(self, step, ["Every acceptance run, local or deployed, runs the profile's checks in a fresh "
                             "checkout created for this run at `<rev>`",
                             "scratch folder outside `<repo>`",
                             "never the owner's clone",
                             "never reused",
                             "no ignored artefacts carry over",
                             "the profile's install"])
        for gone in ("if it is clean", "Use the clone", "separate worktree", "create it only on a yes",
                     "git -C <repo> status --short", "git -C <repo> rev-parse HEAD"):
            with self.subTest(gone=gone):
                self.assertNotIn(gone, step)
        self.assertNotRegex(step, r"(?i)ask the lead before creating")

    def test_accept_checks_are_validated_before_recording(self):
        step = part(read(ACCEPT), r"^## Step 2", r"^## ")
        ran = step.index("Run the profile's full checks")
        record = step.index("portfolio.py checks <product>")
        status = step.index("status --porcelain --untracked-files=no", ran)
        head = step.index("rev-parse HEAD", ran)
        self.assertLess(ran, head)
        self.assertLess(head, record, "the HEAD check must come before the result is recorded")
        self.assertLess(status, record, "the tracked-file check must come before the result is recorded")
        self.assertRegex(step, r"`--result pass` only when the checks passed and this validation succeeded")
        self.assertRegex(step, r"(?s)validation fails, stop; nothing is recorded")
        self.assertRegex(step, r"(?s)rev-parse HEAD[^.]*equals `<rev>`")

    def test_accept_evidence_paths_contract(self):
        text = read(ACCEPT)
        step = part(text, r"^## Step 2", r"^## ")
        before(self, step, "<run>", "-checks-")
        has_all(self, step, ["random suffix", "never write to an evidence path that already exists"])
        self.assertEqual(step.count("<M>-checks-<env>-<rev>-<run>.txt"), 2,
                         "the checks path belongs in the save and in the checks command")
        has_all(self, text, ["<M>-checks-<env>-<rev>-<run>.txt", "<M>-<S>-<env>-<rev>-<run>.txt",
                             "<M>-deployed-<env>-<rev>-<run>.txt",
                             "<M>-deployed-after-<env>-<rev>-<run>.txt",
                             "each `--check` names this run's evidence file"])
        self.assertNotRegex(text, r"-<rev>\.txt")

    def test_accept_deployed_revision_contract(self):
        step = part(read(ACCEPT), r"^## Step 3", r"^## ")
        has_all(self, step, ["preview or production", "must equal `<rev>`", "not established: stop",
                             "<M>-deployed-<env>-<rev>-<run>.txt", "read it again",
                             "the run is void", "`local`"])

    def test_onboard_preflight_destination_contract(self):
        step = part(read(ONBOARD), r"^## Preflight", r"^## ")
        has_all(self, step, ["check-destination", "normalises both URLs",
                             "stop before any assessment",
                             "an approved destination replacement in `/shape`",
                             "With no destination recorded, go on"])

    def test_accept_preflight_destination_contract(self):
        text = read(ACCEPT)
        step = part(text, r"^## Preflight", r"^## ")
        before(self, text, "check-destination", "## Step 1")
        has_all(self, step, ["check-destination",
                             "nothing is recorded from a repository that is not this product's"])

    def test_onboard_scratch_clone_contract(self):
        text = read(ONBOARD)
        section = part(text, r"^## Scratch clone", r"^## ")
        has_all(self, section, [
            "Project commands", "never run in `<repo>`", "git clone --quiet <repo> <scratch>",
            "checkout --quiet --detach <rev>", "`git -C <scratch> rev-parse HEAD` equals `<rev>`",
            "`git -C <scratch> status --short` is empty", "unverified", "were not assessed",
            "`git -C <repo> remote get-url origin`", "Remove the clone", "<path>@<rev>"])
        self.assertIn("in the scratch clone", part(text, r"^## Step 3", r"^## "))
        self.assertIn("in the scratch clone", part(text, r"^## Step 4", r"^## "))
        self.assertIn("Project commands run only in the scratch clone",
                      part(text, r"^## Hard rules", r"^## "))

    def test_product_link_read_back_contract(self):
        step = part(read(LINK), r"^5\. \*\*Read back and record", r"^\S*$")
        has_all(self, step, ["For an object recorded as `created`",
                             "pipeline-id: <product>/repo", "pipeline-id: <product>/project",
                             "For an object recorded as `attached`", "nameWithOwner",
                             "the project's id and its team", "none is added", "may mix"])

    def test_shape_clarification_contract(self):
        item = part(part(read(SHAPE), r"^## Step 4", r"^## "), r"^3\. ", r"^4\. ")
        before(self, item, "show the lead", "rewrites")
        has_all(self, item, ["approves a guess", "context-save", "Agent notes",
                             "no other verdict is recorded for the round", "--decided-by <lead>"])

    def test_edited_skill_files_end_with_newline_and_have_no_wrappers(self):
        for path in (ACCEPT, ONBOARD, SHAPE, LINK):
            with self.subTest(file=path.name):
                raw = path.read_bytes()
                self.assertTrue(raw.endswith(b"\n"), "no final newline")
                self.assertNotIn(b"<!--", raw, "generated comment wrapper")


class AgentFiles(unittest.TestCase):
    def test_ticket_gate_tools_are_read_only(self):
        self.assertEqual(frontmatter(GATE).get("tools"), "Read, Grep, Glob")

    def test_product_shaper_tools_are_read_only(self):
        self.assertEqual(frontmatter(SHAPER).get("tools"), "Read, Grep, Glob, Skill")

    def test_ticket_gate_uses_planner_questions_verbatim(self):
        lines = [ln for ln in read(PLANNER).splitlines() if ln.startswith("The four questions:")]
        self.assertEqual(len(lines), 1, "goal-planner.md should have one 'The four questions:' line")
        self.assertIn(lines[0], read(GATE).splitlines())

    def test_new_agents_report_their_model(self):
        for path in (GATE, SHAPER):
            with self.subTest(agent=path.name):
                self.assertRegex(read(path), r"(?i)first (report )?line[^\n]*`model: ")


class HeadersParseAsYaml(unittest.TestCase):
    """Claude Code reads these headers as YAML. A plain (unquoted) value that holds ': ',
    ' #', a trailing ':' or a leading indicator character does not parse, and the agent
    or skill would not load."""

    def test_new_headers_have_no_value_yaml_rejects(self):
        for path in (GATE, SHAPER, SHAPE, ONBOARD, ACCEPT):
            for key, value in frontmatter(path).items():
                if not value or value[0] in "\"'":
                    continue
                with self.subTest(file=str(path.relative_to(ROOT)), key=key):
                    self.assertNotIn(": ", value)
                    self.assertNotIn(" #", value)
                    self.assertFalse(value.endswith(":"), value)
                    self.assertNotIn(value[0], "[]{}&*!|>%@`")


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

    def test_fixture_checks_leave_the_scratch_repository_clean(self):
        if shutil.which("git") is None:
            self.skipTest("git is not available")
        with tempfile.TemporaryDirectory() as tmp:
            tmp = Path(tmp)
            work = tmp / "recovery-app"
            shutil.copytree(RECOVERY, work, ignore=shutil.ignore_patterns("__pycache__"))
            empty = tmp / "gitconfig"
            empty.write_text("", encoding="utf-8")
            env = {k: v for k, v in os.environ.items()
                   if k not in ("PYTHONDONTWRITEBYTECODE", "PYTHONPYCACHEPREFIX")
                   and not k.startswith("GIT_")}
            env.update({"HOME": str(tmp), "USERPROFILE": str(tmp),
                        "XDG_CONFIG_HOME": str(tmp / "xdg"),
                        "GIT_CONFIG_GLOBAL": str(empty), "GIT_CONFIG_NOSYSTEM": "1"})

            def git(*args):
                return subprocess.run(["git", "-C", str(work)] + list(args), capture_output=True,
                                      text=True, encoding="utf-8", env=env)

            for args in (["init", "-q"], ["add", "."],
                         ["-c", "user.name=t", "-c", "user.email=t@example.com",
                          "-c", "commit.gpgsign=false", "commit", "-qm", "init"]):
                done = git(*args)
                self.assertEqual(done.returncode, 0, done.stdout + done.stderr)
            p = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", ".",
                                "-p", "check_notes.py", "-v"],
                               cwd=str(work), capture_output=True, text=True, encoding="utf-8", env=env)
            out = p.stdout + p.stderr
            self.assertRegex(out, r"test_add\w* \([^)]*\) \.\.\. ok", out)
            self.assertRegex(out, r"test_list\w* \([^)]*\) \.\.\. FAIL", out)
            if not (work / "__pycache__").exists():
                self.skipTest("this interpreter keeps bytecode outside the tree (for example Apple's "
                              "system Python), so there is nothing here to prove")
            status = git("status", "--short")
            self.assertEqual(status.returncode, 0, status.stderr)
            self.assertEqual(status.stdout.strip(), "", "the checks left files behind")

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
