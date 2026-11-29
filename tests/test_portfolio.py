"""Tests for scripts/portfolio.py, packages 1a, 1b and 1c. Run: python -m unittest discover -s tests -v

Domain tests call the real CLI handler against temporary folders. Startup and concurrency tests use real processes. HOME, USERPROFILE and both state roots
point into the temporary folder, so nothing touches the real home folder. Synthetic data only.
"""
import contextlib
import copy
import hashlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "portfolio.py"


def load_portfolio():
    """The script as a module, for tests that need to drive main() in this process."""
    spec = importlib.util.spec_from_file_location("portfolio_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod
P = "acme-intake"
OTHER = "acme-portal"
M = "M1"
LEAD = "lead"
REMOTE = "https://github.com/acme/acme-intake"


def base_batch():
    return {
        "milestone": M, "title": "Caseworker sees missing intake items", "brief_version": 1,
        "workflow": "Caseworker identifies missing intake information",
        "steps": [
            {"id": "S1", "text": "List shows items", "scope": "milestone", "cover": "ticket", "ref": "T1",
             "check": "Open the list"},
            {"id": "S2", "text": "Existing export", "scope": "milestone", "cover": "issue", "ref": "ABC-12",
             "check": "Export runs"},
            {"id": "S3", "text": "Login works", "scope": "milestone", "cover": "existing",
             "ref": "evidence/s3.txt", "revision": "abc1234", "check": "Log in"},
            {"id": "S4", "text": "Reporting", "scope": "later", "cover": "deferred"},
        ],
        "drafts": [
            {"id": "T1", "title": "Show missing items", "type": "outcome", "file": "T1.md", "depends": []},
            {"id": "T3", "title": "Add intake schema", "type": "enabler", "file": "T3.md", "depends": [],
             "unblocks": ["T1"]},
            {"id": "T0", "title": "Probe intake API", "type": "investigation", "file": "T0.md", "depends": [],
             "unblocks": ["T2"]},
            {"id": "T2", "title": "Notify caseworker", "type": "outcome", "file": "T2.md", "depends": ["T0"],
             "provisional_on": "T0"},
        ],
    }


def draft_text(product, milestone, draft):
    return f"# Draft {draft}\n\npipeline-id: {product}/{milestone}/{draft}\n"


class PortfolioCase(unittest.TestCase):
    process_cli = False

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.home = self.tmp / "home"
        self.root = self.tmp / "products"
        self.ledger = self.tmp / "ledger-state"
        self.env = {k: v for k, v in os.environ.items() if k != "CLAUDE_CODE_SESSION_ID"}
        self.env.update(HOME=str(self.home), USERPROFILE=str(self.home),
                        FAHMAD_PORTFOLIO_STATE=str(self.root), FAHMAD_PIPELINE_STATE=str(self.ledger))
        self.pdir = self.root / P
        self.tool = None if self.process_cli else load_portfolio()

    def proc(self, *args, env=None):
        argv = [sys.executable, str(SCRIPT), *args]
        if self.process_cli:
            return subprocess.run(argv, capture_output=True, text=True, env=env or self.env, encoding="utf-8")
        out, err = io.StringIO(), io.StringIO()
        with mock.patch.dict(os.environ, env or self.env, clear=True), contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = self.tool.main([os.fsdecode(arg) for arg in args])
            except SystemExit as error:
                code = error.code or 0
        return subprocess.CompletedProcess(argv, code, out.getvalue(), err.getvalue())

    def cli(self, *args, env=None):
        p = self.proc(*args, env=env)
        return p.returncode, p.stdout + p.stderr

    def ok(self, *args, env=None):
        code, out = self.cli(*args, env=env)
        self.assertEqual(code, 0, out)
        return out

    def refused(self, *args, contains=None, env=None):
        code, out = self.cli(*args, env=env)
        self.assertEqual(code, 3, out)
        self.assertIn("REFUSED:", out)
        for needle in ([contains] if isinstance(contains, str) else contains or []):
            self.assertIn(needle, out)
        return out

    def init(self, product=P):
        out = self.ok("init", product, "--name", "Acme intake", "--client", "Acme Ltd")
        return out

    def pdir_of(self, product):
        return self.root / product

    def write(self, rel, text, product=P):
        f = self.pdir_of(product) / rel
        f.parent.mkdir(parents=True, exist_ok=True)
        with open(f, "w", encoding="utf-8", newline="") as fh:
            fh.write(text)
        return f

    def data(self, product=P):
        return json.loads((self.pdir_of(product) / "product.json").read_text(encoding="utf-8"))

    def edit(self, fn, product=P):
        d = self.data(product)
        fn(d)
        (self.pdir_of(product) / "product.json").write_text(json.dumps(d), encoding="utf-8")


class BatchCase(PortfolioCase):
    """A product with an approved brief v1, evidence for the existing step and a valid batch for M1."""

    def setUp(self):
        super().setUp()
        self.init()
        src = self.write("inputs/brief-src.md", "# Brief\nHelp caseworkers\n")
        self.ok("brief", P, "--file", str(src))
        self.ok("approve-brief", P, "--version", "1", "--approved-by", LEAD)
        self.write("evidence/s3.txt", "login works\n")
        self.put_batch(base_batch())

    def put_batch(self, batch, product=P):
        self.write(f"milestones/{M}/batch.json", json.dumps(batch, indent=2), product)
        for d in batch.get("drafts", []):
            f = self.pdir_of(product) / "milestones" / M / d["file"]
            if isinstance(d.get("file"), str) and not f.exists():
                self.write(f"milestones/{M}/{d['file']}", draft_text(product, M, d["id"]), product)

    def validate(self):
        return self.cli("validate", P, "--milestone", M)

    def problems(self, mutate):
        b = base_batch()
        mutate(b)
        self.put_batch(b)
        code, out = self.validate()
        self.assertEqual(code, 3, out)
        self.assertIn("REFUSED:", out)
        return out

    def set_destination(self):
        self.ok("destination", P, "--repo-remote", "git@github.com:acme/acme-intake.git",
                "--linear-team-id", "team-1", "--project-id", "proj-1",
                "--repo-how", "attached", "--project-how", "attached")

    def clear(self, draft, verdict="CLEAR"):
        self.ok("clarity", P, "--milestone", M, "--draft", draft, "--verdict", verdict, "--reason", "reviewed")

    def clear_all(self):
        for t in ("T1", "T3", "T0"):
            self.clear(t)

    def approve(self):
        self.set_destination()
        self.clear_all()
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)

    def status(self):
        return self.cli("approval-status", P, "--milestone", M)


class TestGeneral(PortfolioCase):
    process_cli = True

    def test_init_creates_record_and_canary(self):
        out = self.init()
        d = self.data()
        self.assertRegex(d["canary"], r"^pf-canary-[0-9a-f]{12}$")
        self.assertIn(d["canary"], out)
        for sub in ("briefs", "milestones", "evidence", "inputs", "context"):
            self.assertTrue((self.pdir / sub).is_dir(), sub)
        text = (self.pdir / "product.md").read_text(encoding="utf-8")
        for needle in ("Acme intake", "Acme Ltd", "Journal"):
            self.assertIn(needle, text)
        self.assertRegex(d["audit"][0]["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.assertEqual(d["audit"][0]["command"], "init")

    def test_init_refuses_when_exists_and_bad_ids(self):
        self.init()
        self.refused("init", P, "--name", "x", contains="exists")
        self.refused("init", "Bad_Name", "--name", "x", contains="invalid product")
        self.refused("init", "sessions", "--name", "x")

    def test_unknown_product_refused(self):
        self.refused("validate", "no-such", "--milestone", M, contains="not initialised")

    def test_default_state_root_is_home(self):
        env = {k: v for k, v in self.env.items() if k != "FAHMAD_PORTFOLIO_STATE"}
        self.ok("init", P, "--name", "x", env=env)
        self.assertTrue((self.home / ".fahmad-pipeline" / "products" / P / "product.json").is_file())

    def test_root_inside_ledger_state_refused(self):
        for root in (self.ledger, self.ledger / "products"):
            env = dict(self.env, FAHMAD_PORTFOLIO_STATE=str(root))
            self.refused("init", P, "--name", "x", env=env, contains="ledger")
            self.refused("bound", "--session", "s1", env=env, contains="ledger")
        self.assertFalse(self.ledger.exists())

    def test_ledger_root_inside_portfolio_root_refused(self):
        for ledger in (self.root / P, self.root / "shared" / "state"):
            env = dict(self.env, FAHMAD_PIPELINE_STATE=str(ledger))
            self.refused("init", P, "--name", "x", env=env, contains="ledger")
            self.refused("bound", "--session", "s1", env=env, contains="ledger")
            self.assertFalse(ledger.exists(), ledger)

    def test_ledger_root_alias_inside_portfolio_root_refused(self):
        self.root.mkdir(parents=True)
        alias = self.tmp / "alias"
        try:
            os.symlink(str(self.root), str(alias), target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("symlinks not available")
        env = dict(self.env, FAHMAD_PIPELINE_STATE=str(alias / "state"))
        self.refused("init", P, "--name", "x", env=env, contains="ledger")
        self.assertFalse((self.root / "state").exists())

    def test_default_roots_do_not_collide(self):
        env = {k: v for k, v in self.env.items() if k not in ("FAHMAD_PORTFOLIO_STATE", "FAHMAD_PIPELINE_STATE")}
        self.ok("bound", "--session", "s1", env=env)

    def test_check_path_inside_and_outside(self):
        self.init()
        f = self.write("inputs/a.txt", "x")
        out = self.ok("check-path", P, str(f))
        self.assertIn("INSIDE " + os.path.realpath(str(f)), out)
        self.refused("check-path", P, str(self.tmp / "elsewhere.txt"), contains="outside")
        self.refused("check-path", P, str(self.pdir / ".." / "x.txt"), contains="outside")

    def test_symlink_out_of_product_refused_and_excluded(self):
        self.init()
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "secret.txt").write_text("private", encoding="utf-8")
        self.write("inputs/ok.txt", "fine")
        try:
            os.symlink(str(outside / "secret.txt"), str(self.pdir / "inputs" / "leak.txt"))
            os.symlink(str(outside), str(self.pdir / "inputs" / "linkdir"))
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("symlinks not available")
        self.refused("check-path", P, str(self.pdir / "inputs" / "leak.txt"), contains="outside")
        p = self.proc("context", P)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("EXCLUDED (outside product)", p.stderr)
        self.assertNotIn("secret.txt", p.stdout)
        self.assertIn(os.path.realpath(str(self.pdir / "inputs" / "ok.txt")), p.stdout.splitlines())

    def test_second_product_binding_refused(self):
        self.init()
        self.init(OTHER)
        self.ok("bind", P, "--session", "s1")
        self.ok("bind", P, "--session", "s1")
        self.assertEqual(self.ok("bound", "--session", "s1").strip(), P)
        self.assertEqual(self.ok("bound", "--session", "other").strip(), "none")
        self.refused("bind", OTHER, "--session", "s1", contains=f"session s1 is bound to {P}")
        self.refused("brief", OTHER, "--file", str(self.write("inputs/b.md", "x", OTHER)), "--session", "s1",
                     contains="is bound to")
        self.refused("bind", P, "--session", "bad id!", contains="session")
        self.assertEqual(len(self.data()["audit"]), 2)  # init and the first bind; the repeat is a no-op

    def test_session_defaults_to_environment(self):
        self.init()
        self.init(OTHER)
        env = dict(self.env, CLAUDE_CODE_SESSION_ID="env-session-1")
        self.ok("bind", P, env=env)
        self.assertEqual(self.ok("bound", env=env).strip(), P)
        self.assertEqual(self.ok("bound", "--session", "env-session-1").strip(), P)
        src = self.write("inputs/b.md", "x", OTHER)
        self.refused("brief", OTHER, "--file", str(src), env=env, contains="is bound to")
        self.ok("brief", OTHER, "--file", str(src))  # without the variable there is no binding to violate
        self.refused("bind", OTHER, env=env, contains="is bound to")

    def test_context_lists_nothing_from_another_product(self):
        self.init()
        self.init(OTHER)
        self.write("inputs/a.txt", "a")
        self.write("evidence/ev.txt", "e")
        self.write("milestones/M1/T1.md", "t")
        self.write("inputs/b.txt", "b", OTHER)
        src = self.write("inputs/brief.md", "brief a")
        self.ok("brief", P, "--file", str(src))
        lines = self.ok("context", P).splitlines()
        real_a = os.path.realpath(str(self.pdir))
        real_b = os.path.realpath(str(self.root / OTHER))
        self.assertEqual(lines, sorted(lines))
        self.assertTrue(lines)
        for line in lines:
            self.assertTrue(line.startswith(real_a + os.sep), line)
            self.assertNotIn(real_b, line)
        names = [os.path.basename(x) for x in lines]
        for n in ("product.md", "brief-v1.md", "a.txt", "ev.txt", "T1.md"):
            self.assertIn(n, names)

    def test_context_prefers_latest_approved_brief(self):
        self.init()
        for i, text in enumerate(("one", "two"), 1):
            self.ok("brief", P, "--file", str(self.write(f"inputs/b{i}.md", text)))
        self.ok("approve-brief", P, "--version", "1", "--approved-by", LEAD)
        names = [os.path.basename(x) for x in self.ok("context", P).splitlines()]
        self.assertIn("brief-v1.md", names)
        self.assertNotIn("brief-v2.md", names)
        self.ok("approve-brief", P, "--version", "2", "--approved-by", LEAD)
        names = [os.path.basename(x) for x in self.ok("context", P).splitlines()]
        self.assertIn("brief-v2.md", names)
        self.assertNotIn("brief-v1.md", names)

    def test_context_save_refuses_other_products_canary(self):
        self.init()
        out_b = self.init(OTHER)
        canary_b = self.data(OTHER)["canary"]
        self.assertIn(canary_b, out_b)
        bad = self.tmp / "ctx-bad.txt"
        bad.write_text(f"Use this.\n# {canary_b}\n", encoding="utf-8")
        self.refused("context-save", P, "--label", "worker", "--file", str(bad),
                     contains=f"contains the marker of product {OTHER}")
        self.assertEqual(os.listdir(self.pdir / "context"), [])
        good = self.tmp / "ctx-good.txt"
        good.write_text(f"Use this.\n# {self.data()['canary']}\n", encoding="utf-8")
        self.ok("context-save", P, "--label", "worker", "--file", str(good))
        saved = os.listdir(self.pdir / "context")
        self.assertEqual(len(saved), 1)
        self.assertRegex(saved[0], r"^worker-\d{8}T\d{6}Z.*\.txt$")
        rec = self.data()["contexts"][0]
        self.assertEqual(rec["label"], "worker")
        self.assertEqual(rec["file"], "context/" + saved[0])
        self.assertEqual(len(rec["sha256"]), 64)
        self.assertTrue(rec["time"].endswith("Z"))
        self.refused("context-save", P, "--label", "../x", "--file", str(good))
        self.refused("context-save", P, "--label", "w", "--file", str(self.tmp / "missing.txt"))


class TestBrief(PortfolioCase):
    def test_brief_versions_and_duplicates(self):
        self.init()
        f1 = self.write("inputs/b1.md", "one\n")
        self.assertIn("brief v1", self.ok("brief", P, "--file", str(f1)))
        self.refused("brief", P, "--file", str(f1), contains="same content")
        f2 = self.write("inputs/b2.md", "two\n")
        self.assertIn("brief v2", self.ok("brief", P, "--file", str(f2)))
        self.assertTrue((self.pdir / "briefs" / "brief-v2.md").is_file())
        crlf = self.write("inputs/b3.md", "two\r\n")
        self.refused("brief", P, "--file", str(crlf), contains="same content")

    def test_brief_file_outside_product_refused(self):
        self.init()
        f = self.tmp / "outside.md"
        f.write_text("x", encoding="utf-8")
        self.refused("brief", P, "--file", str(f), contains="outside")

    def test_approve_brief_refusals(self):
        self.init()
        self.refused("approve-brief", P, "--version", "1", "--approved-by", LEAD, contains="no brief v1")
        self.ok("brief", P, "--file", str(self.write("inputs/b1.md", "one\n")))
        (self.pdir / "briefs" / "brief-v1.md").write_text("tampered\n", encoding="utf-8")
        self.refused("approve-brief", P, "--version", "1", "--approved-by", LEAD, contains="hash")
        self.refused("approve-brief", P, "--version", "1", "--approved-by", " ")

    def test_approve_brief_records_approver(self):
        self.init()
        self.ok("brief", P, "--file", str(self.write("inputs/b1.md", "one\n")))
        self.ok("approve-brief", P, "--version", "1", "--approved-by", LEAD)
        b = self.data()["briefs"][0]
        self.assertEqual(b["approval"]["approved_by"], LEAD)
        self.assertTrue(b["approval"]["time"].endswith("Z"))


class TestValidate(BatchCase):
    def test_valid_batch_prints_table(self):
        out = self.ok("validate", P, "--milestone", M)
        self.assertIn("step | scope | cover | ref | check", out)
        self.assertIn("S1 | milestone | ticket | T1 | Open the list", out)
        self.assertIn("S4 | later | deferred", out)
        self.assertTrue(out.rstrip().endswith("VALID"))

    def test_existing_behaviour_needs_no_ticket(self):
        b = base_batch()
        b["steps"] = [b["steps"][0], b["steps"][2]]
        b["drafts"] = [b["drafts"][0]]
        self.put_batch(b)
        out = self.ok("validate", P, "--milestone", M)
        self.assertIn("S3 | milestone | existing | evidence/s3.txt", out)
        self.assertIn("VALID", out)
        self.assertNotIn("REFUSED", out)

    def test_batch_without_a_milestone_step_is_invalid(self):
        self.set_destination()
        self.clear_all()
        cases = {"no steps at all": lambda b: b.update(steps=[]),
                 "only later steps": lambda b: b.update(steps=[b["steps"][3]])}
        for label, mutate in cases.items():
            with self.subTest(label):
                b = base_batch()
                mutate(b)
                self.put_batch(b)
                self.refused("validate", P, "--milestone", M, contains="no milestone step")
                self.refused("approve-batch", P, "--milestone", M, "--approved-by", LEAD,
                             contains="no milestone step")
                self.assertNotIn("approval", self.data().get("milestones", {}).get(M, {}))

    def test_zero_drafts_with_existing_cover_is_valid(self):  # guard
        b = base_batch()
        b["steps"] = [b["steps"][2]]
        b["drafts"] = []
        self.put_batch(b)
        out = self.ok("validate", P, "--milestone", M)
        self.assertTrue(out.rstrip().endswith("VALID"))

    def test_unmapped_milestone_step_blocks_validate_and_approval(self):
        self.set_destination()
        self.clear_all()
        b = base_batch()
        b["steps"][1]["cover"] = ""
        self.put_batch(b)
        out = self.refused("validate", P, "--milestone", M, contains="S2")
        self.assertIn("not covered", out)
        self.assertIn("S2 | milestone", out)  # the table is still shown
        self.refused("approve-batch", P, "--milestone", M, "--approved-by", LEAD, contains=["S2", "not covered"])
        self.assertNotIn("approval", self.data().get("milestones", {}).get(M, {}))

    def test_later_step_must_be_deferred(self):
        out = self.problems(lambda b: b["steps"][3].update(cover="ticket", ref="T1"))
        self.assertIn("S4", out)
        self.assertIn("deferred", out)

    def test_every_problem_listed(self):
        def mutate(b):
            b["milestone"] = "M2"
            b["steps"][0]["ref"] = "T9"
            b["steps"][1]["ref"] = "abc-12"
        out = self.problems(mutate)
        for needle in ("milestone", "T9", "abc-12"):
            self.assertIn(needle, out)

    def test_batch_problems_table(self):
        cases = [
            (lambda b: b["steps"].append(dict(b["steps"][0])), "duplicate"),
            (lambda b: b["steps"][0].update(id="X1"), "X1"),
            (lambda b: b["drafts"][0].update(id="t1"), "t1"),
            (lambda b: b["drafts"].append(dict(b["drafts"][0])), "duplicate"),
            (lambda b: b.update(brief_version=2), "brief_version"),
            (lambda b: b["steps"][0].update(check=" "), "check"),
            (lambda b: b["steps"][1].update(ref="not a key"), "issue key"),
            (lambda b: b["steps"][2].update(ref="evidence/missing.txt"), "evidence/missing.txt"),
            (lambda b: b["steps"][2].update(ref="../x"), "outside"),
            (lambda b: b["steps"][2].pop("revision"), "revision"),
            (lambda b: b["steps"][0].update(scope="soon"), "scope"),
            (lambda b: b["drafts"][0].update(type="epic"), "type"),
            (lambda b: b["drafts"][1].pop("unblocks"), "unblocks"),
            (lambda b: b["drafts"][1].update(unblocks=["nope"]), "nope"),
            (lambda b: b["drafts"][2].update(unblocks=[]), "unblocks"),
            (lambda b: b["drafts"][0].update(depends=["junk"]), "junk"),
            (lambda b: b["drafts"][0].update(depends=["T3", "ABC-9"]), None),
        ]
        for mutate, needle in cases:
            if needle is None:
                continue
            with self.subTest(needle=needle):
                self.assertIn(needle, self.problems(mutate))

    def test_issue_key_dependency_is_valid(self):
        b = base_batch()
        b["drafts"][0]["depends"] = ["ABC-9"]
        self.put_batch(b)
        self.ok("validate", P, "--milestone", M)

    def test_dependency_cycle_refused(self):
        def mutate(b):
            b["drafts"][0]["depends"] = ["T3"]
            b["drafts"][1]["depends"] = ["T1"]
        self.assertIn("cycle", self.problems(mutate))
        self.assertIn("cycle", self.problems(lambda b: b["drafts"][0].update(depends=["T1"])))

    def test_draft_file_missing_or_outside(self):
        self.setUp_clean_valid()
        (self.pdir / "milestones" / M / "T1.md").unlink()
        self.assertIn("T1.md", self.validate()[1])
        self.setUp_clean_valid()
        outside = self.tmp / "T1-outside.md"
        outside.write_text(draft_text(P, M, "T1"), encoding="utf-8")
        b = base_batch()
        b["drafts"][0]["file"] = str(outside)
        self.put_batch(b)
        self.assertIn("outside", self.validate()[1])
        self.setUp_clean_valid()
        try:
            f = self.pdir / "milestones" / M / "T1.md"
            f.unlink()
            os.symlink(str(outside), str(f))
        except (OSError, NotImplementedError, AttributeError):
            return
        self.assertIn("outside", self.validate()[1])

    def setUp_clean_valid(self):
        self.put_batch(base_batch())
        for d in base_batch()["drafts"]:
            f = self.pdir / "milestones" / M / d["file"]
            if f.is_symlink() or f.exists():
                f.unlink()
            self.write(f"milestones/{M}/{d['file']}", draft_text(P, M, d["id"]))

    def test_draft_without_identity_marker_is_invalid(self):
        for text in ("# Draft T1\nno marker here\n", f"pipeline-id: {P}/{M}/T2\n",
                     draft_text(P, M, "T1") * 2):
            with self.subTest(text=text):
                self.write(f"milestones/{M}/T1.md", text)
                out = self.validate()[1]
                self.assertIn("pipeline-id", out)
                self.assertIn(f"{P}/{M}/T1", out)
        self.write(f"milestones/{M}/T1.md", f"  pipeline-id: {P}/{M}/T1  \r\nbody\r\n")
        self.ok("validate", P, "--milestone", M)

    def test_provisional_draft_needs_no_clear_but_must_depend_on_its_investigation(self):
        self.set_destination()
        self.clear_all()  # T2 is provisional and is not cleared
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)
        out = self.problems(lambda b: b["drafts"][3].update(depends=[]))
        self.assertIn("T2", out)
        self.assertIn("provisional_on", out)
        out = self.problems(lambda b: b["drafts"][3].update(provisional_on="T1", depends=["T1"]))
        self.assertIn("investigation", out)

    def test_confirmed_after_needs_recorded_findings(self):
        def confirm(b):
            b["drafts"][3].pop("provisional_on")
            b["drafts"][3]["confirmed_after"] = "T0"
        self.assertIn("confirmed_after", self.problems(confirm))
        self.write(f"milestones/{M}/findings-T0.md", "findings\n")
        self.edit(lambda d: d.setdefault("milestones", {}).setdefault(M, {}).setdefault("findings", {}).update(
            T0={"sha256": "x", "time": "2026-01-01T00:00:00Z"}))
        self.ok("validate", P, "--milestone", M)

    def test_bad_milestone_or_missing_batch(self):
        self.refused("validate", P, "--milestone", "m1", contains="milestone")
        self.refused("validate", P, "--milestone", "M2", contains="batch.json")
        self.write("milestones/M3/batch.json", "{not json")
        self.refused("validate", P, "--milestone", "M3", contains="JSON")


class TestClarity(BatchCase):
    def test_clarity_verdict_goes_stale_when_draft_changes(self):
        self.set_destination()
        self.clear_all()
        self.write(f"milestones/{M}/T1.md", draft_text(P, M, "T1") + "changed after the verdict\n")
        self.refused("approve-batch", P, "--milestone", M, "--approved-by", LEAD, contains=["T1", "CLEAR"])
        self.clear("T1")
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)

    def test_third_needs_clarification_refused_without_decision(self):
        for _ in range(2):
            self.clear("T1", "NEEDS_CLARIFICATION")
        self.refused("clarity", P, "--milestone", M, "--draft", "T1", "--verdict", "NEEDS_CLARIFICATION",
                     "--reason", "q", contains="two rounds used; the lead decides")
        self.ok("clarity", P, "--milestone", M, "--draft", "T1", "--verdict", "NEEDS_CLARIFICATION",
                "--reason", "q", "--decided-by", LEAD)
        recs = self.data()["milestones"][M]["clarity"]["T1"]
        self.assertEqual(len(recs), 3)
        self.assertEqual(recs[-1]["decided_by"], LEAD)
        self.assertEqual(len(recs[-1]["draft_sha"]), 64)

    def test_clarity_refusals(self):
        self.refused("clarity", P, "--milestone", M, "--draft", "T7", "--verdict", "CLEAR", "--reason", "r",
                     contains="T7")
        self.refused("clarity", P, "--milestone", M, "--draft", "t1", "--verdict", "CLEAR", "--reason", "r")
        (self.pdir / "milestones" / M / "T1.md").unlink()
        self.refused("clarity", P, "--milestone", M, "--draft", "T1", "--verdict", "CLEAR", "--reason", "r")

    def test_needs_clarification_blocks_approval(self):
        self.set_destination()
        self.clear_all()
        self.clear("T3", "NEEDS_CLARIFICATION")
        self.refused("approve-batch", P, "--milestone", M, "--approved-by", LEAD, contains="T3")


