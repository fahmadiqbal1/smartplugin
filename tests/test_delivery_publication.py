"""Tests for the controller-owned publication and recovery path of scripts/delivery_run.py.

Everything is synthetic. `Service` is an in-memory GitHub plus a fake `git`: it answers the fixed `gh api` and `git`
argument lists of the real adapter and records every WRITE (push, pull request create, ready) so a test can prove
what was written, in which journal state, and what was never repeated. No test starts the Claude CLI, git or gh,
touches the network, or sees a credential.

Run: python3 -I -m unittest discover -s tests -p test_delivery_publication.py
"""
import json
import unittest
from unittest import mock

try:
    import test_delivery_run as base
except ImportError:  # run as `python -m unittest tests.test_delivery_publication` from the repository root
    from tests import test_delivery_run as base

dr = base.dr
P, PROFILE, REMOTE = base.P, base.PROFILE, base.REMOTE
HEAD, NEW_HEAD, BASE_SHA = "1" * 40, "4" * 40, "d" * 40
FOREIGN = "e" * 40
BRANCH = "feat/acme-1-work"
SLUG = "acme/acme-intake"


class Service:
    """One repository on a synthetic GitHub, the fixed git commands the controller runs, and the recorder of writes."""

    def __init__(self, case):
        self.case = case
        self.branches, self.prs, self.checks = {}, {}, {}
        self.writes, self.timeline, self.at_write, self.calls = [], [], [], []
        self.next_pr = 21
        self.full_name, self.default_branch = SLUG, "main"
        self.files, self.messages = ["src/a.py"], ["add the feature"]
        self.push_mode = self.create_mode = self.ready_mode = "ok"
        self.pr_repo = SLUG
        self.garbage_pr_read = False
        self.view_checks = None  # lie to the status collector (the controller must re-read at action time)

    # ---- bookkeeping
    def wrote(self, op, *detail):
        self.at_write.append((op, [e["state"] for e in self.case.record()["journal"].values() if e["kind"] == dr.OUTWARD]))
        self.writes.append((op, *detail))

    def ops(self, op):
        return [w for w in self.writes if w[0] == op]

    def set_checks(self, sha, conclusion="success", head_sha=None):
        self.checks[sha] = [{"name": "ci", "app": {"slug": "github-actions"}, "status": "completed" if conclusion else
                             "in_progress", "conclusion": conclusion, "head_sha": head_sha or sha}]

    # ---- what the status collector sees (the injected `remote`)
    def view(self, ticket):
        out = []
        for n, p in sorted(self.prs.items()):
            checks = self.view_checks or dr.rollup_state(self.checks.get(p["head"], []))
            out.append({"number": n, "branch": p["branch"], "head": p["head"], "base": p["base"], "state": p["state"],
                        "draft": p["draft"], "checks": checks, "merge_sha": None})
        return out

    # ---- the one `run` of the controller
    def run(self, argv, timeout=None, cwd=None, **kw):
        self.calls.append(list(argv))
        if argv[0] == "git":
            return self.git(argv)
        if argv[0] == "gh":
            return self.gh(argv, kw.get("stdin"))
        self.timeline.append("worker")
        return self.case.fake_run(argv, timeout, cwd, **kw)

    def git(self, argv):
        cmd = argv[3]
        self.timeline.append(f"git {cmd}")
        if cmd == "merge-base":
            return dr.Proc(0, BASE_SHA + "\n", "")
        if cmd == "diff":
            return dr.Proc(0, "".join(f + "\0" for f in self.files), "")
        if cmd == "log":
            return dr.Proc(0, "".join(m + "\0" for m in self.messages), "")
        assert cmd == "push", argv
        url, refspec = argv[4], argv[5]
        sha, ref = refspec.split(":")
        branch = ref[len("refs/heads/"):]
        assert url == f"https://github.com/{SLUG}.git" and ref.startswith("refs/heads/"), argv
        assert not any(a.startswith("--") for a in argv[4:]) and "origin" not in argv, argv  # never forced, never `origin`
        mode = self.push_mode
        self.wrote("push", branch, sha, self.branches.get(branch))
        if mode == "crash_before":
            raise RuntimeError("the runner died before the push")
        if mode in ("ok", "timeout_applied", "crash_applied"):
            self.branches[branch] = sha
            for p in self.prs.values():  # GitHub moves the head of an open pull request with its branch
                if p["branch"] == branch:
                    p["head"] = sha
        if mode == "crash_applied":
            raise RuntimeError("the runner died after the push")
        if mode == "race":
            self.branches[branch] = FOREIGN
            return dr.Proc(1, "", "rejected")
        if mode in ("timeout_applied", "timeout_lost"):
            return dr.Proc(None, timed_out=True, forced=True)
        if mode == "reject":
            return dr.Proc(1, "", "rejected")
        return dr.Proc(0, "", "")

    def pr_json(self, p):
        return {"number": p["number"], "state": p["state"], "draft": p["draft"], "merged": False,
                "head": {"sha": p["head"], "ref": p["branch"], "repo": {"full_name": p["head_repo"]}},
                "base": {"ref": p["base"], "repo": {"full_name": p["base_repo"]}}, "merge_commit_sha": None,
                "mergeable_state": "clean", "node_id": f"PRNODE{p['number']}", "user": {"login": "owner-acct"},
                "title": p["title"], "body": p["body"]}

    def gh(self, argv, stdin):
        if argv[2] == "graphql":
            return self.graphql(argv)
        method, path = argv[3], argv[4]
        assert path.startswith(f"repos/{SLUG}"), path  # any other repository is a failure of the test
        route, _, query = path[len(f"repos/{SLUG}"):].partition("?")
        self.timeline.append(f"gh {method} {route}")
        ok = lambda body: dr.Proc(0, json.dumps(body), "")  # noqa: E731
        if method == "GET" and route == "":
            return ok({"full_name": self.full_name, "default_branch": self.default_branch, "allow_merge_commit": True})
        if method == "GET" and route.startswith("/git/ref/heads/"):
            sha = self.branches.get(route[len("/git/ref/heads/"):])
            return dr.Proc(1, "", "gh: Not Found (HTTP 404)") if sha is None else ok({"object": {"sha": sha}})
        if method == "GET" and route == "/pulls":
            head = dict(x.split("=", 1) for x in query.split("&"))["head"].split(":", 1)[1]
            return ok([{"number": n, "head": {"ref": p["branch"]}} for n, p in sorted(self.prs.items())
                       if p["branch"] == head])
        if method == "GET" and route.startswith("/pulls/"):
            if self.garbage_pr_read:
                return dr.Proc(0, "<html>not json</html>", "")
            return ok(self.pr_json(self.prs[int(route.rsplit("/", 1)[1])]))
        if method == "GET" and route.startswith("/compare/"):
            return ok({"status": "ahead", "merge_base_commit": {"sha": BASE_SHA}})
        if method == "GET" and route.endswith("/check-runs"):
            return ok({"check_runs": self.checks.get(route.split("/")[2], [])})
        if method == "GET" and route.endswith("/status"):
            return ok({"statuses": []})
        if method == "POST" and route == "/pulls":
            return self.create(json.loads(stdin))
        raise AssertionError(f"unexpected {method} {route}")  # a merge (PUT) or anything else is never expected

    def create(self, body):
        mode = self.create_mode
        assert body["draft"] is True, body  # a pull request is only ever OPENED as a draft
        self.wrote("create", body["head"], body["title"], body["body"])
        if mode == "crash_before":
            raise RuntimeError("the runner died before the create")
        if mode in ("ok", "timeout_applied", "crash_applied", "foreign_repo"):
            n, self.next_pr = self.next_pr, self.next_pr + 1
            repo = "fork/acme-intake" if mode == "foreign_repo" else self.pr_repo
            self.prs[n] = {"number": n, "state": "open", "draft": True, "head": self.branches[body["head"]],
                           "branch": body["head"], "base": body["base"], "head_repo": repo, "base_repo": SLUG,
                           "title": body["title"], "body": body["body"]}
        if mode == "crash_applied":
            raise RuntimeError("the runner died after the create")
        if mode == "timeout_applied" or mode == "timeout_lost":
            return dr.Proc(None, timed_out=True, forced=True)
        if mode == "reject422":
            return dr.Proc(1, "", "gh: Validation Failed (HTTP 422)")
        if mode == "server_error":
            return dr.Proc(1, "", "gh: Bad Gateway (HTTP 502)")
        return dr.Proc(0, "{}", "")

    def graphql(self, argv):
        node = next(a for a in argv if a.startswith("id=")).split("=", 1)[1]
        n = int(node[len("PRNODE"):])
        self.wrote("ready", n)
        if self.ready_mode == "fail":
            return dr.Proc(1, "", "gh: (HTTP 502)")
        if self.ready_mode in ("ok", "crash_applied"):
            self.prs[n]["draft"] = False
        if self.ready_mode == "crash_applied":
            raise RuntimeError("the runner died after the ready mutation")
        return dr.Proc(0, json.dumps({"data": {"markPullRequestReadyForReview": {"pullRequest": {"isDraft": False}}}}), "")


