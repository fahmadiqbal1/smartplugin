"""Native controller integration against synthetic GitHub and Linear transports; no external calls."""
import json
import unittest
from unittest import mock
import test_delivery_publication as pub

dr = pub.dr
MERGE = "a" * 40


class MergeService(pub.Service):
    strict = True
    enforce_admins = True
    integrated = "success"
    merge_mode = "ok"
    review_state = "APPROVED"

    def gh(self, argv, stdin):
        if argv[2] == "graphql" and "reviewThreads" in argv[4]:
            return dr.Proc(0, json.dumps({"data": {"repository": {"pullRequest": {"reviewThreads": {
                "nodes": [], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}}), "")
        if argv[2] == "graphql":
            return super().gh(argv, stdin)
        method, path = argv[3], argv[4]
        route = path.split(pub.SLUG, 1)[1].partition("?")[0]
        ok = lambda d: dr.Proc(0, json.dumps(d), "")
        if method == "GET" and route == "/branches/dev":
            return ok({"commit": {"sha": MERGE}})
        if method == "GET" and route == "/rules/branches/dev":
            return ok([])
        if method == "GET" and route == "/branches/dev/protection":
            return ok({"required_status_checks": {"strict": self.strict, "contexts": ["ci"]},
                       "enforce_admins": {"enabled": self.enforce_admins}})
        if method == "GET" and route.endswith("/files"):
            return ok([{"filename": "src/a.py"}])
        if method == "GET" and route.endswith("/reviews"):
            return ok([{"id": 7, "user": {"login": "review-bot", "type": "Bot"}, "state": self.review_state,
                        "commit_id": pub.HEAD, "body": "", "submitted_at": "2026-11-28T00:00:00Z"}])
        if method == "GET" and route.startswith("/issues/") and route.endswith("/comments"):
            return ok([])
        if method == "GET" and route.startswith("/compare/"):
            return ok({"status": "ahead", "merge_base_commit": {"sha": pub.BASE_SHA}})
        if method == "PUT" and route.endswith("/merge"):
            body = json.loads(stdin)
            assert body == {"sha": pub.HEAD, "merge_method": "merge"}
            self.wrote("merge", pub.HEAD)
            if self.merge_mode == "ok":
                self.prs[21]["state"] = "merged"
            return ok({"merged": self.merge_mode == "ok", "sha": MERGE})
        return super().gh(argv, stdin)

    def pr_json(self, p):
        d = super().pr_json(p)
        d.update(merged=p["state"] == "merged", state="closed" if p["state"] == "merged" else p["state"],
                 merge_commit_sha=MERGE if p["state"] == "merged" else None)
        return d


class IntegrationCase(pub.PubCase):
    def setUp(self):
        super().setUp()
        self.svc = MergeService(self)
        self.ticket_state = "started"
        self.done_type = "completed"
        self.automations = []
        self.state_writes = 0

    def scope(self):
        self.write_profile(features="ACME-1", actions="feature branch, ordinary pushes to it, its PR, merge, ticket updates",
                           shared="code, test evidence, feature requirements, ticket status",
                           linear_ids="viewer=owner@acme.test; done_state=done")
        p = self.root / "repos" / (pub.PROFILE + ".md")
        s = p.read_text().replace("Merge authority: the human code owner", "Merge authority: runner")
        s = s.replace("## Never touch", "- Required hosted checks: ci@github-actions\n"
                      "- Required reviewers: review-bot\n- Mandated human approval: none\n"
                      "- Post-merge checks: ci@github-actions\n\n## Never touch")
        p.write_text(s)

    def fake_linear(self, url, headers, body, timeout):
        d = json.loads(body)
        q = d["query"]
        if "gitAutomationStates(" in q or "states(" in q:
            field = "gitAutomationStates" if "gitAutomationStates(" in q else "states"
            if field == "gitAutomationStates":
                # Vendor SDL: targetBranch is an object, not a scalar. This rejects the original invalid wire query.
                self.assertRegex(q, r"targetBranch\s*\{\s*branchPattern\s+isRegex\s*\}")
            rows = self.automations if field == "gitAutomationStates" else [{"id": "done", "type": self.done_type}]
            return 200, json.dumps({"data": {"team": {field: {"nodes": rows,
                                    "pageInfo": {"hasNextPage": False, "endCursor": None}}}}})
        if "issueUpdate" in q:
            self.state_writes += 1
            self.ticket_state = "completed"
            return 200, json.dumps({"data": {"issueUpdate": {"success": True}}})
        if "state{id name type}" in q:
            return 200, json.dumps({"data": {"issue": {"id": "issue-1", "identifier": "ACME-1", "updatedAt": "v1",
                "state": {"id": "done" if self.ticket_state == "completed" else "started", "type": self.ticket_state},
                "team": {"id": "team-1"}, "project": {"id": "proj-1"}}}})
        return super().fake_linear(url, headers, body, timeout)

    def ready(self, mark_ready=True):
        self.proved()
        self.publish_draft()
        self.review()
        self.svc.set_checks(pub.HEAD)
        if mark_ready:
            self.go(once=True)
        self.svc.set_checks(MERGE)
        self.scope()
        # Scope was intentionally changed by this fixture's owner, so re-freeze it explicitly.
        self.quiet(dr.main, "resume", "--product", pub.P, "--by", "owner", "--note", "enable integration", "--scope")
        ctx = self.ctx()
        ctx.linear_ok = True
        req = dr.requirements(ctx, self.record(), {"ticket": "ACME-1"})
        def accepted(p, d):
            key = pub.P + "/M1/T1/dispatch/1"
            e = dr.portfolio.new_entry(key, dr.DISPATCH, "M1", "T1")
            e.update(intent={"ticket": "ACME-1", "requirements": {k: req[k] for k in ("source", "version", "digest")}},
                     outcome={"progress": True}, receipt={"status": "ready"})
            dr.portfolio.move(e, "done", "fixture: feature proof accepted against the native requirements")
            d["journal"][key] = e
        dr.update(pub.P, accepted)


class TestIntegration(IntegrationCase):
    def test_only_closed_native_bot_conversations_are_resolved_automatically(self):
        for bot in (False, True):
            with self.subTest(bot=bot):
                self.setUp()
                self.ready()
                thread = {"id": "THREAD1", "resolved": False, "outdated": False, "body": "Synthetic review finding",
                          "author": "review-bot", "bot": bot}
                dr.observed_findings(self.ctx(), "ACME-1", "P1", {"number": 21}, [], [thread])
                self.lg("finding-close", pub.PROFILE, "ACME-1", "F1", "--as", "rejected", "--reason",
                        "The fixture's evidence disproves the concern", "--evidence", str(self.evidence))
                def resolve(_):
                    thread["resolved"] = True
                    return {"ok": True}
                with mock.patch.object(dr.adapters.GitHub, "threads", return_value=[thread]), \
                     mock.patch.object(dr.adapters.GitHub, "resolve_thread", side_effect=resolve) as write:
                    self.go(once=True)
                self.assertEqual(write.call_count, 1 if bot else 0)
                self.assertEqual(self.svc.ops("merge"), [])

    def test_clean_coderabbit_completion_without_a_review_object_allows_merge(self):
        self.ready()
        p = self.root / "repos" / (pub.PROFILE + ".md")
        p.write_text(p.read_text().replace("Required reviewers: review-bot", "Required reviewers: coderabbitai[bot]"))
        self.quiet(dr.main, "resume", "--product", pub.P, "--by", "owner", "--note", "name native reviewer", "--scope")
        self.svc.checks[pub.HEAD].append({"id": 101, "name": "CodeRabbit", "app": {"slug": "coderabbitai"},
            "status": "completed", "conclusion": "success", "head_sha": pub.HEAD, "output": {"title": "Finished"}})
        with mock.patch.object(dr.adapters.GitHub, "reviews", return_value=[]):
            self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(len(self.svc.ops("merge")), 1)
        self.assertEqual(self.runs, [])

    def test_optional_queued_check_does_not_block_the_configured_ci_set(self):
        self.ready()
        self.svc.checks[pub.HEAD].append({"id": 100, "name": "optional", "app": {"slug": "other-app"},
                                        "status": "queued", "conclusion": None, "head_sha": pub.HEAD})
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(len(self.svc.ops("merge")), 1)
        self.assertEqual(self.runs, [])

    def test_owner_redraft_is_preserved(self):
        self.ready()
        self.svc.prs[21]["draft"] = True
        before = len(self.svc.ops("ready"))
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(len(self.svc.ops("ready")), before)

    def test_code_rabbit_overflow_comments_reach_same_feature_triage_in_full(self):
        self.ready()
        body = "<!-- coderabbit-collapsed-overflow:v1:head:0 -->\nMinor finding " + "x" * 5000
        comments = [{"id": 91, "login": "review-bot", "body": body}]
        self.responses = [self.ok()]
        with mock.patch.object(dr.adapters.GitHub, "issue_comments", return_value=comments):
            self.go(once=True)
        self.assertEqual(self.contract(self.runs[-1][0])["review_feedback"][0]["body"], body)
        self.assertEqual(self.ledger()["findings"]["F1"]["status"], "open")
        self.assertEqual(self.state_writes, 0)

    def test_changed_acceptance_is_reconciled_before_merge_and_failed_reconciliation_is_not_accepted(self):
        self.ready()
        self.tickets["ACME-1"]["description"] += " Also support denied exports."
        for _ in range(2):
            self.responses = [self.ok()]  # no evidence/plan change is not accepted as successful reconciliation
            self.go(once=True)
        self.assertEqual(self.svc.ops("merge"), [])
        self.assertIn("denied exports", self.contract(self.runs[-1][0])["requirements"]["description"])

    def test_unrelated_ledger_progress_does_not_reconcile_changed_acceptance(self):
        self.ready()
        self.tickets["ACME-1"]["description"] += " Support denied exports."
        def worker():
            self.lg("next", pub.PROFILE, "ACME-1", "--action", "continue later")
            return self.ok()
        self.responses = [worker, self.ok()]
        self.go(once=True)
        self.go(once=True)
        self.assertEqual(self.svc.ops("merge"), [])
        self.assertFalse(self.dispatches()[-1]["outcome"]["requirements_accepted"])

    def test_explicit_digest_and_acceptance_binding_allows_reconciled_requirements(self):
        self.ready()
        self.tickets["ACME-1"]["description"] += " Clarification: the documented invalid case includes denied exports."
        def worker():
            req = self.contract(self.runs[-1][0])["requirements"]
            self.lg("assume", pub.PROFILE, "ACME-1", "--kind", "agent", "--by", "goal-planner", "--text",
                    "Reviewed clarification against G1 invalid-input acceptance and its passing evidence",
                    "--requirements-sha256", req["digest"])
            return self.ok()
        self.responses = [worker]
        self.go(once=True)
        self.assertTrue(self.dispatches()[-1]["outcome"]["progress"])
        self.go(once=True)
        self.assertEqual(len(self.svc.ops("merge")), 1)

    def test_partial_reconciliation_cannot_escape_binding_on_the_next_work_dispatch(self):
        self.ready()
        self.tickets["ACME-1"]["description"] += " Clarified denied export acceptance."
        def partial():
            for state in ("BLOCKED", "READY", "IN_PROGRESS"):
                self.lg("move", pub.PROFILE, "ACME-1", "G1", state, "--reason", "reconcile clarified acceptance")
            return self.ok()
        def finish_proof():
            self.lg("move", pub.PROFILE, "ACME-1", "G1", "VERIFYING")
            self.lg("evidence", pub.PROFILE, "ACME-1", "G1", "--proof", "1", "--file", str(self.evidence),
                    "--result", "pass", "--revision", pub.HEAD, "--command", "pytest clarified case")
            self.lg("move", pub.PROFILE, "ACME-1", "G1", "VERIFIED", "--revision", pub.HEAD)
            return self.ok()
        self.responses = [partial, finish_proof]
        self.go(once=True)
        self.go(once=True)
        self.assertTrue(self.dispatches()[-1]["outcome"]["progress"])
        self.assertFalse(self.dispatches()[-1]["outcome"]["requirements_accepted"])
        self.assertEqual(self.svc.ops("merge"), [])

    def test_changed_requirements_can_merge_first_slice_while_later_slice_remains_pending(self):
        self.ready()
        self.lg("add-goal", pub.PROFILE, "ACME-1", "--id", "G2", "--title", "Second part", "--risk", "Low",
                "--owner", "implementation-engineer", "--problem", "p", "--result", "r", "--why", "w",
                "--proof", "later proof requires first merge", "--files", "src/b.py")
        self.lg("add-slice", pub.PROFILE, "ACME-1", "--id", "P2", "--title", "Later slice", "--goals", "G2")
        self.tickets["ACME-1"]["comments"].append("Clarification: export happens after import.")
        def reconcile():
            req = self.contract(self.runs[-1][0])["requirements"]
            self.lg("assume", pub.PROFILE, "ACME-1", "--kind", "agent", "--by", "goal-planner", "--text",
                    "G1 import is proved, G2 later export acceptance remains planned in this feature",
                    "--requirements-sha256", req["digest"])
            return self.ok()
        self.responses = [reconcile]
        self.go(once=True)
        self.go(once=True)
        self.assertEqual(len(self.svc.ops("merge")), 1)
        self.assertEqual(self.ledger()["goals"]["G2"]["state"], "READY")  # remains unstarted
        self.assertEqual(self.state_writes, 0)

    def test_completed_receipt_without_revision_is_refused(self):
        self.ready()
        for _ in range(3):
            self.go(once=True)
        ld = self.ledger()
        ld["completed"] = {}
        self.assertIn("malformed", dr.completion_problems(ld)[0])

    def test_retry_after_integration_tip_advances_matches_the_recorded_completion(self):
        self.ready()
        self.go(once=True)
        self.go(once=True)
        self.done_type = "started"
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.ledger()["ticket_state"], "COMPLETE")
        self.done_type = "completed"
        advanced = "b" * 40
        self.svc.set_checks(advanced)
        with mock.patch.object(dr.adapters.GitHub, "tip", return_value=advanced):
            self.go(once=True)
            self.go(once=True)
        self.assertEqual(self.state_writes, 1)
        receipts = dr.completion_receipts(self.record(), "ACME-1", self.ledger(), "done")
        self.assertEqual(len(receipts), 1)
        self.assertEqual(receipts[0]["intent"]["head"], MERGE)

    def test_last_moment_requirement_edit_prevents_linear_completion(self):
        self.ready()
        self.go(once=True)
        self.go(once=True)
        original = dr.requirements
        reads = []
        def requirements(*args):
            reads.append(1)
            if len(reads) == 2:
                self.tickets["ACME-1"]["description"] += " New acceptance after verification."
            return original(*args)
        with mock.patch.object(dr, "requirements", requirements):
            self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.state_writes, 0)

    def test_state_only_version_change_does_not_invalidate_proved_requirements(self):
        self.ready()
        self.tickets["ACME-1"]["drift"] = {0: {"updatedAt": "2026-11-28T20:00:00Z"}}
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(len(self.svc.ops("merge")), 1)

    def test_reopened_linear_issue_does_not_release_dependents_or_get_closed_again(self):
        self.ready()
        for _ in range(3):
            self.go(once=True)
        self.assertEqual(self.record()["tickets"][pub.P + "/M1/T1"]["status"], "merged")
        self.ticket_state = "started"
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.state_writes, 1)

    def test_old_done_receipt_does_not_satisfy_a_new_canonical_completion(self):
        self.ready()
        for _ in range(3):
            self.go(once=True)
        self.lg("reopen", pub.PROFILE, "ACME-1", "--reason", "owner re-evaluated this feature", "--approved-by", "owner")
        self.lg("complete", pub.PROFILE, "ACME-1")
        self.ticket_state = "started"
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.state_writes, 2)

    def test_native_automation_default_and_exact_override_use_the_vendor_object_shape(self):
        self.ready()
        self.automations = [{"event": "review", "targetBranch": None, "state": {"id": "done", "type": "completed"}}]
        self.assertEqual(self.go(once=True).status, "HELD")
        self.automations.append({"event": "review", "targetBranch": {"branchPattern": "dev", "isRegex": False},
                                 "state": None})
        self.assertEqual(self.go(once=True).status, "DISPATCHED")

    def test_skipped_draft_bot_check_does_not_deadlock_ready_but_never_allows_merge(self):
        self.ready(mark_ready=False)
        p = self.root / "repos" / (pub.PROFILE + ".md")
        p.write_text(p.read_text().replace("Required hosted checks: ci@github-actions",
                                         "Required hosted checks: ci@github-actions, CodeRabbit@coderabbitai"))
        self.svc.checks[pub.HEAD].append({"name": "CodeRabbit", "app": {"slug": "coderabbitai"}, "status": "completed",
                                        "conclusion": "skipped", "head_sha": pub.HEAD})
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertFalse(self.svc.prs[21]["draft"])
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.svc.ops("merge"), [])

    def test_standing_plan_continuation_is_not_a_new_human_approval(self):
        self.proved()
        before = self.ledger()["approvals"]
        self.lg("plan-approved", pub.PROFILE, "ACME-1", "--version", "2", "--approved-by", "owner standing scope",
                "--standing-note", "Owner granted routine plan continuation before this run")
        self.assertEqual(self.ledger()["approvals"], before)
        self.assertEqual(self.ledger()["plan"]["kind"], "standing")

    def test_first_of_two_required_prs_stays_in_feature_before_any_next_feature(self):
        self.ready()
        self.lg("add-goal", pub.PROFILE, "ACME-1", "--id", "G2", "--title", "Second part", "--risk", "Low",
                "--owner", "implementation-engineer", "--problem", "p", "--result", "r", "--why", "w",
                "--proof", "second proof", "--files", "src/b.py")
        self.lg("add-slice", pub.PROFILE, "ACME-1", "--id", "P2", "--title", "Second slice", "--goals", "G2")
        self.go(once=True)  # merge the first ready PR, even though the next slice has work
        self.go(once=True)  # read back and record its merge
        self.assertNotEqual(self.ledger()["ticket_state"], "COMPLETE")
        self.assertEqual(self.state_writes, 0)
        self.responses = [self.ok()]
        self.go(once=True)
        contract = self.contract(self.runs[-1][0])
        self.assertEqual((contract["ticket"], contract["slice"]), ("ACME-1", "P2"))
        self.assertEqual(self.state_writes, 0)

    def test_body_only_minor_feedback_is_preserved_and_triaged_in_same_feature(self):
        self.ready()
        body = "Minor finding: validate the empty input. " + "x" * 5000
        native = [{"id": 50, "login": "review-bot", "type": "Bot", "state": "APPROVED", "commit": pub.HEAD,
                   "body": body, "time": "2026-11-28T00:00:00Z"}]
        self.responses = [self.ok()]
        with mock.patch.object(dr.adapters.GitHub, "reviews", return_value=native):
            self.go(once=True)
        self.assertEqual(self.contract(self.runs[-1][0])["review_feedback"][0]["body"], body)
        self.assertEqual(self.ledger()["findings"]["F1"]["status"], "open")
        self.assertEqual((self.svc.ops("merge"), self.state_writes), ([], 0))

    def test_weekly_reset_retains_calendar_date_instead_of_guessing_tomorrow(self):
        from datetime import datetime, timezone, timedelta
        now = datetime(2026, 11, 28, tzinfo=timezone.utc).timestamp()
        proc = dr.Proc(1, "", "You've hit your weekly limit · resets Dec 1 at 8am (Asia/Karachi)")
        with mock.patch.object(dr, "ZoneInfo", return_value=timezone(timedelta(hours=5))):
            hit, reset = dr.detect_limit(proc, None, now)
        self.assertTrue(hit)
        self.assertEqual(datetime.fromtimestamp(reset, timezone.utc).isoformat(), "2026-12-01T03:00:00+00:00")

    def test_merge_observation_integrated_checks_and_linear_completion(self):
        self.ready()
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(len(self.svc.ops("merge")), 1)
        self.assertEqual(self.ledger()["slices"]["P1"]["state"], "OPEN")
        self.go(once=True)  # observed merge is recorded separately, safely after a crash
        self.assertEqual(self.ledger()["slices"]["P1"]["state"], "MERGED")
        self.go(once=True)
        self.assertEqual(self.ledger()["ticket_state"], "COMPLETE")
        self.assertEqual(self.state_writes, 1)
        self.go(once=True)
        self.assertEqual(self.state_writes, 1)

    def test_admin_exempt_strict_protection_cannot_merge(self):
        self.ready()
        self.svc.enforce_admins = False
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.svc.ops("merge"), [])

    def test_commented_text_is_not_native_approval(self):
        self.ready()
        self.svc.review_state = "COMMENTED"
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.svc.ops("merge"), [])

    def test_unknown_merge_is_read_back_and_never_repeated(self):
        self.ready()
        self.svc.merge_mode = "pending"
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.go(once=True).status, "PAUSED")
        self.assertEqual(len(self.svc.ops("merge")), 1)
        self.svc.prs[21]["state"] = "merged"
        self.go(once=True)
        self.assertEqual(len(self.svc.ops("merge")), 1)

    def test_failed_integrated_check_or_wrong_done_type_never_closes_ticket(self):
        for failure in ("check", "state"):
            with self.subTest(failure=failure):
                self.setUp()
                self.ready()
                self.go(once=True)
                self.go(once=True)
                if failure == "check":
                    self.svc.set_checks(MERGE, "failure")
                else:
                    self.done_type = "started"
                self.assertEqual(self.go(once=True).status, "HELD")
                self.assertEqual(self.state_writes, 0)

    def test_latest_rerun_is_selected_by_native_id_not_list_order(self):
        runs = [{"id": 20, "name": "ci", "app": "github-actions", "status": "completed", "conclusion": "failure"},
                {"id": 10, "name": "ci", "app": "github-actions", "status": "completed", "conclusion": "success"}]
        self.assertTrue(dr.gates.check_problems([("ci", "github-actions")], runs, pub.HEAD)[0])


