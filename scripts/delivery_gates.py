#!/usr/bin/env python3
"""Pure merge and completion gates of the headless delivery runner. Python 3.9, standard library only.

No I/O and no state: every function takes facts that the adapter read from the SERVICE (never a worker report, a
ledger marker or a policy label) and returns `(problems, pending)`. A problem holds now with a concrete reason; a
pending item is only waiting for something outside the runner (a check still running, a review not yet at the
head) and is polled in code. Nothing here creates authority: the scope record, the expected values and the
service facts are inputs, and an empty required list never means "satisfied" for a gate that must have one."""
import re

# Protection and infrastructure definitions: always outside routine delivery (CODEOWNERS, every `.github/` file except a
# plain workflow definition, Terraform code, variables and state).
PROTECTED_RE = re.compile(r"(?:^|/)(?:\.github/(?!workflows/[^/]+\.ya?ml$)|CODEOWNERS$)|\.tfvars?$|\.tf$|\.tfstate(?:\.backup)?$",
                          re.I)
# A feature may legitimately change a CI workflow definition or authentication source, but only when its goals name the
# path AND a risk review of the final head is recorded: such a path is "review", never silently routine, never blocked.
CI_RE = re.compile(r"(?:^|/)\.github/workflows/[^/]+\.ya?ml$", re.I)
RISK_RE = re.compile(r"(?:^|/)(?:auth|authn|authz|oauth|security|crypto|iam|permissions?|sessions?|tokens?|credentials?|"
                     r"passwords?)(?:[._-][^/]*)?(?:/|$)", re.I)
MERGEABLE_OK = ("clean", "has_hooks")


def same(x, y):
    return bool(x) and bool(y) and str(x).lower() == str(y).lower()


def check_problems(required, runs, head):
    """Every required `(name, app)` must have a COMPLETED, successful run at `head` reported by the EXPECTED app. A
    run from another app, a missing run, a skipped or failed run is a problem; a run still going is pending."""
    why, wait = [], []
    if not required:
        return ["the profile names no required hosted check for this gate"], wait
    for name, app in required:
        rows = [r for r in runs if r.get("name") == name]
        if not rows:
            wait.append(f"required check '{name}' is missing; waiting for the service to publish it")
            continue
        right = [r for r in rows if r.get("app") == app]
        if not right:
            why.append(f"check '{name}' was reported by another source than the expected app '{app}'")
            continue
        if len(right) > 1 and any(type(r.get("id")) is not int for r in right):
            why.append(f"check '{name}' has ambiguous reruns without service identifiers")
            continue
        last = max(right, key=lambda r: r.get("id") or 0)
        if last.get("head_sha") and not same(last["head_sha"], head):
            why.append(f"check '{name}' ran on another commit than the head")
        elif last.get("status") != "completed":
            wait.append(f"check '{name}' is still {last.get('status') or 'unknown'}")
        elif last.get("conclusion") != "success":
            why.append(f"check '{name}' concluded {last.get('conclusion') or 'unknown'}, not success")
    return why, wait


def qualifies(r):
    """A completed review that can be proof: native approval or explicitly observed provider completion; never a skipped,
    errored, empty or dismissed one."""
    # Review prose may discuss rate limiting or errors in the FEATURE. It is not a provider status field.
    return r.get("state") == "APPROVED" or (r.get("state") == "COMMENTED" and r.get("completed_review") is True)


def code_review_completed(runs, head):
    """CodeRabbit publishes clean, zero-comment reviews as a native check without a GitHub review object."""
    rows = [r for r in runs if r.get("name") == "CodeRabbit" and r.get("app") == "coderabbitai"]
    if not rows or any(type(r.get("id")) is not int or r["id"] <= 0 for r in rows):
        return False
    latest = max(rows, key=lambda r: r["id"])
    return (same(latest.get("head_sha"), head) and latest.get("title") == "Finished"
            and latest.get("status") == "completed" and latest.get("conclusion") == "success")