class TestIntentAndDestination(PortfolioCase):
    def intent(self, *extra):
        return self.ok("intent", P, "--linear-team", "ACME", *extra)

    def repo_intent(self):
        self.intent("--project-name", "Acme intake", "--repo-owner", "acme", "--repo-name", "acme-intake",
                    "--visibility", "private")
        self.ok("approve-intent", P, "--approved-by", LEAD)

    def dest_args(self, repo=REMOTE, team="team-1", proj="proj-1", repo_how="attached", proj_how="attached"):
        return ["destination", P, "--repo-remote", repo, "--linear-team-id", team, "--project-id", proj,
                "--repo-how", repo_how, "--project-how", proj_how]

    def journal(self, key, state="done", remote_id=REMOTE):
        self.edit(lambda d: d.setdefault("journal", {}).update({key: {"key": key, "state": state,
                                                                      "remote_id": remote_id}}))

    def setUp(self):
        super().setUp()
        self.init()

    def test_intent_refusals(self):
        self.refused("intent", P, "--linear-team", "ACME", contains="project or a repository")
        self.refused("intent", P, "--linear-team", "ACME", "--repo-owner", "acme", contains="--visibility")
        self.refused("approve-intent", P, "--approved-by", LEAD, contains="no intent")
        self.refused("intent", P, "--linear-team", " ", "--project-name", "x")

    def test_re_recording_intent_clears_approval(self):
        self.repo_intent()
        self.assertEqual(self.data()["intent"]["approval"]["approved_by"], LEAD)
        self.intent("--project-name", "Acme intake v2")
        self.assertFalse(self.data()["intent"].get("approval"))

    def test_remote_url_normalisation(self):
        self.ok(*self.dest_args(repo="git@github.com:o/r.git"))
        self.assertEqual(self.data()["destination"]["repo_remote"], "https://github.com/o/r")
        for given in ("https://github.com/o/r", "HTTPS://GitHub.com/o/r.git/", "ssh://git@github.com/o/r.git",
                      "https://user:tok@github.com/o/r"):
            with self.subTest(given=given):
                self.ok("check-destination", P, "--repo-remote", given, "--linear-team-id", "team-1",
                        "--project-id", "proj-1")
        self.refused("check-destination", P, "--repo-remote", "https://github.com/o/other",
                     "--linear-team-id", "team-1", "--project-id", "proj-1", contains="repo_remote")
        self.refused("destination", P, "--repo-remote", "not a url", "--linear-team-id", "t", "--project-id", "p",
                     "--repo-how", "attached", "--project-how", "attached")

    def test_audit_keeps_no_remote_credentials(self):
        out = self.ok(*self.dest_args(repo="https://user:tok-secret-value@github.com/acme/acme-intake.git"))
        self.assertIn("destination recorded", out)
        for name in ("product.json", "product.md"):
            self.assertNotIn("tok-secret-value", (self.pdir / name).read_text(encoding="utf-8"), name)
        entry = self.data()["audit"][-1]
        self.assertEqual(entry["command"], "destination")
        self.assertEqual(entry["args"]["repo_remote"], REMOTE)

    def test_remote_with_query_or_fragment_refused_without_echo(self):
        self.ok(*self.dest_args())
        for secret, tail in (("query-secret", "?token=query-secret"), ("frag-secret", "#frag-secret")):
            url = "https://github.com/acme/acme-intake" + tail
            with self.subTest(tail=tail):
                out = self.refused(*self.dest_args(repo=url), "--replace", "--approved-by", LEAD)
                self.assertNotIn(secret, out)
                out = self.refused("check-destination", P, "--repo-remote", url, "--linear-team-id", "team-1",
                                   "--project-id", "proj-1")
                self.assertNotIn(secret, out)
                self.assertNotIn(secret, (self.pdir / "product.json").read_text(encoding="utf-8"))

    def test_scheme_less_remote_with_credentials_refused_without_echo(self):
        secret = "tok-secret-value"
        for url in (f"user:{secret}@github.com/o/r", f"{secret}@github.com/o/r.git"):
            with self.subTest(url=url):
                out = self.refused(*self.dest_args(repo=url), contains="remote URL")
                self.assertNotIn(secret, out)
                self.assertNotIn(secret, (self.pdir / "product.json").read_text(encoding="utf-8"))
        self.ok(*self.dest_args(repo="git@github.com:o/r.git"))
        self.assertEqual(self.data()["destination"]["repo_remote"], "https://github.com/o/r")
        out = self.refused("check-destination", P, "--repo-remote", f"user:{secret}@github.com/o/r",
                           "--linear-team-id", "team-1", "--project-id", "proj-1", contains="remote URL")
        self.assertNotIn(secret, out)
        self.assertNotIn(secret, (self.pdir / "product.json").read_text(encoding="utf-8"))

    def test_unrecognisable_remote_is_refused_without_echo(self):
        self.ok(*self.dest_args())
        out = self.refused("check-destination", P, "--repo-remote", "tok-secret-value", "--linear-team-id", "t",
                           "--project-id", "p", contains="remote URL")
        self.assertNotIn("tok-secret-value", out)

    def test_check_destination_names_each_differing_field(self):
        self.refused("check-destination", P, "--repo-remote", REMOTE, "--linear-team-id", "t",
                     "--project-id", "p", contains="no destination")
        self.ok(*self.dest_args())
        out = self.ok("check-destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1",
                      "--project-id", "proj-1")
        self.assertIn("DESTINATION OK", out)
        self.refused("check-destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-2",
                     "--project-id", "proj-1", contains="linear_team_id")
        out = self.refused("check-destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1",
                           "--project-id", "proj-2", contains="project_id")
        self.assertNotIn("linear_team_id", out)

    def test_created_destination_needs_done_journal_entry(self):
        args = self.dest_args(repo_how="created", proj_how="attached")
        self.refused(*args, contains="approved intent")  # no intent at all
        self.repo_intent()
        self.refused(*args, contains=f"{P}/repo")  # no journal entry yet
        self.journal(f"{P}/repo", state="pending")
        self.refused(*args, contains=f"{P}/repo")
        self.journal(f"{P}/repo", state="done", remote_id="https://github.com/acme/other")
        self.refused(*args, contains="remote_id")
        self.journal(f"{P}/repo", state="done", remote_id="git@github.com:acme/acme-intake.git")
        self.ok(*args)
        self.assertEqual(self.data()["destination"]["repo_how"], "created")

    def test_created_project_needs_done_journal_entry_and_intent_scope(self):
        args = self.dest_args(proj_how="created")
        self.intent("--repo-owner", "acme", "--repo-name", "acme-intake", "--visibility", "private")
        self.ok("approve-intent", P, "--approved-by", LEAD)
        self.refused(*args, contains="project")  # the approved intent does not cover a project
        self.intent("--project-name", "Acme intake")
        self.refused(*args, contains="approved intent")  # re-recorded, so unapproved again
        self.ok("approve-intent", P, "--approved-by", LEAD)
        self.refused(*args, contains=f"{P}/project")
        self.journal(f"{P}/project", remote_id="proj-1")
        self.ok(*args)

    def test_replace_destination_needs_flag_and_approver(self):
        self.ok(*self.dest_args())
        self.assertIn("unchanged", self.ok(*self.dest_args()))
        self.refused(*self.dest_args(proj="proj-2"), contains="--replace")
        self.refused(*self.dest_args(proj="proj-2"), "--replace", contains="--approved-by")
        self.ok(*self.dest_args(proj="proj-2"), "--replace", "--approved-by", LEAD)
        d = self.data()
        self.assertEqual(d["destination"]["project_id"], "proj-2")
        self.assertEqual(d["destination_history"][0]["destination"]["project_id"], "proj-1")


