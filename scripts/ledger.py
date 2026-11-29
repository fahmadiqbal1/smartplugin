#!/usr/bin/env python3
"""Goal ledger for the fahmad-pipeline plugin (Part B, B.2/B.5/B.6/B.8/B.9/E.3).

State root: $FAHMAD_PIPELINE_STATE, else ~/.fahmad-pipeline/state.
Per ticket: <root>/<repo>/<TICKET>/ with ledger.json (the only state the tool
trusts), ledger.md (regenerated for humans), G<n>.md contracts, evidence/,
handoff.md. Standard library only. No network, no git.

The ledger checks claims, never Git facts: `complete` requires the latest passing `integrated` record to name
(`--includes`) every live slice's merge sha and every fixed finding's fix revision. That the named shas really
are ancestors of the accepted revision is verified by the live collector (stage 3), not here.

Every refusal prints "REFUSED: <why>" and exits 3.
"""
import argparse
import contextlib
import importlib.util
import json
import os
import re
import shutil
import sys
from datetime import datetime
from pathlib import Path

EXIT_REFUSED = 3
STATES = ["PENDING", "READY", "IN_PROGRESS", "VERIFYING", "VERIFIED", "BLOCKED", "DEFERRED"]
MAX_REMEDIATIONS = 2
MAX_CLARIFICATION_ROUNDS = 2
NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
SHA_RE = re.compile(r"^[0-9a-fA-F]{7,64}$")
SLICE_RE = re.compile(r"^P\d+$")
FINDING_RE = re.compile(r"^F\d+$")
COUNTERS = ("approvals", "questions_answered", "stops")
# While a feature is COMPLETE only these may run; everything else needs `reopen` first.
COMPLETE_OK = {"reopen", "next", "route", "assume", "commit"}


class Refused(Exception):
    pass


def now():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def state_root():
    env = os.environ.get("FAHMAD_PIPELINE_STATE")
    return Path(env) if env else Path.home() / ".fahmad-pipeline" / "state"


def ticket_dir(repo, ticket):
    for label, value in (("repo", repo), ("ticket", ticket)):
        if not NAME_RE.match(value) or value == "..":
            raise Refused(f"invalid {label} name '{value}'")
    return state_root() / repo / ticket


# ---------------------------------------------------------------- persistence

def load(repo, ticket):
    d = ticket_dir(repo, ticket)
    f = d / "ledger.json"
    if not f.is_file():
        raise Refused(f"ticket {repo}/{ticket} is not initialised (run init first)")
    data = json.loads(f.read_text(encoding="utf-8"))
    if not isinstance(data, dict):
        raise Refused(f"ticket {repo}/{ticket} ledger is not a JSON object")
    # Older ledgers gain only empty collections in memory. Existing evidence is never given
    # revision/command fields, so historical proof stays unbound (stale for every current gate), and
    # the counters recorded before provenance tracking are frozen as "legacy", not human interventions.
    data.setdefault("slices", {})
    data.setdefault("findings", {})
    data.setdefault("integrated", [])
    data.setdefault("linear_integration", None)
    data.setdefault("reopened", [])
    if "schema" not in data:
        data.setdefault("legacy_counts", {k: data.get(k, 0) for k in COUNTERS})
    return d, data


_lock_helpers = None


@contextlib.contextmanager
def writer_lock(repo, ticket):
    """Reuse the portfolio's portable lock across the entire ledger read/check/write transaction."""
    global _lock_helpers
    if _lock_helpers is None:
        spec = importlib.util.spec_from_file_location("_ledger_locks", Path(__file__).with_name("portfolio.py"))
        _lock_helpers = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(_lock_helpers)
    d = ticket_dir(repo, ticket)
    try:
        with _lock_helpers.file_lock(state_root() / ".locks" / repo / (ticket + ".lock"), "feature ledger"):
            yield
    except _lock_helpers.Refused as error:
        raise Refused(str(error))


