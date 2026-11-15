#!/usr/bin/env python3
"""Goal ledger for the fahmad-pipeline plugin (Part B, B.2/B.5/B.6/B.8/B.9/E.3).

State root: $FAHMAD_PIPELINE_STATE, else ~/.fahmad-pipeline/state.
Per ticket: <root>/<repo>/<TICKET>/ with ledger.json (the only state the tool
trusts), ledger.md (regenerated for humans), G<n>.md contracts, evidence/,
handoff.md. Standard library only. No network, no git.

Every refusal prints "REFUSED: <why>" and exits 3.
"""
import argparse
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
    return d, json.loads(f.read_text(encoding="utf-8"))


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
    return f"""# {gid} - {g['title']}                                 {data['ticket']} · parent: ticket outcome · depends on: {deps}
Problem      {g.get('problem') or 'TBD'}
Result       {g.get('result') or 'TBD'}
Why it matters {g.get('why') or 'TBD'}
Boundaries   files/components: {', '.join(g['files']) or 'TBD'} · out of scope: {g.get('out_of_scope') or 'TBD'} · risk: {g['risk']}
Proof        success checks, numbered (evidence attaches to the number):
{proof_lines}
             regression checks: {regress} · evidence required: one passing file per proof line
Execution    owner: {g['owner']} · state: {g['state']} · commits: {commits} · evidence: {ev} · blockers/deviations: {notes} / {dev}
Authority    the orchestrator may mark VERIFIED only when every Proof line has evidence; the lead approves commits and pushes as in Part A
"""


def cell(text):
    return str(text).replace("|", "/").replace("\n", " ")