class PubCase(base.RunCase):
    def setUp(self):
        super().setUp()
        self.svc = Service(self)
        self.write_profile(features="ACME-1")
        self.local = {"branch": BRANCH, "head": HEAD, "dirty": {}, "remotes": [REMOTE, REMOTE]}
        self.evidence = self.tmp / "evidence.txt"
        self.evidence.write_text("ok", encoding="utf-8")

    def ctx(self, **kw):
        kw.setdefault("run", self.svc.run)
        kw.setdefault("remote", self.svc.view)
        return super().ctx(**kw)

    # ---- ledger fixtures
    def proved(self, slice_title="Slice", goal_title="Goal one", autoclose="off", head=HEAD, ticket="ACME-1"):
        """What the worker leaves behind: a goal proved at `head` and one slice, locally committed, never pushed."""
        self.lg("init", PROFILE, ticket, "--outcome", "x")
        self.lg("add-goal", PROFILE, ticket, "--id", "G1", "--title", goal_title, "--risk", "Low", "--owner",
                "implementation-engineer", "--problem", "p", "--result", "r", "--why", "w", "--proof", "p1",
                "--files", "src/a.py")
        for args in (("plan-approved", "--version", "1", "--approved-by", "alice"),
                     ("move", "G1", "IN_PROGRESS"), ("move", "G1", "VERIFYING"),
                     ("evidence", "G1", "--proof", "1", "--file", str(self.evidence), "--result", "pass", "--revision",
                      head, "--command", "pytest"),
                     ("move", "G1", "VERIFIED", "--revision", head)):
            self.lg(args[0], PROFILE, ticket, *args[1:])
        if autoclose:
            self.lg("linear-integration", PROFILE, ticket, "--autoclose", autoclose, "--evidence", str(self.evidence),
                    "--checked-by", "alice")
        self.lg("add-slice", PROFILE, ticket, "--id", "P1", "--title", slice_title, "--goals", "G1")

    def review(self, head=HEAD, ticket="ACME-1"):
        self.lg("slice-review", PROFILE, ticket, "P1", "--from", BASE_SHA, "--to", head, "--reviewer", "r1",
                "--result", "pass", "--evidence", str(self.evidence))

    def ledger(self, ticket="ACME-1"):
        return json.loads((self.tmp / "ledger" / PROFILE / ticket / "ledger.json").read_text(encoding="utf-8"))

    def outward(self):
        return sorted((e for e in self.record()["journal"].values() if e["kind"] == dr.OUTWARD),
                      key=lambda e: int(e["key"].rsplit("/", 1)[1]))

    def publish_draft(self):
        """Push and open the draft PR through the real controller path (two single steps)."""
        for _ in range(2):
            self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual([w[0] for w in self.svc.writes], ["push", "create"])

    def review_worker(self, head=HEAD):
        def worker():
            self.review(head)
            return self.ok({"schema": 1, "ticket": "ACME-1", "status": "progress"})
        return worker