def write_text(path, text):
    tmp = path.with_name(path.name + ".tmp")
    with open(tmp, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    os.replace(tmp, path)


def save(d, data):
    write_text(d / "ledger.json", json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    write_text(d / "ledger.md", render_ledger(data))
    for gid, g in data["goals"].items():
        write_text(d / f"{gid}.md", render_contract(data, gid, g))


def audit(data, command, args):
    data["audit"].append({"time": now(), "command": command, "args": args})


# ------------------------------------------------------------------ rendering

def dev_text(x):
    """A deviation is a dict (current) or a plain string (older ledgers)."""
    if isinstance(x, dict):
        return f"{x['text']} (approved by {x.get('approved_by', 'unknown')}, {x.get('date', '?')})"
    return str(x)


def route_note(r):
    return r.get("reason") or "no reason recorded"


def evidence_files(g):
    return [e["file"] for e in g["evidence"]]


def render_contract(data, gid, g):
    deps = ",".join(g["depends"]) or "none"
    ev = ", ".join(evidence_files(g)) or "-"
    commit_by = g.get("commit_by") or {}
    commits = ", ".join(f"{c} (by {commit_by.get(c, 'unknown')})" for c in g["commits"]) or "-"
    proof_lines = "\n".join(f"             {i}. {p}" for i, p in enumerate(g["proof"], 1))
    regress = "; ".join(g.get("regression") or []) or "see Proof"
    notes = g.get("reason") or "-"
    dev = "; ".join(dev_text(x) for x in g.get("deviations") or []) or "-"
    verified_at = f" (verified at {g['verified_revision']})" if g.get("verified_revision") else ""
    return f"""# {gid} - {g['title']}                                 {data['ticket']} · parent: ticket outcome · depends on: {deps}
Problem      {g.get('problem') or 'TBD'}
Result       {g.get('result') or 'TBD'}
Why it matters {g.get('why') or 'TBD'}
Boundaries   files/components: {', '.join(g['files']) or 'TBD'} · out of scope: {g.get('out_of_scope') or 'TBD'} · risk: {g['risk']}
Proof        success checks, numbered (evidence attaches to the number):
{proof_lines}
             regression checks: {regress} · evidence required: one passing file per proof line
Execution    owner: {g['owner']} · state: {g['state']}{verified_at} · commits: {commits} · evidence: {ev} · blockers/deviations: {notes} / {dev}
Authority    the orchestrator may mark VERIFIED only when every Proof line has evidence; the lead approves commits and pushes as in Part A
"""


def cell(text):
    return str(text).replace("|", "/").replace("\n", " ")


def render_ledger(data):
    p = data["plan"]
    plan = (f"v{p['version']} approved {p['approved_date']} by {p['approved_by']}"
            if p["approved_by"] else "not approved")
    if p["approved_by"] and p.get("basis") == "policy":
        plan += " (older record, basis 'policy' is a label only, not verified authority)"
    c = data["clarity"]
    clarity = f"{c['verdict']} ({c['reason']})" if c["verdict"] else "not judged"
    rows = []
    for gid, g in data["goals"].items():
        rows.append("| " + " | ".join(cell(x) for x in (
            gid, g["title"], ",".join(g["depends"]) or "-", g["state"], g["owner"],
            ", ".join(g["commits"]) or "-", ", ".join(evidence_files(g)) or "-",
            g["last_checkpoint"])) + " |")
    slice_rows = []
    for sid, s in (data.get("slices") or {}).items():
        slice_rows.append("| " + " | ".join(cell(x) for x in (
            sid, s["title"], ",".join(s["goals"]), s["state"], s.get("pr") or "-",
            s.get("branch") or "-", s.get("head") or "-", s.get("base") or "-",
            s.get("merge_sha") or "-", "yes" if reviewed_through_head(s) else "no")) + " |")
    finding_rows = []
    for fid, f in (data.get("findings") or {}).items():
        finding_rows.append("| " + " | ".join(cell(x) for x in (
            fid, f["severity"], f["status"], f.get("slice") or "-", f["summary"])) + " |")
    integrated_lines = [
        f"- {r['time']}: {r['result']} at {r['revision']} (command: {r['command']}; "
        f"includes: {', '.join(r['includes'])}; evidence: {r['evidence']})"
        for r in data.get("integrated") or []]
    lin = data.get("linear_integration")
    linear_line = (f"- Linear auto-close behaviour: {lin['autoclose']} (checked by {lin['checked_by']}, "
                   f"{lin['time']}, evidence: {lin['evidence']})" if lin else "- not recorded")
    assumptions = data["assumptions"]
    approved = [x for x in assumptions if x.get("kind") != "agent"]
    agent_assumed = [x for x in assumptions if x.get("kind") == "agent"]

    def approval_note(a):
        if not a.get("kind"):
            return " [older record: approver recorded, not verified]"
        if a["kind"] == "policy":
            return " [older 'policy' record: a label, grants no authority]"
        return ""
    out = [
        f"# Ledger {data['repo']}/{data['ticket']}",
        "",
        "Generated from ledger.json. Edit nothing here; use ledger.py.",
        "",
        f"- Ticket outcome: {data['outcome']}",
        f"- Ticket state: {data['ticket_state']}",
        f"- {feature_progress(data)}",
        f"- Clarity: {clarity}; rounds used {c['rounds']}/{MAX_CLARIFICATION_ROUNDS}",
        f"- Plan: {plan}",
        "",
        "## Goals",
        "",
        "| id | title | depends on | state | owner | commits | evidence | last checkpoint |",
        "|---|---|---|---|---|---|---|---|",
        *rows,
        "",
        "## PR slices",
        "",
        "| id | title | goals | state | PR | branch | head | base | merge sha | reviewed through head |",
        "|---|---|---|---|---|---|---|---|---|---|",
        *slice_rows,
        "",
        "## Findings",
        "",
        "| id | severity | status | slice | summary |",
        "|---|---|---|---|---|",
        *finding_rows,
        "",
        "## Integrated acceptance",
        "",
        *(integrated_lines or ["- none"]),
        "",
        "## Linear integration",
        "",
        linear_line,
        "",
        "## Assumptions with a recorded human approver",
        "",
        *([f"- {a['date']}: {a['text']} (recorded approver: {a.get('approved_by', 'unknown')})"
           + approval_note(a) for a in approved] or ["- none"]),
        "",
        "## Agent assumptions (not human approvals)",
        "",
        *([f"- {a['date']}: {a['text']} (decided by {a.get('decided_by', 'unknown')})"
           for a in agent_assumed] or ["- none"]),
        "",
        "## Next permitted action",
        "",
        data["next_action"] or "not set",
        "",
        "## Routing log",
        "",
        *([f"- {r['time']} {r['agent']}: expected {r['expected']}, reported {r['reported']}"
           f" [source: {r.get('source') or 'unrecorded'}]"
           + (f" SUBSTITUTION ({route_note(r)})" if r["substitution"] else "")
           for r in data["routing"]] or ["- none"]),
        "",
        "## Deviations from contracts",
        "",
        *([f"- {gid}: {dev_text(x)}" for gid, g in data["goals"].items()
           for x in g.get("deviations") or []] or ["- none"]),
        "",
    ]
    return "\n".join(out)


HANDOFF_STUB = """# Handoff

Not yet written. The documentation steward writes this file from the ledger and evidence files.
"""


# ------------------------------------------------------------------- commands

def need_goal(data, gid):
    if gid not in data["goals"]:
        raise Refused(f"unknown goal {gid}")
    return data["goals"][gid]


def need_sha(value, flag):
    if not value or not SHA_RE.match(value):
        raise Refused(f"{flag} must be a commit sha of 7-64 hex characters (got '{value or ''}')")
    return value


def need_text(value, flag):
    if not (value or "").strip():
        raise Refused(f"{flag} must be a non-empty value")
    return value.strip()


def same_sha(x, y):
    return bool(x) and bool(y) and x.lower() == y.lower()


def need_slice(data, sid):
    if sid not in data["slices"]:
        raise Refused(f"unknown PR slice {sid}")
    return data["slices"][sid]


def live_slices(data):
    return {sid: s for sid, s in data["slices"].items() if s["state"] != "DROPPED"}


def check_evidence_file(path):
    if not path or not Path(path).is_file():
        raise Refused(f"evidence file not found: {path}")


def copy_evidence(d, path, prefix):
    """Copy an evidence file into evidence/ under the next free <prefix>-<n>.txt; returns the relative name.
    Callers validate everything else first so a refusal never leaves a stray copy."""
    check_evidence_file(path)
    folder = d / "evidence"
    folder.mkdir(exist_ok=True)
    n = 1
    while (folder / f"{prefix}-{n}.txt").exists():
        n += 1
    shutil.copyfile(path, folder / f"{prefix}-{n}.txt")
    return f"evidence/{prefix}-{n}.txt"


def cmd_init(a):
    d = ticket_dir(a.repo, a.ticket)
    if d.exists():
        raise Refused(f"ledger for {a.repo}/{a.ticket} already exists at {d}")
    (d / "evidence").mkdir(parents=True)
    data = {
        "schema": 2,
        "repo": a.repo, "ticket": a.ticket, "outcome": a.outcome, "created": now(),
        "ticket_state": "NEW",
        "slices": {}, "findings": {}, "integrated": [], "linear_integration": None,
        "clarity": {"verdict": None, "reason": None, "rounds": 0},
        "plan": {"version": None, "approved_by": None, "approved_date": None},
        "assumptions": [], "goals": {}, "routing": [], "next_action": "",
        "stops": 0, "approvals": 0, "questions_answered": 0,
        "acceptance_rejections": [], "audit": [],
    }
    audit(data, "init", vars_of(a))
    save(d, data)
    write_text(d / "handoff.md", HANDOFF_STUB)
    print(f"initialised {d}")
    return None


def cmd_clarity(a, d, data):
    c = data["clarity"]
    if a.verdict == "NEEDS_CLARIFICATION":
        if c["rounds"] >= MAX_CLARIFICATION_ROUNDS:
            raise Refused(f"{MAX_CLARIFICATION_ROUNDS} clarification rounds already used; "
                          "record NOT_ACTIONABLE and let the lead decide")
        c["rounds"] += 1
        data["ticket_state"] = "BLOCKED: clarification"
    elif a.verdict == "CLEAR":
        if data["ticket_state"].startswith("BLOCKED"):
            data["questions_answered"] += 1
        data["ticket_state"] = "CLEAR"
    else:
        data["ticket_state"] = "NOT_ACTIONABLE"
        data["stops"] += 1
    c["verdict"], c["reason"] = a.verdict, a.reason
    print(f"clarity {a.verdict}; ticket state {data['ticket_state']}; rounds {c['rounds']}")


def requirements_proof(data):
    """Assessment of all goals; settled acceptance has current proof, unfinished slices keep their real state."""
    proof = {}
    settled = 0
    for gid, goal in data["goals"].items():
        proof[gid] = {"state": goal["state"], "criteria": goal["proof"]}
        if goal["state"] != "VERIFIED":
            continue
        revision = next((s["head"] for s in live_slices(data).values() if gid in s["goals"]), None)
        revision = revision or goal.get("verified_revision")
        if any(fresh_status(goal, revision)):
            raise Refused("requirements reconciliation needs current passing acceptance for every required goal")
        latest = {e["proof"]: e for e in goal["evidence"] if same_sha(e.get("revision"), revision)}
        proof[gid].update(revision=revision, evidence=[latest[n] for n in range(1, len(goal["proof"]) + 1)])
        settled += 1
    if not settled:
        raise Refused("requirements reconciliation needs at least one proved feature slice; unfinished goals keep their states")
    return proof


def cmd_assume(a, d, data):
    approver = (a.approved_by or "").strip()
    decider = (a.by or "").strip()
    if a.kind == "agent":
        if approver:
            raise Refused("an agent assumption is not a human approval; do not pass --approved-by "
                          "(use --kind approval for a human decision)")
        if not decider:
            raise Refused("an agent assumption needs --by (the agent or role that decided)")
        entry = {"text": a.text, "kind": "agent", "decided_by": decider, "date": now()[:10]}
        if a.requirements_sha256:
            if not re.fullmatch(r"[0-9a-f]{64}", a.requirements_sha256):
                raise Refused("--requirements-sha256 needs the exact current requirements digest")
            entry["requirements"] = {"digest": a.requirements_sha256, "proof": requirements_proof(data)}
        data["assumptions"].append(entry)
        print(f"agent assumption recorded (decided by {decider}); not counted as an approval")
        return
    if a.requirements_sha256:
        raise Refused("requirements reconciliation uses --kind agent, not a human approval")
    if not approver:
        raise Refused(f"a {a.kind} assumption needs --approved-by (the human who approved it)")
    entry = {"text": a.text, "kind": a.kind, "approved_by": approver, "date": now()[:10]}
    if decider:
        entry["recorded_by"] = decider
    data["assumptions"].append(entry)
    data["approvals"] += 1
    print("assumption recorded")


def cmd_add_goal(a, d, data):
    if not re.match(r"^G\d+$", a.id):
        raise Refused(f"goal id '{a.id}' must look like G1")
    if a.id in data["goals"]:
        raise Refused(f"goal {a.id} already exists")
    for flag in ("problem", "result", "why"):
        if not (getattr(a, flag) or "").strip():
            raise Refused(f"a goal needs --{flag} (a non-empty statement)")
    if not a.proof:
        raise Refused("a goal needs at least one --proof line")
    depends = [x.strip() for x in (a.depends or "").split(",") if x.strip()]
    for dep in depends:
        if dep not in data["goals"]:
            raise Refused(f"{a.id} depends on unknown goal {dep}")
    unmet = [x for x in depends if data["goals"][x]["state"] != "VERIFIED"]
    data["goals"][a.id] = {
        "title": a.title, "depends": depends, "risk": a.risk, "proof": a.proof,
        "files": a.files or [], "owner": a.owner, "problem": a.problem, "result": a.result,
        "why": a.why, "out_of_scope": a.out_of_scope, "regression": a.regression or [],
        "state": "PENDING" if unmet else "READY", "commits": [], "commit_by": {}, "evidence": [],
        "remediations": 0, "reason": None, "deviations": [], "last_checkpoint": now(),
    }
    print(f"{a.id} added as {data['goals'][a.id]['state']}")


def cmd_plan_approved(a, d, data):
    standing = getattr(a, "standing_note", None)
    data["plan"] = {"version": a.version, "approved_by": a.approved_by, "approved_date": now()[:10],
                    "kind": "standing" if standing else "human"}
    if standing:
        data["plan"]["standing_note"] = need_text(standing, "--standing-note")
    else:
        data["approvals"] += 1
    print(f"plan v{a.version} approved by {a.approved_by}")


def proof_status(g):
    """Return (missing proof numbers, failed proof numbers). The latest evidence on a proof line decides,
    so a line that failed and then passed after a remediation round counts as passed; the failure stays
    in the evidence list as history."""
    missing, failed = [], []
    for i in range(1, len(g["proof"]) + 1):
        results = [e["result"] for e in g["evidence"] if e["proof"] == i]
        if not results:
            missing.append(i)
        elif results[-1] == "fail":
            failed.append(i)
    return missing, failed


def fresh_status(g, revision):
    """Return (missing, failed, stale) proof numbers for acceptance at `revision`. Only evidence bound to that
    revision counts and the latest of those decides. A proof line with evidence but none at this revision
    (including historical evidence recorded without a revision) is stale, never fresh."""
    missing, failed, stale = [], [], []
    for i in range(1, len(g["proof"]) + 1):
        entries = [e for e in g["evidence"] if e["proof"] == i]
        if not entries:
            missing.append(i)
            continue
        at = [e for e in entries if same_sha(e.get("revision"), revision)]
        if not at:
            stale.append(i)
        elif at[-1]["result"] == "fail":
            failed.append(i)
    return missing, failed, stale


def cmd_move(a, d, data):
    g = need_goal(data, a.goal)
    old, new = g["state"], a.state
    if old == new:
        raise Refused(f"{a.goal} is already {old}")
    if new == "BLOCKED":
        if not a.reason:
            raise Refused("moving to BLOCKED needs --reason (and say who must decide)")
        data["stops"] += 1
    elif new == "DEFERRED":
        if not a.reason:
            raise Refused("moving to DEFERRED needs --reason")
        if not a.approved_by:
            raise Refused("moving to DEFERRED needs --approved-by (the lead's approval)")
        data["approvals"] += 1
    elif (old, new) == ("PENDING", "READY") or (old, new) == ("BLOCKED", "READY"):
        unmet = [x for x in g["depends"] if data["goals"][x]["state"] != "VERIFIED"]
        if unmet:
            raise Refused(f"{a.goal} cannot be READY: dependencies not VERIFIED: {', '.join(unmet)}")
    elif (old, new) == ("READY", "IN_PROGRESS"):
        if not data["plan"]["approved_by"] or data["plan"].get("basis") == "policy":
            raise Refused("plan not approved yet (run plan-approved first)")
    elif (old, new) == ("IN_PROGRESS", "VERIFYING"):
        pass
    elif (old, new) == ("VERIFYING", "IN_PROGRESS"):
        if g["remediations"] >= MAX_REMEDIATIONS and data["plan"].get("kind") != "standing":
            raise Refused(f"{a.goal} already had {MAX_REMEDIATIONS} remediation rounds; "
                          "move it to BLOCKED with a root-cause reason and ask the lead")
        g["remediations"] += 1
    elif (old, new) == ("VERIFYING", "VERIFIED"):
        if not a.revision:
            raise Refused("VERIFIED needs --revision <the commit the proof ran on>")
        need_sha(a.revision, "--revision")
        missing, failed, stale = fresh_status(g, a.revision)
        if missing or failed or stale:
            parts = []
            if missing:
                parts.append("no evidence for " + ", ".join(f"proof {i}" for i in missing))
            if failed:
                parts.append("evidence marked fail for " + ", ".join(f"proof {i}" for i in failed))
            if stale:
                parts.append("evidence for " + ", ".join(f"proof {i}" for i in stale)
                             + f" was recorded at another revision or without one (not at {a.revision})")
            why = "; ".join(parts)
            data["acceptance_rejections"].append(
                {"time": now(), "goal": a.goal, "missing": missing, "failed": failed, "stale": stale})
            save(d, data)
            raise Refused(f"{a.goal} cannot be VERIFIED: {why}")
        g["verified_revision"] = a.revision
    else:
        raise Refused(f"transition {old} -> {new} is not allowed for {a.goal}"
                      + (" (a goal must be READY before it can start)" if new == "VERIFIED" else ""))
    g["state"] = new
    g["reason"] = a.reason or (g["reason"] if new not in ("READY", "IN_PROGRESS") else None)
    g["last_checkpoint"] = now()
    print(f"{a.goal}: {old} -> {new}")


def cmd_evidence(a, d, data):
    g = need_goal(data, a.goal)
    if not 1 <= a.proof <= len(g["proof"]):
        raise Refused(f"{a.goal} has {len(g['proof'])} proof line(s); --proof {a.proof} is out of range")
    if bool(a.file) == bool(a.reuse):
        raise Refused("give exactly one of --file (new evidence) or --reuse evidence/<name> "
                      "(the same run also covers another proof line of this goal)")
    by = a.by or "unknown"
    if a.reuse:
        # Reuse never moves proof to another goal or revision: the revision binding comes from the
        # original run, and a typed reason is documentation, never a relabelling of old evidence.
        if a.result not in (None, "pass"):
            raise Refused("--reuse can only carry a pass result; record a new failing run with --file")
        if a.command or a.environment:
            raise Refused("--reuse copies the command and environment from the source evidence; "
                          "do not pass --command or --environment")
        need_text(a.reason, "--reason (why that run's output also proves this proof line)")
        src = next((e for e in g["evidence"] if e["file"] == a.reuse), None)
        if src is None:
            raise Refused(f"no evidence entry with file {a.reuse} for {a.goal}; evidence from another goal "
                          "cannot be borrowed (run the proof and record it with --file)")
        if not src.get("revision") or not src.get("command"):
            raise Refused(f"{a.reuse}: legacy evidence without a revision and command is unbound and "
                          "cannot be reused; run the proof again and record it with --revision and --command")
        if src["result"] != "pass":
            raise Refused(f"{a.reuse} is a {src['result']} result; only passing evidence can be reused")
        if a.revision and not same_sha(a.revision, src["revision"]):
            raise Refused(f"--revision {a.revision} differs from {src['revision']}, where {a.reuse} was run; "
                          "reuse never carries proof to another revision, run the proof again there")
        if src["proof"] == a.proof:
            raise Refused(f"{a.reuse} is already the evidence for proof {a.proof}")
        source_order = g["evidence"].index(src)
        if any(e["proof"] == a.proof and same_sha(e.get("revision"), src["revision"])
               for e in g["evidence"][source_order + 1:]):
            raise Refused("a newer run already supersedes this evidence for the target proof; run it again")
        g["evidence"].append({
            "proof": a.proof, "file": src["file"], "result": "pass", "time": now(), "by": by,
            "revision": src["revision"], "command": src["command"],
            "environment": src.get("environment") or "unspecified",
            "reused_from": src["file"], "reuse_reason": a.reason.strip()})
        g["last_checkpoint"] = now()
        print(f"{src['file']} also recorded for proof {a.proof} at its own revision {src['revision']} by {by}")
        return
    if a.reason:
        raise Refused("--reason is only for --reuse")
    check_evidence_file(a.file)
    if not a.result:
        raise Refused("--result pass|fail is required with --file")
    need_sha(a.revision, "--revision")
    command = need_text(a.command, "--command (the exact command that produced this evidence)")
    n = sum(1 for e in g["evidence"] if e["proof"] == a.proof) + 1
    name = f"{a.goal}-p{a.proof}-{n}.txt"
    shutil.copyfile(a.file, d / "evidence" / name)
    g["evidence"].append({"proof": a.proof, "file": f"evidence/{name}", "result": a.result,
                          "time": now(), "by": by, "revision": a.revision, "command": command,
                          "environment": (a.environment or "").strip() or "unspecified"})
    g["last_checkpoint"] = now()
    print(f"evidence/{name} recorded ({a.result}) by {by}")


def cmd_route(a, d, data):
    sub = a.expected != a.reported
    data["routing"].append({"time": now(), "agent": a.agent, "expected": a.expected,
                            "reported": a.reported, "substitution": sub,
                            "reason": a.reason or None, "source": a.source})
    if sub:
        print(f"SUBSTITUTION: {a.agent} expected {a.expected} but reported {a.reported}"
              f" (reason: {a.reason or 'none given'})")
    else:
        print(f"routing ok: {a.agent} on {a.reported}")


def cmd_commit(a, d, data):
    g = need_goal(data, a.goal)
    g["commits"].append(a.sha)
    g.setdefault("commit_by", {})[a.sha] = a.by or "unknown"
    g["last_checkpoint"] = now()
    print(f"{a.goal}: commit {a.sha} recorded")


def cmd_deviation(a, d, data):
    g = need_goal(data, a.goal)
    if not (a.approved_by or "").strip():
        raise Refused("a deviation needs --approved-by (who approved the difference)")
    if not (a.text or "").strip():
        raise Refused("a deviation needs --text (what differed from the contract)")
    g.setdefault("deviations", []).append(
        {"text": a.text, "approved_by": a.approved_by, "date": now()[:10]})
    data["approvals"] += 1
    g["last_checkpoint"] = now()
    print(f"{a.goal}: deviation recorded (approved by {a.approved_by})")


# ----------------------------------------------- PR slices, findings, completion

def standing_passes(s, reviewer=None):
    """Passing reviews (by `reviewer` if given) that still stand: a pass is withdrawn when the SAME reviewer
    later recorded a fail or incomplete (error, skipped, partial) review ending at the same commit. A pass by
    another reviewer never withdraws or hides that failure."""
    reviews = s.get("reviews") or []
    return [r for i, r in enumerate(reviews)
            if r["result"] == "pass" and (not reviewer or r["reviewer"] == reviewer)
            and not any(x["reviewer"] == r["reviewer"] and x["result"] != "pass" and same_sha(x["to"], r["to"])
                        for x in reviews[i + 1:])]


def review_covered(s, reviewer=None):
    """True when standing passing reviews (by `reviewer` if given) chain from the slice base to the CURRENT
    head. A review counts only when its `from` is already reachable, so a changed base or a new head needs a
    new review that covers it."""
    if not s.get("base") or not s.get("head"):
        return False
    passes = standing_passes(s, reviewer)
    if same_sha(s["base"], s["head"]):
        return any(same_sha(r["from"], s["base"]) and same_sha(r["to"], s["head"]) for r in passes)
    reachable = {s["base"].lower()}
    grew = True
    while grew:
        grew = False
        for r in passes:
            if r["from"].lower() in reachable and r["to"].lower() not in reachable:
                reachable.add(r["to"].lower())
                grew = True
    return s["head"].lower() in reachable


def failing_reviewers(s):
    """Reviewers whose most recent review ending at the current head is not a pass (and who have not passed it since)."""
    last = {}
    for r in s.get("reviews") or []:
        if s.get("head") and same_sha(r["to"], s["head"]):
            last[r["reviewer"]] = r
    return {who: r["result"] for who, r in last.items() if r["result"] != "pass"}


def reviewed_through_head(s):
    return review_covered(s) and not failing_reviewers(s)


def feature_progress(data):
    if data["ticket_state"] == "COMPLETE":
        return "Feature: COMPLETE"
    live = live_slices(data)
    merged = sum(1 for s in live.values() if s["state"] == "MERGED")
    return f"Feature: open ({merged}/{len(live)} PR slices merged)"


def cmd_add_slice(a, d, data):
    if not SLICE_RE.match(a.id):
        raise Refused(f"slice id '{a.id}' must look like P1")
    if a.id in data["slices"]:
        raise Refused(f"slice {a.id} already exists")
    need_text(a.title, "--title")
    goals = []
    for gid in (x.strip() for x in a.goals.split(",")):
        if gid and gid not in goals:
            goals.append(gid)
    if not goals:
        raise Refused("a slice needs --goals (comma separated goal ids)")
    for gid in goals:
        need_goal(data, gid)
        for sid, s in live_slices(data).items():
            if gid in s["goals"]:
                raise Refused(f"{gid} already belongs to slice {sid} (drop it first to move the goal)")
    data["slices"][a.id] = {
        "title": a.title, "goals": goals, "state": "PLANNED", "pr": None, "branch": None,
        "head": None, "base": None, "ticket_ref": None, "head_history": [], "reviews": [],
        "merge_sha": None, "merge_evidence": None, "dropped": None, "created": now()}
    print(f"slice {a.id} added for {', '.join(goals)}")


def cmd_slice_pr(a, d, data):
    s = need_slice(data, a.slice_id)
    if s["state"] in ("DROPPED", "MERGED"):
        raise Refused(f"{a.slice_id} is {s['state']}; record a new slice for new work")
    if a.pr <= 0:
        raise Refused("--pr must be a positive pull request number")
    if any(sid != a.slice_id and other.get("pr") == a.pr for sid, other in live_slices(data).items()):
        raise Refused("this PR already belongs to another live slice; drop that slice before replacing it")
    if s["pr"] is not None and s["pr"] != a.pr:
        raise Refused(f"{a.slice_id} already has PR {s['pr']}; one PR per slice "
                      "(drop this slice and add a new one to replace the PR)")
    branch = need_text(a.branch, "--branch")
    need_sha(a.head, "--head")
    need_sha(a.base, "--base")
    if a.ticket_ref == "closing":
        raise Refused("no feature PR may use a closing ticket reference, not even the last one: merging it could "
                      "close the ticket before the integrated acceptance on the integration branch passes. "
                      "Use --ticket-ref linking (a non-closing reference such as 'Refs <KEY>')")
    linking = a.ticket_ref == "linking" or data["ticket"].lower() in branch.lower()
    autoclose = (data.get("linear_integration") or {}).get("autoclose")
    if linking and autoclose not in ("closing-words", "off"):
        raise Refused(f"Linear may close {data['ticket']} when this PR merges, because the PR links the ticket "
                      f"(--ticket-ref linking or the key in branch '{branch}') and the GitHub-Linear behaviour "
                      f"is {autoclose or 'not recorded'}. Check the real integration behaviour and record it with "
                      "linear-integration (--autoclose closing-words or off). Never strip the ticket key, "
                      "rename the branch to avoid linking, or change workspace settings yourself; "
                      "if the integration closes on any linked merge, the owner decides")
    if s["head"] and (not same_sha(s["head"], a.head) or not same_sha(s["base"], a.base)):
        s["head_history"].append({"head": s["head"], "base": s["base"], "time": now()})
    s.update({"pr": a.pr, "branch": branch, "head": a.head, "base": a.base,
              "ticket_ref": a.ticket_ref, "state": "OPEN"})
    print(f"{a.slice_id}: PR {a.pr} head {a.head} base {a.base} recorded")


def cmd_linear_integration(a, d, data):
    need_text(a.checked_by, "--checked-by")
    name = copy_evidence(d, a.evidence, "linear-integration")
    data["linear_integration"] = {"autoclose": a.autoclose, "evidence": name,
                                  "checked_by": a.checked_by.strip(), "time": now()}
    print(f"Linear auto-close behaviour recorded: {a.autoclose}")


def local_review_problems(data, sid, head, bases):
    """Why no standing passing review covers the slice from one of `bases` (the commits the range may start at) up to
    the LOCAL `head`, before any pull request has recorded a head. The same chain rules as the recorded head apply
    (`review_covered`, `failing_reviewers`), so a review of an older head, a failing latest review or a chain that
    does not start at the base never counts. Reads only what slice-review recorded."""
    s = data["slices"][sid]
    views = [dict(s, base=b, head=head) for b in dict.fromkeys(bases) if b]
    if any(review_covered(v) and not failing_reviewers(v) for v in views):
        return []
    return [f"no passing review chain covers the base to head {head}"]


def cmd_slice_review(a, d, data):
    """Record a review of a commit range. A PR is not needed: the review of the final LOCAL head must exist before
    the head is published; it is validated against the PR head (`slice_problems`) once `slice-pr` records one."""
    s = need_slice(data, a.slice_id)
    need_sha(a.from_sha, "--from")
    need_sha(a.to_sha, "--to")
    need_text(a.reviewer, "--reviewer")
    name = copy_evidence(d, a.evidence, f"{a.slice_id}-review")
    s["reviews"].append({"from": a.from_sha, "to": a.to_sha, "reviewer": a.reviewer.strip(),
                         "result": a.result, "evidence": name, "time": now()})
    print(f"{a.slice_id}: review {a.from_sha}..{a.to_sha} by {a.reviewer} recorded ({a.result})")


def cmd_slice_merged(a, d, data):
    s = need_slice(data, a.slice_id)
    if s["state"] == "DROPPED":
        raise Refused(f"{a.slice_id} is dropped")
    if not s["pr"]:
        raise Refused(f"{a.slice_id} has no PR recorded (run slice-pr)")
    need_sha(a.merge_sha, "--merge-sha")
    if s["state"] == "MERGED":
        if same_sha(s["merge_sha"], a.merge_sha):
            raise Refused(f"merge {a.merge_sha} already recorded for {a.slice_id}")
        raise Refused(f"{a.slice_id} is already merged at {s['merge_sha']}; refusing a different merge sha")
    s["merge_evidence"] = copy_evidence(d, a.evidence, f"{a.slice_id}-merge")
    s["merge_sha"] = a.merge_sha
    s["state"] = "MERGED"
    print(f"{a.slice_id}: merged at {a.merge_sha}")


def cmd_slice_drop(a, d, data):
    s = need_slice(data, a.slice_id)
    if s["state"] == "MERGED":
        raise Refused(f"{a.slice_id} is merged and cannot be dropped")
    if s["state"] == "DROPPED":
        raise Refused(f"{a.slice_id} is already dropped")
    reason = need_text(a.reason, "--reason")
    s["state"] = "DROPPED"
    s["dropped"] = {"reason": reason, "time": now()}
    print(f"{a.slice_id}: dropped; goals {', '.join(s['goals'])} are free for another slice")


def open_findings(data, sid=None):
    return [fid for fid, f in data["findings"].items()
            if f["status"] == "open" and (sid is None or f.get("slice") == sid)]


def slice_problems(data, sid, required_reviewers):
    s = data["slices"][sid]
    why = []
    if s["state"] == "DROPPED":
        why.append("the slice is dropped")
    for field, label in (("pr", "PR"), ("head", "head"), ("base", "base")):
        if not s.get(field):
            why.append(f"no {label} recorded")
    for gid in s["goals"]:
        g = data["goals"][gid]
        if g["state"] not in ("VERIFIED", "DEFERRED"):
            why.append(f"{gid} is {g['state']}, not VERIFIED or DEFERRED")
        elif g["state"] == "VERIFIED" and s.get("head"):
            missing, failed, stale = fresh_status(g, s["head"])
            for label, nums in (("no evidence", missing), ("failing evidence", failed),
                                ("stale evidence (not at this head)", stale)):
                if nums:
                    why.append(f"{gid} {label} for " + ", ".join(f"proof {i}" for i in nums)
                               + f" at head {s['head']}")
    if s.get("head") and s.get("base"):
        for name in required_reviewers or [None]:
            if not review_covered(s, name):
                who = f"by {name} " if name else ""
                why.append(f"no passing review {who}chain covers base {s['base']} to head {s['head']}")
        for who, result in failing_reviewers(s).items():
            why.append(f"the latest review of head {s['head']} by {who} is {result}; "
                       "a pass by another reviewer does not replace it")
    for fid in open_findings(data, sid):
        why.append(f"open finding {fid} ({data['findings'][fid]['severity']}) is attached to this slice")
    linking = s.get("ticket_ref") == "linking" or data["ticket"].lower() in (s.get("branch") or "").lower()
    if linking and (data.get("linear_integration") or {}).get("autoclose") not in ("closing-words", "off"):
        why.append("the linking PR's current Linear integration mode is unsafe or unverified")
    return why


def cmd_slice_check(a):
    d, data = load(a.repo, a.ticket)
    need_slice(data, a.slice_id)
    why = slice_problems(data, a.slice_id, a.require_reviewer)
    if not why:
        print("READY")
        return
    for line in why:
        print(f"- {line}")
    raise Refused(f"{a.slice_id} is not ready: " + "; ".join(why))


def cmd_finding(a, d, data):
    if not FINDING_RE.match(a.id):
        raise Refused(f"finding id '{a.id}' must look like F1")
    if a.id in data["findings"]:
        raise Refused(f"finding {a.id} already exists")
    if a.slice_id:
        need_slice(data, a.slice_id)
    data["findings"][a.id] = {
        "severity": a.severity, "summary": need_text(a.summary, "--summary"),
        "source": need_text(a.source, "--source"), "slice": a.slice_id, "status": "open",
        "created": now(), "closed": None}
    print(f"finding {a.id} ({a.severity}) recorded; it is fixed inside this ticket "
          "(this PR or another PR under it), never moved to a new ticket, and blocks completion until closed")


def cmd_finding_close(a, d, data):
    if a.finding_id not in data["findings"]:
        raise Refused(f"unknown finding {a.finding_id}")
    f = data["findings"][a.finding_id]
    # The one allowed re-close: an older record closed as fixed without a fix revision may be bound to one.
    legacy = (f["status"] == "closed" and (f.get("closed") or {}).get("as") == "fixed"
              and not (f["closed"].get("revision")))
    if f["status"] != "open" and not (legacy and a.close_as == "fixed"):
        raise Refused(f"finding {a.finding_id} is already closed")
    reason = need_text(a.reason, "--reason")
    if a.revision:
        need_sha(a.revision, "--revision")
    if a.close_as == "fixed" and not a.revision:
        raise Refused("closing as fixed needs --revision (the commit containing the fix)")
    if not a.evidence:
        raise Refused(f"closing as {a.close_as} needs --evidence "
                      + ("(the proof of the fix)" if a.close_as == "fixed"
                         else "(why it is a false positive or does not apply)" if a.close_as == "rejected"
                         else "(why it does not relate to this feature; a real defect, even a minor one, "
                              "is fixed here, never closed as unrelated or moved to another ticket)"))
    name = copy_evidence(d, a.evidence, a.finding_id) if a.evidence else None
    previous = f.get("closed") if legacy else None
    f["status"] = "closed"
    f["closed"] = {"as": a.close_as, "reason": reason, "revision": a.revision, "evidence": name,
                   "time": now()}
    if previous:
        f["closed"]["replaces"] = previous
    if a.close_as == "fixed":
        print(f"finding {a.finding_id} closed as fixed at {a.revision}; completion still needs a passing "
              "integrated acceptance whose --includes names that revision")
        return
    if a.close_as == "unrelated":
        print(f"finding {a.finding_id} closed as unrelated; report it to the owner (no ticket is created here): "
              f"{reason}")
    else:
        print(f"finding {a.finding_id} closed as {a.close_as}")


def cmd_integrated(a, d, data):
    need_sha(a.revision, "--revision")
    if not a.includes:
        raise Refused("--includes needs at least one slice merge sha (and every fixed finding's fix revision)")
    for sha in a.includes:
        need_sha(sha, "--includes")
    command = need_text(a.command, "--command")
    name = copy_evidence(d, a.evidence, "integrated")
    data["integrated"].append({
        "revision": a.revision, "includes": a.includes, "command": command, "result": a.result,
        "environment": (a.environment or "").strip() or "unspecified", "evidence": name,
        "time": now()})
    print(f"integrated acceptance at {a.revision} recorded ({a.result})")


def completion_problems(data):
    """Every reason `complete` is refused. The ledger has no Git or network access: it checks only the claims
    in the records (a merge sha or fix revision named in `integrated --includes`). Whether each claimed sha is
    really an ancestor of the accepted revision is the live collector's job (stage 3), not this check."""
    why = []
    live = live_slices(data)
    if not live:
        why.append("no PR slice is recorded (add-slice)")
    for sid, s in live.items():
        if s["state"] != "MERGED":
            why.append(f"{sid} is {s['state']}, not MERGED")
        if not reviewed_through_head(s):
            why.append(f"{sid} has no standing passing review coverage of its delivered head")
    merged_goals = {gid for s in live.values() if s["state"] == "MERGED" for gid in s["goals"]}
    for gid, g in data["goals"].items():
        if g["state"] not in ("VERIFIED", "DEFERRED"):
            why.append(f"{gid} is {g['state']}, not VERIFIED or DEFERRED")
        elif g["state"] == "VERIFIED":
            if gid not in merged_goals:
                why.append(f"{gid} is VERIFIED but is not in a MERGED PR slice")
            if not g.get("verified_revision"):
                why.append(f"{gid} was VERIFIED before proof was bound to a revision (legacy); "
                           "re-prove it (BLOCKED, READY, then evidence with --revision and --command)")
            else:
                delivered_head = next((s.get("head") for s in live.values() if s["state"] == "MERGED"
                                       and gid in s["goals"]), None)
                missing, failed, stale = fresh_status(g, delivered_head)
                if missing or failed or stale:
                    why.append(f"{gid} has no passing evidence at its delivered slice head {delivered_head}")
    for fid in open_findings(data):
        why.append(f"finding {fid} ({data['findings'][fid]['severity']}) is still open")
    # Resolved text is not delivery: a finding closed as fixed counts only when its fix revision is named in
    # the latest integrated acceptance. A fixed finding with no fix revision (an older record) never passes.
    fixed = {fid: (f.get("closed") or {}).get("revision") for fid, f in data["findings"].items()
             if f["status"] == "closed" and (f.get("closed") or {}).get("as") == "fixed"}
    for fid, rev in fixed.items():
        if not rev:
            why.append(f"finding {fid} was closed as fixed without a fix revision (older record); record it "
                       f"with finding-close {fid} --as fixed --revision <the fix commit> --evidence <file>")
    if not data["integrated"]:
        why.append("no integrated acceptance is recorded")
    else:
        last = data["integrated"][-1]
        if last["result"] != "pass":
            why.append(f"the latest integrated acceptance at {last['revision']} is {last['result']}")
        for sid, s in live.items():
            if s["state"] == "MERGED" and not any(same_sha(s["merge_sha"], x) for x in last["includes"]):
                why.append(f"the latest integrated acceptance does not include {sid} "
                           f"merge {s['merge_sha']}")
        for fid, rev in fixed.items():
            if rev and not any(same_sha(rev, x) for x in last["includes"]):
                why.append(f"the fix for finding {fid} ({rev}) is not named in the latest integrated "
                           "acceptance: merge or include the fix, then record a new integrated acceptance "
                           "with --includes naming it")
    return why


def cmd_complete(a, d, data):
    if data["ticket_state"] == "COMPLETE":
        raise Refused("the feature is already COMPLETE")
    why = completion_problems(data)
    if why:
        raise Refused("feature is not complete: " + "; ".join(why))
    last = data["integrated"][-1]
    data["ticket_state"] = "COMPLETE"
    data["completed"] = {"time": now(), "revision": last["revision"]}
    print(f"feature COMPLETE at {last['revision']}")


def cmd_reopen(a, d, data):
    """A COMPLETE feature is frozen: a new goal, slice, finding, changed PR head or other acceptance change is
    refused until the human who authorized the change reopens it here, on the record."""
    if data["ticket_state"] != "COMPLETE":
        raise Refused("only a COMPLETE feature can be reopened")
    reason = need_text(a.reason, "--reason")
    approver = need_text(a.approved_by, "--approved-by (the human who authorized changing a completed feature)")
    data["reopened"].append({"time": now(), "approved_by": approver, "reason": reason,
                             "completed": data.pop("completed", None)})
    data["ticket_state"] = "CLEAR"
    data["approvals"] += 1
    print(f"feature reopened (approved by {approver}); run complete again after the new work is proven")


def cmd_next(a, d, data):
    data["next_action"] = a.action
    print("next action set")


def cmd_status(a):
    d, data = load(a.repo, a.ticket)
    print(f"{data['repo']}/{data['ticket']}  ticket state: {data['ticket_state']}")
    print(f"outcome: {data['outcome']}")
    print(feature_progress(data))
    print(f"{'id':<5}{'state':<13}{'dep':<10}{'proof ok':<10}title")
    for gid, g in data["goals"].items():
        miss, failed = proof_status(g)
        unbound = {i for i in range(1, len(g["proof"]) + 1)
                   if any(e["proof"] == i for e in g["evidence"])
                   and not [e for e in g["evidence"] if e["proof"] == i][-1].get("revision")}
        ok = len(g["proof"]) - len(set(miss) | set(failed) | unbound)
        print(f"{gid:<5}{g['state']:<13}{(','.join(g['depends']) or '-'):<10}"
              f"{ok}/{len(g['proof']):<8}{g['title']}")
        for i in range(1, len(g["proof"]) + 1):
            es = [e for e in g["evidence"] if e["proof"] == i]
            if es:
                e = es[-1]
                print(f"     proof {i}: {e['result']} by {e.get('by', 'unknown')}"
                      + (f" at {e['revision']}" if e.get("revision")
                         else " (legacy, unbound: never satisfies a current gate)"))
        for x in g.get("deviations") or []:
            print(f"     deviation: {dev_text(x)}")
    for sid, s in data["slices"].items():
        pr = f"PR {s['pr']}" if s.get("pr") else "no PR"
        print(f"slice {sid}: {s['state']} {pr} goals {','.join(s['goals'])} "
              f"reviewed through head: {'yes' if reviewed_through_head(s) else 'no'} - {s['title']}")
    for fid in open_findings(data):
        f = data["findings"][fid]
        print(f"open finding {fid} ({f['severity']}"
              + (f", slice {f['slice']}" if f.get("slice") else "") + f"): {f['summary']}")
    print(f"next permitted action: {data['next_action'] or 'not set'}")


def cmd_scorecard(a):
    d, data = load(a.repo, a.ticket)
    goals = data["goals"]
    total = len(goals)
    verified = sum(1 for g in goals.values() if g["state"] == "VERIFIED")
    rounds = sum(g["remediations"] for g in goals.values())
    missing = len(data["acceptance_rejections"])
    for g in goals.values():
        if g["state"] == "VERIFYING":
            missing += len(proof_status(g)[0])
    sub_list = [r for r in data["routing"] if r["substitution"]]
    subs = len(sub_list)
    devs = sum(len(g.get("deviations") or []) for g in goals.values())
    by_count = {}
    for g in goals.values():
        for e in g["evidence"]:
            by = e.get("by", "unknown")
            by_count[by] = by_count.get(by, 0) + 1
    legacy = data.get("legacy_counts") or {}
    cur = {k: data.get(k, 0) - legacy.get(k, 0) for k in COUNTERS}
    interventions = cur["approvals"] + cur["questions_answered"]
    print(f"Scorecard {data['repo']}/{data['ticket']}")
    print(f"Goals verified / total: {verified}/{total}")
    print(f"Remediation rounds used: {rounds}")
    print(f"Missing evidence (rejected acceptances + unevidenced proof lines in VERIFYING): {missing}")
    print(f"Routing substitutions: {subs}")
    for r in sub_list:
        print(f"  - {r['agent']}: expected {r['expected']}, reported {r['reported']} "
              f"({route_note(r)})")
    print(f"Deviations from contracts: {devs}")
    print("Evidence entries by producer: "
          + (", ".join(f"{k} {v}" for k, v in sorted(by_count.items())) or "none"))
    print(f"Human interventions: {interventions} (approvals {cur['approvals']} + "
          f"questions answered {cur['questions_answered']})")
    print(f"Automatic/blocking stops (not counted as human interventions): {cur['stops']}")
    if sum(legacy.values()):
        print(f"Legacy interventions recorded before provenance tracking: {sum(legacy.values())} "
              "(not verified as human, not counted above)")
    agent_assumed = sum(1 for x in data["assumptions"] if x.get("kind") == "agent")
    print(f"Agent assumptions (not counted as approvals): {agent_assumed}")
    live = live_slices(data)
    merged = sum(1 for s in live.values() if s["state"] == "MERGED")
    print(f"PR slices merged / total: {merged}/{len(live)}")
    print(f"Open findings: {len(open_findings(data))}")
    print("Escaped defects: not tracked here (stage 5 triage and later tickets)")
    print("Context-resumption accuracy: not tracked here (handoff reconciliation report)")


# ----------------------------------------------------------------------- main

def vars_of(a):
    return {k: v for k, v in vars(a).items() if k not in ("func", "cmd")}


def build_parser():
    p = argparse.ArgumentParser(prog="ledger.py", description="Goal ledger for fahmad-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    def base(name, **kw):
        s = sub.add_parser(name, **kw)
        s.add_argument("repo")
        s.add_argument("ticket")
        return s

    s = base("init")
    s.add_argument("--outcome", required=True)
    s = base("clarity")
    s.add_argument("--verdict", required=True, choices=["CLEAR", "NEEDS_CLARIFICATION", "NOT_ACTIONABLE"])
    s.add_argument("--reason", required=True)
    s = base("assume")
    s.add_argument("--text", required=True)
    s.add_argument("--kind", default="approval", choices=["approval", "agent"],
                   help="approval needs --approved-by (the human) and counts as an approval; "
                        "agent needs --by and is not counted as a human approval. "
                        "Neither is authority: the ledger only records what was claimed")
    s.add_argument("--approved-by", dest="approved_by")
    s.add_argument("--by", dest="by")
    s.add_argument("--requirements-sha256", help="agent reconciliation of this exact requirements digest; binds the "
                   "settled goals' passing evidence and unfinished goals' real states, never grants scope")
    s = base("add-goal")
    s.add_argument("--id", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--depends", default="")
    s.add_argument("--risk", required=True, choices=["Low", "Medium", "High"])
    s.add_argument("--proof", action="append")
    s.add_argument("--files", action="append")
    s.add_argument("--owner", required=True)
    s.add_argument("--problem", default="")
    s.add_argument("--result", default="")
    s.add_argument("--why", default="")
    s.add_argument("--out-of-scope", default="", dest="out_of_scope")
    s.add_argument("--regression", action="append")
    s = base("plan-approved")
    s.add_argument("--version", required=True, type=int)
    s.add_argument("--approved-by", required=True, dest="approved_by")
    s.add_argument("--standing-note", help="record an existing standing scope; not a new human approval or authority")
    s = base("move")
    s.add_argument("goal")
    s.add_argument("state", choices=STATES)
    s.add_argument("--reason")
    s.add_argument("--approved-by", dest="approved_by")
    s.add_argument("--revision", help="VERIFIED only: the commit the proof ran on")
    s = base("evidence")
    s.add_argument("goal")
    s.add_argument("--proof", required=True, type=int)
    s.add_argument("--file", help="new evidence file (needs --result, --revision, --command)")
    s.add_argument("--reuse", help="evidence/<name> of THIS goal: the same passing run also covers another "
                                   "proof line, at the revision it ran on (needs --reason)")
    s.add_argument("--result", choices=["pass", "fail"])
    s.add_argument("--revision", help="the commit the proof ran on (7-64 hex); with --reuse it must equal "
                                      "the original run's revision or be omitted")
    s.add_argument("--command", help="the exact command that produced the evidence")
    s.add_argument("--environment")
    s.add_argument("--reason", help="--reuse only: why that run's output also proves this proof line")
    s.add_argument("--by", default="unknown")
    s = base("route")
    s.add_argument("--agent", required=True)
    s.add_argument("--expected", required=True)
    s.add_argument("--reported", required=True)
    s.add_argument("--reason", default="")
    s.add_argument("--source", default="self-report", choices=["runtime", "self-report"])
    s = base("commit")
    s.add_argument("goal")
    s.add_argument("sha")
    s.add_argument("--by", default="unknown")
    s = base("deviation")
    s.add_argument("goal")
    s.add_argument("--text", required=True)
    s.add_argument("--approved-by", dest="approved_by", default="")
    s = base("next")
    s.add_argument("--action", required=True)
    s = base("add-slice")
    s.add_argument("--id", required=True)
    s.add_argument("--title", required=True)
    s.add_argument("--goals", required=True, help="comma separated goal ids")
    s = base("slice-pr")
    s.add_argument("slice_id", metavar="slice")
    s.add_argument("--pr", required=True, type=int)
    s.add_argument("--branch", required=True)
    s.add_argument("--head", required=True)
    s.add_argument("--base", required=True)
    s.add_argument("--ticket-ref", required=True, dest="ticket_ref", choices=["closing", "linking", "none"],
                   help="how the PR references the ticket: linking (non-closing) or none; "
                        "closing is always refused")
    s = base("linear-integration")
    s.add_argument("--autoclose", required=True, choices=["closing-words", "any-linked", "off", "unknown"])
    s.add_argument("--evidence", required=True)
    s.add_argument("--checked-by", required=True, dest="checked_by")
    s = base("slice-review")
    s.add_argument("slice_id", metavar="slice")
    s.add_argument("--from", required=True, dest="from_sha")
    s.add_argument("--to", required=True, dest="to_sha")
    s.add_argument("--reviewer", required=True)
    s.add_argument("--result", required=True, choices=["pass", "fail", "incomplete"],
                   help="an errored or skipped review is recorded as incomplete")
    s.add_argument("--evidence", required=True)
    s = base("slice-merged", description="Record a CONFIRMED merge read back from the server "
                                         "(never an assumed or requested merge).")
    s.add_argument("slice_id", metavar="slice")
    s.add_argument("--merge-sha", required=True, dest="merge_sha")
    s.add_argument("--evidence", required=True)
    s = base("slice-drop")
    s.add_argument("slice_id", metavar="slice")
    s.add_argument("--reason", required=True)
    s = base("slice-check", description="Read-only: READY, or each reason the slice is not ready (exit 3).")
    s.add_argument("slice_id", metavar="slice")
    s.add_argument("--require-reviewer", action="append", dest="require_reviewer")
    s = base("finding")
    s.add_argument("--id", required=True)
    s.add_argument("--severity", required=True, choices=["critical", "required", "optional", "nit"])
    s.add_argument("--summary", required=True)
    s.add_argument("--source", required=True)
    s.add_argument("--slice", dest="slice_id")
    s = base("finding-close")
    s.add_argument("finding_id", metavar="finding")
    s.add_argument("--as", required=True, dest="close_as", choices=["fixed", "rejected", "unrelated"])
    s.add_argument("--reason", required=True)
    s.add_argument("--revision")
    s.add_argument("--evidence")
    s = base("integrated")
    s.add_argument("--revision", required=True,
                   help="the integration-branch revision the acceptance ran on, after every required merge")
    s.add_argument("--includes", action="append",
                   help="a slice merge sha or a fixed finding's fix revision, verified as an ancestor of "
                        "--revision; repeat. The ledger records the claim only (it has no Git access)")
    s.add_argument("--command", required=True)
    s.add_argument("--result", required=True, choices=["pass", "fail"])
    s.add_argument("--evidence", required=True)
    s.add_argument("--environment")
    base("complete")
    s = base("reopen", description="Reopen a COMPLETE feature (recorded). Needed before any change to its "
                                   "goals, slices, findings, PR heads or acceptance.")
    s.add_argument("--reason", required=True)
    s.add_argument("--approved-by", required=True, dest="approved_by")
    base("status")
    base("scorecard")
    return p


WRITERS = {
    "clarity": cmd_clarity, "assume": cmd_assume, "add-goal": cmd_add_goal,
    "plan-approved": cmd_plan_approved, "move": cmd_move, "evidence": cmd_evidence,
    "route": cmd_route, "commit": cmd_commit, "deviation": cmd_deviation, "next": cmd_next,
    "add-slice": cmd_add_slice, "slice-pr": cmd_slice_pr, "linear-integration": cmd_linear_integration,
    "slice-review": cmd_slice_review, "slice-merged": cmd_slice_merged, "slice-drop": cmd_slice_drop,
    "finding": cmd_finding, "finding-close": cmd_finding_close, "integrated": cmd_integrated,
    "complete": cmd_complete, "reopen": cmd_reopen,
}
READERS = {"status": cmd_status, "scorecard": cmd_scorecard, "slice-check": cmd_slice_check}


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "init":
            with writer_lock(a.repo, a.ticket):
                cmd_init(a)
        elif a.cmd in READERS:
            READERS[a.cmd](a)
        else:
            with writer_lock(a.repo, a.ticket):
                d, data = load(a.repo, a.ticket)
                if data["ticket_state"] == "COMPLETE" and a.cmd not in COMPLETE_OK:
                    raise Refused(f"the feature is COMPLETE; '{a.cmd}' would change what was accepted. "
                                  "Run reopen --reason ... --approved-by <human> first")
                WRITERS[a.cmd](a, d, data)
                audit(data, a.cmd, vars_of(a))
                save(d, data)
    except Refused as e:
        print(f"REFUSED: {e}")
        return EXIT_REFUSED
    return 0


if __name__ == "__main__":
    sys.exit(main())
