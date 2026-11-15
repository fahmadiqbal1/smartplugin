#!/usr/bin/env bash
# test-hooks.sh - runs the guard table test, then checks log-agent.sh writes its line.
export MSYS_NO_PATHCONV=1
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
. "$ROOT/scripts/find-python.sh"
find_python || { echo "$PYTHON_MISSING_MSG"; exit 69; }
fail=0

bash "$ROOT/hooks/guard-git-test.sh" --strict || fail=1
bash "$ROOT/tests/test-guard-repos.sh" || fail=1

# log-agent.sh: HOME pointed at a temp folder
TMPHOME=$(mktemp -d)
out=$(printf '%s' '{"session_id":"sess-1","agent_id":"agent-9","agent_type":"goal-planner","cwd":"/x","hook_event_name":"SubagentStart"}' \
  | HOME="$TMPHOME" USERPROFILE="$TMPHOME" bash "$ROOT/hooks/log-agent.sh"); code=$?
log="$TMPHOME/.fahmad-pipeline/routing.log"
if [ "$code" -eq 0 ] && [ -z "$out" ] && [ -f "$log" ] \
   && [ "$(wc -l < "$log" | tr -d ' ')" = "1" ] \
   && grep -Eq $'^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9:]{8}Z\tsess-1\tagent-9\tgoal-planner$' "$log"; then
  echo "PASS log-agent.sh wrote: $(cat "$log")"
else
  echo "FAIL log-agent.sh (exit=$code, stdout='$out', log: $(cat "$log" 2>&1))"; fail=1
fi
# garbage input must still exit 0 and print nothing
out=$(printf 'not json' | HOME="$TMPHOME" USERPROFILE="$TMPHOME" bash "$ROOT/hooks/log-agent.sh"); code=$?
if [ "$code" -eq 0 ] && [ -z "$out" ]; then echo "PASS log-agent.sh tolerates bad input"; else echo "FAIL log-agent.sh bad input (exit=$code)"; fail=1; fi
rm -rf "$TMPHOME"

[ "$fail" -eq 0 ] && echo "ALL HOOK TESTS PASSED" || echo "HOOK TESTS FAILED"
exit "$fail"