class TestApproval(BatchCase):
    def test_never_writes_under_ledger_state(self):
        self.ledger.mkdir()
        self.approve()
        self.ok("context", P)
        self.assertEqual(os.listdir(self.ledger), [])

    def test_approve_batch_records_everything(self):
        self.approve()
        a = self.data()["milestones"][M]["approval"]
        self.assertEqual(a["brief_version"], 1)
        self.assertEqual(a["approved_by"], LEAD)
        self.assertEqual(a["destination"]["repo_remote"], REMOTE)
        for k in ("brief_sha", "batch_sha"):
            self.assertEqual(len(a[k]), 64)
        self.assertIn("APPROVAL MATCHES", self.status()[1])

    def test_approve_batch_refusals(self):
        self.clear_all()
        self.refused("approve-batch", P, "--milestone", M, "--approved-by", LEAD, contains="destination")
        self.set_destination()
        self.edit(lambda d: d["milestones"][M]["clarity"].pop("T0"))
        self.refused("approve-batch", P, "--milestone", M, "--approved-by", LEAD, contains=["T0"])
        self.clear("T0")
        self.refused("approve-batch", P, "--milestone", M, "--approved-by", " ")

    def test_approve_batch_refused_when_brief_not_approved(self):
        self.set_destination()
        self.clear_all()
        (self.pdir / "briefs" / "brief-v1.md").write_text("changed\n", encoding="utf-8")
        self.refused("approve-batch", P, "--milestone", M, "--approved-by", LEAD, contains="brief_version")

    def test_no_approval(self):
        out = self.refused("approval-status", P, "--milestone", M, contains="no approval")
        self.assertNotIn("APPROVAL MATCHES", out)

    def test_coverage_change_after_approval_is_a_mismatch(self):
        self.approve()
        b = base_batch()
        b["steps"][1]["cover"] = "existing"
        self.put_batch(b)
        out = self.status()[1]
        self.assertIn("batch", out)

    def test_approval_mismatch_after_brief_change(self):
        self.approve()
        (self.pdir / "briefs" / "brief-v1.md").write_text("# Brief\nchanged scope\n", encoding="utf-8")
        out = self.refused("approval-status", P, "--milestone", M, contains="brief")
        self.assertNotIn("destination", out)
        self.assertNotIn("batch", out)

    def test_approval_mismatch_after_draft_change(self):
        self.approve()
        self.write(f"milestones/{M}/T1.md", draft_text(P, M, "T1") + "one more requirement\n")
        out = self.refused("approval-status", P, "--milestone", M, contains="batch")
        self.assertNotIn("brief", out)
        self.assertNotIn("destination", out)

    def test_approval_mismatch_after_batch_file_change(self):
        self.approve()
        b = base_batch()
        b["title"] = "A different title"
        self.put_batch(b)
        self.refused("approval-status", P, "--milestone", M, contains="batch")

    def test_approval_mismatch_after_destination_change(self):
        self.approve()
        self.ok("destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1", "--project-id", "proj-2",
                "--repo-how", "attached", "--project-how", "attached", "--replace", "--approved-by", LEAD)
        out = self.refused("approval-status", P, "--milestone", M, contains="destination")
        self.assertNotIn("brief", out)
        self.assertNotIn("batch", out)

    def test_line_endings_do_not_change_the_approval(self):
        self.approve()
        f = self.pdir / "milestones" / M / "T1.md"
        f.write_bytes(f.read_bytes().replace(b"\n", b"\r\n"))
        self.assertIn("APPROVAL MATCHES", self.status()[1])

    def test_several_differences_all_listed(self):
        self.approve()
        (self.pdir / "briefs" / "brief-v1.md").write_text("x\n", encoding="utf-8")
        self.write(f"milestones/{M}/T3.md", "x\n")
        self.refused("approval-status", P, "--milestone", M, contains=["brief", "batch"])

    def test_batch_hash_follows_the_specification(self):
        import hashlib
        self.approve()
        batch = base_batch()
        text = json.dumps(batch, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
        for d in batch["drafts"]:
            body = (self.pdir / "milestones" / M / d["file"]).read_bytes().replace(b"\r\n", b"\n")
            text += "\n" + d["id"] + ":" + hashlib.sha256(body).hexdigest()
        want = hashlib.sha256(text.encode("utf-8")).hexdigest()
        self.assertEqual(self.data()["milestones"][M]["approval"]["batch_sha"], want)


# ====================================================================== package 1b
# A small fake remote (in memory) and a publisher that follows skills/shape/product-link.md through the real
# command line. The fake counts every create call, so "no duplicate" means "the count is exactly one".

class Timeout(Exception):
    """The create happened (or not) but the caller never saw the answer."""


class Rejected(Exception):
    """The provider answered with an error and created nothing."""


class FakeRemote:
    def __init__(self):
        self.items = {"repo": [], "project": [], "issue": []}
        self.rels = {}  # (from, to) -> number of listings it is still invisible for
        self.creates = {"repo": 0, "project": 0, "issue": 0, "link": 0}
        self.n = 100

    def _id(self, kind, title):
        self.n += 1
        return {"repo": f"https://github.com/acme/{title}", "project": f"proj-{self.n}",
                "issue": f"ABC-{self.n}"}[kind]

    def seed(self, kind, title, body):
        """An object somebody else made: not a create call of the pipeline."""
        oid = self._id(kind, title)
        self.items[kind].append({"id": oid, "title": title, "body": body, "hidden": 0})
        return oid

    def create(self, kind, title, body, lose=False, invisible=0, reject=False):
        self.creates[kind] += 1
        if reject:
            raise Rejected("the provider refused the request")
        oid = self._id(kind, title)
        self.items[kind].append({"id": oid, "title": title, "body": body, "hidden": invisible})
        if lose:
            raise Timeout("no response")
        return oid

    def link(self, a, b, lose=False, invisible=0, reject=False):
        self.creates["link"] += 1
        if reject:
            raise Rejected("the provider refused the request")
        self.rels[(a, b)] = invisible
        if lose:
            raise Timeout("no response")

    def listing(self, kind):
        out = []
        for o in self.items[kind]:
            if o["hidden"] > 0:
                o["hidden"] -= 1
            else:
                out.append({k: o[k] for k in ("id", "title", "body")})
        return out

    def relations_from(self, a):
        out = []
        for (f, t), hidden in list(self.rels.items()):
            if f != a:
                continue
            if hidden > 0:
                self.rels[(f, t)] = hidden - 1
            else:
                out.append({"from": f, "to": t})
        return out

    def get(self, oid):
        return [o for kind in self.items for o in self.items[kind] if o["id"] == oid][0]

    def with_marker(self, key):
        return [o["id"] for o in self.items["issue"] if f"pipeline-id: {key}" in o["body"].splitlines()]


def sha(text):
    return hashlib.sha256(text.replace("\r\n", "\n").encode("utf-8")).hexdigest()


def link_batch():
    """T1 is blocked by the enabler T3 and by an existing issue: two link entries."""
    b = base_batch()
    b["drafts"][0]["depends"] = ["T3", "ABC-9"]
    return b


class JournalCase(BatchCase):
    """A batch plus a fake remote and a publisher that follows product-link.md."""

    def setUp(self):
        super().setUp()
        self.fake = FakeRemote()

    def key(self, t):
        return f"{P}/{M}/{t}"

    def stage(self, name, text):
        return self.write(f"reads/{name}", text)

    def entry(self, key):
        return self.data()["journal"][key]

    def state(self, key):
        return self.entry(key)["state"]

    def record_intent(self, project=True, repo=True):
        args = ["intent", P, "--linear-team", "ACME"]
        if project:
            args += ["--project-name", "Acme intake"]
        if repo:
            args += ["--repo-owner", "acme", "--repo-name", "acme-intake", "--visibility", "private"]
        self.ok(*args)

    def intent_approved(self, **kw):
        self.record_intent(**kw)
        self.ok("approve-intent", P, "--approved-by", LEAD)

    def do_entry(self, key, holder, mode=None, crash=None):
        """begin, the write on the fake, then the record. crash is None, 'before_write' or 'after_write'."""
        mode = mode or {}
        out = self.ok("begin", P, key, "--holder", holder)
        marker = [ln for ln in out.splitlines() if ln.startswith("pipeline-id:")]
        self.assertEqual(marker, [f"pipeline-id: {key}"])
        if crash == "before_write":
            return "crashed"
        e = self.entry(key)
        opts = {"lose": mode.get("lose", False), "invisible": mode.get("invisible", 0),
                "reject": mode.get("reject", False)}
        written = draft = None
        try:
            if e["kind"] == "repo":
                rid = self.fake.create("repo", "acme-intake", marker[0], **opts)
            elif e["kind"] == "project":
                rid = self.fake.create("project", "Acme intake", "Intake project\n" + marker[0], **opts)
            elif e["kind"] == "issue":
                draft = e["draft"]
                written = (self.pdir / "milestones" / M / f"{draft}.md").read_text(encoding="utf-8")
                self.assertIn(marker[0], written.splitlines())
                title = [d["title"] for d in base_batch()["drafts"] if d["id"] == draft][0]
                rid = self.fake.create("issue", title, written, **opts)
            else:
                ends = dict(ln.split(": ", 1) for ln in out.splitlines() if ln.startswith(("issue:", "blocked-by:")))
                self.fake.link(ends["issue"], ends["blocked-by"], **opts)
                rid = f"{ends['issue']}-blocked-by-{ends['blocked-by']}"
        except Timeout:
            if crash:
                return "crashed"
            self.ok("unknown", P, key, "--holder", holder, "--reason", "timeout; response lost")
            return "unknown"
        except Rejected:
            self.ok("failed", P, key, "--holder", holder, "--reason", "rejected", "--class", "transient")
            return "failed"
        if crash:
            return "crashed"
        args = ["done", P, key, "--remote-id", rid, "--holder", holder]
        if written is not None:
            args += ["--written-file", str(self.stage(f"written-{draft}.md", written))]
        self.ok(*args)
        return "done"

    def publish(self, holder="pub-a", modes=None, stop_after=None, crash_in=None, crash="after_write"):
        """product-link.md 'Publishing a batch'. Returns finished, stopped or crashed (lock still held)."""
        modes = modes or {}
        self.assertIn("APPROVAL MATCHES", self.ok("approval-status", P, "--milestone", M))
        self.ok("lock", P, "--holder", holder)
        plan = self.ok("publish-plan", P, "--milestone", M)
        processed = 0
        for key in [ln.split()[0] for ln in plan.splitlines() if ln.strip()]:
            e = self.entry(key)
            if e["state"] != "planned" or any(self.state(d) != "done" for d in e["depends"]):
                continue
            if stop_after is not None and processed >= stop_after:
                return "stopped"
            self.ok("check-destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1",
                    "--project-id", "proj-1")
            if self.do_entry(key, holder, modes.get(key), crash if key == crash_in else None) == "crashed":
                return "crashed"
            processed += 1
        self.ok("unlock", P, "--holder", holder)
        return "finished"

    def reconcile(self, key, holder="pub-b"):
        e = self.entry(key)
        if e["kind"] == "link":
            issue = self.entry("/".join(key.split("/")[:3]))["remote_id"]
            listing = self.fake.relations_from(issue)
        else:
            listing = self.fake.listing(e["kind"])
        f = self.stage("candidates.json", json.dumps(listing))
        return self.cli("reconcile", P, key, "--holder", holder, "--candidates", str(f))

    def found(self, key, holder="pub-b"):
        code, out = self.reconcile(key, holder)
        self.assertEqual(code, 0, out)
        self.assertIn("FOUND", out)
        self.assertEqual(self.state(key), "done")
        return out

    def recover_after_crash(self, key):
        """The crashed holder left the entry pending and the lock held: a new holder is refused, the lead
        forces the lock, the new holder reconciles."""
        self.assertEqual(self.state(key), "pending")
        self.refused("lock", P, "--holder", "pub-b", contains="pub-a")
        self.refused("begin", P, key, "--holder", "pub-b", contains=["pending"])
        self.ok("unlock", P, "--force", "--by", LEAD)
        self.ok("lock", P, "--holder", "pub-b")
        return self.found(key)


class TestLockAndPlans(JournalCase):
    def test_lock_is_exclusive_and_force_unlock_is_recorded(self):
        self.ok("lock", P, "--holder", "pub-a")
        self.assertIn("already", self.ok("lock", P, "--holder", "pub-a"))
        info = json.loads((self.pdir / ".lock").read_text(encoding="utf-8"))
        self.assertEqual(info["holder"], "pub-a")
        self.assertRegex(info["time"], r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$")
        self.refused("lock", P, "--holder", "pub-b", contains=["pub-a", info["time"]])
        self.refused("unlock", P, "--holder", "pub-b", contains="pub-a")
        self.refused("unlock", P, "--force", contains="--by")
        self.refused("unlock", P, "--force", "--by", " ")
        self.refused("unlock", P, "--force", "--holder", "pub-a", "--by", LEAD)
        self.assertTrue((self.pdir / ".lock").exists())
        self.ok("unlock", P, "--force", "--by", LEAD)
        self.assertFalse((self.pdir / ".lock").exists())
        ev = self.data()["lock_events"][0]
        self.assertEqual((ev["by"], ev["was_held_by"]), (LEAD, "pub-a"))
        self.ok("lock", P, "--holder", "pub-b")
        self.ok("unlock", P, "--holder", "pub-b")
        self.assertIn("no lock", self.ok("unlock", P, "--holder", "pub-b"))
        self.refused("lock", P, "--holder", "bad holder!", contains="holder")

    def test_unreadable_lock_file_refuses_everything_until_forced(self):
        (self.pdir / ".lock").write_text("not json", encoding="utf-8")
        self.refused("lock", P, "--holder", "pub-a", contains="lock file")
        self.ok("unlock", P, "--force", "--by", LEAD)
        self.ok("lock", P, "--holder", "pub-a")

    def test_plan_creation_needs_approved_intent_and_is_idempotent(self):
        self.refused("plan-creation", P, contains="intent")
        self.record_intent(repo=False)
        self.refused("plan-creation", P, contains="approved")
        self.ok("approve-intent", P, "--approved-by", LEAD)
        self.ok("plan-creation", P)
        self.assertEqual(list(self.data()["journal"]), [f"{P}/project"])
        e = self.entry(f"{P}/project")
        self.assertEqual((e["kind"], e["state"], e["attempts"], e["remote_id"], e["depends"], e["written_sha"]),
                         ("project", "planned", 0, None, [], None))
        self.assertEqual([h["to"] for h in e["history"]], ["planned"])
        audits = len(self.data()["audit"])
        self.ok("plan-creation", P)
        self.assertEqual(len(self.data()["audit"]), audits)  # nothing new, nothing written
        self.intent_approved()
        out = self.ok("plan-creation", P)
        self.assertEqual(sorted(self.data()["journal"]), sorted([f"{P}/project", f"{P}/repo"]))
        self.assertIn(f"{P}/repo repo planned", out)
        self.assertEqual(len(self.entry(f"{P}/project")["history"]), 1)

    def test_publish_plan_adds_issues_and_links_in_dependency_order(self):
        self.put_batch(link_batch())
        self.approve()
        self.intent_approved()
        self.ok("plan-creation", P)
        out = self.ok("publish-plan", P, "--milestone", M)
        j = self.data()["journal"]
        t1, t3, t0 = self.key("T1"), self.key("T3"), self.key("T0")
        l1, l2 = f"{t1}/blocked-by/T3", f"{t1}/blocked-by/ABC-9"
        self.assertEqual(sorted(k for k in j if k.startswith(f"{P}/M1")), sorted([t1, t3, t0, l1, l2]))
        self.assertNotIn(self.key("T2"), j)  # provisional: not published
        for k in (t1, t3, t0):
            self.assertEqual((j[k]["kind"], j[k]["depends"], j[k]["milestone"], j[k]["draft"]),
                             ("issue", [f"{P}/project"], M, k.split("/")[-1]))
        self.assertEqual((j[l1]["kind"], j[l1]["depends"]), ("link", [t1, t3]))
        self.assertEqual(j[l2]["depends"], [t1])
        order = [ln.split()[0] for ln in out.splitlines() if ln.strip()]
        self.assertEqual(sorted(order), sorted([t1, t3, t0, l1, l2]))
        self.assertLess(order.index(t1), order.index(l1))
        self.assertLess(order.index(t3), order.index(l1))
        self.assertLess(order.index(t1), order.index(l2))
        self.edit(lambda d: d["journal"][t1].update(state="pending"))
        audits = len(self.data()["audit"])
        self.ok("publish-plan", P, "--milestone", M)
        self.assertEqual(self.state(t1), "pending")  # existing entries are kept as they are
        self.assertEqual(len(self.data()["audit"]), audits)

    def test_publish_plan_without_a_project_entry_has_no_dependency_on_it(self):
        self.approve()
        self.ok("publish-plan", P, "--milestone", M)
        self.assertEqual(self.entry(self.key("T1"))["depends"], [])

    def test_no_link_to_a_provisional_draft(self):
        b = base_batch()
        b["drafts"][0]["depends"] = ["T2"]  # T2 is provisional on T0
        self.put_batch(b)
        self.approve()
        self.ok("publish-plan", P, "--milestone", M)
        self.assertFalse([k for k in self.data()["journal"] if "blocked-by" in k])

    def test_publish_refused_without_approval(self):
        self.refused("publish-plan", P, "--milestone", M, contains="no approval")

    def _after_change(self, change, field):
        self.approve()
        self.ok("lock", P, "--holder", "pub-a")
        self.ok("publish-plan", P, "--milestone", M)
        change()
        out = self.refused("publish-plan", P, "--milestone", M, contains=field)
        self.assertNotIn("APPROVAL MATCHES", out)
        self.refused("begin", P, self.key("T1"), "--holder", "pub-a", contains=field)
        self.assertEqual(self.state(self.key("T1")), "planned")

    def test_publish_refused_after_brief_change(self):
        self._after_change(lambda: (self.pdir / "briefs" / "brief-v1.md").write_text("changed\n", encoding="utf-8"),
                           "brief")

    def test_publish_refused_after_draft_change(self):
        self._after_change(lambda: self.write(f"milestones/{M}/T1.md", draft_text(P, M, "T1") + "more\n"), "batch")

    def test_publish_refused_after_destination_change(self):
        self._after_change(lambda: self.ok(
            "destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1", "--project-id", "proj-2",
            "--repo-how", "attached", "--project-how", "attached", "--replace", "--approved-by", LEAD),
            "destination")

    def test_journal_lists_one_line_per_entry(self):
        self.approve()
        self.ok("lock", P, "--holder", "pub-a")
        self.ok("publish-plan", P, "--milestone", M)
        t1 = self.key("T1")
        self.ok("begin", P, t1, "--holder", "pub-a")
        lines = self.ok("journal", P).splitlines()
        self.assertEqual(len(lines), 3)
        self.assertIn(f"{t1} issue pending - 1", lines)
        self.assertIn(f"{self.key('T3')} issue planned - 0", lines)


class TestBeginDoneFailed(JournalCase):
    def planned(self, holder="pub-a"):
        self.approve()
        self.ok("lock", P, "--holder", holder)
        self.ok("publish-plan", P, "--milestone", M)

    def test_begin_refusals_and_effects(self):
        self.approve()
        t1 = self.key("T1")
        self.refused("begin", P, t1, "--holder", "pub-a", contains="no journal entry")
        self.ok("publish-plan", P, "--milestone", M)
        self.refused("begin", P, t1, "--holder", "pub-a", contains="lock")  # nobody holds it
        self.ok("lock", P, "--holder", "pub-a")
        self.refused("begin", P, t1, "--holder", "pub-b", contains="pub-a")
        out = self.ok("begin", P, t1, "--holder", "pub-a")
        self.assertEqual(out.strip(), f"pipeline-id: {t1}")
        e = self.entry(t1)
        self.assertEqual((e["state"], e["attempts"]), ("pending", 1))
        self.assertEqual((e["history"][-1]["from"], e["history"][-1]["to"]), ("planned", "pending"))
        self.assertEqual(self.data()["audit"][-1]["command"], "begin")
        self.refused("begin", P, t1, "--holder", "pub-a", contains="pending")

    def test_begin_waits_for_dependencies_and_prints_link_ends(self):
        self.put_batch(link_batch())
        self.approve()
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        self.ok("publish-plan", P, "--milestone", M)
        t1, t3 = self.key("T1"), self.key("T3")
        link = f"{t1}/blocked-by/T3"
        self.refused("begin", P, t1, "--holder", "pub-a", contains=[f"{P}/project", "not done"])
        self.do_entry(f"{P}/project", "pub-a")
        self.refused("begin", P, link, "--holder", "pub-a", contains=[t1, "not done"])
        self.do_entry(t1, "pub-a")
        self.do_entry(t3, "pub-a")
        out = self.ok("begin", P, link, "--holder", "pub-a")
        self.assertIn(f"pipeline-id: {link}", out)
        self.assertIn(f"issue: {self.entry(t1)['remote_id']}", out)
        self.assertIn(f"blocked-by: {self.entry(t3)['remote_id']}", out)

    def test_begin_refuses_a_repo_the_intent_no_longer_covers(self):
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        self.intent_approved(repo=False)
        self.refused("begin", P, f"{P}/repo", "--holder", "pub-a", contains="does not cover")

    def test_done_unknown_failed_refusals(self):
        self.planned()
        t1 = self.key("T1")
        for cmd in (["done", "--remote-id", "ABC-1"], ["unknown", "--reason", "t"],
                    ["failed", "--reason", "r", "--class", "transient"]):
            self.refused(cmd[0], P, t1, *cmd[1:], "--holder", "pub-a", contains=["planned", "not pending"])
        self.ok("begin", P, t1, "--holder", "pub-a")
        self.refused("done", P, t1, "--remote-id", "abc12", "--holder", "pub-a", contains="issue key")
        self.refused("done", P, t1, "--remote-id", " ", "--holder", "pub-a")
        self.refused("done", P, t1, "--remote-id", "ABC-1", "--holder", "pub-b", contains="pub-a")
        self.refused("unknown", P, t1, "--reason", "t", "--holder", "pub-b", contains="pub-a")
        self.refused("unknown", P, t1, "--reason", " ", "--holder", "pub-a")
        self.refused("failed", P, t1, "--reason", " ", "--class", "defect", "--holder", "pub-a")
        self.assertEqual(self.cli("failed", P, t1, "--reason", "r", "--holder", "pub-a")[0], 2)  # --class needed
        outside = self.tmp / "w.md"
        outside.write_text("x", encoding="utf-8")
        self.refused("done", P, t1, "--remote-id", "ABC-1", "--holder", "pub-a", "--written-file", str(outside),
                     contains="outside")
        self.assertEqual(self.state(t1), "pending")

    def test_done_copies_the_written_text_and_stores_its_hash(self):
        self.planned()
        t1 = self.key("T1")
        self.ok("begin", P, t1, "--holder", "pub-a")
        text = draft_text(P, M, "T1")
        w = self.stage("sent.md", text.replace("\n", "\r\n"))
        self.ok("done", P, t1, "--remote-id", "ABC-1", "--holder", "pub-a", "--written-file", str(w))
        e = self.entry(t1)
        self.assertEqual((e["state"], e["remote_id"], e["written_sha"]), ("done", "ABC-1", sha(text)))
        self.assertEqual((self.pdir / "milestones" / M / "written" / "T1.md").read_bytes(),
                         w.read_bytes())
        self.refused("done", P, t1, "--remote-id", "ABC-2", "--holder", "pub-a", contains="done")
        self.ok("lock", P, "--holder", "pub-a")
        self.refused("done", P, f"{P}/nothing", "--remote-id", "x", "--holder", "pub-a", contains="no journal")

    def test_written_file_is_for_issues_only(self):
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        self.ok("begin", P, f"{P}/repo", "--holder", "pub-a")
        w = self.stage("sent.md", "x\n")
        self.refused("done", P, f"{P}/repo", "--remote-id", "https://github.com/acme/acme-intake",
                     "--holder", "pub-a", "--written-file", str(w), contains="issue")

    def test_failed_returns_to_planned_and_the_entry_can_begin_again(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(modes={t1: {"reject": True}}), "finished")
        e = self.entry(t1)
        self.assertEqual((e["state"], e["attempts"], e["remote_id"]), ("planned", 1, None))
        self.assertIn("transient", e["history"][-1]["note"])
        self.assertEqual(len(self.fake.items["issue"]), 2)  # T3 and T0 only: the rejected create made nothing
        self.assertEqual(self.publish(), "finished")
        self.assertEqual(self.entry(t1)["attempts"], 2)
        self.assertEqual(self.fake.with_marker(t1), [self.entry(t1)["remote_id"]])

    def test_holder_defaults_to_session_environment(self):
        self.approve()
        t1, t3 = self.key("T1"), self.key("T3")
        env = dict(self.env, CLAUDE_CODE_SESSION_ID="sess-1")
        self.refused("lock", P, contains="holder")
        self.refused("unlock", P, contains="holder")
        self.refused("lock", P, env=dict(self.env, CLAUDE_CODE_SESSION_ID="bad id!"), contains="holder")
        self.ok("lock", P, env=env)
        self.assertEqual(json.loads((self.pdir / ".lock").read_text(encoding="utf-8"))["holder"], "sess-1")
        self.ok("publish-plan", P, "--milestone", M)
        self.refused("begin", P, t1, contains="holder")
        self.refused("begin", P, t1, "--holder", "other", env=env, contains="sess-1")  # --holder beats the variable
        self.ok("begin", P, t1, env=env)
        self.ok("done", P, t1, "--remote-id", "ABC-1", env=env)
        self.ok("begin", P, t3, env=env)
        self.ok("unknown", P, t3, "--reason", "timeout", env=env)
        empty = self.stage("empty.json", "[]")
        self.assertEqual(self.cli("reconcile", P, t3, "--candidates", str(empty), env=env)[0], 4)
        self.refused("reconcile", P, t3, "--candidates", str(empty), contains="holder")
        self.refused("safe-repeat", P, t3, "--mechanism", "m", contains="holder")
        self.ok("unlock", P, env=env)
        self.ok("lock", P, "--holder", "explicit", env=env)
        self.assertEqual(json.loads((self.pdir / ".lock").read_text(encoding="utf-8"))["holder"], "explicit")

    def test_second_publisher_is_refused(self):
        self.approve()
        self.assertEqual(self.publish("pub-a", stop_after=1), "stopped")  # pub-a still holds the lock
        t3 = self.key("T3")
        before = dict(self.fake.creates)
        self.refused("lock", P, "--holder", "pub-b", contains="pub-a")
        self.refused("begin", P, t3, "--holder", "pub-b", contains="pub-a")
        self.ok("begin", P, t3, "--holder", "pub-a")
        self.refused("done", P, t3, "--remote-id", "ABC-2", "--holder", "pub-b", contains="pub-a")
        self.refused("unknown", P, t3, "--reason", "r", "--holder", "pub-b", contains="pub-a")
        self.refused("failed", P, t3, "--reason", "r", "--class", "defect", "--holder", "pub-b", contains="pub-a")
        self.refused("unlock", P, "--holder", "pub-b", contains="pub-a")
        self.assertEqual(self.fake.creates, before)  # the second publisher wrote nothing
        self.assertEqual(self.state(t3), "pending")
        self.ok("done", P, t3, "--remote-id", "ABC-2", "--holder", "pub-a")
        self.ok("unlock", P, "--holder", "pub-a")
        self.ok("lock", P, "--holder", "pub-b")


class TestPublicationGate(JournalCase):
    """The approval must still describe what is being published: clarity, batch membership, the provider."""

    def without(self, *gone):
        """The base batch with some drafts removed."""
        b = base_batch()
        b["drafts"] = [d for d in b["drafts"] if d["id"] not in gone]
        return b

    def reapprove(self, batch):
        self.put_batch(batch)
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)

    def planned(self, batch=None, holder="pub-a"):
        if batch:
            self.put_batch(batch)
        self.approve()
        self.ok("lock", P, "--holder", holder)
        self.ok("publish-plan", P, "--milestone", M)

    def unknown(self, t, holder="pub-a"):
        self.ok("begin", P, self.key(t), "--holder", holder)
        self.ok("unknown", P, self.key(t), "--holder", holder, "--reason", "timeout; response lost")

    def mechanism(self, name, provider):
        evidence = self.tmp / f"{name}.txt"
        evidence.write_text("same request sent twice; one object\n", encoding="utf-8")
        self.ok("verify-mechanism", "--name", name, "--provider", provider, "--evidence", str(evidence),
                "--by", LEAD)

    # ---- T6: a later verdict

    def test_a_later_unclear_verdict_stops_publication(self):
        self.planned()
        t1, t3 = self.key("T1"), self.key("T3")
        self.unknown("T1")
        self.mechanism("idem-l", "linear")
        self.clear("T1", "NOT_ACTIONABLE")
        self.refused("approval-status", P, "--milestone", M, contains="clarity")
        self.refused("publish-plan", P, "--milestone", M, contains="clarity")
        self.refused("begin", P, t3, "--holder", "pub-a", contains="clarity")
        self.refused("safe-repeat", P, t1, "--mechanism", "idem-l", "--holder", "pub-a", contains="clarity")
        self.assertEqual((self.state(t1), self.state(t3)), ("unknown", "planned"))
        self.clear("T1")
        self.assertIn("APPROVAL MATCHES", self.status()[1])

    def test_unclear_provisional_draft_does_not_block_publication(self):
        self.approve()
        self.clear("T2", "NEEDS_CLARIFICATION")  # T2 is provisional on T0
        self.assertIn("APPROVAL MATCHES", self.status()[1])

    def test_status_survives_a_malformed_batch_after_approval(self):  # guard
        self.approve()
        b = base_batch()
        b["drafts"] = "oops"
        self.write(f"milestones/{M}/batch.json", json.dumps(b))
        out = self.ok("status", P)
        self.assertIn("does not match: batch", out)
        self.assertNotIn("Traceback", out)

    # ---- T7: batch membership

    def test_begin_refuses_an_entry_whose_draft_left_the_batch(self):
        self.planned()
        self.reapprove(self.without("T3"))
        self.refused("begin", P, self.key("T3"), "--holder", "pub-a", contains="not part of the approved batch")
        self.assertEqual(self.state(self.key("T3")), "planned")

    def test_begin_refuses_an_entry_whose_draft_became_provisional(self):
        self.planned()
        b = base_batch()
        b["drafts"][0].update(depends=["T0"], provisional_on="T0")
        b["drafts"][2]["unblocks"] = ["T2", "T1"]
        self.reapprove(b)
        self.refused("begin", P, self.key("T1"), "--holder", "pub-a", contains="not part of the approved batch")
        self.assertEqual(self.state(self.key("T1")), "planned")

    def test_begin_refuses_links_whose_dependency_left_the_batch(self):
        self.planned(link_batch())
        t1, t3 = self.key("T1"), self.key("T3")
        self.assertEqual(self.do_entry(t1, "pub-a"), "done")
        self.assertEqual(self.do_entry(t3, "pub-a"), "done")
        b = link_batch()
        b["drafts"][0]["depends"] = ["T3"]
        self.reapprove(b)
        self.refused("begin", P, f"{t1}/blocked-by/ABC-9", "--holder", "pub-a",
                     contains="no longer depends on ABC-9")
        b["drafts"][0]["depends"] = []
        self.reapprove(b)
        self.refused("begin", P, f"{t1}/blocked-by/T3", "--holder", "pub-a", contains="no longer depends on T3")
        self.assertEqual(self.state(f"{t1}/blocked-by/T3"), "planned")

    def test_safe_repeat_refuses_an_entry_that_left_the_batch(self):
        self.planned()
        t3 = self.key("T3")
        self.unknown("T3")
        self.mechanism("idem-l", "linear")
        self.reapprove(self.without("T3"))
        self.refused("safe-repeat", P, t3, "--mechanism", "idem-l", "--holder", "pub-a",
                     contains="not part of the approved batch")
        self.assertEqual(self.state(t3), "unknown")

    def test_publish_plan_drops_and_saves_planned_entries_that_left_the_batch(self):
        self.planned()
        t3 = self.key("T3")
        self.assertIn(t3, self.data()["journal"])
        self.reapprove(self.without("T3"))
        p = self.proc("publish-plan", P, "--milestone", M)
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        self.assertNotIn("DROPPED", p.stdout)
        self.assertIn(f"DROPPED {t3}", p.stderr)
        d = self.data()
        self.assertNotIn(t3, d["journal"])
        self.assertEqual(d["journal_dropped"][0]["key"], t3)
        self.assertEqual(d["journal_dropped"][0]["entry"]["state"], "planned")
        self.assertEqual(d["audit"][-1]["command"], "publish-plan")
        with self.subTest("a done entry is kept as history"):
            self.reapprove(base_batch())
            self.ok("publish-plan", P, "--milestone", M)
            self.assertEqual(self.state(t3), "planned")
            self.edit(lambda x: x["journal"][t3].update(state="done", remote_id="ABC-103"))
            self.reapprove(self.without("T3"))
            p = self.proc("publish-plan", P, "--milestone", M)
            self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
            self.assertNotIn("DROPPED", p.stderr)
            self.assertEqual(self.state(t3), "done")
            self.assertEqual(len(self.data()["journal_dropped"]), 1)

    # ---- T8: the provider

    def test_safe_repeat_needs_a_github_mechanism_for_a_repo(self):
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        repo = f"{P}/repo"
        self.ok("begin", P, repo, "--holder", "pub-a")
        self.ok("unknown", P, repo, "--holder", "pub-a", "--reason", "timeout; response lost")
        self.mechanism("idem-l", "linear")
        self.refused("safe-repeat", P, repo, "--mechanism", "idem-l", "--holder", "pub-a", contains="github")
        self.assertEqual(self.state(repo), "unknown")
        self.mechanism("idem-g", "github")
        self.ok("safe-repeat", P, repo, "--mechanism", "idem-g", "--holder", "pub-a")
        self.assertEqual(self.state(repo), "pending")

    def test_safe_repeat_needs_a_linear_mechanism_for_an_issue(self):
        self.planned()
        t3 = self.key("T3")
        self.unknown("T3")
        self.mechanism("idem-g", "github")
        self.refused("safe-repeat", P, t3, "--mechanism", "idem-g", "--holder", "pub-a", contains="linear")
        self.assertEqual(self.state(t3), "unknown")
        self.mechanism("idem-l", "linear")
        self.ok("safe-repeat", P, t3, "--mechanism", "idem-l", "--holder", "pub-a")
        self.assertEqual(self.state(t3), "pending")


class TestNewProduct(JournalCase):
    def test_new_product_created_through_intent_without_placeholders(self):
        repo_key, project_key = f"{P}/repo", f"{P}/project"
        self.refused("plan-creation", P, contains="intent")
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        self.record_intent()  # re-recording clears the approval
        self.refused("begin", P, repo_key, "--holder", "pub-a", contains="intent")
        self.refused("begin", P, project_key, "--holder", "pub-a", contains="intent")
        self.ok("approve-intent", P, "--approved-by", LEAD)
        self.assertEqual(self.do_entry(repo_key, "pub-a"), "done")
        self.assertEqual(self.do_entry(project_key, "pub-a"), "done")
        repo_id, project_id = self.entry(repo_key)["remote_id"], self.entry(project_key)["remote_id"]
        self.assertEqual(repo_id, "https://github.com/acme/acme-intake")
        dest = ["destination", P, "--repo-remote", repo_id, "--linear-team-id", "team-1"]
        self.refused(*dest, "--project-id", "proj-1", "--repo-how", "created", "--project-how", "created",
                     contains="project")  # a placeholder, not the journal's id
        self.refused("destination", P, "--repo-remote", "https://github.com/acme/other", "--linear-team-id",
                     "team-1", "--project-id", project_id, "--repo-how", "created", "--project-how", "created",
                     contains="repo")
        self.ok(*dest, "--project-id", project_id, "--repo-how", "created", "--project-how", "created")
        d = self.data()["destination"]
        self.assertEqual((d["repo_remote"], d["project_id"]), (repo_id, project_id))
        self.ok("unlock", P, "--holder", "pub-a")
        self.assertEqual((self.fake.creates["repo"], self.fake.creates["project"]), (1, 1))


class TestRecovery(JournalCase):
    """A lost response and an interrupted run each end with exactly one create, found by identity."""

    def lose_creation(self, kind):
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        key = f"{P}/{kind}"
        self.assertEqual(self.do_entry(key, "pub-a", {"lose": True}), "unknown")
        self.assertEqual((self.state(key), self.entry(key)["attempts"]), ("unknown", 1))
        return key

    def test_lost_response_resumes_without_duplicate_repo(self):
        key = self.lose_creation("repo")
        out = self.found(key, "pub-a")
        self.assertIn("FOUND https://github.com/acme/acme-intake", out)
        self.assertEqual(self.fake.creates["repo"], 1)
        self.refused("begin", P, key, "--holder", "pub-a", contains="done")

    def test_lost_response_resumes_without_duplicate_project(self):
        key = self.lose_creation("project")
        out = self.found(key, "pub-a")
        self.assertIn("FOUND " + self.fake.items["project"][0]["id"], out)
        self.assertEqual((self.fake.creates["project"], self.fake.creates["repo"]), (1, 0))
        self.assertEqual(self.entry(key)["remote_id"], self.fake.items["project"][0]["id"])

    def test_lost_response_resumes_without_duplicate_issue(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(modes={t1: {"lose": True}}), "finished")
        self.assertEqual(self.state(t1), "unknown")
        self.assertEqual(self.state(self.key("T3")), "done")  # independent entries went on
        self.found(t1, "pub-a")
        self.assertEqual(self.entry(t1)["remote_id"], self.fake.with_marker(t1)[0])
        self.assertEqual(self.publish(), "finished")
        self.assertEqual(self.fake.creates["issue"], 3)

    def test_lost_response_resumes_without_duplicate_link(self):
        self.put_batch(link_batch())
        self.approve()
        link = f"{self.key('T1')}/blocked-by/T3"
        self.assertEqual(self.publish(modes={link: {"lose": True}}), "finished")
        self.assertEqual(self.state(link), "unknown")
        out = self.found(link, "pub-a")
        self.assertIn("FOUND", out)
        self.assertEqual(self.entry(link)["remote_id"],
                         f"{self.entry(self.key('T1'))['remote_id']}-blocked-by-{self.entry(self.key('T3'))['remote_id']}")
        self.assertEqual(self.publish(), "finished")
        self.assertEqual(self.fake.creates["link"], 2)
        self.assertEqual(self.fake.creates["issue"], 3)

    def crash_creation(self, kind):
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        key = f"{P}/{kind}"
        self.assertEqual(self.do_entry(key, "pub-a", crash="after_write"), "crashed")
        return key

    def test_interruption_resumes_without_duplicate_repo(self):
        key = self.crash_creation("repo")
        self.recover_after_crash(key)
        self.assertEqual(self.fake.creates["repo"], 1)

    def test_interruption_resumes_without_duplicate_project(self):
        key = self.crash_creation("project")
        self.recover_after_crash(key)
        self.assertEqual((self.fake.creates["project"], self.fake.creates["repo"]), (1, 0))

    def test_interruption_resumes_without_duplicate_issue(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(crash_in=t1), "crashed")
        self.recover_after_crash(t1)
        self.assertEqual(self.publish("pub-b"), "finished")
        self.assertEqual(self.fake.creates["issue"], 3)
        self.assertEqual(len(self.fake.items["issue"]), 3)

    def test_interruption_resumes_without_duplicate_link(self):
        self.put_batch(link_batch())
        self.approve()
        link = f"{self.key('T1')}/blocked-by/T3"
        self.assertEqual(self.publish(crash_in=link), "crashed")
        self.recover_after_crash(link)
        self.assertEqual(self.publish("pub-b"), "finished")
        self.assertEqual(self.fake.creates["link"], 2)
        self.assertEqual(len(self.fake.rels), 2)

    def test_interruption_before_the_write_needs_the_lead_to_confirm_absence(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(crash_in=t1, crash="before_write"), "crashed")
        self.ok("unlock", P, "--force", "--by", LEAD)
        self.ok("lock", P, "--holder", "pub-b")
        code, out = self.reconcile(t1)
        self.assertEqual(code, 4, out)
        self.assertEqual(self.state(t1), "pending")  # reconcile never moves an entry to planned
        self.ok("unknown", P, t1, "--holder", "pub-b", "--reason", "crashed mid-entry; unknown if written")
        self.ok("resolve", P, t1, "--by", LEAD, "--absent", "--note", "read the project: no such ticket")
        self.assertEqual(self.publish("pub-b"), "finished")
        self.assertEqual((self.entry(t1)["attempts"], self.fake.creates["issue"]), (2, 3))

    def test_invisible_create_is_not_repeated(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(modes={t1: {"lose": True, "invisible": 2}}), "finished")
        self.assertEqual(self.state(t1), "unknown")
        for _ in range(2):  # the object exists but listings do not show it yet
            code, out = self.reconcile(t1, "pub-a")
            self.assertEqual(code, 4, out)
            self.assertIn("UNRESOLVED", out)
            self.assertEqual(self.state(t1), "unknown")
            self.refused("begin", P, t1, "--holder", "pub-a", contains="unknown")
        self.assertEqual(self.publish(), "finished")  # resuming does not repeat the unknown create
        self.assertEqual(self.fake.creates["issue"], 3)
        out = self.found(t1, "pub-a")
        self.assertIn("FOUND " + self.fake.with_marker(t1)[0], out)
        self.assertEqual(self.fake.creates["issue"], 3)

    def test_title_match_is_never_adopted(self):
        self.approve()
        t1 = self.key("T1")
        stranger = self.fake.seed("issue", "Show missing items", "Somebody else's ticket.\nNo marker here.")
        self.assertEqual(self.publish(modes={t1: {"lose": True, "invisible": 1}}), "finished")
        before = (self.pdir / "product.json").read_bytes()
        code, out = self.reconcile(t1, "pub-a")
        self.assertEqual(code, 4, out)
        self.assertIn(f"CANDIDATE (title only, not attached): {stranger} Show missing items", out)
        self.assertIn("not found; the outcome stays unknown. An empty or partial listing does not show "
                      "that the create failed.", out)
        self.assertEqual((self.pdir / "product.json").read_bytes(), before)  # nothing changed
        self.assertEqual((self.state(t1), self.entry(t1)["remote_id"]), ("unknown", None))
        self.found(t1, "pub-a")
        real = self.fake.with_marker(t1)[0]
        self.assertNotEqual(real, stranger)
        self.assertEqual(self.entry(t1)["remote_id"], real)

    def test_marker_must_be_a_whole_line(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(modes={t1: {"lose": True, "invisible": 9}}), "finished")
        self.fake.seed("issue", "Mentions it", f"see pipeline-id: {t1} for details")
        code, out = self.reconcile(t1, "pub-a")
        self.assertEqual(code, 4, out)
        near = self.fake.seed("issue", "Other title", f"intro\r\n   pipeline-id: {t1}   \r\noutro")
        code, out = self.reconcile(t1, "pub-a")
        self.assertEqual(code, 0, out)
        self.assertIn(f"FOUND {near}", out)

    def test_two_objects_with_same_identity_are_unresolved(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(modes={t1: {"lose": True}}), "finished")
        twin = self.fake.seed("issue", "Show missing items (copy)", f"copy\npipeline-id: {t1}\n")
        before = (self.pdir / "product.json").read_bytes()
        code, out = self.reconcile(t1, "pub-a")
        self.assertEqual(code, 4, out)
        self.assertIn("2 objects carry pipeline-id", out)
        self.assertIn(twin, out)
        self.assertEqual((self.pdir / "product.json").read_bytes(), before)
        self.assertEqual(self.state(t1), "unknown")

    def test_two_identical_relations_are_unresolved(self):
        self.put_batch(link_batch())
        self.approve()
        link = f"{self.key('T1')}/blocked-by/T3"
        self.assertEqual(self.publish(modes={link: {"lose": True}}), "finished")
        issue, target = self.entry(self.key("T1"))["remote_id"], self.entry(self.key("T3"))["remote_id"]
        f = self.stage("rels.json", json.dumps([{"from": issue, "to": target}, {"from": issue, "to": target},
                                                 {"from": issue, "to": "ABC-9"}]))
        code, out = self.cli("reconcile", P, link, "--holder", "pub-a", "--candidates", str(f))
        self.assertEqual(code, 4, out)
        self.assertEqual(self.state(link), "unknown")

    def test_publish_interrupted_after_three_of_five_ends_with_exactly_five(self):
        self.put_batch(link_batch())
        self.approve()
        t1, t3, t0 = self.key("T1"), self.key("T3"), self.key("T0")
        self.assertEqual(self.publish("pub-a", modes={t3: {"lose": True}}, stop_after=3), "stopped")
        self.assertEqual([self.state(k) for k in (t1, t3, t0)], ["done", "unknown", "done"])
        self.refused("lock", P, "--holder", "pub-b", contains="pub-a")
        self.ok("unlock", P, "--force", "--by", LEAD)
        self.found(t3, "pub-b")
        self.assertEqual(self.publish("pub-b"), "finished")
        self.assertEqual(self.fake.creates, {"repo": 0, "project": 0, "issue": 3, "link": 2})
        self.assertEqual((len(self.fake.items["issue"]), len(self.fake.rels)), (3, 2))
        self.assertEqual({e["state"] for e in self.data()["journal"].values()}, {"done"})
        self.assertEqual(len(self.data()["journal"]), 5)

    def test_unknown_leaves_only_by_three_ways(self):
        self.approve()
        t1, t3, t0 = self.key("T1"), self.key("T3"), self.key("T0")
        self.assertEqual(self.publish(modes={k: {"lose": True} for k in (t1, t3, t0)}), "finished")
        self.ok("lock", P, "--holder", "pub-a")
        empty = self.stage("empty.json", "[]")
        for k in (t1, t3, t0):  # none of these moves an unknown entry
            self.refused("begin", P, k, "--holder", "pub-a", contains="unknown")
            self.refused("failed", P, k, "--holder", "pub-a", "--reason", "r", "--class", "transient",
                         contains="unknown")
            self.refused("done", P, k, "--remote-id", "ABC-1", "--holder", "pub-a", contains="unknown")
            code, out = self.cli("reconcile", P, k, "--holder", "pub-a", "--candidates", str(empty))
            self.assertEqual(code, 4, out)
            self.assertEqual(self.state(k), "unknown")
        self.assertEqual(self.cli("resolve", P, t1, "--by", LEAD, "--note", "n")[0], 2)  # --found or --absent
        self.refused("resolve", P, t1, "--by", " ", "--absent", "--note", "n")
        self.refused("resolve", P, t1, "--by", LEAD, "--absent", "--note", " ")
        self.refused("resolve", P, t1, "--by", LEAD, "--found", "abc12", "--note", "n", contains="issue key")
        # the lead's finding
        self.ok("resolve", P, t1, "--by", LEAD, "--absent", "--note", "read the project; no such ticket")
        self.assertEqual(self.state(t1), "planned")
        self.assertIn(LEAD, self.entry(t1)["history"][-1]["note"])
        real = self.fake.with_marker(t3)[0]
        self.ok("resolve", P, t3, "--by", LEAD, "--found", real, "--note", "found it by hand")
        self.assertEqual((self.state(t3), self.entry(t3)["remote_id"]), ("done", real))
        self.refused("resolve", P, t3, "--by", LEAD, "--absent", "--note", "n", contains="done")
        # a verified safe repeat
        mech = ["--mechanism", "idempotency-key", "--holder", "pub-a"]
        self.refused("safe-repeat", P, t0, *mech, contains="verify-mechanism")
        self.assertEqual(self.state(t0), "unknown")
        evidence = self.tmp / "connector-run.txt"
        evidence.write_text("same request sent twice; one ticket\n", encoding="utf-8")
        self.refused("verify-mechanism", "--name", "idempotency-key", "--provider", "linear",
                     "--evidence", str(self.tmp / "missing.txt"), "--by", LEAD, contains="evidence")
        self.refused("verify-mechanism", "--name", "idempotency-key", "--provider", "linear",
                     "--evidence", str(evidence), "--by", " ")
        self.assertEqual(self.cli("verify-mechanism", "--name", "m", "--provider", "jira", "--evidence",
                                  str(evidence), "--by", LEAD)[0], 2)
        self.refused("safe-repeat", P, t0, "--mechanism", "other-name", "--holder", "pub-a", contains="verify")
        self.ok("verify-mechanism", "--name", "idempotency-key", "--provider", "linear",
                "--evidence", str(evidence), "--by", LEAD)
        listed = json.loads((self.root / "verified-mechanisms.json").read_text(encoding="utf-8"))
        self.assertEqual([m["name"] for m in listed["mechanisms"]], ["idempotency-key"])
        self.refused("safe-repeat", P, t3, *mech, contains="unknown")  # done now: not unknown
        out = self.ok("safe-repeat", P, t0, *mech)
        self.assertIn(f"pipeline-id: {t0}", out)
        self.assertEqual((self.state(t0), self.entry(t0)["attempts"]), ("pending", 2))

    def test_reconcile_refusals_and_input_rules(self):
        self.approve()
        t1 = self.key("T1")
        self.ok("lock", P, "--holder", "pub-a")
        self.ok("publish-plan", P, "--milestone", M)
        f = self.stage("c.json", "[]")
        base = ["reconcile", P, t1, "--holder", "pub-a"]
        self.refused(*base, "--candidates", str(f), contains="planned")
        self.ok("begin", P, t1, "--holder", "pub-a")
        outside = self.tmp / "c.json"
        outside.write_text("[]", encoding="utf-8")
        self.refused(*base, "--candidates", str(outside), contains="outside")
        self.refused(*base, "--candidates", str(self.stage("bad.json", "{nope")), contains="JSON")
        self.refused(*base, "--candidates", str(self.stage("obj.json", '{"id": 1}')), contains="list")
        self.refused(*base, "--candidates", str(self.stage("num.json", "[1]")), contains="list")
        self.refused(*base, "--candidates", str(self.pdir / "reads" / "none.json"), contains="not found")
        self.refused("reconcile", P, t1, "--holder", "pub-b", "--candidates", str(f), contains="pub-a")
        try:
            os.symlink(str(outside), str(self.pdir / "reads" / "link.json"))
        except (OSError, NotImplementedError, AttributeError):
            pass
        else:
            self.refused(*base, "--candidates", str(self.pdir / "reads" / "link.json"), contains="outside")
        self.assertEqual(self.cli(*base, "--candidates", str(f))[0], 4)
        self.ok("done", P, t1, "--remote-id", "ABC-1", "--holder", "pub-a")
        self.refused(*base, "--candidates", str(f), contains="done")


class TestUpdates(JournalCase):
    def published(self):
        self.approve()
        self.assertEqual(self.publish(), "finished")
        t1 = self.key("T1")
        return t1, self.entry(t1)["remote_id"]

    def update(self, key, proposed, approved_by=None, remote=None, base=None):
        """product-link.md 'Updating a published ticket': the remote is written only after UPDATE OK."""
        oid = self.entry(key)["remote_id"]
        remote_text = self.fake.get(oid)["body"] if remote is None else remote
        args = ["update-check", P, key, "--remote-file", str(self.stage("remote.txt", remote_text)),
                "--base-sha", base or sha(remote_text), "--proposed-file", str(self.stage("proposed.txt", proposed))]
        if approved_by:
            args += ["--approved-by", approved_by]
        code, out = self.cli(*args)
        if code == 0:
            self.fake.get(oid)["body"] = proposed
        return code, out

    def test_insertions_only_update_is_ok_and_written_records_it(self):
        t1, oid = self.published()
        text = self.fake.get(oid)["body"]
        new = text + "Extra acceptance note.\n"
        code, out = self.update(t1, new)
        self.assertEqual(code, 0, out)
        self.assertIn("UPDATE OK", out)
        self.assertNotIn("HUMAN EDITS", out)
        self.ok("written", P, t1, "--file", str(self.stage("after.txt", new)))
        self.assertEqual(self.entry(t1)["written_sha"], sha(new))
        self.assertEqual((self.pdir / "milestones" / M / "written" / "T1.md").read_text(encoding="utf-8"), new)
        code, out = self.update(t1, new + "Another note.\n")
        self.assertEqual(code, 0, out)  # the remote still equals what was written

    def test_conflicting_remote_edit_stops_update(self):
        t1, oid = self.published()
        original = self.fake.get(oid)["body"]
        self.fake.get(oid)["body"] = original.replace("# Draft T1", "# Draft T1 - reworded by Sam")
        stored = self.fake.get(oid)["body"]
        code, out = self.update(t1, original + "A new line.\n")  # built from the old text: undoes Sam's edit
        self.assertEqual(code, 3, out)
        self.assertIn("REFUSED", out)
        self.assertIn("# Draft T1 - reworded by Sam", out)
        self.assertNotIn("UPDATE OK", out)
        self.assertEqual(self.fake.get(oid)["body"], stored)  # nothing was written to the remote
        code, out = self.update(t1, original.replace(f"pipeline-id: {t1}\n", "") + "x\n", remote=original)
        self.assertEqual(code, 3, out)
        self.assertIn(f"pipeline-id: {t1}", out)  # a removed line is listed
        code, out = self.update(t1, "pipeline-id: " + t1 + "\n\n# Draft T1\n", remote=original)  # reordered
        self.assertEqual(code, 3, out)

    def test_human_edit_needs_approval_even_for_insertions(self):
        t1, oid = self.published()
        edited = self.fake.get(oid)["body"] + "Note from Sam: the customer is blind.\n"
        self.fake.get(oid)["body"] = edited
        proposed = edited + "New acceptance line.\n"
        code, out = self.update(t1, proposed)
        self.assertEqual(code, 3, out)
        self.assertIn("HUMAN EDITS PRESENT", out)
        self.assertIn("Note from Sam: the customer is blind.", out)
        self.assertNotIn("# Draft T1", out)  # only the lines the pipeline did not write
        self.assertEqual(self.fake.get(oid)["body"], edited)
        code, out = self.update(t1, proposed, approved_by=LEAD)
        self.assertEqual(code, 0, out)
        self.assertIn("UPDATE OK", out)
        self.assertEqual(self.fake.get(oid)["body"], proposed)

    def test_update_refused_when_remote_changed_since_draft(self):
        t1, oid = self.published()
        drafted_from = self.fake.get(oid)["body"]
        changed = drafted_from + "Added by a person after the draft was made.\n"
        code, out = self.update(t1, drafted_from + "Mine.\n", remote=changed, base=sha(drafted_from))
        self.assertEqual(code, 3, out)
        self.assertIn("the ticket changed since the update was drafted; read it again", out)
        self.assertNotIn("UPDATE OK", out)
        self.assertEqual(self.fake.get(oid)["body"], drafted_from)

    def test_update_after_reconcile_has_no_written_record(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(modes={t1: {"lose": True}}), "finished")
        self.found(t1, "pub-a")
        self.assertIsNone(self.entry(t1)["written_sha"])
        oid = self.entry(t1)["remote_id"]
        proposed = self.fake.get(oid)["body"] + "More.\n"
        code, out = self.update(t1, proposed)
        self.assertEqual(code, 3, out)
        self.assertIn("HUMAN EDITS PRESENT", out)  # nothing shows what the pipeline wrote
        code, out = self.update(t1, proposed, approved_by=LEAD)
        self.assertEqual(code, 0, out)

    def test_update_and_written_refusals(self):
        t1, oid = self.published()
        text = self.fake.get(oid)["body"]
        base = ["--remote-file", str(self.stage("r.txt", text)), "--base-sha", sha(text),
                "--proposed-file", str(self.stage("p.txt", text + "x\n"))]
        self.refused("update-check", P, f"{P}/nothing", *base, contains="no journal entry")
        self.refused("update-check", P, t1, *base, "--approved-by", " ")
        outside = self.tmp / "r.txt"
        outside.write_text(text, encoding="utf-8")
        self.refused("update-check", P, t1, "--remote-file", str(outside), "--base-sha", sha(text),
                     "--proposed-file", str(self.stage("p.txt", text)), contains="outside")
        self.refused("written", P, t1, "--file", str(outside), contains="outside")
        self.refused("written", P, self.key("T9"), "--file", str(self.stage("w.txt", text)), contains="no journal")
        self.ok("lock", P, "--holder", "pub-a")
        self.ok("publish-plan", P, "--milestone", M)
        self.edit(lambda d: d["journal"][t1].update(state="planned"))
        self.refused("update-check", P, t1, *base, contains="done")
        self.refused("written", P, t1, "--file", str(self.stage("w.txt", text)), contains="done")
        self.intent_approved()
        self.ok("plan-creation", P)
        self.edit(lambda d: d["journal"][f"{P}/repo"].update(state="done", remote_id="https://github.com/acme/x"))
        self.refused("update-check", P, f"{P}/repo", *base, contains="issue")
        self.refused("written", P, f"{P}/repo", "--file", str(self.stage("w.txt", text)), contains="issue")
        self.edit(lambda d: d["journal"][t1].update(state="done"))
        self.write(f"milestones/{M}/written/T1.md", "tampered\n")
        edited = text + "Edited by a person.\n"  # the remote differs, so the pipeline's record is consulted
        self.refused("update-check", P, t1, "--remote-file", str(self.stage("r2.txt", edited)),
                     "--base-sha", sha(edited), "--proposed-file", str(self.stage("p2.txt", edited + "x\n")),
                     contains="written")


# ====================================================================== package 1c
# Progress, acceptance, next action, runs. A published milestone is set up quickly: approve, publish-plan, then
# the issue entries are marked done in product.json (publishing itself is tested above).

IDS = {"T0": "ABC-100", "T1": "ABC-101", "T2": "ABC-102", "T3": "ABC-103"}
TS = r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ"


def flow_batch():
    """T1 depends on the enabler T3; no investigation, nothing provisional."""
    b = base_batch()
    b["drafts"] = [dict(b["drafts"][0], depends=["T3"]), b["drafts"][1]]
    return b


class ProgressCase(JournalCase):
    def approve_batch(self, batch):
        self.put_batch(batch)
        self.set_destination()
        for d in batch["drafts"]:
            if not d.get("provisional_on"):
                self.clear(d["id"])
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)

    def published(self, batch=None):
        batch = batch or flow_batch()
        self.approve_batch(batch)
        self.ok("publish-plan", P, "--milestone", M)

        def mark(d):
            for e in d["journal"].values():
                if e["kind"] == "issue":
                    e["state"], e["remote_id"] = "done", IDS[e["draft"]]
        self.edit(mark)
        return batch

    def ticket(self, t, status, *extra):
        return self.ok("ticket", P, IDS[t], "--status", status, *extra)

    def head(self, rev):
        return self.ok("head", P, "--revision", rev, "--branch", "main")

    def checks(self, rev, result="pass"):
        name = f"evidence/checks-{rev}.txt"
        self.write(name, f"checks {result}\n")
        return self.ok("checks", P, "--milestone", M, "--revision", rev, "--result", result, "--evidence", name)

    def accept_args(self, rev, env, kind, fails=(), version=1):
        args = ["--milestone", M, "--revision", rev, "--environment", env, "--env-kind", kind,
                "--brief-version", str(version)]
        for s in ("S1", "S2", "S3"):
            name = f"evidence/{s.lower()}-{rev}.txt"
            self.write(name, "evidence\n")
            args += ["--check", f"{s}={'fail' if s in fails else 'pass'}@{name}"]
        return args

    def accept(self, rev="r1", env="preview-a", kind="preview", fails=(), version=1):
        return self.ok("accept", P, *self.accept_args(rev, env, kind, fails, version))

    def finished(self, rev="r1", batch=None):
        """Every ticket merged, head and passing checks at rev."""
        self.published(batch or flow_batch())
        self.ticket("T3", "merged")
        self.ticket("T1", "merged")
        self.head(rev)
        self.checks(rev)

    def state_out(self):
        return self.ok("state", P, "--milestone", M)

    def next_lines(self):
        out = self.ok("next", P)
        lines = out.splitlines()
        self.assertEqual(len(lines), 4, out)
        for line, label in zip(lines, ("Action: ", "Reason: ", "Prerequisite: ", "Done when: ")):
            self.assertTrue(line.startswith(label), out)
        return lines

    def next_is(self, action, reason, prereq, done):
        self.assertEqual(self.next_lines(), [f"Action: {action}", f"Reason: {reason}",
                                             f"Prerequisite: {prereq}", f"Done when: {done}"])

    def block(self, action, reason="no production access", clears="the owner grants access", *extra):
        return self.ok("block", P, "--action", action, "--reason", reason, "--clears-when", clears, *extra)

    def attempt(self, action, inputs, result="fail", *extra):
        args = ["attempt", P, "--action", action, "--inputs", inputs, "--result", result]
        if result == "fail":
            args += ["--class", "transient", "--retry-when", "the service is back"]
        return self.ok(*args, *extra)


