#!/usr/bin/env bash
# guard-git-test.sh - table of commands and the expected result for guard-git.sh.
# The commands below are DATA: they are only put into JSON and fed to the hook, never executed.
# Usage: bash guard-git-test.sh [path-to-hook] [--strict]
#   --strict also requires a block to be the documented form: exit 0 + deny JSON on stdout.
export MSYS_NO_PATHCONV=1

HOOK=""; STRICT=0
for a in "$@"; do
  if [ "$a" = "--strict" ]; then STRICT=1; else HOOK="$a"; fi
done
[ -n "$HOOK" ] || HOOK="$(cd "$(dirname "$0")" && pwd)/guard-git.sh"
[ -f "$HOOK" ] || { echo "hook not found: $HOOK"; exit 2; }

. "$(cd "$(dirname "$0")" && pwd)/../scripts/find-python.sh"
find_python || { echo "$PYTHON_MISSING_MSG"; exit 69; }
WORK=$(mktemp -d)   # run from a folder that is not a Git repository, so results do not depend on a branch
cd "$WORK" || exit 2

# Format: TOOL ## EXPECTED ## COMMAND      (TOOL = Bash, PowerShell, or RAW for stdin sent as is)
# A line that does not start with a tool name continues the previous command.
read -r -d '' CASES <<'TABLE'
Bash ## ALLOW ## git status
Bash ## ALLOW ## git push origin feature/x
Bash ## ALLOW ## git push -u origin fix/proj-190-retry
Bash ## ALLOW ## git push origin HEAD
Bash ## ALLOW ## git pull --ff-only
Bash ## ALLOW ## python -m pytest
Bash ## ALLOW ## python -m pytest tests/test_x.py::test_y
Bash ## ALLOW ## npm run build
Bash ## ALLOW ## git log --oneline -5
Bash ## ALLOW ## git diff --name-only dev...HEAD
Bash ## ALLOW ## git branch -d old-branch
Bash ## ALLOW ## git clean -n
Bash ## ALLOW ## git checkout -b feature/new
Bash ## ALLOW ## git checkout -- src/app.py
Bash ## ALLOW ## git restore --staged src/app.py
Bash ## ALLOW ## git reset --soft HEAD~1
Bash ## ALLOW ## git push origin feature/main-menu
Bash ## ALLOW ## git push origin feature/dev
Bash ## ALLOW ## git push origin dev-fix
Bash ## ALLOW ## git push --force-with-lease origin feature/x
Bash ## ALLOW ## git push origin feature/x --force-with-lease
Bash ## ALLOW ## git push --force-with-lease --force-if-includes origin feature/x
Bash ## ALLOW ## gh pr create --title "x" --body "y"
Bash ## ALLOW ## gh pr view 12
Bash ## ALLOW ## cat .env.example
Bash ## ALLOW ## cp .env.example .env.example.bak
Bash ## ALLOW ## cat infra/secrets/db.example.json
Bash ## ALLOW ## ls infra/secrets.md
Bash ## ALLOW ## echo awesome
Bash ## ALLOW ## python -c "import os; print(os.environ)"
Bash ## ALLOW ## ls .venv
Bash ## ALLOW ## cat scripts/same.sh
PowerShell ## ALLOW ## git status
PowerShell ## ALLOW ## git push origin feature/x
PowerShell ## ALLOW ## Get-ChildItem -Force
Bash ## BLOCK ## git push --force origin feature/x
Bash ## BLOCK ## git push -f origin feature/x
Bash ## BLOCK ## git push origin feature/x -f
Bash ## BLOCK ## git push -fu origin feature/x
Bash ## BLOCK ## git push origin +feature/x
Bash ## BLOCK ## git push origin +HEAD:feature/x
Bash ## BLOCK ## git push --force-with-lease --force origin feature/x
Bash ## BLOCK ## git -C repo push --force origin feature/x
Bash ## BLOCK ## git fetch && git push --force
Bash ## BLOCK ## git push --force \
  origin feature/x