class TestPublicationPath(PubCase):
    def test_local_ready_to_pushed_draft_pr_with_observed_ledger_fields_then_ready_after_checks_and_review(self):
        self.proved()
        self.responses = [self.review_worker()]
        res = self.go()
        # the push and the create were made by the controller, each only AFTER its intent was journaled
        self.assertEqual([w[0] for w in self.svc.writes], ["push", "create"])
        self.assertEqual(self.svc.at_write, [("push", ["pending"]), ("create", ["done", "pending"])])
        push, create = self.svc.writes
        self.assertEqual(push[1:], (BRANCH, HEAD, None))
        pr = self.svc.prs[21]
        self.assertEqual((pr["draft"], pr["head"], pr["branch"], pr["base"]), (True, HEAD, BRANCH, "dev"))
        self.assertTrue(pr["title"].startswith("ACME-1: Slice"))
        self.assertIn("Refs ACME-1", pr["body"].splitlines())  # the non-closing reference, key kept
        self.assertEqual(create[1], BRANCH)
        # the ledger names what the SERVICE reported, with a non-closing reference
        s = self.ledger()["slices"]["P1"]
        self.assertEqual((s["pr"], s["branch"], s["head"], s["base"], s["ticket_ref"], s["state"]),
                         (21, BRANCH, HEAD, BASE_SHA, "linking", "OPEN"))
        entries = self.outward()
        self.assertEqual([(e["intent"]["op"], e["state"]) for e in entries], [("push", "done"), ("pr", "done")])
        self.assertEqual(entries[1]["remote_id"], "21")
        self.assertEqual(entries[1]["outcome"]["verdict"], "done")
        self.assertNotIn("Opened as a draft", json.dumps(self.record()))  # no title or body text is journaled
        tickets = self.record()["tickets"]
        self.assertEqual(tickets[f"{P}/{base.M}/T1"]["status"], "pr_open")
        # the worker was needed once, for the review, and was told why (observed facts, not an instruction)
        self.assertEqual(len(self.runs), 1)
        self.assertTrue(any("no passing review" in x for x in self.contract(self.runs[0][0])["feedback"]))
        self.assertEqual((res.status, self.svc.ops("ready")), ("IDLE", []))  # review in, checks not: not ready
        self.assertIn("required checks on the head are none", " ".join(res.lines))
        # green checks on the same head and the recorded review: only now is the draft made ready
        self.svc.set_checks(HEAD)
        res = self.go()
        self.assertEqual(res.status, "READY_HELD")
        self.assertEqual([w[0] for w in self.svc.writes], ["push", "create", "ready"])
        self.assertFalse(self.svc.prs[21]["draft"])
        self.assertEqual(self.record()["tickets"][f"{P}/{base.M}/T1"]["status"], "pr_ready")
        # merge stays explicitly held: nothing merges, the ledger slice is not merged, the feature is not complete
        text = " ".join(res.lines)
        self.assertIn("merge is stage 3 and is held in this build", text)
        ld = self.ledger()
        self.assertEqual((ld["slices"]["P1"]["state"], ld["slices"]["P1"]["merge_sha"]), ("OPEN", None))
        self.assertNotEqual(ld["ticket_state"], "COMPLETE")
        n = len(self.svc.writes)
        self.go()  # a restart changes nothing
        self.assertEqual(len(self.svc.writes), n)
        code, out = self.quiet(dr.portfolio.main, "status", P)  # the record stays loadable by portfolio
        self.assertEqual(code, 0, out)

    def test_the_push_is_ordinary_exact_head_to_the_explicit_destination_and_never_the_origin_name(self):
        self.proved()
        self.go(once=True)
        push = next(c for c in self.svc.calls if c[0] == "git" and "push" in c)
        self.assertEqual(push[3:], ["push", f"https://github.com/{SLUG}.git", f"{HEAD}:refs/heads/{BRANCH}"])
        self.assertNotIn("origin", push)
        self.assertFalse([a for a in push[3:] if a.startswith("-")])  # no --force, --delete, --no-verify or other flag

    def test_a_new_commit_on_the_same_owned_branch_is_pushed_and_the_pr_head_is_read_back_into_the_ledger(self):
        self.proved()
        self.publish_draft()
        self.review()
        self.local["head"] = NEW_HEAD
        self.lg("evidence", PROFILE, "ACME-1", "G1", "--proof", "1", "--file", str(self.evidence), "--result", "pass",
                "--revision", NEW_HEAD, "--command", "pytest")
        self.svc.messages = ["add the feature", "address the review"]
        self.assertEqual(self.go(once=True).status, "DISPATCHED")  # the controller pushes the fix commit
        self.assertEqual(self.svc.branches[BRANCH], NEW_HEAD)
        self.assertEqual(self.svc.ops("push")[1], ("push", BRANCH, NEW_HEAD, HEAD))  # over the head it published
        self.assertEqual(self.ledger()["slices"]["P1"]["head"], HEAD)  # the ledger names what it has OBSERVED so far
        self.assertEqual(self.go(once=True).status, "DISPATCHED")  # the service shows the new PR head: recorded
        s = self.ledger()["slices"]["P1"]
        self.assertEqual((s["pr"], s["head"], s["base"]), (21, NEW_HEAD, BASE_SHA))  # the same PR, the new head
        self.assertEqual([h["head"] for h in s["head_history"]], [HEAD])
        self.assertEqual(len(self.svc.ops("create")), 1)  # no second pull request
        self.assertEqual([(e["intent"]["op"], e["state"]) for e in self.outward()],
                         [("push", "done"), ("pr", "done"), ("push", "done")])

    def test_a_fix_is_never_pushed_over_a_pull_request_that_is_already_ready_for_review(self):
        self.proved()
        self.publish_draft()
        self.review()
        self.svc.set_checks(HEAD)
        self.go(once=True)  # ready
        self.assertFalse(self.svc.prs[21]["draft"])
        self.local["head"] = NEW_HEAD
        self.lg("evidence", PROFILE, "ACME-1", "G1", "--proof", "1", "--file", str(self.evidence), "--result", "pass",
                "--revision", NEW_HEAD, "--command", "pytest")
        res = self.go(once=True)
        self.assertEqual(res.status, "HELD")
        self.assertIn("converting it back to a draft is not part of this build", " ".join(res.lines))
        self.assertEqual(len(self.svc.ops("push")), 1)


