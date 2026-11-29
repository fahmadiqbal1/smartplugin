#!/usr/bin/env python3
"""The outward boundary of the headless delivery runner (stage 3). Python 3.9, standard library only.

Every read of the GitHub service, every outward write (push, pull request, ready, merge), every Linear request and
the observation of the Claude account identity lives in THIS file and nowhere else, so the permission boundary can
be audited in one place.

Rules that hold for everything below:
- No shell and no model-generated command text. A `gh` or `git` argument list is built from fixed tokens plus
  identifiers that were validated here (the owner/repository slug, integers, 40-hex commit ids, branch names). A
  value a provider returned (a cursor, a node id) is validated against a strict pattern before it is used again.
- Facts come from the service itself and are returned as small allowlisted dicts. A provider body is never kept,
  logged or journaled; error text is never echoed, only a status class.
- The key for Linear is read from an environment variable at execution only. It is never an argument, never
  logged, never placed in the journal and never given to a child process (run_process strips it).
- A write returns what the service answered; the caller never treats that answer as the outcome, it reads the state
  back (see delivery_run.settle).

The Linear path is a narrow GraphQL client (urllib, https://api.linear.app/graphql). The MCP connector is a
separate, interactive path: it cannot hand this controller an authenticated receipt unattended, so it is not used.
"""
import json
import os
import re
import urllib.error
import urllib.request


class CollectorError(Exception):
    """A fact could not be read, or a capability is missing: the run holds with this concrete reason."""
    def __init__(self, message, code="collector-error"):
        super().__init__(message)
        self.code = code


SLUG_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,99}/[A-Za-z0-9._-]{1,100}$")
SHA_RE = re.compile(r"^[0-9a-f]{40}$")
BRANCH_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._/-]{0,100}$")
OPAQUE_RE = re.compile(r"^[A-Za-z0-9_=+/-]{1,200}$")  # node ids and cursors the service returned
APP_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
LOGIN_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9-]{0,38}(?:\[bot\])?$")
ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,64}$")
ISSUE_KEY_RE = re.compile(r"^[A-Z][A-Z0-9]*-[0-9]+$")
STATUS_RE = re.compile(r"HTTP (\d{3})")
PAGE = 100
MAX_PAGES = 50
GH_TIMEOUT = 120
MAX_FILES = 3000  # the files API stops here: a larger change cannot be proven complete
LINEAR_ENDPOINT = "https://api.linear.app/graphql"
LINEAR_KEY_ENV = "LINEAR_API_KEY"
MAX_BODY = 1 << 20

THREADS_QUERY = ("query($owner:String!,$name:String!,$number:Int!,$after:String){repository(owner:$owner,name:$name)"
                 "{pullRequest(number:$number){reviewThreads(first:100,after:$after){pageInfo{hasNextPage endCursor}"
                 "nodes{id isResolved isOutdated comments(first:1){nodes{databaseId path body author{login}}}}}}}}")
READY_MUTATION = ("mutation($id:ID!){markPullRequestReadyForReview(input:{pullRequestId:$id})"
                  "{pullRequest{isDraft}}}")
VIEWER_QUERY = "query{viewer{id name email}}"
TEAM_QUERY = "query($id:String!){team(id:$id){id name key}}"
ISSUE_QUERY = ("query($id:String!){issue(id:$id){id identifier updatedAt state{id name type} team{id} project{id}}}")
REQUIREMENTS_QUERY = ("query($id:String!,$after:String){issue(id:$id){id identifier title description updatedAt team{id} "
                      "project{id} comments(first:100,after:$after){pageInfo{hasNextPage endCursor} "
                      "nodes{id body createdAt}}}}")
ISSUE_UPDATE = ("mutation($id:String!,$stateId:String!){issueUpdate(id:$id,input:{stateId:$stateId})"
                "{success issue{id updatedAt state{id}}}}")


def is_int(v):
    return isinstance(v, int) and not isinstance(v, bool)


def need_pos(n):
    if not is_int(n) or n < 1:
        raise CollectorError("a positive number was expected")
    return n


def need_sha(sha):
    if not isinstance(sha, str) or not SHA_RE.match(sha):
        raise CollectorError("a full 40-hex commit id was expected")
    return sha


def need_branch(name):
    if not isinstance(name, str) or not BRANCH_RE.match(name) or ".." in name or name.endswith(("/", ".lock")):
        raise CollectorError("an unsafe branch name was refused")
    return name


def text(value, n=4000):
    """A provider string as plain text (control characters replaced) for an in-memory check; never stored. `n` bounds a
    summary or presentation text; `n=None` keeps the whole text (requirement data is never shortened)."""
    return re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", " ", value)[:n] if isinstance(value, str) else ""