def review_problems(reviews, head, required, is_ancestor, checks=()):
    """Each required reviewer needs a completed review of the FINAL head. An older review is stale (pending: the
    reviewer may still come). An incremental review counts only with a whole-range baseline review and an
    unbroken chain of ancestors up to the head."""
    why, wait = [], []
    if not required:
        return ["the profile names no required reviewer"], wait
    for who in required:
        mine = sorted([r for r in reviews if str(r.get("login", "")).lower() == who.lower()],
                      key=lambda r: (r.get("time") or "", r.get("id") or 0))
        if mine and mine[-1].get("state") == "CHANGES_REQUESTED":
            why.append(f"{who} requested changes")
            continue
        if who.lower() == "coderabbitai[bot]":
            if mine and same(mine[-1].get("commit"), head) and mine[-1].get("state") not in ("APPROVED", "COMMENTED"):
                why.append(f"the latest review of this head by {who} is not active completed review proof")
            elif (not any(r.get("name") == "CodeRabbit" and r.get("app") == "coderabbitai" for r in checks)
                  and any(r.get("name") == "CodeRabbit" and r.get("app") == "status" and r.get("status") == "completed"
                          for r in checks)):
                why.append("CodeRabbit's legacy commit status cannot prove review completion; enable "
                           "reviews.review_progress to publish the required native CodeRabbit check run")
            elif not code_review_completed(checks, head):
                wait.append(f"no completed native review by {who} of this head yet")
            continue
        if not mine:
            wait.append(f"no review by {who} yet")
            continue
        good = [r for r in mine if qualifies(r)]
        if not good:
            why.append(f"the reviews by {who} are skipped, errored or empty, which is not review proof")
            continue
        if not same(good[-1].get("commit"), head):
            wait.append(f"the latest completed review by {who} is of an older head (stale)")
            continue
        if mine[-1] is not good[-1] and same(mine[-1].get("commit"), head):
            why.append(f"the latest review of this head by {who} was skipped or errored")
            continue
        # Native final-head completion and the ledger's explicit range chain are checked separately.
        # Commit ancestry alone does not prove what an incremental reviewer inspected.
    return why, wait


def human_problems(reviews, head, approvers, author, is_ancestor):
    """The mandated human approval. An approval stands while the service still reports it APPROVED and its commit is
    the head or an ancestor of it: an ordinary fix pushed after the approval needs no new approval, and a repository
    that dismisses stale approvals is enforced by the server, not here. Empty `approvers` means none is mandated."""
    if not approvers:
        return [], []
    latest = {}
    for r in reviews:
        if r.get("type") == "User" and r.get("state") in ("APPROVED", "CHANGES_REQUESTED", "DISMISSED"):
            latest[str(r.get("login", "")).lower()] = r
    blocking = sorted(k for k, r in latest.items() if r["state"] == "CHANGES_REQUESTED")
    if blocking:
        return ["a human reviewer requested changes"], []
    for who in approvers:
        r = latest.get(who.lower())
        if (r and r["state"] == "APPROVED" and who.lower() != str(author or "").lower()
                and (same(r.get("commit"), head) or is_ancestor(r["commit"], head))):
            return [], []
    return ["the mandated human approval is missing"], []


def thread_problems(threads):
    open_ = [t for t in threads if not t.get("resolved")]
    return ([f"{len(open_)} review conversation(s) have no recorded disposition (resolved)"] if open_ else []), []


def enforcement_problems(enf, repo):
    """Server-side rules the merge relies on. The expected-head `sha` of the merge call does NOT stop the BASE from
    moving, so the server must enforce up-to-date (strict) required checks or a merge queue. Squash and rebase are
    not supported (completion needs the fix commits to be ancestors of the integration branch)."""
    why = []
    if not enf.get("seen"):
        why.append("the server-side branch rules and protection could not be read, so strict enforcement is unverified")
    elif not enf.get("strict"):
        why.append("no verified server-side strict up-to-date required checks on the base branch")
    if not enf.get("applies"):
        why.append("strict protection is not verified to apply without bypass to this actor")
    if enf.get("queue"):
        why.append("the branch requires a merge queue; the supported controller path uses ordinary merge commits")
    if enf.get("linear_history"):
        why.append("the base branch requires linear history: only ordinary merge commits are supported (no squash or rebase)")
    if enf.get("merge_methods") is not None and "merge" not in enf["merge_methods"]:
        why.append("the repository rules do not allow ordinary merge commits (squash or rebase is not supported)")
    if not repo.get("allow_merge_commit"):
        why.append("the repository does not allow merge commits (squash or rebase is not supported)")
    return why, []