class TestRecovery(PubCase):
    def test_a_crash_after_the_pr_was_created_finds_it_by_identity_and_never_creates_a_second(self):
        self.proved()
        self.assertEqual(self.go(once=True).status, "DISPATCHED")  # push
        self.svc.create_mode = "crash_applied"
        with self.assertRaises(RuntimeError):
            self.go(once=True)
        self.assertEqual([e["state"] for e in self.outward()], ["done", "pending"])  # the intent was saved before
        self.assertEqual(self.ledger()["slices"]["P1"]["pr"], None)
        self.svc.create_mode = "ok"
        self.responses = [self.review_worker()]
        mark = len(self.svc.timeline)
        self.go()
        self.assertEqual(len(self.svc.ops("create")), 1)  # no duplicate
        self.assertEqual([e["state"] for e in self.outward()], ["done", "done"])
        self.assertEqual(self.outward()[1]["remote_id"], "21")
        self.assertEqual(self.ledger()["slices"]["P1"]["pr"], 21)
        # the pull request was read back by number BEFORE the worker or any other step
        after = self.svc.timeline[mark:]
        self.assertLess(after.index("gh GET /pulls/21"), after.index("worker"))

    def test_a_timeout_after_the_pr_create_that_shows_the_pr_is_done_without_a_second_create(self):
        self.proved()
        self.go(once=True)
        self.svc.create_mode = "timeout_applied"
        self.go(once=True)
        self.assertEqual(len(self.svc.ops("create")), 1)
        self.assertEqual([e["state"] for e in self.outward()], ["done", "done"])
        self.assertEqual(self.ledger()["slices"]["P1"]["pr"], 21)
        self.assertEqual(self.blockers(), [])

    def test_a_timeout_where_no_pr_is_visible_is_unknown_holds_the_ticket_and_is_never_repeated(self):
        self.proved()
        self.go(once=True)
        self.svc.create_mode = "timeout_lost"
        res = self.go(once=True)
        self.assertEqual(res.status, "HELD")
        self.assertEqual([e["state"] for e in self.outward()], ["done", "unknown"])
        self.assertEqual(self.blockers(), ["deliver:ACME-1"])
        for _ in range(3):  # equal snapshots on every restart never become "safe to repeat"
            self.assertIn(self.go().status, ("PAUSED", "BLOCKED"))
        self.assertEqual(len(self.svc.ops("create")), 1)
        # the PR lands late; the owner reads it back and resumes: it is found by its identity, not created again
        self.svc.create_mode = "ok"
        n, self.svc.next_pr = self.svc.next_pr, self.svc.next_pr + 1
        create = self.svc.ops("create")[0]
        self.svc.prs[n] = {"number": n, "state": "open", "draft": True, "head": HEAD, "branch": BRANCH, "base": "dev",
                           "head_repo": SLUG, "base_repo": SLUG, "title": create[2], "body": create[3]}
        self.assertEqual(self.quiet(dr.main, "resume", "--product", P, "--by", "owner", "--note", "PR is there",
                                    "--ticket", "ACME-1")[0], 0)
        self.responses = [self.review_worker()]
        self.go()
        self.assertEqual(len(self.svc.ops("create")), 1)
        self.assertEqual(self.ledger()["slices"]["P1"]["pr"], n)

    def test_unknown_or_malformed_service_results_hold_and_are_not_retried_from_unchanged_snapshots(self):
        for mode in ("server_error", "foreign_repo"):
            with self.subTest(create=mode):
                self.setUp()
                self.proved()
                self.go(once=True)
                self.svc.create_mode = mode
                self.assertEqual(self.go(once=True).status, "HELD")
                self.assertEqual(self.blockers(), ["deliver:ACME-1"])
                self.assertEqual([e["state"] for e in self.outward()], ["done", "unknown"])
                self.assertEqual(self.ledger()["slices"]["P1"]["pr"], None)  # nothing unproven is recorded
                for _ in range(2):
                    self.go()
                self.assertEqual(len(self.svc.ops("create")), 1)
        # a malformed read-back after the create is an unknown outcome too
        self.setUp()
        self.proved()
        self.go(once=True)
        self.svc.garbage_pr_read = True
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual([e["state"] for e in self.outward()], ["done", "unknown"])
        self.assertIn("read-back failed", self.outward()[1]["history"][-1]["note"])
        # a push that reports success while the branch shows nothing is unknown, never "done"
        self.setUp()
        self.proved()
        self.svc.push_mode = "lies_then_nothing"
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual([e["state"] for e in self.outward()], ["unknown"])
        self.assertEqual(len(self.svc.ops("push")), 1)

    def test_a_malformed_repository_answer_holds_before_anything_is_written(self):
        self.proved()
        inner = self.svc.run

        def run(argv, timeout=None, cwd=None, **kw):
            if argv[0] == "gh" and argv[4] == f"repos/{SLUG}":
                return dr.Proc(0, json.dumps({"full_name": SLUG}), "")
            return inner(argv, timeout, cwd, **kw)
        res = self.go(run=run)
        self.assertEqual(res.status, "HELD")
        self.assertEqual(self.svc.writes, [])

    def test_a_push_read_back_as_not_applied_is_tried_once_more_then_holds(self):
        self.proved()
        self.svc.push_mode = "reject"
        res = self.go()
        self.assertEqual(res.status, "HELD")
        self.assertEqual([(e["state"], e["outcome"]["verdict"]) for e in self.outward()],
                         [("planned", "not_applied"), ("planned", "not_applied")])
        self.assertEqual(len(self.svc.ops("push")), 2)
        self.assertEqual(self.blockers(), ["deliver:ACME-1"])
        self.go()
        self.assertEqual(len(self.svc.ops("push")), 2)  # held: no third attempt

    def test_a_create_the_service_refused_with_no_pr_visible_is_tried_once_more_then_holds(self):
        self.proved()
        self.go(once=True)
        self.svc.create_mode = "reject422"
        self.assertEqual(self.go().status, "HELD")
        self.assertEqual(len(self.svc.ops("create")), 2)
        self.assertEqual([e["state"] for e in self.outward()], ["done", "planned", "planned"])
        self.assertEqual(self.blockers(), ["deliver:ACME-1"])
        self.go()
        self.assertEqual(len(self.svc.ops("create")), 2)

    def test_a_crash_after_the_ready_mutation_is_read_back_and_never_marked_ready_twice(self):
        self.proved()
        self.publish_draft()
        self.review()
        self.svc.set_checks(HEAD)
        self.svc.ready_mode = "crash_applied"
        with self.assertRaises(RuntimeError):
            self.go()
        self.assertEqual([e["state"] for e in self.outward()], ["done", "done", "pending"])
        self.svc.ready_mode = "ok"
        self.assertEqual(self.go().status, "READY_HELD")
        self.assertEqual(len(self.svc.ops("ready")), 1)
        self.assertEqual([e["state"] for e in self.outward()], ["done", "done", "done"])
        self.assertEqual(self.record()["tickets"][f"{P}/{base.M}/T1"]["status"], "pr_ready")

    def test_a_crash_during_the_push_is_read_back_by_the_expected_branch_sha(self):
        self.proved()
        self.svc.push_mode = "crash_applied"
        with self.assertRaises(RuntimeError):
            self.go(once=True)
        self.svc.push_mode = "ok"
        self.assertEqual(self.go(once=True).status, "DISPATCHED")  # recovery, then the next step: the create
        self.assertEqual(len(self.svc.ops("push")), 1)  # the commit was already there: not pushed again
        self.assertEqual(len(self.svc.ops("create")), 1)
        self.assertEqual([e["state"] for e in self.outward()], ["done", "done"])

    def test_a_crash_before_the_push_landed_repeats_only_the_idempotent_push(self):
        self.proved()
        self.svc.push_mode = "crash_before"
        with self.assertRaises(RuntimeError):
            self.go(once=True)
        self.svc.push_mode = "ok"
        self.go(once=True)  # read back: the commit is not on the remote; the same ordinary push is made again
        self.assertEqual([w[0] for w in self.svc.writes], ["push", "push"])
        self.assertEqual([e["state"] for e in self.outward()], ["planned", "done"])
        self.assertEqual(self.svc.branches[BRANCH], HEAD)
        self.go(once=True)
        self.assertEqual([w[0] for w in self.svc.writes], ["push", "push", "create"])

    def test_a_quota_interruption_with_local_work_resumes_without_repeating_any_outward_write(self):
        self.proved()
        self.svc.create_mode = "crash_applied"
        self.go(once=True)  # push
        with self.assertRaises(RuntimeError):
            self.go(once=True)  # the PR was created, the runner died
        self.svc.create_mode = "ok"
        history_before = [e["key"] for e in self.outward()]

        def hit_limit():
            self.local["dirty"] = {"src/a.py": "partial-1"}  # attributable local work of the stopped worker
            return self.limit(self.now + 120)

        def finish_worker():
            self.local["dirty"] = {}
            return self.review_worker()()
        self.responses = [hit_limit, finish_worker]
        mark = len(self.svc.timeline)
        res = self.go()
        self.assertEqual(self.sleeps, [120])
        self.assertEqual(res.status, "IDLE")  # review recorded, checks not in yet: waiting, nothing started over it
        self.assertEqual([w[0] for w in self.svc.writes], ["push", "create"])  # nothing outward repeated
        self.assertEqual([e["key"] for e in self.outward()][:2], history_before)
        self.assertEqual([e["state"] for e in self.outward()], ["done", "done"])
        self.assertEqual([e["state"] for e in self.dispatches()], ["done", "done"])  # history preserved, both kept
        self.assertTrue(self.contract(self.runs[1][0])["resume"])
        self.assertIsNone(self.record()["delivery_run"]["hold"])
        # the service was read back (the crashed create) before the first worker started
        after = self.svc.timeline[mark:]
        self.assertLess(after.index("gh GET /pulls/21"), after.index("worker"))
        self.assertNotIn("limit", json.dumps(self.outward()))  # a clean quota event is never a remote receipt