def parse(stdout, what):
    try:
        return json.loads(stdout)
    except (ValueError, TypeError):
        raise CollectorError(f"{what}: the service returned unreadable output")


def http_status(stderr):
    """The HTTP status class gh reported, or None. Only the number is kept, never the message."""
    m = STATUS_RE.search(stderr or "")
    return int(m.group(1)) if m else None


class GitHub:
    """Fixed-argv `gh api` access to ONE repository. `run(argv, timeout, cwd, **kw)` is the runner's command helper
    (injectable); `stdin=` carries a JSON body for `--input -`."""

    def __init__(self, run, slug, timeout=GH_TIMEOUT):
        if not isinstance(slug, str) or not SLUG_RE.match(slug):
            raise CollectorError("the destination is not an owner/repository on GitHub")
        self.run, self.slug, self.timeout = run, slug, timeout
        self.owner = slug.split("/")[0]

    # ---------------------------------------------------------------- transport
    def request(self, method, path, body=None):
        argv = ["gh", "api", "--method", method, path]
        if body is None:
            return self.run(argv, self.timeout, None)
        return self.run(argv + ["--input", "-"], self.timeout, None, stdin=json.dumps(body))

    def get(self, path, what, missing_ok=False):
        p = self.request("GET", path)
        if getattr(p, "timed_out", False):
            raise CollectorError(f"{what}: timed out")
        if p.returncode != 0:
            if missing_ok and http_status(p.stderr) == 404:
                return None
            raise CollectorError(f"{what}: the read failed" + (f" (HTTP {http_status(p.stderr)})"
                                                                 if http_status(p.stderr) else ""))
        return parse(p.stdout, what)

    def pages(self, path, what, key=None):
        """Every page of a list, exhaustively (a short page ends it); more than MAX_PAGES pages is a hold, never a guess."""
        out, sep = [], "&" if "?" in path else "?"
        for page in range(1, MAX_PAGES + 1):
            d = self.get(f"{path}{sep}per_page={PAGE}&page={page}", what)
            rows = d.get(key) if key and isinstance(d, dict) else d
            if not isinstance(rows, list):
                raise CollectorError(f"{what}: an unexpected shape")
            out += rows
            if len(rows) < PAGE:
                return out
        raise CollectorError(f"{what}: more than {MAX_PAGES * PAGE} entries; not guessing")

    def graphql(self, query, fields, what):
        argv = ["gh", "api", "graphql", "-f", f"query={query}"]
        for k, v in fields:
            argv += ["-F" if is_int(v) else "-f", f"{k}={v}"]
        p = self.run(argv, self.timeout, None)
        if getattr(p, "timed_out", False) or p.returncode != 0:
            raise CollectorError(f"{what}: the request failed")
        d = parse(p.stdout, what)
        if not isinstance(d, dict) or d.get("errors") or not isinstance(d.get("data"), dict):
            raise CollectorError(f"{what}: the service reported errors")
        return d["data"]

    # ------------------------------------------------------------------ reads
    def pr(self, number):
        d = self.get(f"repos/{self.slug}/pulls/{need_pos(number)}", "pull request")
        try:
            head, base = d["head"], d["base"]
            out = {"number": d["number"], "state": "merged" if d.get("merged") is True else d["state"],
                   "draft": bool(d.get("draft")), "head": head["sha"], "branch": head["ref"],
                   "head_repo": str((head.get("repo") or {}).get("full_name") or "").lower(), "base": base["ref"],
                   "base_repo": str((base.get("repo") or {}).get("full_name") or "").lower(),
                   "title": text(d.get("title"), 400), "body": text(d.get("body"), None),
                   "merge_sha": d.get("merge_commit_sha"), "mergeable_state": d.get("mergeable_state"),
                   "node_id": d.get("node_id"), "author": (d.get("user") or {}).get("login")}
        except (KeyError, TypeError, AttributeError):
            raise CollectorError("pull request: an unexpected shape")
        if (out["number"] != number or out["state"] not in ("open", "closed", "merged")
                or (out["state"] == "merged" and not out["merge_sha"])
                or not isinstance(out["head"], str) or not SHA_RE.match(out["head"])
                or not isinstance(out["branch"], str) or not BRANCH_RE.match(out["branch"])
                or not isinstance(out["base"], str) or not BRANCH_RE.match(out["base"])
                or (out["merge_sha"] is not None and not (isinstance(out["merge_sha"], str)
                                                         and SHA_RE.match(out["merge_sha"])))
                or (out["node_id"] is not None and not (isinstance(out["node_id"], str)
                                                       and OPAQUE_RE.match(out["node_id"])))
                or not isinstance(out["mergeable_state"], (str, type(None)))):
            raise CollectorError("pull request: unexpected values")
        return out

    def branch_sha(self, branch):
        """The commit a remote branch points at, or None when the branch does not exist."""
        d = self.get(f"repos/{self.slug}/git/ref/heads/{need_branch(branch)}", "branch", missing_ok=True)
        sha = ((d or {}).get("object") or {}).get("sha") if isinstance(d, dict) else None
        if d is not None and not (isinstance(sha, str) and SHA_RE.match(sha)):
            raise CollectorError("branch: unexpected values")
        return sha

    def tip(self, branch):
        d = self.get(f"repos/{self.slug}/branches/{need_branch(branch)}", "integration branch")
        sha = ((d or {}).get("commit") or {}).get("sha") if isinstance(d, dict) else None
        if not (isinstance(sha, str) and SHA_RE.match(sha)):
            raise CollectorError("integration branch: unexpected values")
        return sha

    def pr_numbers(self, branch=None, pattern=None):
        """PR numbers (any state) by exact head branch (a head-scoped, exhaustive listing: a page that fails, an
        unexpected shape or more than MAX_PAGES pages is a CollectorError, never "no PR"), or by scanning every PR and
        matching the head branch name. The scan is only used while no PR number or branch of the feature is known."""
        if branch is not None:
            rows = self.pages(f"repos/{self.slug}/pulls?state=all&head={self.owner}:{need_branch(branch)}", "pull requests")
        else:
            rows = self.pages(f"repos/{self.slug}/pulls?state=all", "pull requests")
        out = []
        for r in rows:
            if not isinstance(r, dict):
                raise CollectorError("pull requests: an unexpected shape")
            ref = (r.get("head") or {}).get("ref") if isinstance(r.get("head"), dict) else None
            if branch is not None and ref != branch:
                continue  # the head filter is a request, not a promise: only the exact branch counts
            if is_int(r.get("number")) and isinstance(ref, str) and (pattern is None or pattern.search(ref.lower())):
                out.append(r["number"])
        return out

    def check_runs(self, sha, statuses=False):
        """Check runs of a commit (name, app slug, status, conclusion) and, when asked, legacy commit statuses
        (app 'status'). The app is the one the service names for the run; it is never taken from a model."""
        out = []
        for r in self.pages(f"repos/{self.slug}/commits/{need_sha(sha)}/check-runs?filter=latest", "check runs",
                            "check_runs"):
            if not isinstance(r, dict) or not isinstance(r.get("name"), str):
                raise CollectorError("check runs: an unexpected shape")
            app = r["app"].get("slug") if isinstance(r.get("app"), dict) else None
            out.append({"name": r["name"], "id": r.get("id"),
                        "title": text((r.get("output") or {}).get("title"), None),
                        "summary": text((r.get("output") or {}).get("summary"), None),
                        "app": app if isinstance(app, str) and APP_RE.match(app) else None,
                        "status": r.get("status"), "conclusion": r.get("conclusion"), "head_sha": r.get("head_sha")})
        if statuses:
            for r in self.pages(f"repos/{self.slug}/commits/{sha}/status", "commit statuses", "statuses"):
                if not isinstance(r, dict) or not isinstance(r.get("context"), str):
                    raise CollectorError("commit statuses: an unexpected shape")
                st = r.get("state")
                out.append({"name": r["context"], "id": r.get("id"), "description": text(r.get("description"), None),
                            "app": "status", "status": "in_progress" if st == "pending" else "completed",
                            "conclusion": "failure" if st == "error" else st, "head_sha": sha})
        return out

    def reviews(self, number):
        out = []
        for r in self.pages(f"repos/{self.slug}/pulls/{need_pos(number)}/reviews", "reviews"):
            user = (r or {}).get("user") if isinstance(r, dict) else None
            if (not isinstance(r, dict) or not isinstance(user, dict) or not isinstance(user.get("login"), str)
                    or not isinstance(r.get("state"), str) or not isinstance(r.get("commit_id"), str)):
                raise CollectorError("reviews: an unexpected shape")
            out.append({"id": r.get("id"), "login": user["login"], "type": user.get("type"), "state": r["state"],
                        "commit": r["commit_id"], "body": text(r.get("body"), None), "time": r.get("submitted_at")})
        return out

    def issue_comments(self, number):
        out = []
        for row in self.pages(f"repos/{self.slug}/issues/{need_pos(number)}/comments", "PR conversation comments"):
            if not isinstance(row, dict) or not is_int(row.get("id")) or not isinstance(row.get("user"), dict):
                raise CollectorError("PR conversation comments: unexpected shape")
            out.append({"id": row["id"], "login": row["user"].get("login"), "body": text(row.get("body"), None)})
        return out

    def threads(self, number):
        """Review conversation threads of a PR: [{'resolved', 'outdated'}]."""
        out, after = [], None
        for _ in range(MAX_PAGES):
            fields = [("owner", self.owner), ("name", self.slug.split("/")[1]), ("number", need_pos(number))]
            if after:
                fields.append(("after", after))
            data = self.graphql(THREADS_QUERY, fields, "review threads")
            try:
                block = data["repository"]["pullRequest"]["reviewThreads"]
                for n in block["nodes"]:
                    first = n["comments"]["nodes"][0] if n["comments"]["nodes"] else {}
                    out.append({"id": n["id"], "resolved": n["isResolved"] is True,
                                "outdated": n["isOutdated"] is True, "body": text(first.get("body"), None),
                                "comment_id": first.get("databaseId"),
                                "path": first.get("path"), "author": (first.get("author") or {}).get("login")})
                more, after = block["pageInfo"]["hasNextPage"] is True, block["pageInfo"]["endCursor"]
            except (KeyError, TypeError):
                raise CollectorError("review threads: an unexpected shape")
            if not more:
                if out:
                    comments = self.pages(f"repos/{self.slug}/pulls/{number}/comments", "review comments")
                    for thread in out:
                        root = thread["comment_id"]
                        if not is_int(root):
                            raise CollectorError("review thread has no native root comment identity")
                        replies = [c for c in comments if c.get("id") == root or c.get("in_reply_to_id") == root]
                        root_comment = next((c for c in replies if c.get("id") == root), None)
                        if root_comment is None:
                            raise CollectorError("review thread comment listing is incomplete")
                        user = root_comment.get("user") or {}
                        if not isinstance(user, dict) or not isinstance(user.get("login"), str) or not user["login"]:
                            raise CollectorError("review thread has no native author identity")
                        thread.update(author=user["login"], bot=user.get("type") == "Bot")
                        thread["body"] = "\n\n".join(text(c.get("body"), None) for c in sorted(replies, key=lambda c: c["id"]))
                return out
            if not (isinstance(after, str) and OPAQUE_RE.match(after)):
                raise CollectorError("review threads: an unusable cursor")
        raise CollectorError("review threads: too many pages; not guessing")

    def files(self, number):
        names = []
        for r in self.pages(f"repos/{self.slug}/pulls/{need_pos(number)}/files", "changed files"):
            if not isinstance(r, dict) or not isinstance(r.get("filename"), str):
                raise CollectorError("changed files: an unexpected shape")
            names += [r["filename"]] + ([r["previous_filename"]] if isinstance(r.get("previous_filename"), str) else [])
        if len(names) >= MAX_FILES:
            raise CollectorError("changed files: the listing may be truncated; not guessing")
        return names

    def compare(self, older, newer):
        d = self.get(f"repos/{self.slug}/compare/{need_sha(older)}...{need_sha(newer)}?per_page=1", "comparison")
        if not isinstance(d, dict) or d.get("status") not in ("ahead", "behind", "identical", "diverged"):
            raise CollectorError("comparison: an unexpected shape")
        return d

    def is_ancestor(self, older, newer):
        """True when `older` is `newer` or reachable from it (the service's own comparison)."""
        return self.compare(older, newer)["status"] in ("ahead", "identical")

    def merge_base(self, base_branch, head):
        d = self.get(f"repos/{self.slug}/compare/{need_branch(base_branch)}...{need_sha(head)}?per_page=1", "comparison")
        sha = ((d or {}).get("merge_base_commit") or {}).get("sha") if isinstance(d, dict) else None
        if not (isinstance(sha, str) and SHA_RE.match(sha)):
            raise CollectorError("comparison: no merge base")
        return sha

    def repo(self):
        d = self.get(f"repos/{self.slug}", "repository")
        if (not isinstance(d, dict) or not isinstance(d.get("allow_merge_commit"), bool)
                or not isinstance(d.get("full_name"), str) or not SLUG_RE.match(d["full_name"])
                or not isinstance(d.get("default_branch"), str) or not BRANCH_RE.match(d["default_branch"])):
            raise CollectorError("repository: an unexpected shape")
        # `full_name` is the identity the SERVICE reports (a renamed or transferred repository answers with its new
        # name): callers compare it with the expected slug before any write
        return {"allow_merge_commit": d["allow_merge_commit"], "full_name": d["full_name"].lower(),
                "default_branch": d["default_branch"]}

    def enforcement(self, base):
        """What the SERVER enforces on the base branch, from effective rulesets and classic protection: strict
        (up-to-date) required status checks, a merge queue, linear history, allowed merge methods. `seen` lists the
        sources that could be read; an unreadable source proves nothing."""
        out = {"strict": False, "queue": False, "linear_history": False, "merge_methods": None, "seen": [],
               "applies": False}
        try:
            rules = self.get(f"repos/{self.slug}/rules/branches/{need_branch(base)}", "branch rules", missing_ok=True)
        except CollectorError:
            rules = None
        if isinstance(rules, list):
            out["seen"].append("rules")
            for r in rules:
                if not isinstance(r, dict):
                    continue
                kind, params = r.get("type"), r.get("parameters") if isinstance(r.get("parameters"), dict) else {}
                if kind == "merge_queue":
                    out["queue"] = True
                elif kind == "required_status_checks" and params.get("strict_required_status_checks_policy") is True:
                    out["strict"] = True
                elif kind == "required_linear_history":
                    out["linear_history"] = True
                elif kind == "pull_request" and isinstance(params.get("allowed_merge_methods"), list):
                    mine = {m for m in params["allowed_merge_methods"] if isinstance(m, str)}
                    out["merge_methods"] = mine if out["merge_methods"] is None else out["merge_methods"] & mine
        try:
            prot = self.get(f"repos/{self.slug}/branches/{need_branch(base)}/protection", "branch protection", missing_ok=True)
        except CollectorError:
            prot = None
        if isinstance(prot, dict):
            out["seen"].append("protection")
            for key, field, flag in (("required_status_checks", "strict", "strict"),
                                     ("required_linear_history", "enabled", "linear_history")):
                section = prot.get(key)
                if isinstance(section, dict) and section.get(field) is True:
                    out[flag] = True
            # The narrow supported atomic constraint: classic strict checks enforced for administrators too.
            # Ruleset-only/bypass configurations are held rather than simulated by a local IAM model.
            checks = prot.get("required_status_checks") or {}
            out["applies"] = (isinstance(rules, list) and not rules and checks.get("strict") is True
                              and bool(checks.get("checks") or checks.get("contexts"))
                              and (prot.get("enforce_admins") or {}).get("enabled") is True)
        return out

    # ----------------------------------------------------------------- writes
    def create_pr(self, branch, base, title, body):
        """Open a DRAFT pull request. The caller reads the result back; this returns only what the service said."""
        p = self.request("POST", f"repos/{self.slug}/pulls",
                         {"title": title, "head": need_branch(branch), "base": need_branch(base), "body": body, "draft": True})
        timed_out = bool(getattr(p, "timed_out", False))
        return {"ok": p.returncode == 0 and not timed_out, "timed_out": timed_out, "http": http_status(p.stderr)}

    def mark_ready(self, node_id):
        if not (isinstance(node_id, str) and OPAQUE_RE.match(node_id)):
            raise CollectorError("the pull request has no usable node id")
        try:
            self.graphql(READY_MUTATION, [("id", node_id)], "ready for review")
        except CollectorError:
            return {"ok": False}
        return {"ok": True}

    def resolve_thread(self, node_id):
        if not isinstance(node_id, str) or not OPAQUE_RE.fullmatch(node_id):
            raise CollectorError("an unusable review thread id")
        query = "mutation($id:ID!){resolveReviewThread(input:{threadId:$id}){thread{isResolved}}}"
        self.graphql(query, [("id", node_id)], "resolve review thread")
        return {"ok": True}

    def merge(self, number, head):
        """THE merge: `gh api --method PUT repos/{owner}/{repo}/pulls/{n}/merge --input -` with a JSON body holding the
        expected head `sha` and merge_method `merge` (an ordinary merge commit). No bypass, no admin override, no
        auto-merge. The answer (merged, ambiguous, refused, timed out) is never the outcome: the caller reads back."""
        p = self.request("PUT", f"repos/{self.slug}/pulls/{need_pos(number)}/merge",
                         {"sha": need_sha(head), "merge_method": "merge"})
        timed_out = bool(getattr(p, "timed_out", False))
        merged, sha = None, None
        if p.returncode == 0 and not timed_out:
            try:
                d = json.loads(p.stdout)
                merged = d.get("merged") is True if isinstance(d, dict) else None
                sha = d.get("sha") if isinstance(d, dict) and isinstance(d.get("sha"), str) and SHA_RE.match(d["sha"]) else None
            except ValueError:
                merged = None
        return {"ok": p.returncode == 0 and not timed_out, "timed_out": timed_out, "merged": merged, "sha": sha,
                "http": http_status(p.stderr)}


