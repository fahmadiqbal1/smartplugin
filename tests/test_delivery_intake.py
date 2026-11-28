"""Scoped source intake and native feature publication, entirely synthetic."""
import copy
import hashlib
import json
import re
import unittest
from unittest import mock
import test_delivery_run as base

dr = base.dr


class IntakeCase(base.RunCase):
    def setUp(self):
        super().setUp()
        self.issues, self.relations, self.creates = [], [], []
        self.source = self.pdir / "inputs" / "snapshot-v1.md"
        self.source.write_text(self.record()["canary"] + "\nA user imports records and exports a report.\n")
        sha = hashlib.sha256(self.source.read_bytes()).hexdigest()
        self.write_profile(features="M2")
        p = self.root / "repos" / (base.PROFILE + ".md")
        p.write_text(p.read_text().replace("## Never touch", "- Feature intake: granted; milestone=M2; source_sha256=" + sha +
                                         "\n\n## Never touch"))
        self.plan = {"brief": "Import and export records", "workflow": "Import then export", "questions": [], "features": [
            {"id": "T1", "title": "Import records", "description": "A user imports records. Done when invalid rows are rejected.",
             "depends": [], "existing": None},
            {"id": "T2", "title": "Export a report", "description": "A user exports a report. Done when imported rows appear.",
             "depends": ["T1"], "existing": None}]}

    def ctx(self, **kw):
        ctx = super().ctx(**kw)
        ctx.source = str(self.source)
        return ctx

    def fake_linear(self, url, headers, body, timeout):
        d = json.loads(body)
        q, v = d["query"], d["variables"]
        if "project(id" in q:
            return 200, json.dumps({"data": {"project": {"id": "proj-1", "issues": {"nodes": self.issues,
                                  "pageInfo": {"hasNextPage": False, "endCursor": None}}}}})
        if "issueCreate" in q:
            i = v["input"]
            self.creates.append(i)
            self.issues.append({"id": i["id"], "identifier": "ACME-" + str(10 + len(self.issues)), "title": i["title"],
                "description": i["description"], "archivedAt": None, "state": {"type": "unstarted"},
                "team": {"id": "team-1"}, "project": {"id": "proj-1"}})
            return 200, json.dumps({"data": {"issueCreate": {"success": True}}})
        if "issueRelationCreate" in q:
            self.fail("autonomous intake must not replace native Linear relations")
        if "state{id name type}" in q:
            i = next(i for i in self.issues if i["identifier"] == v["id"])
            return 200, json.dumps({"data": {"issue": dict(i, updatedAt="v1", state={"id": "todo", "type": "unstarted"})}})
        return super().fake_linear(url, headers, body, timeout)

    def shape(self):
        self.responses = [self.ok(self.plan)]
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.go(once=True).status, "DISPATCHED")


