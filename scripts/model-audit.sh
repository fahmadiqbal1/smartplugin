#!/usr/bin/env bash
# model-audit.sh <session-id> [project-dir-name] [--expect <agent-type>=<model-id>]... [--allow-background-haiku]
# Reads Claude Code transcripts (main + subagents) and prints which model produced each assistant message.
# Output: one line per transcript  "<main|agent-id>\t<agent type or ->\t<model=count ...>"  then  "models: <id>=<count> ..."
# Exit: 0 ok, 1 --expect mismatch, 2 transcript has assistant messages but no "model" field (format is internal; never guess), 64 usage,
#       69 no Python 3.9 or newer found (python3, python or py -3).
# Read-only. Env MODEL_AUDIT_PROJECTS_DIR overrides ~/.claude/projects (used by the test).
export MSYS_NO_PATHCONV=1
src="${BASH_SOURCE[0]}"; case "$src" in */*) here="${src%/*}" ;; *) here="." ;; esac
. "$here/find-python.sh"
find_python || { echo "ERROR: $PYTHON_MISSING_MSG" >&2; exit 69; }
"${PYTHON[@]}" - "$@" <<'PY'
import sys, os, json, glob, collections

args = sys.argv[1:]
expects, positional, allow_haiku = {}, [], False
i = 0
while i < len(args):
    a = args[i]
    if a == "--expect":
        i += 1
        if i >= len(args) or "=" not in args[i]:
            print("usage: model-audit.sh <session-id> [project-dir-name] [--expect type=model]... [--allow-background-haiku]"); sys.exit(64)
        t, m = args[i].split("=", 1); expects[t] = m
    elif a.startswith("--expect="):
        t, m = a[9:].split("=", 1); expects[t] = m
    elif a == "--allow-background-haiku":
        allow_haiku = True
    else:
        positional.append(a)
    i += 1
if not positional or len(positional) > 2:
    print("usage: model-audit.sh <session-id> [project-dir-name] [--expect type=model]... [--allow-background-haiku]"); sys.exit(64)

sid = positional[0]
root = os.environ.get("MODEL_AUDIT_PROJECTS_DIR") or os.path.join(os.path.expanduser("~"), ".claude", "projects")
if len(positional) == 2:
    proj = os.path.join(root, positional[1])
else:
    hits = glob.glob(os.path.join(root, "*", sid + ".jsonl"))
    if not hits:
        print("ERROR: no transcript %s.jsonl under %s" % (sid, root)); sys.exit(64)
    proj = os.path.dirname(hits[0])
main = os.path.join(proj, sid + ".jsonl")
if not os.path.isfile(main):
    print("ERROR: not found: " + main); sys.exit(64)

def scan(path):
    """Return (Counter of model -> assistant messages). Raises ValueError if assistant messages lack model."""
    counts, seen, assistant, missing = collections.Counter(), set(), 0, 0
    with open(path, encoding="utf-8", errors="replace") as f:
        for line in f:
            line = line.strip()
            if not line:
                continue
            try:
                rec = json.loads(line)
            except ValueError:
                continue
            if not isinstance(rec, dict) or rec.get("type") != "assistant":
                continue
            msg = rec.get("message") if isinstance(rec.get("message"), dict) else {}
            assistant += 1
            model = msg.get("model") or rec.get("model")
            if not model:
                missing += 1
                continue
            mid = msg.get("id")
            key = (mid, model) if mid else None
            # one API message can be logged in several lines (one per content block): count it once
            if key and key in seen:
                continue
            if key:
                seen.add(key)
            counts[model] += 1
    if assistant and not counts and missing:
        raise ValueError(path)
    if missing:
        raise ValueError(path)
    return counts

rows = []  # (label, type, counts, is_main)
try:
    rows.append(("main", "-", scan(main), True))
    sub = os.path.join(proj, sid, "subagents")
    for p in sorted(glob.glob(os.path.join(sub, "agent-*.jsonl"))):
        aid = os.path.basename(p)[len("agent-"):-len(".jsonl")]
        atype = "-"
        meta = p[:-len(".jsonl")] + ".meta.json"
        if os.path.isfile(meta):
            try:
                with open(meta, encoding="utf-8") as mf:
                    atype = json.load(mf).get("agentType") or "-"
            except Exception:
                pass
        rows.append((aid, atype, scan(p), False))
except ValueError as e:
    print("ERROR: no model field in %s" % e.args[0]); sys.exit(2)

total = collections.Counter()
mismatch = []
for label, atype, c, is_main in rows:
    shown = {m: n for m, n in c.items() if m != "<synthetic>"}
    print("%s\t%s\t%s" % (label, atype, " ".join("%s=%d" % kv for kv in sorted(shown.items())) or "-"))
    total.update(shown)
    if atype in expects:
        bad = {m: n for m, n in shown.items() if m != expects[atype]}
        if bad:
            mismatch.append("MISMATCH: %s (%s) expected %s, ran on %s" % (label, atype, expects[atype], " ".join("%s=%d" % kv for kv in sorted(bad.items()))))
    if is_main and "main" in expects:
        bad = {m: n for m, n in shown.items() if m != expects["main"] and not (allow_haiku and m == "claude-haiku-5-5")}
        if bad:
            mismatch.append("MISMATCH: main expected %s, ran on %s" % (expects["main"], " ".join("%s=%d" % kv for kv in sorted(bad.items()))))
print("models: " + " ".join("%s=%d" % kv for kv in sorted(total.items())))
for m in mismatch:
    print(m)
sys.exit(1 if mismatch else 0)
PY
exit $?