def git_push(run, worktree, slug, branch, head):
    """`git push https://github.com/<slug>.git <40-hex head>:refs/heads/<branch>`: one fixed argument list. The
    destination is the explicit approved repository, never the mutable name `origin`; the source is the exact approved
    commit, not whatever the local branch name points at later; the push is an ordinary one (no force, no delete, no
    lease override, no `--no-verify`), so a remote branch that moved is rejected by git, never overwritten. Returns
    what the process said (exit status and whether it timed out); the caller never treats that as the outcome and
    reads the remote branch back. Matching Git URL rewrite rules are refused before any transfer; even a literal
    URL otherwise obeys insteadOf/pushInsteadOf from the effective configuration. A remote named exactly like the
    URL is also refused, since Git would use that remote's configured destination instead of the literal URL."""
    if not isinstance(slug, str) or not SLUG_RE.match(slug):
        raise CollectorError("the destination is not an owner/repository on GitHub")
    url = f"https://github.com/{slug}.git"
    remote_key = "remote." + url + "."
    refspec = f"{need_sha(head)}:refs/heads/{need_branch(branch)}"
    pattern = (r"^(url\..*\.(insteadof|pushinsteadof)|" + remote_key.replace(".", r"\.") + r"(url|pushurl))$")
    config = run(["git", "-C", str(worktree), "config", "--null", "--get-regexp",
                  pattern], 60, None)
    if getattr(config, "timed_out", False) or config.returncode not in (0, 1):
        raise CollectorError("the effective Git URL rewrite configuration could not be verified")
    for row in config.stdout.split("\0") if config.returncode == 0 else []:
        if not row:
            continue
        key, sep, prefix = row.partition("\n")
        if key in (remote_key + "url", remote_key + "pushurl"):
            raise CollectorError("a configured remote could redirect the literal destination; reconcile configuration first")
        if not sep or not prefix or url.startswith(prefix):
            raise CollectorError("a Git URL rewrite could redirect the approved push; reconcile configuration first")
    p = run(["git", "-C", str(worktree), "push", "--no-follow-tags", url, refspec], 300, None)
    timed_out = bool(getattr(p, "timed_out", False))
    return {"ok": p.returncode == 0 and not timed_out, "timed_out": timed_out}