def path_class(path, secret_re):
    """'blocked' (a real secret file, a protection or infrastructure definition), 'review' (a CI workflow or an
    authentication, session or token source path: legitimate feature work that needs a risk review) or 'routine'."""
    if secret_re.search(path) or PROTECTED_RE.search(path):
        return "blocked"
    return "review" if CI_RE.search(path) or RISK_RE.search(path) else "routine"


def is_covered(path, covered):
    """True when the feature's goals name the path (an entry ending in '/' names a folder)."""
    return any(path == c or (c.endswith("/") and path.startswith(c)) for c in covered or ())


def path_problems(files, secret_re, covered=(), risk_reviewed=False):
    """Changed paths against the routine authorization. Secrets, protection and infrastructure definitions are always
    a problem. A CI workflow or authentication source path is allowed only when the goals name it (`covered`) AND the
    risk review of the final head is recorded (`risk_reviewed`, a fact the caller read from the review record, never a
    model's marker); otherwise it is a problem that names the missing condition."""
    classes = {f: path_class(f, secret_re) for f in files}
    blocked = sorted(f for f, c in classes.items() if c == "blocked")
    review = sorted(f for f, c in classes.items() if c == "review")
    uncovered = [f for f in review if not is_covered(f, covered)]
    why = []
    if blocked:
        why.append(f"the change touches {len(blocked)} path(s) outside the routine authorization (secret files, "
                   f"protection definitions, infrastructure)")
    if uncovered:
        why.append(f"the change touches {len(uncovered)} CI or authentication path(s) that no goal of the feature names")
    elif review and not risk_reviewed:
        why.append(f"the change touches {len(review)} CI or authentication path(s) that need a recorded risk review "
                   f"of the final head")
    return why, []


# Publication gates (pure). Linear (https://linear.app/docs/github) closes or advances a ticket when a pull request that
# mentions it is merged after one of these words: close(s/d/ing), fix(es/ed/ing), resolve(s/d/ing), complete(s/d/ing).
# `refs`, `references`, `part of`, `contributes to` (and `related to`) apply no merge status. The same words next to a
# GitHub issue number (`#12`, `owner/repo#12`) or an issue URL are GitHub's own closing keywords. A word that is not
# directly followed by a reference is plain prose and is not a link, so it is not matched.
CLOSING_WORD = (r"(?<![A-Za-z0-9_])(?:close[sd]?|closing|fix(?:e[sd]|ing)?|resolv(?:e[sd]?|ing)|complet(?:e[sd]?|ing)|implement(?:s|ed|ing)?|linear\s+issue)"
                r"(?![A-Za-z0-9_])[\s:,(\[-]*")
CLOSING_RE = re.compile(CLOSING_WORD + r"(?:https?://\S+|(?:[A-Za-z0-9._-]+/[A-Za-z0-9._-]+)?#[0-9]+|(?-i:[A-Z][A-Z0-9]*-[0-9]+))",
                        re.I)
PROTECTED_BRANCHES = frozenset(("main", "master", "dev", "develop", "development", "trunk", "default", "staging",
                                "stage", "production", "prod", "head"))
PROTECTED_PREFIXES = ("release/", "releases/", "hotfix/", "refs/")


def closing_problems(texts, ticket):
    """`texts` is {label: text}: every title, body or commit message the controller is about to publish. A closing
    keyword next to a ticket or issue reference (the feature's own key in any letter case included) is a problem
    (rejected, never edited out); the text is not echoed."""
    own = re.compile(CLOSING_WORD + re.escape(ticket), re.I)
    return [f"{label} has a closing keyword next to a ticket or issue reference; only a non-closing reference "
            "('Refs <KEY>', 'Part of <KEY>') may be published"
            for label, t in texts.items() if CLOSING_RE.search(t or "") or own.search(t or "")]