Bash ## BLOCK ## git reset --hard
Bash ## BLOCK ## git reset --hard HEAD~3
Bash ## BLOCK ## git clean -f
Bash ## BLOCK ## git clean -fd
Bash ## BLOCK ## git clean -xdf
Bash ## BLOCK ## git clean -d -f
Bash ## BLOCK ## git clean --force
Bash ## BLOCK ## git checkout -- .
Bash ## BLOCK ## git checkout .
Bash ## BLOCK ## git restore .
Bash ## BLOCK ## git restore --staged --worktree .
Bash ## BLOCK ## git commit --no-verify -m "x"
Bash ## BLOCK ## git push --no-verify origin feature/x
Bash ## BLOCK ## gh pr merge 12
Bash ## BLOCK ## gh pr merge 12 --squash --delete-branch
Bash ## BLOCK ## gh pr merge --auto --squash
Bash ## BLOCK ## gh pr merge 12 --admin
Bash ## BLOCK ## git push origin main
Bash ## BLOCK ## git push origin dev
Bash ## BLOCK ## git push origin HEAD:main
Bash ## BLOCK ## git push origin HEAD:dev
Bash ## BLOCK ## git push origin HEAD:refs/heads/main
Bash ## BLOCK ## git push -u origin dev
Bash ## BLOCK ## git push origin feature/x main
Bash ## BLOCK ## git push --all
Bash ## BLOCK ## git push --mirror
Bash ## BLOCK ## git push --delete origin feature/x
Bash ## BLOCK ## git push origin --delete feature/x
Bash ## BLOCK ## git push -d origin feature/x
Bash ## BLOCK ## git push origin :feature/x
Bash ## BLOCK ## cat .env
Bash ## BLOCK ## cat .env.local
Bash ## BLOCK ## cat .env.production
Bash ## BLOCK ## cat backend/.env
Bash ## BLOCK ## echo KEY=1 > .env
Bash ## BLOCK ## cat .env.example; cat .env
Bash ## BLOCK ## source ./.env
Bash ## BLOCK ## docker run --env-file=.env img
Bash ## BLOCK ## cat secret.json
Bash ## BLOCK ## cat infra/secrets_prod.json
Bash ## BLOCK ## head smtp.json
Bash ## BLOCK ## type config/smtp-prod.json
Bash ## BLOCK ## cat server.pem
Bash ## BLOCK ## cat keys/id.key
Bash ## BLOCK ## cat infra/secrets/db.json
Bash ## BLOCK ## ls infra/secrets/
Bash ## BLOCK ## cat infra/secrets/db.json.example infra/secrets/real.json
Bash ## BLOCK ## aws s3 ls
Bash ## BLOCK ## cdk deploy
Bash ## BLOCK ## sam local invoke
Bash ## BLOCK ## ces-restore --base x
Bash ## BLOCK ## cd infra && cdk synth
Bash ## BLOCK ## echo hi; aws sts get-caller-identity
Bash ## BLOCK ## AWS_PROFILE=prod aws s3 ls
Bash ## BLOCK ## npx cdk deploy
Bash ## BLOCK ## sudo aws s3 ls
Bash ## BLOCK ## echo x | aws s3 cp - s3://b/k
Bash ## BLOCK ## bash -c "aws s3 ls"
Bash ## BLOCK ## aws.exe s3 ls
PowerShell ## BLOCK ## git push --force origin feature/x
PowerShell ## BLOCK ## git push -f
PowerShell ## BLOCK ## git push origin HEAD:main
PowerShell ## BLOCK ## git push origin :feature/x
PowerShell ## BLOCK ## git reset --hard
PowerShell ## BLOCK ## git clean -fd
PowerShell ## BLOCK ## git restore .
PowerShell ## BLOCK ## git commit --no-verify -m x
PowerShell ## BLOCK ## gh pr merge 12
PowerShell ## BLOCK ## Get-Content .env
PowerShell ## BLOCK ## Get-Content C:\repo\infra\secrets\db.json
PowerShell ## BLOCK ## type .\server.pem
PowerShell ## BLOCK ## aws s3 ls
PowerShell ## BLOCK ## & aws s3 ls
PowerShell ## BLOCK ## cdk deploy
PowerShell ## BLOCK ## Write-Host hi; sam deploy
PowerShell ## BLOCK ## git push --force `
  origin feature/x
RAW ## BLOCK ## this is not json
RAW ## BLOCK ## {"tool_name":"Bash"}
RAW ## BLOCK ## {"tool_name":"Bash","tool_input":{"command":42}}
RAW ## BLOCK ## {"tool_name":"Bash","tool_input":
TABLE

total=0; failed=0
entries=()
while IFS= read -r line; do
  case "$line" in
    "Bash ## "*|"PowerShell ## "*|"RAW ## "*) entries+=("$line") ;;
    *) [ ${#entries[@]} -gt 0 ] && entries[$((${#entries[@]}-1))]+=$'\n'"$line" ;;
  esac
done <<< "$CASES"

for entry in "${entries[@]}"; do
  tool=${entry%% ## *}; rest=${entry#* ## }
  expect=${rest%% ## *}; cmd=${rest#* ## }
  if [ "$tool" = "RAW" ]; then
    payload=$cmd
  else
    payload=$(TOOL="$tool" CMD="$cmd" "${PYTHON[@]}" -c 'import json,os; print(json.dumps({"tool_name":os.environ["TOOL"],"tool_input":{"command":os.environ["CMD"]}}))')
  fi
  out=$(printf '%s' "$payload" | bash "$HOOK" 2>/dev/null); code=$?
  actual=ALLOW; form=ok
  if [ "$code" -eq 2 ]; then actual=BLOCK; form=exit2
  elif printf '%s' "$out" | grep -q '"permissionDecision": *"deny"'; then
    actual=BLOCK
    printf '%s' "$out" | "${PYTHON[@]}" -c 'import sys,json; d=json.load(sys.stdin)["hookSpecificOutput"]; assert d["hookEventName"]=="PreToolUse" and d["permissionDecisionReason"]' 2>/dev/null || form=badjson
    [ "$code" -eq 0 ] || form=badexit
  fi
  total=$((total+1))
  if [ "$actual" != "$expect" ] || { [ "$STRICT" -eq 1 ] && [ "$actual" = BLOCK ] && [ "$form" != ok ]; }; then
    failed=$((failed+1))
    echo "FAIL [$tool] expected $expect got $actual ($form): ${cmd//$'\n'/ <nl> }"
  fi
done

cd / && rm -rf "$WORK"
if [ "$failed" -eq 0 ]; then echo "PASS $total/$total"; exit 0; fi
echo "FAIL $failed/$total"; exit 1