def claude_auth(run, claude="claude"):
    """Returns observe(): the Claude account actually in force, from the native read-only `claude auth status --json`
    (loggedIn, authMethod, apiProvider, email). Nothing is read from credentials or settings files."""
    def observe():
        p = run([claude, "auth", "status", "--json"], 60, None)
        # A failed, timed-out or killed process proves nothing, whatever it printed: its output is never read.
        if getattr(p, "timed_out", False) or p.returncode != 0:
            raise CollectorError("claude auth status: the command failed or timed out")
        d = parse(p.stdout, "claude auth status")
        if not isinstance(d, dict) or not isinstance(d.get("loggedIn"), bool):
            raise CollectorError("claude auth status: an unexpected shape")
        seen = {k: (d.get(k) if isinstance(d.get(k), str) else None) for k in ("authMethod", "apiProvider", "email")}
        seen["loggedIn"] = d["loggedIn"]
        return seen
    return observe


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None  # a redirect would carry the key to another host: never followed


def urllib_transport(url, headers, body, timeout):
    """(status, text) of one HTTPS POST. Redirects are refused; the response is size-bounded."""
    if not url.startswith("https://"):
        raise CollectorError("only https is used")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, r.read(MAX_BODY).decode("utf-8", "replace")
    except urllib.error.HTTPError as e:
        return e.code, e.read(MAX_BODY).decode("utf-8", "replace")