class TestFindingsAndRecordedProgress(ProgressCase):
    def test_findings_copies_file_and_records_hash_for_investigations_only(self):
        text = "The intake API is not available to us.\n"
        src = self.write("inputs/f.md", text)
        self.refused("findings", P, "--milestone", M, "--draft", "T1", "--file", str(src), contains="investigation")
        self.refused("findings", P, "--milestone", M, "--draft", "T9", "--file", str(src), contains="not in the batch")
        outside = self.tmp / "out.md"
        outside.write_text(text, encoding="utf-8")
        self.refused("findings", P, "--milestone", M, "--draft", "T0", "--file", str(outside), contains="outside")
        self.refused("findings", P, "--milestone", M, "--draft", "T0", "--file", str(self.pdir / "nope.md"),
                     contains="not found")
        self.ok("findings", P, "--milestone", M, "--draft", "T0", "--file", str(src))
        self.assertEqual((self.pdir / "milestones" / M / "findings-T0.md").read_text(encoding="utf-8"), text)
        self.assertEqual(self.data()["milestones"][M]["findings"]["T0"]["sha256"], sha(text))

    def test_ticket_accepts_issue_key(self):
        self.published()
        t1 = self.key("T1")
        self.ok("ticket", P, "ABC-101", "--status", "in_progress")
        self.ok("ticket", P, t1, "--status", "pr_open", "--pr", "7")
        rec = self.data()["tickets"][t1]
        self.assertEqual((rec["status"], rec["pr"]), ("pr_open", 7))
        self.ok("ticket", P, "ABC-101", "--status", "merged", "--merge-sha", "abc1234")
        rec = self.data()["tickets"][t1]
        self.assertEqual((rec["status"], rec["pr"], rec["merge_sha"]), ("merged", 7, "abc1234"))

    def test_ticket_refusals(self):
        self.published()
        self.refused("ticket", P, "ABC-999", "--status", "todo", contains="neither")
        self.refused("ticket", P, f"{P}/M1/T9", "--status", "todo", contains="neither")
        self.assertEqual(self.cli("ticket", P, "ABC-101", "--status", "finished")[0], 2)  # argparse usage error
        self.intent_approved()
        self.ok("plan-creation", P)
        self.refused("ticket", P, f"{P}/repo", "--status", "todo", contains="not an issue")
        self.edit(lambda d: d["journal"][self.key("T1")].update(state="planned"))
        self.refused("ticket", P, self.key("T1"), "--status", "todo", contains="not done")
        self.refused("ticket", P, "ABC-101", "--status", "todo", contains="not done")  # found by its issue key
        self.refused("ticket", P, self.key("T3"), "--status", "todo", "--pr", "0", contains="--pr")

    def test_head_and_checks_refusals_and_records(self):
        self.published()
        self.refused("head", P, "--revision", "not a sha")
        self.head("r1")
        self.head("r2")
        d = self.data()
        self.assertEqual((d["head"]["revision"], d["head"]["branch"]), ("r2", "main"))
        self.write("evidence/c.txt", "ok\n")
        self.refused("checks", P, "--milestone", M, "--revision", "r2", "--result", "pass",
                     "--evidence", str(self.tmp / "c.txt"), contains="outside")
        self.refused("checks", P, "--milestone", M, "--revision", "r2", "--result", "pass",
                     "--evidence", "evidence/none.txt", contains="not found")
        self.refused("checks", P, "--milestone", "M7", "--revision", "r2", "--result", "pass",
                     "--evidence", "evidence/c.txt", contains="no batch")
        self.ok("checks", P, "--milestone", M, "--revision", "r2", "--result", "pass", "--evidence", "evidence/c.txt")
        rec = self.data()["milestones"][M]["checks"][0]
        self.assertEqual((rec["revision"], rec["result"], rec["evidence"]), ("r2", "pass", "evidence/c.txt"))


