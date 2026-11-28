"""Scoped source intake and native feature publication, entirely synthetic."""
import copy
import hashlib
import json
import unittest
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
            i = v["input"]
            self.relations.append({"id": i["id"], "type": "blocks", "relatedIssue": {"id": i["relatedIssueId"]}})
            return 200, json.dumps({"data": {"issueRelationCreate": {"success": True}}})
        if "relations(first" in q:
            return 200, json.dumps({"data": {"issue": {"relations": {"nodes": self.relations,
                                   "pageInfo": {"hasNextPage": False, "endCursor": None}}}}})
        if "inverseRelations(first" in q:
            return 200, json.dumps({"data": {"issue": {"inverseRelations": {"nodes": [],
                                   "pageInfo": {"hasNextPage": False, "endCursor": None}}}}})
        if "state{id name type}" in q:
            i = next(i for i in self.issues if i["identifier"] == v["id"])
            return 200, json.dumps({"data": {"issue": dict(i, updatedAt="v1", state={"id": "todo", "type": "unstarted"})}})
        return super().fake_linear(url, headers, body, timeout)

    def shape(self):
        self.responses = [self.ok(self.plan)]
        self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual(self.go(once=True).status, "DISPATCHED")


class TestIntake(IntakeCase):
    def test_snapshot_becomes_two_feature_tickets_and_one_dependency_without_human_signoffs(self):
        self.shape()
        for _ in range(6):
            self.assertEqual(self.go(once=True).status, "DISPATCHED")
        self.assertEqual([x["title"] for x in self.creates], ["Import records", "Export a report"])
        self.assertEqual(len(self.relations), 1)
        data = self.record()
        self.assertEqual(data["milestones"]["M2"]["approval"]["kind"], "standing")
        self.assertEqual(data["journal"][base.P + "/M2/T1"]["remote_id"], "ACME-10")
        self.assertEqual(data["journal"][base.P + "/M2/T2"]["remote_id"], "ACME-11")
        self.assertEqual(len(self.runs), 1)  # only one shaping request, no model polling

    def test_existing_feature_is_attached_without_create_or_content_edit(self):
        self.issues = [{"id": "known", "identifier": "ACME-9", "title": "Original feature", "description": "Owner content",
                        "archivedAt": None, "state": {"type": "started"}, "team": {"id": "team-1"},
                        "project": {"id": "proj-1"}}]
        self.plan["features"] = [dict(self.plan["features"][0], existing="ACME-9")]
        self.shape()
        self.go(once=True)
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


if __name__ == "__main__":
    unittest.main()