class Linear:
    """A narrow Linear GraphQL client: read `viewer`, `team`, `issue`; write one `issueUpdate` that sets a workflow
    state id (never a description, never a comment). `transport(url, headers, body, timeout) -> (status, text)` is
    injectable; `getenv` supplies the key at execution. The `errors` array is checked on every answer, HTTP 200 included."""

    def __init__(self, transport=None, getenv=os.environ.get, timeout=30):
        self.transport, self.getenv, self.timeout = transport or urllib_transport, getenv, timeout

    def gql(self, query, variables):
        key = (self.getenv(LINEAR_KEY_ENV) or "").strip()
        if not key:
            raise CollectorError(f"Linear is needed but {LINEAR_KEY_ENV} is not set (setup: create a Linear personal API "
                                 f"key and export it as {LINEAR_KEY_ENV} for the runner only)")
        try:
            status, body = self.transport(LINEAR_ENDPOINT, {"Authorization": key, "Content-Type": "application/json"},
                                          json.dumps({"query": query, "variables": variables}).encode("utf-8"), self.timeout)
        except CollectorError:
            raise
        except Exception as e:  # noqa: BLE001
            raise CollectorError(f"the Linear request failed ({type(e).__name__})")
        try:
            doc = json.loads(body)
        except (ValueError, TypeError):
            raise CollectorError(f"Linear returned unreadable output (HTTP {status})")
        if isinstance(doc, dict) and doc.get("errors"):  # an `errors` array is a failure even with HTTP 200
            raise CollectorError("Linear returned an errors array", "graphql-errors" if status == 200 else f"http-{status}")
        if status != 200 or not isinstance(doc, dict) or not isinstance(doc.get("data"), dict):
            raise CollectorError(f"Linear answered HTTP {status} without usable data", f"http-{status}")
        return doc["data"]

    def viewer(self):
        v = self.gql(VIEWER_QUERY, {}).get("viewer")
        if not isinstance(v, dict) or not all(isinstance(v.get(k), str) and v[k] for k in ("id", "email")):
            raise CollectorError("Linear viewer: an unexpected shape")
        return {"id": v["id"], "email": v["email"]}

    def team(self, team_id):
        if not ID_RE.match(str(team_id)):
            raise CollectorError("an unusable Linear team id")
        t = self.gql(TEAM_QUERY, {"id": team_id}).get("team")
        if not isinstance(t, dict) or not isinstance(t.get("id"), str):
            raise CollectorError("Linear team: not found or an unexpected shape")
        return {"id": t["id"]}

    def issue(self, key):
        if not (ISSUE_KEY_RE.fullmatch(str(key)) or ID_RE.fullmatch(str(key))):
            raise CollectorError("an unusable Linear issue key")
        i = self.gql(ISSUE_QUERY, {"id": key}).get("issue")
        try:
            out = {"id": i["id"], "key": i["identifier"], "updated_at": i["updatedAt"], "state_id": i["state"]["id"],
                   "state_type": i["state"]["type"], "team_id": (i.get("team") or {}).get("id"),
                   "project_id": (i.get("project") or {}).get("id")}
        except (KeyError, TypeError):
            raise CollectorError("Linear issue: not found or an unexpected shape")
        if not all(isinstance(out[k], str) and out[k] for k in ("id", "key", "updated_at", "state_id", "state_type")):
            raise CollectorError("Linear issue: unexpected values")
        return out

    def requirements(self, key):
        """READ-ONLY: the ticket's current definition (title, description, every comment) for the worker, which runs
        without MCP. The comments are read page by page with the connection's own cursor until the service says there
        is no next page, in the order the service returns them. A page that fails, is malformed, or a cursor that does
        not advance is an error, never a silent cut; no text is shortened. Every later page must answer for the very
        same issue, team, project and version (`updatedAt`) as the first: a page that differs is an observed change of
        scope or of the ticket itself, and requirements are never combined across it. This read is not write permission
        and returns no state or write handle."""
        if not ISSUE_KEY_RE.match(str(key)):
            raise CollectorError("an unusable Linear issue key")
        out, cursor, seen, first = None, None, set(), None
        while True:
            i = self.gql(REQUIREMENTS_QUERY, {"id": key, "after": cursor}).get("issue")
            try:
                block = i["comments"]
                page = [{"id": c["id"], "body": c.get("body") or "", "created_at": c["createdAt"]}
                        for c in block["nodes"]]
                more, cursor = block["pageInfo"]["hasNextPage"], block["pageInfo"].get("endCursor")
                here = (i["id"], i["identifier"], i["updatedAt"], (i.get("team") or {}).get("id"),
                        (i.get("project") or {}).get("id"))
                if out is None:
                    first = here
                    out = {"key": i["identifier"], "title": i["title"], "description": i.get("description") or "",
                           "updated_at": i["updatedAt"], "team_id": here[3], "project_id": here[4], "comments": []}
                elif here != first:
                    raise CollectorError("Linear issue: a later comments page answers for a different issue, team, "
                                         "project or version; not combining them")
            except (KeyError, TypeError, AttributeError):
                raise CollectorError("Linear issue: not found or an unexpected shape")
            if not all(isinstance(c["id"], str) and isinstance(c["body"], str) and isinstance(c["created_at"], str)
                       for c in page):
                raise CollectorError("Linear issue: unexpected values")
            out["comments"] += page
            if more is False:
                break
            if more is not True or not (isinstance(cursor, str) and OPAQUE_RE.match(cursor)):
                raise CollectorError("Linear issue: an unexpected comments page shape")
            if cursor in seen:
                raise CollectorError("Linear issue: the comments cursor did not advance; not guessing")
            seen.add(cursor)
        if (not all(isinstance(out[k], str) and out[k] for k in ("key", "title", "updated_at"))
                or not (isinstance(first[0], str) and first[0]) or not isinstance(out["description"], str)):
            raise CollectorError("Linear issue: unexpected values")
        out["title"], out["description"] = text(out["title"], None), text(out["description"], None)
        for c in out["comments"]:
            c["body"] = text(c["body"], None)
        return out

    def set_state(self, issue_id, state_id):
        """The one write. Returns what the service answered; the caller reads the issue back."""
        if not (ID_RE.match(str(issue_id)) and ID_RE.match(str(state_id))):
            raise CollectorError("an unusable Linear id")
        u = self.gql(ISSUE_UPDATE, {"id": issue_id, "stateId": state_id}).get("issueUpdate")
        if not isinstance(u, dict) or u.get("success") is not True:
            return {"ok": False}
        i = u.get("issue") or {}
        return {"ok": True, "updated_at": i.get("updatedAt"), "state_id": (i.get("state") or {}).get("id")}

    def team_connection(self, team_id, field, selection):
        if not ID_RE.fullmatch(str(team_id)) or field not in ("states", "gitAutomationStates"):
            raise CollectorError("an unusable Linear team connection")
        query = ("query($id:String!,$after:String){team(id:$id){" + field +
                 "(first:100,after:$after){nodes{" + selection + "}pageInfo{hasNextPage endCursor}}}}")
        out, after, seen = [], None, set()
        while True:
            try:
                block = self.gql(query, {"id": team_id, "after": after})["team"][field]
                if not isinstance(block["nodes"], list) or not all(isinstance(r, dict) for r in block["nodes"]):
                    raise CollectorError("Linear team connection: unexpected rows")
                out += block["nodes"]
                more, after = block["pageInfo"]["hasNextPage"], block["pageInfo"].get("endCursor")
            except (KeyError, TypeError):
                raise CollectorError("Linear team connection: unexpected shape")
            if more is False:
                return out
            if more is not True or not isinstance(after, str) or not OPAQUE_RE.fullmatch(after) or after in seen:
                raise CollectorError("Linear team connection: incomplete pagination")
            seen.add(after)

    def completed_state(self, team_id, state_id):
        # Team.states is effective membership, including valid inherited states.
        states = self.team_connection(team_id, "states", "id type")
        return any(s.get("id") == state_id and s.get("type") == "completed" for s in states)

    def automation(self, team_id):
        return self.team_connection(team_id, "gitAutomationStates", "event targetBranch{branchPattern isRegex} state{id type}")

    def project_issues(self, project_id, team_id):
        if not all(ID_RE.fullmatch(str(x)) for x in (project_id, team_id)):
            raise CollectorError("an unusable Linear project id")
        query = ("query($id:String!,$team:String!,$after:String){project(id:$id){id issues(first:100,after:$after,"
                 "includeArchived:true,filter:{team:{id:{eq:$team}}})"
                 "{nodes{id identifier title description archivedAt state{type} team{id} project{id}}"
                 "pageInfo{hasNextPage endCursor}}}}")
        out, after, seen = [], None, set()
        while True:
            p = self.gql(query, {"id": project_id, "team": team_id, "after": after}).get("project")
            try:
                if p["id"] != project_id:
                    raise CollectorError("Linear returned another project")
                block = p["issues"]
                for i in block["nodes"]:
                    if not all(isinstance(i[k], str) for k in ("id", "identifier", "title")):
                        raise CollectorError("Linear project issues: unexpected values")
                    if not all(isinstance((i.get(k) or {}).get("id"), str) for k in ("team", "project")):
                        raise CollectorError("Linear project issues: missing destination identity")
                    out.append(i)
                more, after = block["pageInfo"]["hasNextPage"], block["pageInfo"].get("endCursor")
            except (KeyError, TypeError):
                raise CollectorError("Linear project issues: incomplete listing")
            if more is False:
                return out
            if more is not True or not isinstance(after, str) or not OPAQUE_RE.fullmatch(after) or after in seen:
                raise CollectorError("Linear project issues: incomplete pagination")
            seen.add(after)

    def create_issue(self, issue_id, team, project, title, body):
        if not all(ID_RE.fullmatch(str(x)) for x in (issue_id, team, project)):
            raise CollectorError("an unusable Linear issue creation id")
        query = "mutation($input:IssueCreateInput!){issueCreate(input:$input){success issue{id identifier}}}"
        result = self.gql(query, {"input": {"id": issue_id, "teamId": team, "projectId": project,
                                          "title": title, "description": body}}).get("issueCreate")
        return {"ok": isinstance(result, dict) and result.get("success") is True}