class TestAccept(ProgressCase):
    def test_accept_requires_every_milestone_step_once(self):
        self.finished()
        base = ["accept", P, "--milestone", M, "--revision", "r1", "--environment", "preview-a",
                "--env-kind", "preview", "--brief-version", "1"]
        for s in ("s1", "s2", "s3"):
            self.write(f"evidence/{s}.txt", "e\n")
        one = lambda s, r="pass": ["--check", f"{s.upper()}={r}@evidence/{s}.txt"]
        self.refused(*base, *one("s1"), *one("s2"), contains="missing checks for: S3")
        self.refused(*base, *one("s1"), *one("s2"), *one("s3"), *one("s1"), contains="more than once: S1")
        self.refused(*base, *one("s1"), *one("s2"), *one("s3"), "--check", "S4=pass@evidence/s1.txt",
                     contains="not a milestone step of M1: S4")  # S4 is a later step
        self.refused(*base, *one("s1"), *one("s2"), "--check", "S3=maybe@evidence/s3.txt", contains="--check")
        self.refused(*base, *one("s1"), *one("s2"), "--check", "S3=pass@evidence/missing.txt", contains="not found")
        self.refused(*base, *one("s1"), *one("s2"), "--check", f"S3=pass@{self.tmp / 'x.txt'}", contains="outside")
        self.assertNotIn("acceptance", self.data()["milestones"][M])
        self.ok(*base, *one("s1"), *one("s2"), *one("s3"))
        self.assertEqual(len(self.data()["milestones"][M]["acceptance"]), 1)

    def test_accept_refuses_local_as_production(self):
        self.finished()
        for env in ("local", "Local", "LOCAL"):
            with self.subTest(env=env):
                self.refused("accept", P, *self.accept_args("r1", env, "production"),
                             contains="a production acceptance needs a deployed environment, not local")
                self.assertNotIn("acceptance", self.data()["milestones"][M])
        self.accept(env="local", kind="preview")  # a local run is a preview acceptance
        rec = self.data()["milestones"][M]["acceptance"][0]
        self.assertEqual((rec["environment"], rec["env_kind"]), ("local", "preview"))

    def test_accept_records_failures_as_given(self):
        self.finished()
        self.accept(fails=("S2",))
        rec = self.data()["milestones"][M]["acceptance"][0]
        self.assertEqual((rec["revision"], rec["environment"], rec["env_kind"], rec["brief_version"]),
                         ("r1", "preview-a", "preview", 1))
        self.assertEqual(rec["checks"]["S2"]["result"], "fail")
        out = self.state_out()
        self.assertIn("not verified: preview-a (failed: S2)", out)
        self.assertNotIn("workflow verified: preview-a", out)

    def test_signoff_operational_and_outcome_refusals_before_verification(self):
        self.finished()
        args = ["--milestone", M, "--revision", "r1", "--environment", "preview-a"]
        self.refused("signoff", P, *args, "--by", LEAD, "--role", "lead", contains="no acceptance record")
        self.accept(fails=("S1",))
        self.refused("signoff", P, *args, "--by", LEAD, "--role", "lead", contains="failed: S1")
        self.write("evidence/a.txt", "a\n")
        ops = ["operational", P, *args, "--owner", "ops", "--access-evidence", "evidence/a.txt",
               "--recovery-evidence", "evidence/a.txt"]
        self.refused(*ops, contains="production")
        self.refused("outcome", P, "--milestone", M, "--measure", "m", "--value", "v", "--evidence", "evidence/a.txt",
                     contains="not Operational")


class TestAcceptanceIdentity(ProgressCase):
    def change_the_batch(self):
        changed = flow_batch()
        changed["steps"][0]["check"] = "Open the list and read the first row"
        self.approve_batch(changed)

    def operational_args(self, env="prod-a"):
        self.write("evidence/access.txt", "access ok\n")
        self.write("evidence/recovery.txt", "restore ok\n")
        return ["--milestone", M, "--revision", "r1", "--environment", env, "--owner", "ops",
                "--access-evidence", "evidence/access.txt", "--recovery-evidence", "evidence/recovery.txt"]

    def test_acceptance_records_carry_an_id_and_the_batch_hash(self):
        self.finished()
        self.accept()
        self.accept(env="prod-a", kind="production")
        recs = self.data()["milestones"][M]["acceptance"]
        self.assertEqual([r["id"] for r in recs], ["A1", "A2"])
        self.assertRegex(recs[0]["batch_sha"], r"^[0-9a-f]{64}$")
        self.assertEqual(recs[0]["batch_sha"], recs[1]["batch_sha"])

    def test_changed_batch_makes_acceptance_stale(self):
        self.finished()
        self.accept()
        self.assertIn("workflow verified: preview-a", self.state_out())
        self.change_the_batch()
        out = self.state_out()
        self.assertIn("stale: preview-a (batch changed since this acceptance)", out)
        self.assertNotIn("workflow verified: preview-a", out)
        self.refused("signoff", P, "--milestone", M, "--revision", "r1", "--environment", "preview-a",
                     "--by", LEAD, "--role", "lead", contains="stale")

    def test_reacceptance_does_not_revive_later_states(self):
        self.finished()
        self.accept(env="prod-a", kind="production")
        self.ok("signoff", P, "--milestone", M, "--revision", "r1", "--environment", "prod-a", "--by", "Dana",
                "--role", "client")
        self.ok("operational", P, *self.operational_args())
        self.ok("outcome", P, "--milestone", M, "--measure", "intake time", "--value", "down 20 percent",
                "--evidence", "evidence/access.txt")
        out = self.state_out()
        self.assertIn("acceptance recorded: yes", out)
        self.assertIn("operational: yes (prod-a at r1)", out)
        self.assertIn("summary: Outcome measured", out)
        self.change_the_batch()
        self.accept(env="prod-a", kind="production")
        out = self.state_out()
        self.assertIn("workflow verified: prod-a", out)
        self.assertIn("acceptance recorded: no", out)
        self.assertIn("operational: no", out)
        self.assertIn("outcome measured: no", out)
        self.assertNotIn("Outcome measured", out)

    def test_records_are_bound_to_the_evidence_they_authorise(self):
        self.finished()
        self.accept(env="prod-a", kind="production")
        self.ok("signoff", P, "--milestone", M, "--revision", "r1", "--environment", "prod-a", "--by", "Dana",
                "--role", "client")
        self.ok("operational", P, *self.operational_args())
        self.ok("outcome", P, "--milestone", M, "--measure", "intake time", "--value", "down 20 percent",
                "--evidence", "evidence/access.txt")
        m = self.data()["milestones"][M]
        self.assertEqual(m["signoffs"][0]["acceptance"], "A1")
        self.assertEqual((m["operational"][0]["id"], m["operational"][0]["acceptance"]), ("O1", "A1"))
        self.assertEqual(m["outcomes"][0]["operational"], "O1")

    def test_records_without_identity_count_for_nothing(self):
        self.finished()
        self.accept(env="prod-a", kind="production")
        self.ok("signoff", P, "--milestone", M, "--revision", "r1", "--environment", "prod-a", "--by", "Dana",
                "--role", "client")
        self.ok("operational", P, *self.operational_args())
        self.ok("outcome", P, "--milestone", M, "--measure", "intake time", "--value", "down 20 percent",
                "--evidence", "evidence/access.txt")

        def strip(key, field):
            def go(d):
                for r in d["milestones"][M][key]:
                    r.pop(field, None)
            self.edit(go)
        strip("outcomes", "operational")
        out = self.state_out()
        self.assertIn("operational: yes", out)
        self.assertIn("outcome measured: no", out)
        strip("operational", "acceptance")
        out = self.state_out()
        self.assertIn("operational: no", out)
        strip("signoffs", "acceptance")
        self.assertIn("acceptance recorded: no", self.state_out())

    def test_legacy_acceptance_without_batch_identity_is_stale(self):
        self.finished()
        self.accept()

        def legacy(d):
            for r in d["milestones"][M]["acceptance"]:
                r.pop("batch_sha", None)
                r.pop("id", None)
        self.edit(legacy)
        out = self.state_out()
        self.assertIn("stale: preview-a (batch changed since this acceptance)", out)
        self.assertNotIn("workflow verified: preview-a", out)

    def test_an_unchanged_batch_keeps_acceptance_verified(self):  # guard
        self.finished()
        self.accept()
        self.approve_batch(flow_batch())
        out = self.state_out()
        self.assertIn("workflow verified: preview-a", out)
        self.assertNotIn("batch changed", out)


class TestState(ProgressCase):
    def test_nothing_recorded_means_nothing_verified(self):
        self.published()
        out = self.state_out()
        self.assertIn("implementation: not complete", out)
        self.assertIn("workflow verified: none", out)
        self.assertIn("summary: Not implemented", out)
        self.assertNotRegex(out, TS)
        self.refused("state", P, "--milestone", "M7", contains="no batch")

    def test_implementation_complete_needs_merged_tickets_no_provisional_and_passing_checks(self):
        self.published(base_batch())  # T2 is provisional on T0
        for t in ("T0", "T1", "T3"):
            self.ticket(t, "merged")
        self.head("r1")
        self.checks("r1")
        out = self.state_out()
        self.assertIn("implementation: not complete (provisional drafts remain: T2)", out)
        self.accept()
        self.assertNotIn("workflow verified: preview-a", self.state_out())
        self.checks("r1", "fail")  # the latest checks record at the head decides
        self.assertIn("checks at r1 failed", self.state_out())

    def test_evidence_for_revision_a_does_not_verify_revision_b(self):
        self.finished("revA")
        self.accept("revA")
        out = self.state_out()
        self.assertIn("implementation: complete at revA", out)
        self.assertIn("workflow verified: preview-a (preview) at revA", out)
        self.signoff_args = ["signoff", P, "--milestone", M, "--revision", "revA", "--environment", "preview-a",
                             "--by", LEAD, "--role", "lead"]
        self.head("revB")
        out = self.state_out()
        self.assertIn("stale: preview-a (recorded at revA, head is revB)", out)
        self.assertNotIn("workflow verified: preview-a", out)
        self.assertNotIn("summary: Workflow verified", out)
        self.refused(*self.signoff_args, contains="stale")
        self.assertNotIn("signoffs", self.data()["milestones"][M])

    def test_new_brief_version_makes_acceptance_stale(self):
        self.finished()
        self.accept()
        self.assertIn("workflow verified: preview-a", self.state_out())
        self.ok("brief", P, "--file", str(self.write("inputs/b2.md", "A second brief\n")))
        self.assertIn("workflow verified: preview-a", self.state_out())  # v2 is not approved: not the current version
        self.ok("approve-brief", P, "--version", "2", "--approved-by", LEAD)
        out = self.state_out()
        self.assertIn("stale: preview-a (brief v1, current v2)", out)
        self.assertNotIn("workflow verified: preview-a", out)
        self.accept(version=2)
        self.assertIn("workflow verified: preview-a", self.state_out())

    def test_preview_verified_production_pending_is_reported(self):
        self.finished()
        self.accept()
        self.assertIn("summary: Workflow verified (preview preview-a); production: pending deployment\n",
                      self.state_out() + "\n")
        self.block("deploy-production", "no production access", "the owner grants access")
        self.assertIn("summary: Workflow verified (preview preview-a); production: pending deployment "
                      "(blocker: no production access)", self.state_out())
        self.ok("unblock", P, "--action", "deploy-production", "--by", LEAD, "--note", "access granted")
        self.assertNotIn("blocker", self.state_out())

    def test_both_reasons_for_a_stale_record_are_named(self):
        self.finished()
        self.accept()
        self.head("r2")
        self.ok("brief", P, "--file", str(self.write("inputs/b2.md", "A second brief\n")))
        self.ok("approve-brief", P, "--version", "2", "--approved-by", LEAD)
        out = self.state_out().splitlines()
        self.assertIn("stale: preview-a (recorded at r1, head is r2)", out)
        self.assertIn("stale: preview-a (brief v1, current v2)", out)

    def test_signoff_needs_a_verified_revision_and_environment(self):
        self.finished()
        self.accept()
        base = ["signoff", P, "--milestone", M, "--environment", "preview-a", "--by", LEAD]
        self.refused(*base, "--revision", "other", "--role", "lead", contains="at r1, not other")
        self.assertEqual(self.cli(*base, "--revision", "r1", "--role", "boss")[0], 2)  # argparse usage error
        self.refused("signoff", P, "--milestone", M, "--revision", "r1", "--environment", "elsewhere", "--by", LEAD,
                     "--role", "lead", contains="no acceptance record")
        self.ok(*base, "--revision", "r1", "--role", "client")
        out = self.state_out()
        self.assertIn("acceptance recorded: yes (client by lead on preview-a at r1)", out)
        self.head("r2")
        self.assertIn("acceptance recorded: no", self.state_out())

    def test_operational_requires_production_verification(self):
        self.finished()
        self.accept(env="preview-a", kind="preview")
        self.write("evidence/access.txt", "access ok\n")
        self.write("evidence/recovery.txt", "restore ok\n")
        ops = ["operational", P, "--milestone", M, "--revision", "r1", "--environment", "prod-a", "--owner", "ops",
               "--access-evidence", "evidence/access.txt", "--recovery-evidence", "evidence/recovery.txt"]
        self.refused(*ops, contains="no acceptance record")
        preview = list(ops)
        preview[preview.index("prod-a")] = "preview-a"
        self.refused(*preview, contains="not a production environment")
        self.accept(env="prod-a", kind="production", fails=("S3",))
        self.refused(*ops, contains="failed: S3")
        self.accept(env="prod-a", kind="production")
        self.refused(*ops[:-1], str(self.tmp / "nowhere.txt"), contains="outside")
        self.assertIn("operational: no", self.state_out())
        self.ok(*ops)
        out = self.state_out()
        self.assertIn("operational: yes (prod-a at r1)", out)
        self.assertIn("summary: Operational (production prod-a)", out)
        self.head("r2")  # a new head: the operational record no longer supports anything
        self.assertIn("operational: no", self.state_out())

    def test_outcome_requires_operational(self):
        self.finished()
        self.accept(env="prod-a", kind="production")
        self.write("evidence/e.txt", "measured\n")
        out_args = ["outcome", P, "--milestone", M, "--measure", "intake time", "--value", "down 20 percent",
                    "--evidence", "evidence/e.txt"]
        self.refused(*out_args, contains="not Operational")
        self.ok("operational", P, "--milestone", M, "--revision", "r1", "--environment", "prod-a", "--owner", "ops",
                "--access-evidence", "evidence/e.txt", "--recovery-evidence", "evidence/e.txt")
        self.refused(*out_args[:-1], "evidence/none.txt", contains="not found")
        self.ok(*out_args)
        out = self.state_out()
        self.assertIn("outcome measured: yes (intake time: down 20 percent)", out)
        self.assertIn("summary: Outcome measured", out)
        self.head("r2")
        self.assertIn("outcome measured: no", self.state_out())

    def test_environment_summary_prefers_production_and_names_signoff(self):
        self.finished()
        self.accept(env="prod-a", kind="production")
        self.assertIn("summary: Workflow verified (production prod-a)", self.state_out())
        self.ok("signoff", P, "--milestone", M, "--revision", "r1", "--environment", "prod-a", "--by", "Dana",
                "--role", "client")
        self.assertIn("summary: Workflow verified (production prod-a); acceptance recorded", self.state_out())

    def test_state_and_next_are_deterministic(self):
        def twice(label):
            a = (self.state_out(), self.ok("next", P))
            b = (self.state_out(), self.ok("next", P))
            self.assertEqual(a, b, label)
            self.assertNotRegex(a[0] + a[1], TS, label)
            return a
        self.published()
        self.ticket("T3", "pr_ready", "--pr", "4")
        self.assertIn("awaiting owner review and merge", twice("pr_ready")[1])
        self.ticket("T3", "merged")
        self.ticket("T1", "merged")
        self.head("r1")
        self.checks("r1")
        self.accept()
        self.head("r2")
        state, _ = twice("stale evidence")
        self.assertIn("stale: preview-a (recorded at r1, head is r2)", state)
        self.head("r1")
        self.block("deploy-production", "no production access", "the owner grants access")
        state, nxt = twice("missing production access")
        self.assertIn("(blocker: no production access)", state)
        self.assertIn("Action: report the blocker on deploy-production to the lead", nxt)
        self.block("tidy", "waiting on docs", "docs are ready", "--independent", "update the readme")
        self.block("work ABC-1", "reviewer away", "reviewer is back", "--independent", "write the notes")
        _, nxt = twice("active blocker")
        self.assertIn("Action: report the blocker on deploy-production", nxt)  # the first active one, by record order