class TestIntake(IntakeCase):
    def test_foreign_team_or_project_text_never_reaches_shaping(self):
        self.issues = [{"id": "foreign", "identifier": "OTHER-9", "title": "FOREIGN-CONTENT",
                        "description": "FOREIGN-CONTENT", "archivedAt": None, "state": {"type": "started"},
                        "team": {"id": "team-other"}, "project": {"id": "proj-1"}}]
        self.issues.append(dict(self.issues[0], id="foreign-project", identifier="ACME-99", title="OTHER-PROJECT",
                                description="OTHER-PROJECT", team={"id": "team-1"}, project={"id": "proj-other"}))
        self.responses = [self.ok(self.plan)]
        self.go(once=True)
        self.assertNotIn("FOREIGN-CONTENT", self.prompt(self.runs[-1][0]))
        self.assertNotIn("OTHER-PROJECT", self.prompt(self.runs[-1][0]))
        query = dr.adapters.Linear.project_issues
        # Exercise the actual adapter; the fixture deliberately returns a foreign row despite the server filter.
        with mock.patch.object(dr.adapters.Linear, "gql", return_value={"project": {"id": "proj-1", "issues": {
                "nodes": [], "pageInfo": {"hasNextPage": False}}}}) as gql:
            query(self.ctx().linear, "proj-1", "team-1")
        self.assertIn("filter:{team:{id:{eq:$team}}}", gql.call_args[0][0])
        self.assertEqual(gql.call_args[0][1]["team"], "team-1")

    def test_unconfirmed_shaping_exit_holds_until_owner_confirms_termination(self):
        self.responses = [dr.Proc(None, timed_out=True, exited=False, forced=True)]
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(len(self.runs), 1)
        rc, _ = self.quiet(dr.main, "resume", "--product", base.P, "--intake-stopped", "--by", "owner",
                           "--note", "verified original process group has stopped")
        self.assertEqual(rc, 0)
        self.assertEqual(self.go(once=True).status, "DISPATCHED")  # clear only the confirmed stopped intent
        self.responses = [self.ok(self.plan)]
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(len(self.runs), 2)

    def test_rejected_create_needs_owner_absence_finding_and_reuses_native_uuid(self):
        self.shape()
        with mock.patch.object(dr.adapters.Linear, "create_issue", return_value={"ok": False}) as create:
            self.go(once=True)
            native_id = create.call_args[0][0]
        key = base.P + "/M2/T1"
        self.assertEqual(self.record()["journal"][key]["state"], "unknown")
        self.go(once=True)
        self.assertEqual(self.creates, [])  # no blind repeat on an empty readback
        rc, _ = self.quiet(dr.portfolio.main, "resolve", base.P, key, "--absent", "--by", "owner",
                           "--note", "verified service rejection and confirmed no issue was created")
        self.assertEqual(rc, 0)
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.creates[0]["id"], native_id)
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.record()["journal"][key]["state"], "done")

    def test_feature_array_order_cannot_override_dependency_order(self):
        self.plan["features"].reverse()
        self.shape()
        for _ in range(4):
            self.go(once=True)
        self.assertEqual([i["title"] for i in self.creates], ["Import records", "Export a report"])

    def test_intake_rejects_identifiers_the_canonical_batch_cannot_represent(self):
        plan = copy.deepcopy(self.plan)
        plan["features"][0]["id"] = "T1000"
        self.assertTrue(dr.gates.intake_problems(plan, set()))
        plan["features"] = self.plan["features"] * 500
        self.assertIn("at most 999", dr.gates.intake_problems(plan, set())[0])

    def test_identifier_and_marker_cannot_attach_one_issue_to_two_features(self):
        self.issues = [{"id": "known", "identifier": "ACME-9", "title": "Existing feature", "description":
                        "Owner content\n\npipeline-id: " + base.P + "/M2/T2\n", "archivedAt": None,
                        "state": {"type": "started"}, "team": {"id": "team-1"}, "project": {"id": "proj-1"}}]
        self.plan["features"][0]["existing"] = "ACME-9"
        self.shape()
        self.go(once=True)
        self.issues[0]["identifier"] = "ACME-99"  # identifier changes cannot bypass the stable native identity
        self.assertEqual(self.go(once=True).status, "HELD")
        self.assertNotEqual(self.record()["journal"][base.P + "/M2/T2"]["state"], "done")

    def test_legacy_link_started_after_snapshot_is_not_removed(self):
        self.shape()
        key = base.P + "/M2/T2/blocked-by/T1"
        def seed(p, d):
            d["journal"][key] = dr.portfolio.new_entry(key, "link", "M2", "T2")
        dr.update(base.P, seed)
        original = dr.update
        def concurrent(product, fn):
            if fn.__name__ == "drop_unwritten":
                def begin(p, d):
                    dr.portfolio.move(d["journal"][key], "pending", "manual write started concurrently")
                original(product, begin)
            return original(product, fn)
        with mock.patch.object(dr, "update", concurrent):
            self.go(once=True)
        self.assertEqual(self.record()["journal"][key]["state"], "pending")

    def test_concurrent_attachment_is_rechecked_inside_the_record_transaction(self):
        self.issues = [{"id": "known", "identifier": "ACME-9", "title": "Existing feature", "description": "Owner",
                        "archivedAt": None, "state": {"type": "started"}, "team": {"id": "team-1"},
                        "project": {"id": "proj-1"}}]
        self.plan["features"][0]["existing"] = "ACME-9"
        self.shape()
        original = dr.update
        def concurrent(product, fn):
            if fn.__name__ == "done":
                def attach(p, d):
                    row = d["journal"][base.P + "/M2/T2"]
                    row["remote_id"] = "ACME-9"
                    dr.portfolio.move(row, "done", "manual attachment concurrently confirmed")
                original(product, attach)
            return original(product, fn)
        with mock.patch.object(dr, "update", concurrent):
            self.assertEqual(self.go(once=True).status, "HELD")
        self.assertNotEqual(self.record()["journal"][base.P + "/M2/T1"]["state"], "done")

    def test_concurrent_owner_mapping_of_the_same_feature_is_preserved(self):
        self.issues = [{"id": "known", "identifier": "ACME-9", "title": "Existing feature", "description": "Owner",
                        "archivedAt": None, "state": {"type": "started"}, "team": {"id": "team-1"},
                        "project": {"id": "proj-1"}}]
        self.plan["features"][0]["existing"] = "ACME-9"
        self.shape()
        original = dr.update
        def concurrent(product, fn):
            if fn.__name__ == "done":
                def attach(p, d):
                    d["journal"][base.P + "/M2/T1"]["remote_id"] = "ACME-88"
                original(product, attach)
            return original(product, fn)
        with mock.patch.object(dr, "update", concurrent):
            self.assertEqual(self.go(once=True).status, "HELD")
        self.assertEqual(self.record()["journal"][base.P + "/M2/T1"]["remote_id"], "ACME-88")

    def test_snapshot_becomes_two_feature_tickets_with_safe_canonical_dependencies_without_human_signoffs(self):
        self.shape()
        for _ in range(4):
            self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual([x["title"] for x in self.creates], ["Import records", "Export a report"])
        self.assertEqual(self.relations, [])  # native relation creation can replace concurrent human edits
        data = self.record()
        self.assertEqual(data["milestones"]["M2"]["approval"]["kind"], "standing")
        self.assertEqual(data["journal"][base.P + "/M2/T1"]["remote_id"], "ACME-10")
        self.assertEqual(data["journal"][base.P + "/M2/T2"]["remote_id"], "ACME-11")
        self.assertIn(base.P + "/M2/T1", data["journal"][base.P + "/M2/T2"]["depends"])
        self.assertEqual(len(self.runs), 1)  # only one shaping request, no model polling

    def test_existing_feature_is_attached_without_create_or_content_edit(self):
        self.issues = [{"id": "known", "identifier": "ACME-9", "title": "Original feature", "description": "Owner content",
                        "archivedAt": None, "state": {"type": "started"}, "team": {"id": "team-1"},
                        "project": {"id": "proj-1"}}]
        self.plan["features"] = [dict(self.plan["features"][0], existing="ACME-9")]
        self.shape()
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.record()["journal"][base.P + "/M2/T1"]["state"], "done")
        self.assertEqual(self.record()["journal"][base.P + "/M2/T1"]["remote_id"], "ACME-9")
        self.assertEqual(self.record()["journal"][base.P + "/M2/T1"]["native_id"], "known")
        self.assertEqual(self.creates, [])
        self.assertEqual(self.issues[0]["description"], "Owner content")

    def test_source_change_or_unavailable_project_link_never_creates_tickets(self):
        self.source.write_text(self.source.read_text() + "Changed")
        self.assertEqual(self.go(once=True).status, "NO_SCOPE")
        ctx = self.ctx(once=True)
        ctx.source = "https://chatgpt.com/g/project"
        self.assertEqual(dr.run_product(ctx).status, "SOURCE_NEEDED")
        self.assertEqual(self.creates, [])

    def test_cycles_and_duplicate_features_are_rejected_before_publication(self):
        plan = copy.deepcopy(self.plan)
        plan["features"][0]["depends"] = ["T2"]
        self.assertTrue(dr.gates.intake_problems(plan, set()))
        plan = copy.deepcopy(self.plan)
        plan["features"][1]["title"] = plan["features"][0]["title"]
        self.assertTrue(dr.gates.intake_problems(plan, set()))

    def test_owner_can_resume_unpublished_source_planning_after_answering_a_question(self):
        self.responses = [self.ok(dict(self.plan, questions=["Which output columns?"]))]
        self.assertEqual(self.go(once=True).status, "NEEDS_INPUT")
        self.source.write_text(self.source.read_text() + "Output columns: name and total.\n")
        sha = hashlib.sha256(self.source.read_bytes()).hexdigest()
        profile = self.root / "repos" / (base.PROFILE + ".md")
        profile.write_text(re.sub(r"source_sha256=[0-9a-f]{64}", "source_sha256=" + sha, profile.read_text()))
        self.assertEqual(self.go(once=True).status, "NO_SCOPE")  # a file change alone cannot widen authority
        self.quiet(dr.main, "resume", "--product", base.P, "--scope", "--by", "owner", "--note", "answered source question")
        self.assertEqual(self.go(once=True).status, "DISPATCHED")  # archive only unpublished planning
        self.responses = [self.ok(self.plan)]
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.record()["milestones"]["M2"]["approval"]["source_sha256"], sha)
        self.assertEqual(self.creates, [])


if __name__ == "__main__":
    unittest.main()