def render_ledger(data):
    p = data["plan"]
    plan = (f"v{p['version']} approved {p['approved_date']} by {p['approved_by']}"
            if p["approved_by"] else "not approved")
    c = data["clarity"]
    clarity = f"{c['verdict']} ({c['reason']})" if c["verdict"] else "not judged"
    rows = []
    for gid, g in data["goals"].items():
        rows.append("| " + " | ".join(cell(x) for x in (
            gid, g["title"], ",".join(g["depends"]) or "-", g["state"], g["owner"],
            ", ".join(g["commits"]) or "-", ", ".join(evidence_files(g)) or "-",
            g["last_checkpoint"])) + " |")
    out = [
        f"# Ledger {data['repo']}/{data['ticket']}",
        "",
        "Generated from ledger.json. Edit nothing here; use ledger.py.",
        "",
        f"- Ticket outcome: {data['outcome']}",
        f"- Ticket state: {data['ticket_state']}",
        f"- Clarity: {clarity}; rounds used {c['rounds']}/{MAX_CLARIFICATION_ROUNDS}",
        f"- Plan: {plan}",
        "",
        "## Goals",
        "",
        "| id | title | depends on | state | owner | commits | evidence | last checkpoint |",
        "|---|---|---|---|---|---|---|---|",
        *rows,
        "",
        "## Assumptions approved by the lead",
        "",
        *([f"- {a['date']}: {a['text']} (approved by {a['approved_by']})" for a in data["assumptions"]]
          or ["- none"]),
        "",
        "## Next permitted action",
        "",
        data["next_action"] or "not set",
        "",
        "## Routing log",
        "",
        *([f"- {r['time']} {r['agent']}: expected {r['expected']}, reported {r['reported']}"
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


def cmd_init(a):
    d = ticket_dir(a.repo, a.ticket)
    if d.exists():
        raise Refused(f"ledger for {a.repo}/{a.ticket} already exists at {d}")
    (d / "evidence").mkdir(parents=True)
    data = {
        "repo": a.repo, "ticket": a.ticket, "outcome": a.outcome, "created": now(),
        "ticket_state": "NEW",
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


def cmd_assume(a, d, data):
    data["assumptions"].append({"text": a.text, "approved_by": a.approved_by,
                                "date": now()[:10]})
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
    data["plan"] = {"version": a.version, "approved_by": a.approved_by, "approved_date": now()[:10]}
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
        if not data["plan"]["approved_by"]:
            raise Refused("plan not approved yet (run plan-approved first)")
    elif (old, new) == ("IN_PROGRESS", "VERIFYING"):
        pass
    elif (old, new) == ("VERIFYING", "IN_PROGRESS"):
        if g["remediations"] >= MAX_REMEDIATIONS:
            raise Refused(f"{a.goal} already had {MAX_REMEDIATIONS} remediation rounds; "
                          "move it to BLOCKED with a root-cause reason and ask the lead")
        g["remediations"] += 1
    elif (old, new) == ("VERIFYING", "VERIFIED"):
        missing, failed = proof_status(g)
        if missing or failed:
            parts = []
            if missing:
                parts.append("no evidence for " + ", ".join(f"proof {i}" for i in missing))
            if failed:
                parts.append("evidence marked fail for " + ", ".join(f"proof {i}" for i in failed))
            why = "; ".join(parts)
            data["acceptance_rejections"].append(
                {"time": now(), "goal": a.goal, "missing": missing, "failed": failed})
            save(d, data)
            raise Refused(f"{a.goal} cannot be VERIFIED: {why}")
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
    src = Path(a.file)
    if not src.is_file():
        raise Refused(f"evidence file not found: {a.file}")
    n = sum(1 for e in g["evidence"] if e["proof"] == a.proof) + 1
    name = f"{a.goal}-p{a.proof}-{n}.txt"
    shutil.copyfile(src, d / "evidence" / name)
    g["evidence"].append({"proof": a.proof, "file": f"evidence/{name}", "result": a.result,
                          "time": now(), "by": a.by or "unknown"})
    g["last_checkpoint"] = now()
    print(f"evidence/{name} recorded ({a.result}) by {a.by or 'unknown'}")


def cmd_route(a, d, data):
    sub = a.expected != a.reported
    data["routing"].append({"time": now(), "agent": a.agent, "expected": a.expected,
                            "reported": a.reported, "substitution": sub,
                            "reason": a.reason or None})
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


def cmd_next(a, d, data):
    data["next_action"] = a.action
    print("next action set")


def cmd_status(a):
    d, data = load(a.repo, a.ticket)
    print(f"{data['repo']}/{data['ticket']}  ticket state: {data['ticket_state']}")
    print(f"outcome: {data['outcome']}")
    print(f"{'id':<5}{'state':<13}{'dep':<10}{'proof ok':<10}title")
    for gid, g in data["goals"].items():
        miss, failed = proof_status(g)
        ok = len(g["proof"]) - len(set(miss) | set(failed))
        print(f"{gid:<5}{g['state']:<13}{(','.join(g['depends']) or '-'):<10}"
              f"{ok}/{len(g['proof']):<8}{g['title']}")
        for i in range(1, len(g["proof"]) + 1):
            es = [e for e in g["evidence"] if e["proof"] == i]
            if es:
                e = es[-1]
                print(f"     proof {i}: {e['result']} by {e.get('by', 'unknown')}")
        for x in g.get("deviations") or []:
            print(f"     deviation: {dev_text(x)}")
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
    interventions = data["approvals"] + data["questions_answered"] + data["stops"]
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
    print(f"Human interventions: {interventions} (approvals {data['approvals']} + "
          f"questions answered {data['questions_answered']} + stops {data['stops']})")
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
    s.add_argument("--approved-by", required=True, dest="approved_by")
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
    s = base("move")
    s.add_argument("goal")
    s.add_argument("state", choices=STATES)
    s.add_argument("--reason")
    s.add_argument("--approved-by", dest="approved_by")
    s = base("evidence")
    s.add_argument("goal")
    s.add_argument("--proof", required=True, type=int)
    s.add_argument("--file", required=True)
    s.add_argument("--result", required=True, choices=["pass", "fail"])
    s.add_argument("--by", default="unknown")
    s = base("route")
    s.add_argument("--agent", required=True)
    s.add_argument("--expected", required=True)
    s.add_argument("--reported", required=True)
    s.add_argument("--reason", default="")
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
    base("status")
    base("scorecard")
    return p


WRITERS = {
    "clarity": cmd_clarity, "assume": cmd_assume, "add-goal": cmd_add_goal,
    "plan-approved": cmd_plan_approved, "move": cmd_move, "evidence": cmd_evidence,
    "route": cmd_route, "commit": cmd_commit, "deviation": cmd_deviation, "next": cmd_next,
}


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        if a.cmd == "init":
            cmd_init(a)
        elif a.cmd == "status":
            cmd_status(a)
        elif a.cmd == "scorecard":
            cmd_scorecard(a)
        else:
            d, data = load(a.repo, a.ticket)
            WRITERS[a.cmd](a, d, data)
            audit(data, a.cmd, vars_of(a))
            save(d, data)
    except Refused as e:
        print(f"REFUSED: {e}")
        return EXIT_REFUSED
    return 0


if __name__ == "__main__":
    sys.exit(main())