class TestBlockersAndAttempts(ProgressCase):
    def test_block_and_unblock_refusals(self):
        self.block("deploy-production")
        self.refused("block", P, "--action", "deploy-production", "--reason", "x", "--clears-when", "y",
                     contains="already blocked")
        self.refused("block", P, "--action", " ", "--reason", "x", "--clears-when", "y")
        self.refused("block", P, "--action", "a", "--reason", " ", "--clears-when", "y")
        self.refused("block", P, "--action", "a", "--reason", "x", "--clears-when", " ")
        self.refused("unblock", P, "--action", "other", "--by", LEAD, "--note", "n", contains="no active blocker")
        self.refused("unblock", P, "--action", "deploy-production", "--by", " ", "--note", "n")
        self.ok("unblock", P, "--action", "deploy-production", "--by", LEAD, "--note", "granted")
        self.refused("unblock", P, "--action", "deploy-production", "--by", LEAD, "--note", "n",
                     contains="no active blocker")
        self.block("deploy-production")  # the same action can be blocked again once it was cleared
        recs = self.data()["blockers"]
        self.assertEqual([bool(b.get("unblocked")) for b in recs], [True, False])
        self.assertEqual(recs[0]["unblocked"]["by"], LEAD)

    def test_attempt_stores_only_the_hash_and_needs_class_and_retry_for_failures(self):
        self.refused("attempt", P, "--action", "a", "--inputs", "i", "--result", "fail", "--retry-when", "later",
                     contains="--class")
        self.refused("attempt", P, "--action", "a", "--inputs", "i", "--result", "fail", "--class", "defect",
                     contains="--retry-when")
        self.attempt("a", "secret-looking input text")
        rec = self.data()["attempt_log"][0]
        self.assertEqual(rec["inputs_sha256"], hashlib.sha256(b"secret-looking input text").hexdigest())
        self.assertNotIn("secret-looking", json.dumps(self.data()))
        self.attempt("a", "i", "pass")

    def test_audit_keeps_no_raw_inputs(self):
        self.attempt("a", "secret-looking input text")
        text = (self.pdir / "product.json").read_text(encoding="utf-8")
        self.assertNotIn("secret-looking", text)
        entry = self.data()["audit"][-1]
        self.assertEqual(entry["command"], "attempt")
        self.assertEqual(entry["args"]["inputs_sha256"], hashlib.sha256(b"secret-looking input text").hexdigest())
        self.assertNotIn("inputs", entry["args"])

    def test_two_failures_same_inputs_stop_and_ask(self):
        self.published()
        self.attempt("deploy-check", "inputs one")
        self.assertNotIn("ask the lead", self.ok("next", P))
        self.attempt("deploy-check", "inputs two")  # a different inputs text is not the same pair
        self.assertNotIn("ask the lead", self.ok("next", P))
        self.attempt("deploy-check", "inputs one")
        self.next_is("ask the lead how to proceed with deploy-check",
                     "deploy-check failed twice with the same inputs and has no pass since",
                     "retry only when: the service is back",
                     "the lead has decided how to proceed and deploy-check has a recorded pass")
        self.attempt("other-action", "inputs one")  # another action does not join the pair
        self.attempt("deploy-check", "inputs one", "pass")
        self.assertNotIn("ask the lead", self.ok("next", P))
        self.attempt("deploy-check", "inputs three")
        self.assertNotIn("ask the lead", self.ok("next", P))  # the pass reset the count for the action

    def test_blocked_action_not_offered_again_until_unblocked(self):
        self.published()
        self.assertEqual(self.next_lines()[0], "Action: /work ABC-103")
        self.block("/work ABC-103", "the sandbox is down", "the sandbox is back")
        out = self.ok("next", P)
        self.assertNotIn("Action: /work", out)
        self.next_is("report the blocker on /work ABC-103 to the lead", "/work ABC-103 is blocked: the sandbox is down",
                     "the sandbox is back", "/work ABC-103 is unblocked (unblock records who cleared it)")
        self.ok("unblock", P, "--action", "/work ABC-103", "--by", LEAD, "--note", "sandbox is back")
        self.assertEqual(self.next_lines()[0], "Action: /work ABC-103")


class TestNext(ProgressCase):
    def test_next_prints_exactly_four_lines(self):
        for setup in (lambda: None, lambda: self.published(), lambda: self.ticket("T3", "merged"),
                      lambda: self.block("x")):
            setup()
            p = self.proc("next", P)
            self.assertEqual(p.returncode, 0, p.stderr)
            self.assertEqual(p.stderr, "")
            self.assertEqual(len(p.stdout.splitlines()), 4, p.stdout)
            self.assertTrue(p.stdout.endswith("\n"))

    def test_next_rule_1_reconcile_unknown_or_unlocked_pending(self):
        self.published()
        t1 = self.key("T1")
        self.edit(lambda d: d["journal"][t1].update(state="unknown"))
        self.next_is(f"reconcile {t1}", f"{t1} is unknown: the outcome of its last write is not known",
                     "hold the lock and stage the destination listing under reads/",
                     f"{t1} is done (reconcile says FOUND), or the lead has recorded a finding with resolve")
        self.edit(lambda d: d["journal"][t1].update(state="pending"))
        self.next_is(f"reconcile {t1}", f"{t1} is pending and no lock is held: the holder stopped before "
                     "recording the result", "hold the lock and stage the destination listing under reads/",
                     f"{t1} is done (reconcile says FOUND), or the lead has recorded a finding with resolve")
        def both_unknown_reversed(d):  # the entry named does not depend on the order of the stored journal
            d["journal"][self.key("T3")]["state"] = "unknown"
            d["journal"][t1]["state"] = "unknown"
            d["journal"] = dict(reversed(list(d["journal"].items())))
        self.edit(both_unknown_reversed)
        self.assertEqual(self.next_lines()[0], f"Action: reconcile {t1}")
        self.edit(lambda d: d["journal"][self.key("T3")].update(state="done"))
        self.edit(lambda d: d["journal"][t1].update(state="pending"))
        self.ok("lock", P, "--holder", "pub-a")  # somebody is publishing it right now: not rule 1 (it is rule 6)
        self.assertEqual(self.next_lines()[0], "Action: publish the approved drafts of M1: T1")

    def test_next_rule_2_two_failures_ask_the_lead(self):
        self.published()
        self.attempt("publish-check", "same inputs")
        self.attempt("publish-check", "same inputs")
        self.next_is("ask the lead how to proceed with publish-check",
                     "publish-check failed twice with the same inputs and has no pass since",
                     "retry only when: the service is back",
                     "the lead has decided how to proceed and publish-check has a recorded pass")

    def test_next_rule_3_active_blocker_and_independent_work(self):
        self.published()
        self.block("deploy-production", "no production access", "the owner grants production access")
        self.next_is("report the blocker on deploy-production to the lead",
                     "deploy-production is blocked: no production access", "the owner grants production access",
                     "deploy-production is unblocked (unblock records who cleared it)")
        self.ok("unblock", P, "--action", "deploy-production", "--by", LEAD, "--note", "granted")
        self.block("deploy-production", "no production access", "the owner grants production access",
                   "--independent", "update the readme")
        self.next_is("do the independent work: update the readme (deploy-production stays blocked)",
                     "deploy-production is blocked: no production access", "the owner grants production access",
                     "deploy-production is unblocked (unblock records who cleared it)")

    def test_next_rule_4_failed_checks_diagnose(self):
        self.published()
        self.ticket("T3", "in_progress")
        self.head("r1")
        self.checks("r1", "fail")
        self.next_is("diagnose the failed checks for M1 at r1 before advancing",
                     "the latest checks record for M1 at r1 is fail (evidence evidence/checks-r1.txt)",
                     "read evidence/checks-r1.txt",
                     "checks at the head are recorded as pass")
        self.checks("r1", "pass")  # the latest record at the head wins
        self.assertEqual(self.next_lines()[0], "Action: /work ABC-103")
        self.head("r2")  # a failure at another revision is not the head's
        self.checks("r1", "fail")
        self.assertEqual(self.next_lines()[0], "Action: /work ABC-103")

    def test_next_rule_5_intent_needs_approval(self):
        self.record_intent()
        self.next_is("ask the lead to approve the creation intent",
                     "a creation intent is recorded and not approved",
                     "the lead has read what would be created", "approve-intent is recorded")
        self.ok("approve-intent", P, "--approved-by", LEAD)
        self.assertNotIn("approve the creation intent", self.ok("next", P))

    def test_next_rule_5_latest_brief_not_approved(self):
        self.ok("brief", P, "--file", str(self.write("inputs/b2.md", "Second brief\n")))
        self.next_is("ask the lead to approve brief v2", "the latest brief (v2) is not approved",
                     "the lead has read brief v2", "approve-brief records v2")
        self.ok("approve-brief", P, "--version", "2", "--approved-by", LEAD)
        self.write("briefs/brief-v2.md", "Tampered\n")
        self.next_is("ask the lead to approve brief v2", "brief v2 no longer matches its recorded hash",
                     "the lead has read brief v2", "approve-brief records v2")

    def test_next_rule_5_no_destination_while_a_batch_exists(self):
        self.next_is("create or attach the repository and Linear project",
                     "a batch exists for M1 and no destination is recorded",
                     "an approved creation intent, or the lead's decision to attach existing ones",
                     "destination is recorded after a read-back")

    def test_next_rule_5_batch_fails_validate(self):
        self.set_destination()
        b = base_batch()
        b["steps"][0]["cover"] = None
        self.put_batch(b)
        code, out = self.validate()
        first = [ln for ln in out.splitlines() if ln.startswith("- ")][0][2:]
        self.next_is(f"finish shaping M1: {first}", "validate lists 1 problem(s) in the batch for M1", "none",
                     "validate prints VALID")
        self.write(f"milestones/{M}/batch.json", "{not json")
        self.assertTrue(self.next_lines()[0].startswith("Action: finish shaping M1: "))

    def test_next_rule_5_clarity_missing_for_drafts(self):
        self.set_destination()
        self.clear("T1")
        no = "no verdict recorded"
        self.next_is("run the clarity check on T0, T3",
                     f"no current CLEAR verdict: T0 ({no}); T3 ({no})", "none",
                     "every draft has a current CLEAR verdict, or the lead's decision (clarity)")
        self.clear("T0")
        self.clear("T3", "NEEDS_CLARIFICATION")
        self.assertEqual(self.next_lines()[0], "Action: run the clarity check on T3")  # T2 is provisional: excluded

    def test_next_rule_5_batch_not_approved_or_approval_changed(self):
        self.set_destination()
        self.clear_all()
        self.next_is("approve the batch for M1",
                     "the batch for M1 is valid and every draft is clear, but no approval is recorded",
                     "the lead has seen every draft in full and the destination",
                     "approval-status prints APPROVAL MATCHES")
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)
        self.assertEqual(self.next_lines()[0], "Action: publish the approved drafts of M1: T0, T1, T3")
        self.ok("destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1", "--project-id", "proj-2",
                "--repo-how", "attached", "--project-how", "attached", "--replace", "--approved-by", LEAD)
        self.next_is("approve the batch for M1 (changed: destination)",
                     "the approval recorded for M1 no longer matches: destination",
                     "the lead has seen every draft in full and the destination",
                     "approval-status prints APPROVAL MATCHES")

    def test_next_rule_6_publish_approved_drafts(self):
        self.approve()
        self.next_is("publish the approved drafts of M1: T0, T1, T3", "no done issue entry for T0, T1, T3",
                     "approval-status prints APPROVAL MATCHES; take the lock before the first write",
                     "every approved draft has an issue entry in state done (journal)")
        self.ok("publish-plan", P, "--milestone", M)
        self.edit(lambda d: d["journal"][self.key("T1")].update(state="done", remote_id="ABC-101"))
        self.assertEqual(self.next_lines()[0], "Action: publish the approved drafts of M1: T0, T3")

    def test_next_rule_7_work_the_ticket_in_progress_or_pr_open(self):
        self.published()
        self.ticket("T3", "in_progress")
        self.next_is("/work ABC-103", "ticket ABC-103 (T3) is in_progress", "none",
                     "ticket ABC-103 reaches pr_ready or merged (record it with ticket)")
        self.ticket("T3", "pr_open")
        self.ticket("T1", "in_progress")  # the lowest-numbered draft among the open ones comes first
        self.next_is("/work ABC-101", "ticket ABC-101 (T1) is in_progress", "none",
                     "ticket ABC-101 reaches pr_ready or merged (record it with ticket)")

    def test_next_rule_7_lowest_todo_ticket_whose_dependencies_are_merged(self):
        self.published()
        self.next_is("/work ABC-103", "ticket ABC-103 (T3) is todo and every draft it depends on is merged", "none",
                     "ticket ABC-103 reaches pr_ready or merged (record it with ticket)")  # T1 waits for T3
        self.ticket("T3", "merged")
        self.next_is("/work ABC-101", "ticket ABC-101 (T1) is todo and every draft it depends on is merged",
                     "draft dependencies merged: T3",
                     "ticket ABC-101 reaches pr_ready or merged (record it with ticket)")
        self.ticket("T1", "closed")  # neither todo nor merged: not offered
        self.assertNotIn("Action: /work", self.ok("next", P))

    def test_next_rule_7_provisional_draft_is_never_named_for_work(self):
        self.published(base_batch())
        self.ticket("T1", "merged")
        self.ticket("T3", "merged")
        self.next_is("/work ABC-100", "ticket ABC-100 (T0) is todo and every draft it depends on is merged", "none",
                     "ticket ABC-100 reaches pr_ready or merged (record it with ticket)")
        self.ticket("T0", "merged")
        out = self.ok("next", P)
        self.assertNotIn("/work", out)
        self.assertNotIn("ABC-102", out)
        self.assertNotIn(self.key("T2"), self.data()["journal"])

    def test_next_rule_8_awaiting_owner_review_and_merge(self):
        self.published()
        self.ticket("T3", "pr_ready", "--pr", "7")
        self.next_is("awaiting owner review and merge of ABC-103 (T3)",
                     "ticket ABC-103 (T3) is pr_ready (pull request #7)",
                     "this action is the owner's: review and merge the pull request",
                     "ticket ABC-103 is recorded as merged")

    def test_next_rule_9_accept_milestone(self):
        self.finished()
        reason = "all 2 issue entries of M1 are merged and there is no current acceptance record"
        prereq = "the integration branch head is read (head) and the profile's checks run at it"
        done = "accept records every milestone step and state reports Workflow verified"
        self.next_is("run accept-milestone for M1", reason, prereq, done)
        self.accept(fails=("S2",))  # a current record that does not pass is not an acceptance
        self.next_is("run accept-milestone for M1", reason.replace("is no current acceptance record",
                     "is no current acceptance record that passes every check"), prereq, done)

    def test_next_rule_10_deploy_or_record_why_not(self):
        self.finished()
        self.accept()
        self.next_is("deploy to production, or record why not",
                     "Workflow verified in preview preview-a; no production environment is verified",
                     "this action is the lead's: the lead deploys, or records why not "
                     "(block --action deploy-production)",
                     "a production environment is verified (accept), or the reason is recorded")

    def test_next_rule_11_shape_the_next_milestone(self):
        self.finished()
        self.accept(env="prod-a", kind="production")
        self.next_is("shape the next milestone (M2)",
                     "no earlier rule applies (M1: Workflow verified (production prod-a))",
                     "an approved brief (v1)", "a valid batch for M2 exists (validate prints VALID)")

    def test_next_rules_apply_in_order(self):
        self.published()
        t1 = self.key("T1")
        self.ticket("T3", "pr_ready")
        self.assertTrue(self.next_lines()[0].startswith("Action: awaiting owner"))
        self.ok("brief", P, "--file", str(self.write("inputs/b2.md", "Second brief\n")))
        self.assertEqual(self.next_lines()[0], "Action: ask the lead to approve brief v2")  # 5 before 7 and 8
        self.block("x")
        self.assertTrue(self.next_lines()[0].startswith("Action: report the blocker"))  # 3 before 5
        self.attempt("y", "i")
        self.attempt("y", "i")
        self.assertTrue(self.next_lines()[0].startswith("Action: ask the lead how to proceed"))  # 2 before 3
        self.edit(lambda d: d["journal"][t1].update(state="unknown"))
        self.assertEqual(self.next_lines()[0], f"Action: reconcile {t1}")  # 1 before 2

    def test_unavailable_integration_keeps_dependent_ticket_unpublished(self):
        self.published(base_batch())  # T2 (notify) is provisional on the investigation T0
        t2 = self.key("T2")
        self.ticket("T0", "merged")
        text = "Findings: the intake API is not available to us; the notification cannot be built as drafted.\n"
        self.ok("findings", P, "--milestone", M, "--draft", "T0", "--file", str(self.write("inputs/f.md", text)))
        self.ok("publish-plan", P, "--milestone", M)  # findings never publish a provisional draft
        self.assertNotIn(t2, self.data()["journal"])
        self.ok("lock", P, "--holder", "pub-a")
        self.refused("begin", P, t2, "--holder", "pub-a", contains="no journal entry")
        out = self.ok("next", P)  # it asks for the revision; it never names the provisional ticket for /work
        self.assertNotIn("ABC-102", out)
        self.assertNotIn("/work", out)
        self.assertEqual(self.next_lines()[0], "Action: revise or confirm T2 after the findings of T0")
        # the skill revises the draft after the findings: provisional_on removed, confirmed_after set
        b = base_batch()
        b["drafts"][3].pop("provisional_on")
        b["drafts"][3]["confirmed_after"] = "T0"
        self.put_batch(b)
        self.write(f"milestones/{M}/T2.md", draft_text(P, M, "T2") + "Revised after the T0 findings.\n")
        self.assertEqual(self.next_lines()[0], "Action: run the clarity check on T2")
        self.clear("T2")
        self.assertEqual(self.next_lines()[0], "Action: approve the batch for M1 (changed: batch)")
        self.refused("publish-plan", P, "--milestone", M, contains="batch")  # still the old approval
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)
        self.ok("publish-plan", P, "--milestone", M)
        self.assertEqual(self.state(t2), "planned")
        self.ok("begin", P, t2, "--holder", "pub-a")
        self.ok("done", P, t2, "--remote-id", "ABC-102", "--holder", "pub-a")
        self.ok("unlock", P, "--holder", "pub-a")
        self.ticket("T1", "merged")
        self.ticket("T3", "merged")
        self.next_is("/work ABC-102", "ticket ABC-102 (T2) is todo and every draft it depends on is merged",
                     "draft dependencies merged: T0", "ticket ABC-102 reaches pr_ready or merged (record it with ticket)")