class TestNativeReviewCompletion(unittest.TestCase):
    def test_terminal_legacy_status_without_native_check_reports_required_configuration(self):
        status = {"id": 101, "name": "CodeRabbit", "app": "status", "head_sha": pub.HEAD,
                  "status": "completed", "conclusion": "success"}
        why, wait = dr.gates.review_problems([], pub.HEAD, ["coderabbitai[bot]"], lambda *_: True, checks=[status])
        self.assertTrue(why)
        self.assertIn("reviews.review_progress", " ".join(why))
        self.assertEqual(wait, [])
        why, wait = dr.gates.review_problems([], pub.HEAD, ["coderabbitai[bot]"], lambda *_: True,
                                            checks=[dict(status, status="in_progress", conclusion=None)])
        self.assertEqual(why, [])
        self.assertTrue(wait)

    def test_conversation_author_uses_the_canonical_rest_identity_and_type(self):
        gh = dr.adapters.GitHub(lambda *_: None, pub.SLUG)
        block = {"repository": {"pullRequest": {"reviewThreads": {"nodes": [{"id": "THREAD1", "isResolved": False,
            "isOutdated": False, "comments": {"nodes": [{"databaseId": 10, "path": "src/a.py", "body": "finding",
                "author": {"login": "coderabbitai"}}]}}], "pageInfo": {"hasNextPage": False, "endCursor": None}}}}}
        for login, kind in (("coderabbitai[bot]", "Bot"), ("reviewer", "User")):
            with self.subTest(kind=kind), mock.patch.object(gh, "graphql", return_value=block), \
                 mock.patch.object(gh, "pages", return_value=[{"id": 10, "body": "finding",
                     "user": {"login": login, "type": kind}}]):
                thread = gh.threads(21)[0]
                self.assertEqual(thread["author"], login)
                self.assertEqual(thread["bot"], kind == "Bot")

    def test_only_latest_successful_final_head_check_from_coderabbit_counts(self):
        check = {"id": 101, "name": "CodeRabbit", "app": "coderabbitai", "head_sha": pub.HEAD,
                 "title": "Finished", "status": "completed", "conclusion": "success"}
        reviewer = ["coderabbitai[bot]"]
        gate = lambda runs: dr.gates.review_problems([], pub.HEAD, reviewer, lambda *_: True, checks=runs)
        self.assertEqual(gate([check]), ([], []))
        for change in ({"app": "other-app"}, {"name": "ci"}, {"head_sha": pub.BASE_SHA}, {"head_sha": None},
                       {"title": "Review paused"}, {"title": None}, {"status": "in_progress"},
                       {"conclusion": "skipped"}, {"conclusion": "neutral"}, {"conclusion": "failure"}, {"id": None}):
            with self.subTest(change=change):
                why, wait = gate([dict(check, **change)])
                self.assertTrue(why or wait)
        for runs in ([], [check, dict(check, id=102, status="in_progress", conclusion=None)],
                     [check, dict(check, id=None)]):
            with self.subTest(runs=runs):
                why, wait = gate(runs)
                self.assertTrue(why or wait)

    def test_completion_does_not_override_review_withdrawal_or_another_required_reviewer(self):
        check = {"id": 101, "name": "CodeRabbit", "app": "coderabbitai", "head_sha": pub.HEAD,
                 "title": "Finished", "status": "completed", "conclusion": "success"}
        for state in ("CHANGES_REQUESTED", "DISMISSED", "PENDING"):
            with self.subTest(state=state):
                review = {"id": 7, "login": "coderabbitai[bot]", "commit": pub.HEAD, "state": state}
                why, wait = dr.gates.review_problems([review], pub.HEAD, ["coderabbitai[bot]"], lambda *_: True,
                                                     checks=[check])
                self.assertTrue(why)
        why, wait = dr.gates.review_problems([], pub.HEAD, ["coderabbitai[bot]", "another-reviewer"],
                                             lambda *_: True, checks=[check])
        self.assertTrue(why or wait)


if __name__ == "__main__":
    unittest.main()
