#!/usr/bin/env bash
# pr-threads.sh <pr-number>
# Prints every review thread of a pull request in full, plus general comments and reviews.
# Read-only: one GraphQL query through the GitHub CLI, formatted with gh's own --jq (standalone jq is not needed).
# First line:  threads=<n> open=<n> resolved_with_reply=<n> resolved_no_reply=<n>
export MSYS_NO_PATHCONV=1
set -u
pr="${1:-}"
case "$pr" in ''|*[!0-9]*) echo "usage: pr-threads.sh <pr-number>"; exit 64;; esac
command -v gh >/dev/null 2>&1 || { echo "gh (GitHub CLI) not found"; exit 1; }

repo=$(gh repo view --json owner,name --jq '.owner.login + " " + .name') || { echo "Cannot read the repository with gh repo view"; exit 1; }
owner=${repo%% *}; name=${repo#* }

query='query($owner:String!,$name:String!,$pr:Int!){repository(owner:$owner,name:$name){pullRequest(number:$pr){
  title state url
  reviewThreads(first:100){totalCount nodes{isResolved isOutdated path line originalLine
    comments(first:50){totalCount nodes{author{login} createdAt url body}}}}
  comments(first:100){totalCount nodes{author{login} createdAt url body}}
  reviews(first:100){totalCount nodes{author{login} state submittedAt body}}}}}'

jqf='.data.repository.pullRequest as $p
| if $p == null then "ERROR: pull request not found" else
  ($p.reviewThreads.nodes) as $t
  | ("threads=\($t|length) open=\([$t[]|select(.isResolved|not)]|length) resolved_with_reply=\([$t[]|select(.isResolved and .comments.totalCount>1)]|length) resolved_no_reply=\([$t[]|select(.isResolved and .comments.totalCount<=1)]|length)"),
    ("PR: \($p.title) [\($p.state)] \($p.url)"),
    (if $p.reviewThreads.totalCount > ($t|length) then "TRUNCATED: review threads: \($p.reviewThreads.totalCount) exist, \($t|length) shown" else empty end),
    (if $p.comments.totalCount > ($p.comments.nodes|length) then "TRUNCATED: general comments: \($p.comments.totalCount) exist, \($p.comments.nodes|length) shown" else empty end),
    (if $p.reviews.totalCount > ($p.reviews.nodes|length) then "TRUNCATED: reviews: \($p.reviews.totalCount) exist, \($p.reviews.nodes|length) shown" else empty end),
    ($t | to_entries[] | .key as $i | .value as $th
      | "",
        "=== Thread \($i+1): \(if ($th.isResolved|not) then "OPEN" elif $th.comments.totalCount>1 then "RESOLVED_WITH_REPLY" else "RESOLVED_NO_REPLY" end)\(if $th.isOutdated then " (outdated)" else "" end) \($th.path):\($th.line // $th.originalLine // "?")",
        (if $th.comments.totalCount > ($th.comments.nodes|length) then "TRUNCATED: thread \($i+1) comments: \($th.comments.totalCount) exist, \($th.comments.nodes|length) shown" else empty end),
        ($th.comments.nodes[] | "--- \(.author.login // "ghost") \(.createdAt) \(.url)", .body)),
    "",
    "=== General comments: \($p.comments.nodes|length)",
    ($p.comments.nodes[] | "--- \(.author.login // "ghost") \(.createdAt) \(.url)", .body),
    "",
    "=== Reviews: \($p.reviews.nodes|length)",
    ($p.reviews.nodes[] | "--- \(.author.login // "ghost") \(.state) \(.submittedAt // "")", (if (.body // "") != "" then .body else empty end))
  end'

gh api graphql -F owner="$owner" -F name="$name" -F pr="$pr" -f query="$query" --jq "$jqf"