class TestProvisionalDrafts(ProgressCase):
    """Drafts with provisional_on: next asks for findings, then for the revision, and never says accept."""

    def two_provisional(self):
        b = base_batch()
        b["drafts"].append({"id": "T4", "title": "Notify by letter", "type": "outcome", "file": "T4.md",
                            "depends": ["T0"], "provisional_on": "T0"})
        return b

    def record_findings(self):
        self.ok("findings", P, "--milestone", M, "--draft", "T0",
                "--file", str(self.write("inputs/f.md", "The integration is not available.\n")))

    def test_next_offers_revision_after_findings(self):
        self.published(base_batch())
        self.ticket("T0", "merged")
        self.record_findings()
        self.next_is("revise or confirm T2 after the findings of T0",
                     "T2 is provisional on T0 and the findings are recorded (milestones/M1/findings-T0.md)",
                     "the findings of T0 are recorded (findings)",
                     "T2 has confirmed_after: T0 and no provisional_on, its clarity is CLEAR, and the batch is "
                     "approved again")

    def test_next_revision_after_findings_lists_several_drafts_sorted(self):
        self.published(self.two_provisional())
        self.ticket("T0", "merged")
        self.record_findings()
        self.next_is("revise or confirm T2, T4 after the findings of T0",
                     "T2, T4 are provisional on T0 and the findings are recorded (milestones/M1/findings-T0.md)",
                     "the findings of T0 are recorded (findings)",
                     "T2 has confirmed_after: T0 and no provisional_on; T4 has confirmed_after: T0 and no "
                     "provisional_on, their clarity is CLEAR, and the batch is approved again")

    def test_next_revision_comes_after_the_approval_check(self):
        self.published(base_batch())
        self.ticket("T0", "merged")
        self.record_findings()
        self.ok("destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1", "--project-id", "proj-2",
                "--repo-how", "attached", "--project-how", "attached", "--replace", "--approved-by", LEAD,
                "--published", "replan")
        self.assertEqual(self.next_lines()[0], "Action: approve the batch for M1 (changed: destination)")

    def test_next_asks_for_findings_when_investigation_merged(self):
        self.published(base_batch())
        self.ticket("T1", "merged")
        self.ticket("T3", "merged")
        self.ticket("T0", "in_progress")  # while the investigation is open the existing rules apply
        self.assertEqual(self.next_lines()[0], "Action: /work ABC-100")
        self.ticket("T0", "merged")
        self.next_is("record the findings of T0 (its ticket is merged)",
                     "T2 is provisional on T0, whose ticket is merged and has no findings recorded",
                     "the investigation's findings are written to a file inside the product folder",
                     "findings is recorded for T0")
        self.record_findings()
        self.assertEqual(self.next_lines()[0], "Action: revise or confirm T2 after the findings of T0")

    def test_next_never_says_accept_while_provisional_drafts_remain(self):
        self.published(base_batch())
        for t in ("T1", "T3", "T0"):
            self.ticket(t, "merged")
        self.head("r1")
        self.checks("r1")
        for setup in (lambda: None, self.record_findings):
            setup()
            out = self.ok("next", P)
            self.assertNotIn("accept-milestone", out)
            self.assertNotIn("/work", out)
        # no rule above applies: a ticket the pipeline cannot advance (closed) leaves rule 11, naming the waiters
        self.ticket("T0", "closed")
        self.edit(lambda d: d["milestones"][M]["findings"].pop("T0"))
        out = self.next_lines()
        self.assertEqual(out[0], "Action: shape the next milestone (M2)")
        self.assertIn("drafts waiting on an investigation: T2 (on T0)", out[1])
        self.assertNotIn("accept-milestone", "".join(out))


class TestDestinationReplacement(ProgressCase):
    """Replacing a destination: the lead decides what happens to published tickets and recorded progress."""

    REPO2 = "https://github.com/acme/acme-intake-2"

    def replace(self, *extra, repo=REMOTE, team="team-1", proj="proj-2"):
        return ["destination", P, "--repo-remote", repo, "--linear-team-id", team, "--project-id", proj,
                "--repo-how", "attached", "--project-how", "attached", "--replace", "--approved-by", LEAD, *extra]

    def add_issue(self, milestone, draft, remote_id, state="done"):
        key = f"{P}/{milestone}/{draft}"

        def put(d):
            d["journal"][key] = {"key": key, "kind": "issue", "milestone": milestone, "draft": draft,
                                 "state": state, "remote_id": remote_id, "depends": [], "attempts": 0,
                                 "written_sha": None, "history": []}
        self.edit(put)
        return key

    def listing(self, skip=(), body=None):
        """What reading the new project would return: every done issue entry with its marker."""
        out = []
        for key, e in self.data()["journal"].items():
            if e["kind"] == "issue" and e["state"] == "done" and e["remote_id"] not in skip:
                out.append({"id": e["remote_id"], "title": key,
                            "body": body if body is not None else f"# t\n\npipeline-id: {key}\n"})
        return self.stage("listing.json", json.dumps(out))

    def published_in_two_milestones(self):
        self.published()
        return self.add_issue("M2", "T1", "ABC-200")

    def test_project_change_with_published_issues_needs_a_decision(self):
        self.published_in_two_milestones()
        before = self.data()
        self.refused(*self.replace(), contains="--published")
        d = self.data()
        self.assertEqual(d["destination"]["project_id"], "proj-1")
        self.assertEqual(d["journal"], before["journal"])
        self.assertNotIn("destination_history", d)

    def test_keep_refused_across_teams(self):
        self.published_in_two_milestones()
        out = self.refused(*self.replace("--published", "keep", "--published-listing", str(self.listing()),
                                         team="team-2"), contains="replan")
        self.assertIn("team", out)
        self.assertEqual(self.data()["destination"]["linear_team_id"], "team-1")

    def test_keep_verifies_every_published_issue_in_the_listing(self):
        m2 = self.published_in_two_milestones()
        journal = copy.deepcopy(self.data()["journal"])
        self.refused(*self.replace("--published", "keep"), contains="--published-listing")
        out = self.refused(*self.replace("--published", "keep", "--published-listing",
                                         str(self.listing(skip=("ABC-200",)))), contains=m2)
        self.assertNotIn(self.key("T1"), out)
        out = self.refused(*self.replace("--published", "keep", "--published-listing",
                                         str(self.listing(body="no marker here\n"))), contains=m2)
        self.assertIn(self.key("T1"), out)
        self.assertEqual(self.data()["destination"]["project_id"], "proj-1")
        self.ok(*self.replace("--published", "keep", "--published-listing", str(self.listing())))
        d = self.data()
        self.assertEqual(d["destination"]["project_id"], "proj-2")
        self.assertEqual(d["journal"], journal)
        rec = d["destination_history"][-1]
        self.assertEqual(rec["destination"]["project_id"], "proj-1")
        self.assertEqual((rec["published"], rec["verified_by"]), ("keep", LEAD))
        for key in (self.key("T1"), self.key("T3"), m2):
            self.assertIn(key, rec["retained"])
        self.assertIn(f"{P}/M1/T1/blocked-by/T3", rec["retained"])  # link entries move with their issues
        self.assertEqual((rec["archived_journal"], rec["archived_tickets"], rec["progress"]), ({}, {}, None))

    def test_replan_archives_all_milestones_and_written_text(self):
        m2 = self.published_in_two_milestones()
        text = draft_text(P, M, "T1") + "what the pipeline wrote\n"
        self.ok("written", P, self.key("T1"), "--file", str(self.stage("w-T1.md", text)))
        self.ticket("T1", "in_progress")
        self.ticket("T3", "merged")
        self.head("r1")
        old = self.data()
        self.assertEqual(old["journal"][self.key("T1")]["written_sha"], sha(text))
        self.ok(*self.replace("--published", "replan"))
        d = self.data()
        for key in (self.key("T1"), self.key("T3"), m2, f"{P}/M1/T1/blocked-by/T3"):
            self.assertNotIn(key, d["journal"])
        rec = d["destination_history"][-1]
        self.assertEqual(rec["published"], "replan")
        self.assertEqual(rec["archived_journal"][m2]["remote_id"], "ABC-200")
        self.assertEqual(rec["archived_journal"][self.key("T1")]["remote_id"], "ABC-101")
        self.assertEqual(set(rec["archived_tickets"]), {self.key("T1"), self.key("T3")})
        self.assertFalse(d.get("tickets"))
        self.assertEqual(d["head"]["revision"], "r1")  # a project change leaves the repository's facts alone
        moved = self.pdir / "milestones" / M / "written" / "replaced-1" / "T1.md"
        self.assertTrue(moved.is_file())
        self.assertTrue((self.pdir / "milestones" / M / "written" / "T1.md").is_file())  # copied, not moved
        archived = rec["archived_journal"][self.key("T1")]
        self.assertEqual(archived["written_sha"], sha(text))
        self.assertEqual(sha(moved.read_text(encoding="utf-8")), archived["written_sha"])
        self.assertEqual(archived["written_file"], f"milestones/{M}/written/replaced-1/T1.md")
        # the batch is approved again and published again; the archived text cannot be overwritten
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)
        self.ok("publish-plan", P, "--milestone", M)
        self.assertEqual(self.state(self.key("T1")), "planned")
        self.assertIsNone(self.entry(self.key("T1"))["remote_id"])
        self.assertEqual(sha(moved.read_text(encoding="utf-8")), sha(text))

    def written_T1(self, text):
        self.published()
        self.ok("written", P, self.key("T1"), "--file", str(self.stage("w-T1.md", text)))
        return self.pdir / "milestones" / M / "written"

    def test_replan_copies_written_text_and_keeps_the_original(self):
        text = draft_text(P, M, "T1") + "what the pipeline wrote\n"
        base = self.written_T1(text)
        self.ok(*self.replace("--published", "replan"))
        original, copy_ = base / "T1.md", base / "replaced-1" / "T1.md"
        self.assertTrue(original.is_file())
        self.assertTrue(copy_.is_file())
        self.assertEqual(original.read_bytes(), copy_.read_bytes())
        archived = self.data()["destination_history"][-1]["archived_journal"][self.key("T1")]
        self.assertEqual(archived["written_file"], f"milestones/{M}/written/replaced-1/T1.md")
        self.assertEqual(archived["written_sha"], sha(text))

    def test_replan_retry_after_a_failed_save_links_the_archived_text(self):
        text = draft_text(P, M, "T1") + "what the pipeline wrote\n"
        base = self.written_T1(text)
        before_replan = (self.pdir / "product.json").read_bytes()
        self.ok(*self.replace("--published", "replan"))
        # the save is what failed: the record is as it was, but the copy was already made
        (self.pdir / "product.json").write_bytes(before_replan)
        self.assertTrue((base / "T1.md").is_file())
        self.assertTrue((base / "replaced-1" / "T1.md").is_file())
        self.ok(*self.replace("--published", "replan"))
        d = self.data()
        archived = d["destination_history"][-1]["archived_journal"][self.key("T1")]
        self.assertEqual(archived["written_file"], f"milestones/{M}/written/replaced-1/T1.md")
        self.assertEqual(archived["written_sha"], sha(text))
        self.assertEqual(d["destination"]["project_id"], "proj-2")
        self.assertEqual((base / "T1.md").read_text(encoding="utf-8"), text)
        self.assertEqual((base / "replaced-1" / "T1.md").read_text(encoding="utf-8"), text)

    def test_replan_copy_that_fails_midway_leaves_nothing_behind_and_a_retry_succeeds(self):
        text = draft_text(P, M, "T1") + "what the pipeline wrote\n"
        base = self.written_T1(text)
        record = (self.pdir / "product.json").read_bytes()
        mod = load_portfolio()

        def half_then_fail(fsrc, fdst, *args):
            fdst.write(fsrc.read(10))
            raise OSError(28, "No space left on device")

        def copyfile_half_then_fail(src, dst, *args, **kwargs):  # the same failure for a whole-file copy call
            with open(src, "rb") as fsrc, open(dst, "wb") as fdst:
                half_then_fail(fsrc, fdst)

        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), \
                mock.patch.object(mod.shutil, "copyfileobj", half_then_fail), \
                mock.patch.object(mod.shutil, "copyfile", copyfile_half_then_fail), \
                contextlib.redirect_stdout(out):
            with self.assertRaises(OSError):
                mod.main(self.replace("--published", "replan"))
        archive = base / "replaced-1"
        self.assertFalse((archive / "T1.md").exists())
        self.assertEqual(list(archive.iterdir()) if archive.exists() else [], [])  # no temporary file either
        self.assertEqual((self.pdir / "product.json").read_bytes(), record)
        self.assertEqual((base / "T1.md").read_text(encoding="utf-8"), text)
        self.ok(*self.replace("--published", "replan"))
        archived = self.data()["destination_history"][-1]["archived_journal"][self.key("T1")]
        self.assertEqual(archived["written_file"], f"milestones/{M}/written/replaced-1/T1.md")
        self.assertEqual((archive / "T1.md").read_text(encoding="utf-8"), text)
        self.assertEqual([p.name for p in archive.iterdir()], ["T1.md"])

    def test_replan_refuses_a_different_text_at_the_archive_path(self):
        text = draft_text(P, M, "T1") + "what the pipeline wrote\n"
        base = self.written_T1(text)
        other = base / "replaced-1" / "T1.md"
        other.parent.mkdir(parents=True)
        other.write_text("someone else's text\n", encoding="utf-8")
        before = self.data()
        out = self.refused(*self.replace("--published", "replan"), contains="already holds a different text")
        self.assertIn(f"milestones/{M}/written/replaced-1/T1.md", out)
        self.assertEqual(self.data(), before)
        self.assertEqual((base / "T1.md").read_text(encoding="utf-8"), text)
        self.assertEqual(other.read_text(encoding="utf-8"), "someone else's text\n")

    def test_second_replan_does_not_reuse_the_archive_folder(self):
        self.published()
        text = draft_text(P, M, "T1") + "first\n"
        self.ok("written", P, self.key("T1"), "--file", str(self.stage("w1.md", text)))
        self.ok(*self.replace("--published", "replan"))
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)
        self.ok("publish-plan", P, "--milestone", M)

        def done(d):
            e = d["journal"][self.key("T1")]
            e["state"], e["remote_id"] = "done", "ABC-301"
        self.edit(done)
        text2 = draft_text(P, M, "T1") + "second\n"
        self.ok("written", P, self.key("T1"), "--file", str(self.stage("w2.md", text2)))
        self.ok(*self.replace("--published", "replan", proj="proj-3"))
        base = self.pdir / "milestones" / M / "written"
        self.assertEqual(sha((base / "replaced-1" / "T1.md").read_text(encoding="utf-8")), sha(text))
        self.assertEqual(sha((base / "replaced-2" / "T1.md").read_text(encoding="utf-8")), sha(text2))

    def test_replacement_waits_for_pending_and_unknown(self):
        self.published_in_two_milestones()
        for state in ("pending", "unknown"):
            with self.subTest(state=state):
                self.edit(lambda d: d["journal"][self.key("T3")].update(state=state))
                self.refused(*self.replace("--published", "replan"), contains="pending or unknown")
                self.refused(*self.replace(), contains="pending or unknown")
                self.assertEqual(self.data()["destination"]["project_id"], "proj-1")
                self.assertIn(self.key("T3"), self.data()["journal"])

    def test_planned_entries_alone_need_no_decision(self):
        self.approve_batch(flow_batch())
        self.ok("publish-plan", P, "--milestone", M)
        self.assertEqual(self.state(self.key("T1")), "planned")
        self.ok(*self.replace())
        self.assertEqual(self.data()["destination"]["project_id"], "proj-2")
        self.assertEqual(self.state(self.key("T1")), "planned")

    def test_decision_flags_need_replace(self):
        self.published()
        base = self.replace()
        base.remove("--replace")
        base = base[:-2]  # without --approved-by <lead>
        for flag in (["--published", "replan"], ["--progress", "reset"], ["--published-listing", "x.json"]):
            with self.subTest(flag=flag):
                self.refused(*base, *flag, contains="--replace")
        self.assertEqual(self.data()["destination"]["project_id"], "proj-1")

    def progress_everywhere(self):
        self.finished()
        self.accept(env="prod-a", kind="production")
        self.write("evidence/e.txt", "ok\n")
        self.ok("operational", P, "--milestone", M, "--revision", "r1", "--environment", "prod-a", "--owner", "ops",
                "--access-evidence", "evidence/e.txt", "--recovery-evidence", "evidence/e.txt")
        self.ok("outcome", P, "--milestone", M, "--measure", "intake time", "--value", "down 20 percent",
                "--evidence", "evidence/e.txt")
        self.assertIn("summary: Outcome measured", self.state_out())

    def test_repository_change_needs_a_progress_decision(self):
        self.progress_everywhere()
        journal = copy.deepcopy(self.data()["journal"])
        out = self.refused(*self.replace(repo=self.REPO2, proj="proj-1"), contains="--progress")
        self.assertIn("acme/acme-intake", out)
        self.assertEqual(self.data()["destination"]["repo_remote"], REMOTE)
        self.ok(*self.replace("--progress", "reset", repo=self.REPO2, proj="proj-1"))
        d = self.data()
        self.assertEqual(d["destination"]["repo_remote"], self.REPO2)
        self.assertEqual(d["journal"], journal)
        out = self.state_out()
        self.assertIn("implementation: not complete", out)
        self.assertIn("operational: no", out)
        self.assertIn("outcome measured: no", out)
        self.assertNotIn("summary: Outcome measured", out)
        rec = d["destination_history"][-1]
        self.assertEqual(rec["progress"], "reset")
        arch = rec["archived_progress"]
        self.assertEqual(arch["head"]["revision"], "r1")
        self.assertEqual(arch["milestones"][M]["acceptance"][0]["environment"], "prod-a")
        for kind in ("checks", "operational", "outcomes"):
            self.assertTrue(arch["milestones"][M][kind], kind)
        self.assertEqual(set(arch["tickets"]), {self.key("T1"), self.key("T3")})
        self.assertIsNone(d.get("head"))
        self.assertFalse(d.get("tickets"))
        for kind in ("checks", "acceptance", "signoffs", "operational", "outcomes"):
            self.assertFalse(d["milestones"][M].get(kind), kind)
        self.assertTrue(d["head_history"])  # the history of heads stays

    def test_repository_change_keeping_progress(self):
        self.progress_everywhere()
        self.ok(*self.replace("--progress", "keep", repo=self.REPO2, proj="proj-1"))
        d = self.data()
        self.assertEqual(d["destination_history"][-1]["progress"], "keep")
        self.assertEqual(d["head"]["revision"], "r1")
        self.assertIn("summary: Outcome measured", self.state_out())

    def test_repository_change_without_progress_needs_no_decision(self):
        self.approve_batch(flow_batch())
        self.ok(*self.replace(repo=self.REPO2, proj="proj-1"))
        self.assertEqual(self.data()["destination"]["repo_remote"], self.REPO2)

    def test_team_and_repository_change_needs_both_decisions(self):
        self.published_in_two_milestones()
        self.head("r1")
        self.refused(*self.replace("--published", "replan", repo=self.REPO2), contains="--progress")
        self.refused(*self.replace("--progress", "keep", repo=self.REPO2), contains="--published")
        self.ok(*self.replace("--published", "replan", "--progress", "keep", repo=self.REPO2))
        rec = self.data()["destination_history"][-1]
        self.assertEqual((rec["published"], rec["progress"]), ("replan", "keep"))


class TestRemovedIssues(ProgressCase):
    def test_removed_done_issue_is_not_active_work(self):
        self.published(flow_batch())
        only_t1 = flow_batch()
        only_t1["drafts"] = [dict(only_t1["drafts"][0], depends=[])]
        self.approve_batch(only_t1)
        self.ticket("T3", "in_progress")
        out = self.next_lines()
        self.assertEqual(out[0], "Action: /work ABC-101")  # the removed T3 is not offered
        self.ticket("T1", "merged")
        self.head("r1")
        self.checks("r1")
        out = self.state_out()
        self.assertIn("implementation: complete at r1", out)
        self.assertEqual(self.data()["tickets"][self.key("T3")]["status"], "in_progress")


class TestNextWithoutABatch(PortfolioCase):
    def test_next_rule_11_shape_the_brief_and_the_first_milestone(self):
        self.init()
        lines = self.ok("next", P).splitlines()
        self.assertEqual(lines, ["Action: shape the brief", "Reason: no brief is recorded",
                                 "Prerequisite: an idea, a client message or an audit saved under inputs/",
                                 "Done when: a brief is recorded (brief) and approved (approve-brief)"])
        self.ok("brief", P, "--file", str(self.write("inputs/b.md", "Brief\n")))
        self.assertEqual(self.ok("next", P).splitlines()[0], "Action: ask the lead to approve brief v1")
        self.ok("approve-brief", P, "--version", "1", "--approved-by", LEAD)
        self.assertEqual(self.ok("next", P).splitlines(), [
            "Action: shape the next milestone (M1)", "Reason: no milestone has a batch yet",
            "Prerequisite: an approved brief (v1)", "Done when: a valid batch for M1 exists (validate prints VALID)"])

    def test_product_md_shows_next(self):
        self.init()
        for step in (lambda: None, lambda: self.ok("brief", P, "--file", str(self.write("inputs/b.md", "Brief\n"))),
                     lambda: self.ok("approve-brief", P, "--version", "1", "--approved-by", LEAD)):
            step()
            nxt = self.ok("next", P)
            text = (self.pdir / "product.md").read_text(encoding="utf-8")
            self.assertTrue(text.endswith("## Next\n\n" + nxt), text)  # nxt ends with its own newline
            self.assertNotIn("not available yet", text)