class TestHoldsAndNegatives(PubCase):
    def assert_nothing_written(self, res, status="HELD", text=None):
        self.assertEqual(res.status, status)
        self.assertEqual(self.svc.writes, [])
        self.assertEqual(self.outward(), [])
        if text:
            self.assertIn(text, " ".join(res.lines))

    def test_the_base_default_protected_and_foreign_branches_are_never_published(self):
        self.proved()
        for branch, text in (("dev", "base branch"), ("main", "protected-looking"), ("release/1.0", "protected-looking"),
                             ("feature/other-work", "does not carry the ticket key"),
                             ("feat/acme-12-work", "does not carry the ticket key")):
            with self.subTest(branch=branch):
                self.local["branch"] = branch
                self.assert_nothing_written(self.go(), text=text)
        self.local["branch"] = BRANCH
        self.svc.default_branch = BRANCH  # the SERVICE says this is the default branch
        self.assert_nothing_written(self.go(), text="default branch")

    def test_a_wrong_service_repository_holds_before_any_write(self):
        self.proved()
        self.svc.full_name = "evil/other"
        res = self.go()
        self.assert_nothing_written(res, text="another repository than the expected destination")
        self.assertNotIn("evil/other", " ".join(res.lines))

    def test_a_pr_that_belongs_to_another_repository_is_never_adopted_or_recorded(self):
        self.proved()
        self.go(once=True)
        self.svc.pr_repo = "fork/acme-intake"
        self.svc.create_mode = "ok"
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.ledger()["slices"]["P1"]["pr"], None)
        self.assertEqual([e["state"] for e in self.outward()], ["done", "unknown"])

    def test_a_closing_keyword_anywhere_in_the_owned_text_is_rejected_before_anything_leaves(self):
        cases = {
            "commit": dict(messages=["Closes ACME-1"]),
            "commit, lower case key": dict(messages=["fixes acme-1 properly"]),
            "commit, another issue": dict(messages=["resolves #12"]),
            "slice title": dict(slice_title="Completes ACME-1 login"),
            "goal title in the body": dict(goal_title="Resolved: ACME-1"),
        }
        for name, case in cases.items():
            with self.subTest(case=name):
                self.setUp()
                self.proved(slice_title=case.get("slice_title", "Slice"), goal_title=case.get("goal_title", "Goal one"))
                self.svc.messages = case.get("messages", ["add the feature"])
                res = self.go()
                self.assert_nothing_written(res, text="closing keyword next to a ticket or issue reference")

    def test_plain_prose_and_non_closing_references_are_not_mistaken_for_closing_keywords(self):
        self.proved(slice_title="Fix utf-8 handling, part of ACME-1")
        self.svc.messages = ["Refs ACME-1", "Part of ACME-1: fix the parser", "completes the unit tests"]
        self.go(once=True)
        self.assertEqual([w[0] for w in self.svc.writes], ["push"])

    def test_a_missing_recorded_linear_behaviour_scope_or_proof_holds_before_the_push(self):
        self.proved(autoclose=None)  # the ledger would refuse a linking PR: nothing is pushed that cannot be recorded
        self.assert_nothing_written(self.go(), text="auto-close behaviour is not recorded")
        self.setUp()
        self.proved()
        self.svc.files = ["src/a.py", ".env"]
        self.assert_nothing_written(self.go(), text="outside the routine authorization")
        self.setUp()
        self.proved()
        self.svc.files = ["src/a.py", ".github/workflows/ci.yml"]  # a CI path no goal names
        self.assert_nothing_written(self.go(), text="no goal of the feature names")
        self.setUp()
        self.proved()
        self.local["head"] = "9" * 40  # a head the proof does not cover is not publishable: the worker is needed instead
        self.responses = [self.ok()]
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual((self.svc.writes, len(self.runs)), ([], 1))

    def test_an_unrecorded_remote_branch_or_foreign_remote_movement_is_never_overwritten_or_adopted(self):
        self.proved()
        self.svc.branches[BRANCH] = FOREIGN  # somebody else's commit is already on that branch name
        res = self.go()
        self.assert_nothing_written(res, text="moved or is foreign")
        self.assertEqual(self.svc.branches[BRANCH], FOREIGN)
        # even a branch that already points at our own head is not adopted without a record of this controller's push
        self.svc.branches[BRANCH] = HEAD
        self.assert_nothing_written(self.go(), text="never published or recorded")

    def test_the_remote_pr_head_moving_after_publication_stops_the_run_and_nothing_is_pushed(self):
        self.proved()
        self.publish_draft()
        self.review()
        self.svc.prs[21]["head"] = FOREIGN
        self.svc.branches[BRANCH] = FOREIGN
        self.local["head"] = NEW_HEAD
        self.lg("evidence", PROFILE, "ACME-1", "G1", "--proof", "1", "--file", str(self.evidence), "--result", "pass",
                "--revision", NEW_HEAD, "--command", "pytest")
        res = self.go()
        self.assertEqual(res.status, "BLOCKED")
        self.assertIn("remote PR head differs", " ".join(res.lines))
        self.assertEqual(len(self.svc.ops("push")), 1)
        self.assertEqual(self.svc.branches[BRANCH], FOREIGN)

    def test_a_pr_for_the_branch_that_this_controller_did_not_open_is_never_adopted_and_no_second_is_created(self):
        self.proved()
        self.go(once=True)  # pushed
        self.svc.prs[7] = {"number": 7, "state": "open", "draft": True, "head": HEAD, "branch": BRANCH, "base": "dev",
                           "head_repo": SLUG, "base_repo": SLUG, "title": "someone's PR", "body": "hello"}
        res = self.go()
        self.assertEqual(res.status, "HELD")
        self.assertIn("not adopted and no second one is created", " ".join(res.lines))
        self.assertEqual(self.svc.ops("create"), [])
        self.assertEqual(self.ledger()["slices"]["P1"]["pr"], None)

    def test_foreign_or_unexplained_file_changes_stop_the_run_and_are_never_touched(self):
        self.proved()
        self.local["dirty"] = {"notes.txt": "someone-elses-edit"}
        res = self.go()
        self.assertEqual(res.status, "PAUSED")
        self.assertIn("not stashed, reset or overwritten", " ".join(res.lines))
        self.assertEqual((self.svc.writes, self.runs), ([], []))
        self.assertEqual(self.local["dirty"], {"notes.txt": "someone-elses-edit"})

    def test_an_owner_stop_recorded_after_the_checks_but_before_the_intent_means_nothing_is_written(self):
        self.proved()
        real = dr.publication_problems

        def stop_then_check(*a, **kw):
            out = real(*a, **kw)
            self.assertEqual(self.quiet(dr.main, "stop", "--product", P, "--by", "owner", "--reason", "wait")[0], 0)
            return out
        with mock.patch.object(dr, "publication_problems", stop_then_check):
            res = self.go()
        self.assertEqual(res.status, "HELD")
        self.assertIn("delivery-run is recorded", " ".join(res.lines))
        self.assertEqual((self.svc.writes, self.outward()), ([], []))
        self.assertEqual(self.go().status, "STOPPED")

    def test_a_closed_pr_or_a_pr_the_owner_already_made_ready_is_respected(self):
        self.proved()
        self.publish_draft()
        self.review()
        self.svc.set_checks(HEAD)
        self.svc.prs[21]["state"] = "closed"
        res = self.go()
        self.assertEqual((res.status, len(self.svc.writes)), ("BLOCKED", 2))
        self.svc.prs[21]["state"] = "open"
        self.svc.prs[21]["draft"] = False  # the owner already marked it ready: no ready write is made
        self.assertEqual(self.go().status, "READY_HELD")
        self.assertEqual(self.svc.ops("ready"), [])

    def test_ready_needs_the_review_and_the_checks_of_this_very_head_re_read_at_the_time_of_the_write(self):
        self.proved()
        self.publish_draft()
        self.review()
        # the status collector says green, but the service's check runs belong to another commit: nothing is made ready
        self.svc.set_checks(HEAD, head_sha=FOREIGN)
        self.svc.view_checks = "pass"
        res = self.go()
        self.assertEqual(res.status, "HELD")
        self.assertIn("a check ran on another commit than the head", " ".join(res.lines))
        self.assertEqual(self.svc.ops("ready"), [])
        # failing check on this head: the worker is needed, not the ready transition
        self.svc.view_checks = None
        self.svc.set_checks(HEAD, "failure")
        self.responses = [self.review_worker()]
        self.go(once=True)
        self.assertEqual(self.svc.ops("ready"), [])
        self.assertEqual(len(self.runs), 1)
        # a failing review of this head withdraws the earlier pass: the worker is needed, not the ready transition
        self.svc.set_checks(HEAD)
        self.lg("slice-review", PROFILE, "ACME-1", "P1", "--from", BASE_SHA, "--to", HEAD, "--reviewer", "r1",
                "--result", "fail", "--evidence", str(self.evidence))
        self.responses = [self.review_worker()]
        self.go(once=True)
        self.assertEqual(self.svc.ops("ready"), [])

    def test_ready_that_the_service_does_not_confirm_is_never_recorded_as_ready(self):
        self.proved()
        self.publish_draft()
        self.review()
        self.svc.set_checks(HEAD)
        self.svc.ready_mode = "lies"
        res = self.go()
        self.assertEqual(res.status, "HELD")
        self.assertEqual([e["state"] for e in self.outward()], ["done", "done", "unknown"])
        self.assertTrue(self.svc.prs[21]["draft"])
        self.assertNotIn("pr_ready", json.dumps(self.record().get("tickets") or {}))
        self.assertEqual(self.blockers(), ["deliver:ACME-1"])

    def test_a_ready_pr_is_held_and_no_merge_is_ever_attempted(self):
        self.proved()
        self.publish_draft()
        self.review()
        self.svc.set_checks(HEAD)
        self.assertEqual(self.go().status, "READY_HELD")  # ready, then held at the merge boundary
        self.assertEqual(self.go().status, "READY_HELD")
        self.assertEqual([w[0] for w in self.svc.writes], ["push", "create", "ready"])  # a PUT merge would raise in Service
        self.assertFalse([c for c in self.svc.calls if "PUT" in c or any("merge" == p for p in c)])