def live_text_problems(title, body, ticket):
    """The same audit for the title and body the SERVICE shows NOW (never the text the controller asked for): owners
    and bots may edit a pull request, but a closing keyword next to a ticket or issue reference that appeared later
    is a problem before the pull request is adopted, marked ready or merged. A body edited in any other way is not."""
    return closing_problems({"the live pull request title": title, "the live pull request body": body}, ticket)


def ref_line(ticket):
    """The one non-closing reference line every pull request of the feature carries."""
    return f"Refs {ticket}"


def has_ref(ticket, body):
    return any(ln.strip().lower() == ref_line(ticket).lower() for ln in (body or "").splitlines())


def key_in(ticket, name):
    """True when the ticket key stands in `name` as a whole key (acme-1 in feat/acme-1-x, not in acme-12)."""
    return bool(re.search(r"(?<![a-z0-9])" + re.escape(ticket.lower()) + r"(?![0-9])", (name or "").lower()))


def branch_problems(branch, ticket, base, default):
    """Why `branch` is not an OWNED feature branch of `ticket`: never the base, the default or a protected-looking
    branch, and the ticket key must be in the name (the ledger links by it; it is never stripped or renamed away)."""
    low = (branch or "").lower()
    if not low:
        return ["the checkout is not on a branch"]
    why = []
    if low in PROTECTED_BRANCHES or low.startswith(PROTECTED_PREFIXES):
        why.append("the branch name is a protected-looking branch")
    for other, label in ((base, "base"), (default, "default")):
        if other and low == other.lower():
            why.append(f"the branch is the {label} branch")
    if not key_in(ticket, low):
        why.append(f"the branch name does not carry the ticket key {ticket}, so it is not this feature's own branch")
    return why


def mergeable_problems(pr):
    state = pr.get("mergeable_state")
    if state in MERGEABLE_OK:
        return [], []
    if state in (None, "unknown"):
        return [], ["the service has not computed whether the pull request is mergeable"]
    return [f"the service reports the pull request as '{state}', not clean (for example behind its base, blocked or "
            f"conflicting)"], []


def intake_problems(plan, existing):
    if not isinstance(plan, dict) or set(plan) != {"brief", "workflow", "questions", "features"}:
        return ["the shaping result has an unsupported contract"]
    if not all(isinstance(plan[k], str) and plan[k].strip() for k in ("brief", "workflow")):
        return ["the source needs a concrete brief and workflow"]
    if not isinstance(plan["questions"], list) or not all(isinstance(q, str) for q in plan["questions"]):
        return ["invalid source clarification contract"]
    if plan["questions"]:
        return ["source clarification needed: " + q for q in plan["questions"]]
    features = plan["features"]
    if not isinstance(features, list) or not features:
        return ["no feature outcomes were identified"]
    if len(features) > 999:
        return ["a canonical batch supports at most 999 features; split this source into smaller feature batches"]
    ids, titles, mapped = set(), set(), set()
    for f in features:
        if (not isinstance(f, dict) or set(f) != {"id", "title", "description", "depends", "existing"}
                or not isinstance(f["id"], str) or not re.fullmatch(r"T[1-9][0-9]{0,2}", f["id"])
                or not all(isinstance(f[k], str) and f[k].strip() for k in ("title", "description"))
                or "done when" not in f["description"].lower()
                or not isinstance(f["depends"], list) or not all(isinstance(x, str) for x in f["depends"])
                or (f["existing"] is not None and (not isinstance(f["existing"], str) or f["existing"] not in existing))):
            return ["a feature lacks an outcome, acceptance, valid dependencies or a verified existing issue"]
        if f["id"] in ids or f["title"].casefold() in titles or (f["existing"] and f["existing"] in mapped):
            return ["duplicate feature or existing-issue mapping"]
        ids.add(f["id"])
        titles.add(f["title"].casefold())
        if f["existing"]:
            mapped.add(f["existing"])
    graph = {f["id"]: f["depends"] for f in features}
    if any(x not in ids or x == fid for fid, deps in graph.items() for x in deps):
        return ["missing or self-referential feature prerequisite"]
    ready = set()
    while len(ready) < len(ids):
        new = {fid for fid, deps in graph.items() if set(deps) <= ready} - ready
        if not new:
            return ["feature dependency cycle"]
        ready |= new
    return []