class TestRuns(ProgressCase):
    def test_runs_are_never_deleted_and_counted_by_outcome(self):
        r1 = self.ok("run-start", P, "--milestone", M, "--eligible", "yes", "--limits", "synthetic data", "--by",
                     "Dana").strip()
        r2 = self.ok("run-start", P, "--milestone", M, "--eligible", "no", "--limits", "the lead helped", "--by",
                     "Dana").strip()
        r3 = self.ok("run-start", P, "--milestone", M, "--eligible", "yes", "--limits", "synthetic data", "--by",
                     "Dana").strip()
        r4 = self.ok("run-start", P, "--milestone", M, "--eligible", "yes", "--limits", "synthetic data", "--by",
                     "Dana").strip()
        self.assertEqual((r1, r2, r3, r4), ("R1", "R2", "R3", "R4"))
        self.ok("run-end", P, "--run", r1, "--outcome", "first-attempt", "--note", "clean")
        self.ok("run-end", P, "--run", r2, "--outcome", "first-attempt", "--note", "clean but ineligible")
        self.ok("run-end", P, "--run", r3, "--outcome", "after-recovery", "--note", "one retry")
        self.refused("run-end", P, "--run", r1, "--outcome", "failed", "--note", "again", contains="already ended")
        self.refused("run-end", P, "--run", "R9", "--outcome", "failed", "--note", "n", contains="no run R9")
        self.refused("run-end", P, "--run", r4, "--outcome", "failed", "--note", " ")
        self.assertEqual(len(self.data()["runs"]), 4)  # nothing is ever deleted
        out = self.ok("runs", P)
        self.assertEqual([ln.split()[0] for ln in out.splitlines()[:4]], ["R1", "R2", "R3", "R4"])
        self.assertIn("R2 M1 eligible=no", out)
        counts = out.split("eligible runs:")[1]
        for line in ("first-attempt: 1", "after-recovery: 1", "blocked: 0", "failed: 0", "not ended: 1"):
            self.assertIn(line, counts)
        self.refused("run-start", P, "--milestone", "bad", "--eligible", "yes", "--limits", "l", "--by", "d")
        self.refused("run-start", P, "--milestone", M, "--eligible", "yes", "--limits", " ", "--by", "d")
        self.refused("run-start", P, "--milestone", M, "--eligible", "yes", "--limits", "l", "--by", " ")


class TestStatus(ProgressCase):
    def test_status_first_lines_are_folder_and_canary(self):
        self.set_destination()
        out = self.ok("status", P)
        lines = out.splitlines()
        self.assertEqual(lines[0], "folder: " + os.path.realpath(str(self.pdir)))
        self.assertEqual(lines[1], "canary: " + self.data()["canary"])
        for needle in ("name: Acme intake", "client: Acme Ltd", "https://github.com/acme/acme-intake",
                       "briefs: v1 approved by lead", "M1: 4 drafts, batch not approved", "journal: planned 0"):
            self.assertIn(needle, out)
        self.assertEqual(lines[-4:], self.ok("next", P).splitlines())
        self.clear_all()
        self.ok("approve-batch", P, "--milestone", M, "--approved-by", LEAD)
        self.assertIn("M1: 4 drafts, batch approved (matches)", self.ok("status", P))
        self.ok("destination", P, "--repo-remote", REMOTE, "--linear-team-id", "team-1", "--project-id", "proj-2",
                "--repo-how", "attached", "--project-how", "attached", "--replace", "--approved-by", LEAD)
        self.assertIn("M1: 4 drafts, batch approved (does not match: destination)", self.ok("status", P))
        self.refused("status", "no-such", contains="not initialised")

    def test_readers_write_nothing_and_writers_are_audited(self):
        self.published()
        self.head("r1")
        self.assertEqual(self.data()["audit"][-1]["command"], "head")
        before = (self.pdir / "product.json").read_bytes()
        for args in (("state", P, "--milestone", M), ("next", P), ("status", P), ("runs", P)):
            self.ok(*args)
        self.assertEqual((self.pdir / "product.json").read_bytes(), before)

    def test_progress_writers_refuse_a_session_bound_to_another_product(self):
        self.published()
        self.init(OTHER)
        self.ok("bind", OTHER, "--session", "s-other")
        for args in (("head", "--revision", "r1"), ("block", "--action", "a", "--reason", "r", "--clears-when", "c"),
                     ("run-start", "--milestone", M, "--eligible", "yes", "--limits", "l", "--by", "d")):
            self.refused(args[0], P, *args[1:], "--session", "s-other", contains="is bound to")
        self.refused("state", P, "--milestone", M, "--session", "s-other", contains="is bound to")
        self.assertNotIn("head", self.data())

    def test_progress_commands_stay_inside_the_product(self):
        self.published()
        outside = self.tmp / "outside"
        outside.mkdir()
        (outside / "e.txt").write_text("e", encoding="utf-8")
        try:
            os.symlink(str(outside / "e.txt"), str(self.pdir / "evidence" / "link.txt"))
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("symlinks not available")
        self.refused("checks", P, "--milestone", M, "--revision", "r1", "--result", "pass",
                     "--evidence", "evidence/link.txt", contains="outside")


class TestRedirectedWrites(PortfolioCase):
    """A link planted inside a product must never let a write, or a read of the record, leave the product."""

    def setUp(self):
        super().setUp()
        self.init()
        self.init(OTHER)
        self.outside = self.tmp / "outside"
        self.outside.mkdir()

    def link(self, link, target, folder=False):
        try:
            os.symlink(str(target), str(link), target_is_directory=folder)
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("symlinks not available")

    def redirect_folder(self, name):
        """Replace P/<name> with a link to OTHER/<name>."""
        (self.pdir / name).rmdir()
        self.link(self.pdir / name, self.pdir_of(OTHER) / name, folder=True)
        return self.pdir_of(OTHER) / name

    def test_brief_into_a_redirected_briefs_folder_refused(self):
        src = self.write("inputs/b.md", "# Brief\n")
        target = self.redirect_folder("briefs")
        self.refused("brief", P, "--file", str(src), contains="outside")
        self.assertEqual(os.listdir(str(target)), [])
        self.assertEqual(self.data()["briefs"], [])

    def test_brief_onto_a_linked_brief_file_refused(self):
        src = self.write("inputs/b.md", "# Brief\n")
        leak = self.outside / "leak.md"
        self.link(self.pdir / "briefs" / "brief-v1.md", leak)
        self.refused("brief", P, "--file", str(src), contains="outside")
        self.assertFalse(leak.exists())
        self.assertEqual(self.data()["briefs"], [])

    def test_context_into_a_redirected_context_folder_refused(self):
        src = self.tmp / "prompt.txt"
        src.write_text("worker prompt\n", encoding="utf-8")
        target = self.redirect_folder("context")
        self.refused("context-save", P, "--label", "worker", "--file", str(src), contains="outside")
        self.assertEqual(os.listdir(str(target)), [])
        self.assertEqual(self.data()["contexts"], [])

    def test_context_onto_a_dangling_linked_name_never_writes_through(self):
        mod = load_portfolio()
        real_dt = mod.datetime

        class FixedDatetime(real_dt):
            @classmethod
            def now(cls, tz=None):
                return real_dt(2026, 1, 2, 3, 4, 5, tzinfo=mod.timezone.utc)

        src = self.tmp / "prompt.txt"
        src.write_bytes(b"worker prompt\n")  # bytes, so Windows does not translate the newline
        leak = self.outside / "leak.txt"
        self.link(self.pdir / "context" / "worker-20260102T030405Z.txt", leak)
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), mock.patch.object(mod, "datetime", FixedDatetime), \
                contextlib.redirect_stdout(out):
            code = mod.main(["context-save", P, "--label", "worker", "--file", str(src)])
        self.assertIn(code, (0, 3), out.getvalue())
        self.assertFalse(leak.exists())
        if code == 0:  # the planted name is skipped and the text is kept under the next free name
            self.assertIn("context saved: context/worker-20260102T030405Z-2.txt", out.getvalue())
            self.assertEqual((self.pdir / "context" / "worker-20260102T030405Z-2.txt").read_bytes(), b"worker prompt\n")
        self.assertFalse((self.pdir / "context" / "worker-20260102T030405Z.txt").is_file())

    def test_linked_product_record_refused_for_readers_and_writers(self):
        other_record = self.pdir_of(OTHER) / "product.json"
        canary = self.data(OTHER)["canary"]
        before = other_record.read_bytes()
        (self.pdir / "product.json").unlink()
        self.link(self.pdir / "product.json", other_record)
        for args in (("status", P), ("head", P, "--revision", "r1")):
            with self.subTest(args=args):
                out = self.refused(*args, contains="outside")
                self.assertNotIn(canary, out)
        self.assertEqual(other_record.read_bytes(), before)
        self.assertTrue((self.pdir / "product.json").is_symlink())


class TestConcurrency(PortfolioCase):
    """Session binding is created exclusively; every writer, init and the mechanisms registry hold a lock."""
    process_cli = True

    def setUp(self):
        super().setUp()
        self.init()
        self.init(OTHER)
        self.outside = self.tmp / "outside"
        self.outside.mkdir()

    def in_process(self, mod, argv):
        out = io.StringIO()
        with mock.patch.dict(os.environ, self.env, clear=True), contextlib.redirect_stdout(out):
            code = mod.main(argv)
        return code, out.getvalue()

    def instrumented(self, mod, argv, names, writer=None):
        """Run main() with file_lock replaced by a fake that sets a flag, and `names` recording that flag."""
        state = {"held": False, "calls": [], "locks": []}

        @contextlib.contextmanager
        def fake_lock(path, what=None):
            state["locks"].append(Path(path).name)
            state["held"] = True
            try:
                yield
            finally:
                state["held"] = False

        def spy(name, fn):
            def inner(*a, **k):
                state["calls"].append((name, state["held"]))
                return fn(*a, **k)
            return inner

        with contextlib.ExitStack() as stack:
            stack.enter_context(mock.patch.object(mod, "file_lock", fake_lock, create=True))
            for n in names:
                stack.enter_context(mock.patch.object(mod, n, spy(n, getattr(mod, n))))
            if writer:
                stack.enter_context(mock.patch.dict(mod.WRITERS, {writer: spy(writer, mod.WRITERS[writer])}))
            code, out = self.in_process(mod, argv)
        return code, out, state

    def link(self, link, target):
        try:
            os.symlink(str(target), str(link))
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("symlinks not available")

    # ---- session binding

    def test_bind_never_replaces_a_binding_made_after_its_check(self):
        self.ok("bind", OTHER, "--session", "s1")
        mod = load_portfolio()
        with mock.patch.object(mod, "session_bound", return_value=None):  # the check saw no binding yet
            code, out = self.in_process(mod, ["bind", P, "--session", "s1"])
        self.assertEqual(code, 3, out)
        self.assertIn(f"is bound to {OTHER}", out)
        self.assertEqual(self.ok("bound", "--session", "s1").strip(), OTHER)

    def test_bind_race_with_the_same_product_is_a_noop(self):
        self.ok("bind", P, "--session", "s1")
        audits = len(self.data()["audit"])
        mod = load_portfolio()
        with mock.patch.object(mod, "session_bound", return_value=None):
            code, out = self.in_process(mod, ["bind", P, "--session", "s1"])
        self.assertEqual(code, 0, out)
        self.assertIn("already bound", out)
        self.assertEqual(len(self.data()["audit"]), audits)

    def test_bind_refuses_an_unreadable_binding(self):  # guard
        f = self.root / "sessions" / "s1.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        f.write_text("{", encoding="utf-8")
        self.refused("bind", P, "--session", "s1", contains="unreadable")
        self.assertEqual(f.read_text(encoding="utf-8"), "{")

    def test_bind_refuses_a_binding_that_is_a_dangling_link(self):
        f = self.root / "sessions" / "s1.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        self.link(f, self.outside / "never.json")
        mod = load_portfolio()
        with mock.patch.object(mod, "session_bound", return_value=None):
            code, out = self.in_process(mod, ["bind", P, "--session", "s1"])
        self.assertEqual(code, 3, out)
        self.assertIn("unreadable", out)
        self.assertFalse((self.outside / "never.json").exists())

    def test_bind_never_opens_a_name_that_already_exists_even_as_a_dangling_link(self):
        # Windows follows a dangling link when O_CREAT|O_EXCL opens it and creates the target; POSIX refuses with
        # EEXIST. This stand-in opens the way Windows does, so the test proves the script checks the name first
        # rather than relying on the platform's refusal.
        f = self.root / "sessions" / "s1.json"
        f.parent.mkdir(parents=True, exist_ok=True)
        never = self.outside / "never.json"
        self.link(f, never)
        mod = load_portfolio()
        real_open = os.open

        def follows_links(path, flags, *rest):
            return real_open(os.path.realpath(str(path)), flags, *rest)

        with mock.patch.object(mod, "session_bound", return_value=None), \
                mock.patch.object(mod.os, "open", follows_links):
            code, out = self.in_process(mod, ["bind", P, "--session", "s1"])
        self.assertEqual(code, 3, out)
        self.assertIn("unreadable", out)
        self.assertFalse(never.exists())

    # ---- the transaction boundary

    def test_writer_transaction_runs_inside_the_lock(self):
        mod = load_portfolio()
        code, out, st = self.instrumented(mod, ["head", P, "--revision", "r1"],
                                          ["load", "check_session", "audit", "save"], writer="head")
        self.assertEqual(code, 0, out)
        for name in ("load", "check_session", "head", "audit", "save"):
            flags = [held for n, held in st["calls"] if n == name]
            self.assertTrue(flags, f"{name} was not called")
            self.assertTrue(all(flags), f"{name} ran outside the lock: {st['calls']}")
        self.assertEqual(st["locks"], [f"{P}.record.lock"])

    def test_init_runs_inside_the_lock(self):
        mod = load_portfolio()
        code, out, st = self.instrumented(mod, ["init", "acme-new", "--name", "N", "--client", "C"], ["cmd_init"])
        self.assertEqual(code, 0, out)
        self.assertEqual(st["calls"], [("cmd_init", True)])
        self.assertEqual(st["locks"], ["acme-new.record.lock"])

    def test_verify_mechanism_runs_inside_the_registry_lock(self):
        evidence = self.tmp / "connector-run.txt"
        evidence.write_text("same request sent twice; one ticket\n", encoding="utf-8")
        mod = load_portfolio()
        code, out, st = self.instrumented(
            mod, ["verify-mechanism", "--name", "m1", "--provider", "linear", "--evidence", str(evidence),
                  "--by", LEAD], ["cmd_verify_mechanism"])
        self.assertEqual(code, 0, out)
        self.assertEqual(st["calls"], [("cmd_verify_mechanism", True)])
        self.assertEqual(st["locks"], ["mechanisms.registry.lock"])

    def test_uninitialised_product_is_refused_before_any_lock(self):  # guard
        mod = load_portfolio()
        code, out, st = self.instrumented(mod, ["head", "acme-missing", "--revision", "r1"], [])
        self.assertEqual(code, 3, out)
        self.assertIn("not initialised", out)
        self.assertEqual(st["locks"], [])

    def test_readers_take_no_lock(self):  # guard
        mod = load_portfolio()
        code, out, st = self.instrumented(mod, ["status", P], [])
        self.assertEqual(code, 0, out)
        self.assertEqual(st["locks"], [])

    def test_lock_gives_up_with_a_refusal(self):
        mod = load_portfolio()
        with mock.patch.dict(os.environ, self.env, clear=True):
            path = mod.lock_path(P)
        with mod.file_lock(path, "product"):
            with mock.patch.object(mod, "LOCK_WAIT_SECONDS", 0.3):
                with self.assertRaises(mod.Refused) as cm:
                    with mod.file_lock(path, "product acme-intake"):
                        self.fail("the lock was granted twice")
        self.assertIn("is busy", str(cm.exception))
        with mod.file_lock(path, "product"):  # released: it can be taken again
            pass
        self.assertTrue(path.is_file())  # lock files are stable and never removed

    def test_lock_folder_redirected_outside_the_state_root_refused(self):
        shutil.rmtree(str(self.root / ".locks"), ignore_errors=True)  # the setUp commands may have created it
        try:
            os.symlink(str(self.outside), str(self.root / ".locks"), target_is_directory=True)
        except (OSError, NotImplementedError, AttributeError):
            self.skipTest("symlinks not available")
        self.refused("head", P, "--revision", "r1", contains="outside")
        self.assertEqual(os.listdir(str(self.outside)), [])
        self.assertNotIn("head", self.data())

    # ---- replacing files

    def test_replace_retries_while_the_target_is_held(self):
        mod = load_portfolio()
        target = self.tmp / "target.txt"
        real_replace, calls = os.replace, []

        def flaky(src, dst):
            calls.append(1)
            if len(calls) <= 2:
                raise PermissionError(13, "in use by another program")
            return real_replace(src, dst)

        with mock.patch.object(mod.os, "replace", flaky):
            mod.write_text(target, "hello\n")
        self.assertEqual(len(calls), 3)
        self.assertEqual(target.read_text(encoding="utf-8"), "hello\n")
        self.assertFalse((self.tmp / "target.txt.tmp").exists())

    def test_replace_gives_up_with_a_refusal_and_removes_the_temporary_file(self):
        mod = load_portfolio()
        target = self.tmp / "target.txt"
        target.write_text("old\n", encoding="utf-8")

        def held(src, dst):
            raise PermissionError(13, "in use by another program")

        with mock.patch.object(mod.os, "replace", held), mock.patch.object(mod, "REPLACE_WAIT_SECONDS", 0.2):
            with self.assertRaises(mod.Refused) as cm:
                mod.write_text(target, "new\n")
        self.assertIn("another program holds it open", str(cm.exception))
        self.assertEqual(target.read_text(encoding="utf-8"), "old\n")
        self.assertFalse((self.tmp / "target.txt.tmp").exists())

    @unittest.skipUnless(os.name == "nt", "a reader holding a file blocks replacement only on Windows")
    def test_replace_while_a_reader_holds_the_file(self):
        mod = load_portfolio()
        target = self.pdir / "product.json"
        fh = open(str(target), "rb")
        timer = threading.Timer(0.3, fh.close)
        timer.start()
        try:
            mod.write_text(target, "{}\n")
        finally:
            timer.join()
            fh.close()
        self.assertEqual(target.read_text(encoding="utf-8"), "{}\n")

    def test_planted_temp_link_is_not_written_through(self):
        x = self.outside / "x"
        self.link(self.pdir / "product.json.tmp", x)
        self.ok("head", P, "--revision", "r1")
        self.assertFalse(x.exists())
        record = self.pdir / "product.json"
        self.assertTrue(record.is_file() and not record.is_symlink())
        self.assertEqual(self.data()["head"]["revision"], "r1")

    # ---- real processes

    def test_writer_waits_for_a_held_lock(self):
        mod = load_portfolio()
        with mock.patch.dict(os.environ, self.env, clear=True):
            path = mod.lock_path(P)
        with mod.file_lock(path, "product"):
            child = subprocess.Popen([sys.executable, str(SCRIPT), "head", P, "--revision", "r1"],
                                     stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self.env,
                                     text=True, encoding="utf-8")
            try:
                time.sleep(2)
                self.assertIsNone(child.poll(), "the writer did not wait for the lock")
                self.assertNotIn("head", self.data())
            except BaseException:
                child.kill()
                child.communicate()
                raise
        out, _ = child.communicate(timeout=60)
        self.assertEqual(child.returncode, 0, out)
        self.assertEqual(self.data()["head"]["revision"], "r1")

    def spawn_all(self, commands):
        children = [subprocess.Popen([sys.executable, str(SCRIPT), *c], stdout=subprocess.PIPE,
                                     stderr=subprocess.STDOUT, env=self.env, text=True, encoding="utf-8")
                    for c in commands]
        results = []
        for c in children:
            out, _ = c.communicate(timeout=120)
            results.append((c.returncode, out))
        return results

    def test_parallel_writers_lose_nothing(self):
        before = len(self.data()["audit"])
        results = self.spawn_all([["attempt", P, "--action", "a", "--inputs", f"input {i}", "--result", "pass"]
                                  for i in range(12)])
        for code, out in results:
            self.assertEqual(code, 0, out)
        d = self.data()
        self.assertEqual(len(d["attempt_log"]), 12)
        self.assertEqual(len(d["audit"]), before + 12)

    def test_parallel_inits_give_one_product(self):
        results = self.spawn_all([["init", "acme-race", "--name", "N", "--client", "C"] for _ in range(2)])
        self.assertEqual(sorted(code for code, _ in results), [0, 3], results)
        for _, out in results:
            self.assertNotIn("Traceback", out)
        self.assertEqual(len(self.data("acme-race")["audit"]), 1)


class TestRepoMarkerReconcile(JournalCase):
    """A GitHub description is one line: for a repo entry only, the marker may end the line."""

    def repo_unknown(self):
        self.intent_approved()
        self.ok("plan-creation", P)
        self.ok("lock", P, "--holder", "pub-a")
        key = f"{P}/repo"
        self.ok("begin", P, key, "--holder", "pub-a")
        self.ok("unknown", P, key, "--holder", "pub-a", "--reason", "timeout")
        return key

    def listing(self, key, *bodies):
        f = self.stage("candidates.json", json.dumps([{"id": f"https://github.com/acme/r{i}", "title": "acme-intake",
                                                       "body": b} for i, b in enumerate(bodies)]))
        return self.cli("reconcile", P, key, "--holder", "pub-a", "--candidates", str(f))

    def test_repo_marker_at_end_of_one_line_description_is_found(self):
        key = self.repo_unknown()
        code, out = self.listing(key, f"Intake tool for Acme pipeline-id: {key}  ")
        self.assertEqual(code, 0, out)
        self.assertIn("FOUND https://github.com/acme/r0", out)
        self.assertEqual(self.state(key), "done")

    def test_repo_marker_must_stand_alone_at_the_end(self):
        key = self.repo_unknown()
        for body in (f"pipeline-id: {key}2", f"pipeline-id: other-{key}", f"xpipeline-id: {key}",
                     f"pipeline-id: {key} and more words", f"see pipeline-id: {key}/x"):
            code, out = self.listing(key, body)
            self.assertEqual(code, 4, f"{body}: {out}")
            self.assertEqual(self.state(key), "unknown")
        code, out = self.listing(key, f"pipeline-id: {key}")
        self.assertEqual(code, 0, out)

    def test_end_of_line_marker_is_for_repo_entries_only(self):
        self.approve()
        t1 = self.key("T1")
        self.assertEqual(self.publish(modes={t1: {"lose": True, "invisible": 9}}), "finished")
        self.fake.seed("issue", "Trailing", f"text pipeline-id: {t1}")
        code, out = self.reconcile(t1, "pub-a")
        self.assertEqual(code, 4, out)


if __name__ == "__main__":
    unittest.main()