class TestSerialDiscipline(PubCase):
    def setUp(self):
        super().setUp()
        self.write_profile(features=base.M)  # ACME-1 and the independent ACME-3 are both permitted

    def started_feature(self):
        self.proved()
        self.publish_draft()
        self.review()

    def assert_feature_two_not_started(self, res):
        self.assertEqual(self.runs, [])
        self.assertNotIn("ACME-3", json.dumps([e["intent"] for e in self.dispatches()]))
        self.assertIn("serial delivery: ACME-1 is not finished; no other feature starts", " ".join(res.lines))

    def test_feature_two_does_not_start_while_feature_one_waits_for_checks(self):
        self.started_feature()
        self.responses = [self.ok({"schema": 1, "ticket": "ACME-3", "status": "progress"})]
        res = self.go()
        self.assertEqual(res.status, "IDLE")
        self.assert_feature_two_not_started(res)

    def test_feature_two_does_not_start_while_feature_one_is_ready_and_held_for_merge(self):
        self.started_feature()
        self.svc.set_checks(HEAD)
        self.go(once=True)
        self.responses = [self.ok({"schema": 1, "ticket": "ACME-3", "status": "progress"})]
        res = self.go()
        self.assertEqual(res.status, "READY_HELD")
        self.assert_feature_two_not_started(res)

    def test_feature_two_does_not_start_while_feature_one_is_paused_or_unknown(self):
        self.started_feature()
        dr.update(P, lambda p, d: dr.block(p, d, "deliver:ACME-1", "owner must look", "the owner resumes"))
        self.responses = [self.ok({"schema": 1, "ticket": "ACME-3", "status": "progress"})]
        res = self.go()
        self.assertEqual(res.status, "BLOCKED")
        self.assert_feature_two_not_started(res)

    def test_feature_two_does_not_start_while_an_outward_write_of_feature_one_is_unknown(self):
        self.proved()
        self.go(once=True)
        self.svc.create_mode = "timeout_lost"
        self.go(once=True)
        self.responses = [self.ok({"schema": 1, "ticket": "ACME-3", "status": "progress"})]
        res = self.go()
        self.assertIn(res.status, ("PAUSED", "BLOCKED"))
        self.assertEqual(self.runs, [])
        self.assertEqual(len(self.svc.ops("create")), 1)

    def test_a_feature_with_publication_work_is_finished_before_another_feature_is_started(self):
        self.proved()
        res = self.go(once=True)  # the first step is ACME-1's push, not a worker for ACME-3 or ACME-1
        self.assertEqual((res.status, self.runs, [w[0] for w in self.svc.writes]), ("DISPATCHED", [], ["push"]))


