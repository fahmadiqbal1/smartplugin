#!/usr/bin/env bash
# log-agent.sh - SubagentStart hook. Appends one line per started subagent to the routing log:
#   <UTC ISO time> <TAB> session_id <TAB> agent_id <TAB> agent_type
# Never blocks and never prints: any problem is swallowed and the exit code is always 0.
export MSYS_NO_PATHCONV=1
{
  dir="${HOME:-$USERPROFILE}/.fahmad-pipeline"
  mkdir -p "$dir"
  PY=""
  for p in python python3 py; do command -v "$p" >/dev/null 2>&1 && { PY=$p; break; }; done
  cat | "$PY" -c '
import sys, json, datetime
try:
    d = json.loads(sys.stdin.buffer.read())
except Exception:
    d = {}
def f(k):
    return " ".join(str(d.get(k, "")).split())   # one line, no tabs
t = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
sys.stdout.write("\t".join([t, f("session_id"), f("agent_id"), f("agent_type")]) + "\n")
' >> "$dir/routing.log"
} >/dev/null 2>&1
exit 0