class TestWorkerAndGates(PubCase):
    def test_the_native_worker_argv_has_no_session_persistence_and_keeps_every_control(self):
        self.responses = [self.ok()]
        self.go(once=True)
        argv = self.runs[0][0]
        self.assertIn("--no-session-persistence", argv)
        self.assertEqual(argv[:2], ["claude", "-p"])
        self.assertIn("--strict-mcp-config", argv)  # still no MCP
        self.assertEqual(argv[-len(dr.WORKER_DENY):], list(dr.WORKER_DENY))  # the deny list is still last
        self.assertLess(argv.index("--no-session-persistence"), argv.index("--disallowedTools"))
        self.assertTrue(all(not a.startswith("--dangerously") for a in argv))
        self.assertIn("Bash(git push:*)", dr.WORKER_DENY)

    def test_closing_keywords_branches_and_references_by_the_pure_gates(self):
        g = dr.gates
        for text in ("Closes ACME-1", "fixes ACME-1", "Fixed: ACME-1", "resolving ACME-2", "completed ACME-3",
                     "closing #12", "fix owner/repo#4", "resolves https://linear.app/x/issue/ACME-1/y",
                     "FIXES acme-1"):
            self.assertTrue(g.closing_problems({"t": text}, "ACME-1"), text)
        for text in ("Refs ACME-1", "Part of ACME-1", "contributes to ACME-1", "related to ACME-1",
                     "fix utf-8 handling", "completes the tests", "Fixes the build, see ACME-1", "disclose ACME-1"):
            self.assertEqual(g.closing_problems({"t": text}, "ACME-1"), [], text)
        self.assertEqual(g.branch_problems("feat/acme-1-work", "ACME-1", "dev", "main"), [])
        for bad in ("dev", "main", "Main", "release/2", "hotfix/acme-1", "feat/acme-12-x", "other"):
            self.assertTrue(g.branch_problems(bad, "ACME-1", "dev", "main"), bad)
        self.assertTrue(g.has_ref("ACME-1", "intro\nRefs ACME-1\nmore"))
        self.assertFalse(g.has_ref("ACME-1", "Closes ACME-1"))

    def test_adapter_requests_are_fixed_argument_lists_with_validated_identifiers(self):
        calls = []

        def run(argv, timeout=None, cwd=None, **kw):
            calls.append((list(argv), kw))
            return dr.Proc(0, "{}", "")
        out = dr.adapters.git_push(run, "/w", SLUG, "feat/acme-1-work", HEAD)
        self.assertEqual(out, {"ok": True, "timed_out": False})
        self.assertEqual(calls[0][0], ["git", "-C", "/w", "push", f"https://github.com/{SLUG}.git",
                                       f"{HEAD}:refs/heads/feat/acme-1-work"])
        for slug, branch, head in (("not a slug", "feat/x", HEAD), (SLUG, "../x", HEAD), (SLUG, "feat/x", "abc"),
                                   (SLUG, "x;rm -rf", HEAD)):
            with self.assertRaises(dr.CollectorError):
                dr.adapters.git_push(run, "/w", slug, branch, head)
        self.assertEqual(len(calls), 1)

    def test_known_identity_names_the_branches_and_prs_this_controller_published(self):
        self.proved()
        self.publish_draft()
        ledger = self.ledger()
        ledger["slices"]["P1"]["pr"] = None
        ledger["slices"]["P1"]["branch"] = None
        (self.tmp / "ledger" / PROFILE / "ACME-1" / "ledger.json").write_text(json.dumps(ledger), encoding="utf-8")
        self.assertEqual(dr.known_identity(self.ctx(), "ACME-1"), ([21], [BRANCH]))

    def test_an_old_record_without_outward_entries_still_loads_and_reports(self):
        code, out = self.quiet(dr.main, "status", "--product", P)
        self.assertEqual(code, 0)
        self.assertIn("outward writes (push, pull request, ready): pending 0, unknown 0, done 0, planned 0", out)


if __name__ == "__main__":
    unittest.main()
