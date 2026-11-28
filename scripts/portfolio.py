#!/usr/bin/env python3
"""Product record for the fahmad-pipeline (idea or unfinished product -> brief -> milestone -> tickets).

State root: $FAHMAD_PORTFOLIO_STATE, else ~/.fahmad-pipeline/products. Per product: <root>/<product>/ with
product.json (the only state the tool trusts), product.md (regenerated for humans), briefs/, milestones/,
evidence/, inputs/, context/. Standard library only, Python 3.9 compatible. No network, no git.

Package 1a: record, session binding, paths, context, brief, batch, coverage, clarity, creation intent,
destination, batch approval. Package 1b: journal, lock, reconciliation, safe updates. Package 1c: findings,
ticket/head/checks progress, acceptance states, state, blockers and attempts, next, runs, status. Each command is
a `cmd_<name>` function listed in WRITERS (changes the record) or READERS (reads only).

Every refusal prints "REFUSED: <why>" and exits 3. "UNRESOLVED: <why>" exits 4 (used by reconcile).
Argparse usage errors exit 2.
"""
import argparse
import contextlib
import copy
import errno
import hashlib
import json
import os
import re
import secrets
import shutil
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

EXIT_REFUSED = 3
EXIT_UNRESOLVED = 4
PRODUCT_RE = re.compile(r"^[a-z0-9][a-z0-9-]{1,40}$")
MILESTONE_RE = re.compile(r"^M[0-9]{1,3}$")
DRAFT_RE = re.compile(r"^T[0-9]{1,3}$")
STEP_RE = re.compile(r"^S[0-9]{1,3}$")
ISSUE_RE = re.compile(r"^[A-Z][A-Z0-9]*-[0-9]+$")
SESSION_RE = re.compile(r"^[A-Za-z0-9._-]{1,100}$")
LABEL_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,60}$")
RESERVED_PRODUCTS = {"sessions"}
DRAFT_TYPES = ("outcome", "enabler", "investigation")
COVERS = ("ticket", "issue", "existing")
DEST_FIELDS = ("repo_remote", "linear_team_id", "project_id", "repo_how", "project_how")
NOOP = "noop"  # a writer returns this to skip the audit entry and the save
LOCK_WAIT_SECONDS = 30  # how long a command waits for another portfolio.py command before refusing
REPLACE_WAIT_SECONDS = 5  # how long a file replacement is retried while another program holds the target
RETRY_SLEEP_SECONDS = 0.05


class Refused(Exception):
    pass


class Unresolved(Exception):
    pass


def now():
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


# ------------------------------------------------------------------ paths and roots

def state_root():
    env = os.environ.get("FAHMAD_PORTFOLIO_STATE")
    return Path(env) if env else Path.home() / ".fahmad-pipeline" / "products"


def ledger_root():
    env = os.environ.get("FAHMAD_PIPELINE_STATE")
    return Path(env) if env else Path.home() / ".fahmad-pipeline" / "state"


def real(p):
    return os.path.realpath(str(p))


def is_inside(child, parent):
    """True when the (already resolved) child is the parent or lies below it."""
    c, p = os.path.normcase(str(child)), os.path.normcase(str(parent))
    try:
        return os.path.commonpath([c, p]) == p
    except ValueError:
        return False


def check_root():
    if is_inside(real(state_root()), real(ledger_root())):
        raise Refused("the portfolio state root is, or is inside, the ledger state root "
                      f"({ledger_root()}); set FAHMAD_PORTFOLIO_STATE to a different folder")
    if is_inside(real(ledger_root()), real(state_root())):
        raise Refused(f"the ledger state root ({ledger_root()}) is inside the portfolio state root "
                      f"({state_root()}); set FAHMAD_PIPELINE_STATE or FAHMAD_PORTFOLIO_STATE to separate folders")


def product_dir(product):
    if not PRODUCT_RE.fullmatch(product) or product in RESERVED_PRODUCTS:
        raise Refused(f"invalid product id '{product}'")
    root = real(state_root())
    d = os.path.join(root, product)
    if os.path.lexists(d) and os.path.normcase(real(d)) != os.path.normcase(d):
        raise Refused(f"product folder {d} resolves elsewhere; refusing to use it")
    return Path(d)


def resolve_in(pdir, raw, what="path"):
    """Resolve a path (relative paths are taken from the product folder) and require it inside the product."""
    p = Path(raw)
    if not p.is_absolute():
        p = pdir / p
    r = real(p)
    if not is_inside(r, real(pdir)):
        raise Refused(f"{what} {raw} is outside the product folder")
    return Path(r)


def need_milestone(m):
    if not MILESTONE_RE.fullmatch(m):
        raise Refused(f"invalid milestone id '{m}' (expected M<n>)")
    return m


def need_name(value, flag):
    if not (value or "").strip():
        raise Refused(f"{flag} needs a non-empty name")
    return value.strip()


# ---------------------------------------------------------------------- hashing

def sha_bytes(b):
    return hashlib.sha256(b.replace(b"\r\n", b"\n")).hexdigest()


def file_sha(p):
    return sha_bytes(Path(p).read_bytes())


# ------------------------------------------------------------------ persistence

def lock_path(product=None, kind="record"):
    """The lock file for a product's record (a product id), or for the mechanisms registry (no argument).
    `kind` names another per-product lock, such as the headless runner's one-live-writer lock ("run").

    Lock files live in <state root>/.locks/, are never removed, and must not lead outside the state root.
    A product id cannot contain '.', so the two kinds of name never collide."""
    root = real(state_root())
    base = Path(root) / ".locks"
    f = base / (f"{product}.{kind}.lock" if product else "mechanisms.registry.lock")
    if not (is_inside(real(base), root) and is_inside(real(f), real(base))):
        raise Refused(f"the lock folder {base} resolves outside the state root; refusing to use it")
    return f


def _try_lock(fd):
    """Take the exclusive lock without waiting. True when taken, False when another process holds it."""
    if os.name == "nt":
        import msvcrt  # Windows only; unverified until CI's windows-latest job runs
        try:
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_NBLCK, 1)  # one byte, which may lie past the end of the file
        except OSError as e:
            if e.errno in (errno.EACCES, getattr(errno, "EDEADLOCK", 36)):
                return False
            raise
        return True
    import fcntl
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        return False
    return True


def _unlock(fd):
    try:
        if os.name == "nt":
            import msvcrt  # unverified until CI's windows-latest job runs
            os.lseek(fd, 0, 0)
            msvcrt.locking(fd, msvcrt.LK_UNLCK, 1)
        else:
            import fcntl
            fcntl.flock(fd, fcntl.LOCK_UN)
    except OSError:
        pass  # closing the descriptor releases the lock anyway


@contextlib.contextmanager
def file_lock(path, what=None, wait=None):
    """Hold an exclusive lock on `path` for the block, waiting up to `wait` (default LOCK_WAIT_SECONDS) for another command."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(path), os.O_RDWR | os.O_CREAT | getattr(os, "O_BINARY", 0), 0o666)
    locked = False
    try:
        deadline = time.monotonic() + (LOCK_WAIT_SECONDS if wait is None else wait)
        while not _try_lock(fd):
            if time.monotonic() >= deadline:
                raise Refused(f"{what or path.name} is busy (another portfolio.py command holds it); try again")
            time.sleep(RETRY_SLEEP_SECONDS)
        locked = True
        yield
    finally:
        if locked:
            _unlock(fd)
        os.close(fd)


def write_text(path, text):
    """Write the file by replacement. The temporary file is created exclusively, so a planted link is never
    written through; the replacement is retried while another program (a reader, an editor, antivirus) holds
    the target, which Windows reports as PermissionError."""
    tmp = path.with_name(path.name + ".tmp")
    if os.path.lexists(tmp):
        try:
            os.remove(tmp)
        except OSError:
            raise Refused(f"could not clear the temporary file {tmp.name}")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(text)
    deadline = time.monotonic() + REPLACE_WAIT_SECONDS
    while True:
        try:
            os.replace(tmp, path)
            return
        except PermissionError:
            if time.monotonic() >= deadline:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise Refused(f"could not replace {path.name}; another program holds it open")
            time.sleep(RETRY_SLEEP_SECONDS)


def record_file(pdir):
    """The product record, resolved inside the product folder (a linked product.json is refused)."""
    f = resolve_in(pdir, pdir / "product.json", "product record")
    if not f.is_file():
        raise Refused(f"product {pdir.name} is not initialised (run init first)")
    return f


def load(pdir):
    f = record_file(pdir)
    try:
        data = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        raise Refused(f"{f} is not valid JSON")
    return data


def save(pdir, data):
    write_text(pdir / "product.json", json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    write_text(pdir / "product.md", render_summary(pdir, data))


def audit(data, command, args):
    data["audit"].append({"time": now(), "command": command, "args": args})


def vars_of(a):
    """The arguments as kept in the audit: no raw inputs text, and no credentials in a repository URL."""
    values = {k: v for k, v in vars(a).items() if k not in ("func", "cmd")}
    if "inputs" in values:
        values["inputs_sha256"] = hashlib.sha256(values.pop("inputs").encode("utf-8")).hexdigest()
    if "repo_remote" in values:
        try:
            values["repo_remote"] = norm_remote(values["repo_remote"])
        except Refused:
            values["repo_remote"] = "(not a recognisable remote URL; not stored)"
    return values


def ms(data, m):
    """The writable record for milestone m."""
    return data.setdefault("milestones", {}).setdefault(m, {})


def ms_get(data, m, key, default=None):
    return ((data.get("milestones") or {}).get(m) or {}).get(key, default)


# -------------------------------------------------------------------- rendering

def milestone_ids(pdir, data):
    ids = set((data.get("milestones") or {}).keys())
    base = pdir / "milestones"
    if base.is_dir():
        ids.update(n for n in os.listdir(base) if MILESTONE_RE.fullmatch(n) and (base / n / "batch.json").is_file())
    return sorted(ids, key=lambda x: int(x[1:]))


def journal_counts(data):
    counts = {"planned": 0, "pending": 0, "done": 0, "unknown": 0}
    for e in (data.get("journal") or {}).values():
        if e.get("state") in counts:
            counts[e["state"]] += 1
    return counts


def next_text(pdir, data):
    """The four lines of `next`, for product.md. Saving the record must never fail because of this."""
    try:
        return "\n".join(compute_next(pdir, data))
    except Exception as e:  # noqa: BLE001
        return f"not available: {type(e).__name__}: {e}"


def dest_text(dest):
    if not dest:
        return "not recorded"
    return (f"repository {dest['repo_remote']} ({dest['repo_how']}); Linear team {dest['linear_team_id']}, "
            f"project {dest['project_id']} ({dest['project_how']})")


def render_summary(pdir, data):
    lines = [f"# {data['name']} ({data['product']})", "",
             "Generated from product.json. Edit nothing here; use portfolio.py.", "",
             f"- Client: {data.get('client') or 'none'}",
             f"- Destination: {dest_text(data.get('destination'))}"]
    briefs = data.get("briefs") or []
    lines.append("- Briefs: " + ("; ".join(
        f"v{b['version']} " + (f"approved by {b['approval']['approved_by']}" if b.get("approval") else "not approved")
        for b in briefs) or "none"))
    parts = []
    for m in milestone_ids(pdir, data):
        try:
            n = len(json.loads((pdir / "milestones" / m / "batch.json").read_text(encoding="utf-8"))["drafts"])
            desc = f"{n} drafts"
        except (OSError, ValueError, KeyError, TypeError):
            desc = "no readable batch"
        if ms_get(data, m, "approval"):
            desc += ", batch approved"
        parts.append(f"{m} ({desc})")
    lines.append("- Milestones: " + ("; ".join(parts) or "none"))
    c = journal_counts(data)
    lines.append("- Journal: " + ", ".join(f"{k} {v}" for k, v in c.items()))
    lines += ["", "## Next", "", next_text(pdir, data), ""]
    return "\n".join(lines)


def cell(x):
    return (str(x) if x not in (None, "") else "-").replace("|", "/").replace("\n", " ")


# --------------------------------------------------------------------- sessions

def session_file(sid):
    if not SESSION_RE.fullmatch(sid):
        raise Refused(f"invalid session id '{sid}'")
    return Path(real(state_root())) / "sessions" / f"{sid}.json"


def effective_session(a):
    """--session if given, else CLAUDE_CODE_SESSION_ID when it is a usable id, else None."""
    sid = getattr(a, "session", None)
    if sid:
        return sid
    env = os.environ.get("CLAUDE_CODE_SESSION_ID", "")
    return env if SESSION_RE.fullmatch(env) else None


def read_binding(f):
    """The product a binding file names. A file that cannot be read, or is half written, is refused."""
    try:
        return json.loads(f.read_text(encoding="utf-8"))["product"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused(f"session file {f} is unreadable")


def session_bound(sid):
    f = session_file(sid)
    if not f.is_file():
        return None
    return read_binding(f)


def check_session(a, product):
    sid = effective_session(a)
    if sid:
        bound = session_bound(sid)
        if bound and bound != product:
            raise Refused(f"session {sid} is bound to {bound}; use a fresh worker or a new session")


def cmd_bind(a, pdir, data):
    sid = effective_session(a)
    if not sid:
        raise Refused("bind needs --session (or CLAUDE_CODE_SESSION_ID in the environment)")
    cur = session_bound(sid)
    if cur == a.product:
        print(f"session {sid} is already bound to {a.product}")
        return NOOP
    if cur:
        raise Refused(f"session {sid} is bound to {cur}; use a fresh worker or a new session")
    f = session_file(sid)
    f.parent.mkdir(parents=True, exist_ok=True)
    try:  # exclusive: a binding made since the check above is never replaced
        if os.path.lexists(f):  # a file or a link, even a dangling one; Windows would follow it and create its target
            raise FileExistsError(str(f))
        fd = os.open(str(f), os.O_CREAT | os.O_EXCL | os.O_WRONLY | getattr(os, "O_BINARY", 0), 0o600)
    except FileExistsError:
        cur = read_binding(f)
        if cur == a.product:
            print(f"session {sid} is already bound to {a.product}")
            return NOOP
        raise Refused(f"session {sid} is bound to {cur}; use a fresh worker or a new session")
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps({"product": a.product, "time": now()}) + "\n")
    print(f"session {sid} bound to {a.product}")
    return None


def cmd_bound(a):
    sid = effective_session(a)
    if not sid:
        raise Refused("bound needs --session (or CLAUDE_CODE_SESSION_ID in the environment)")
    print(session_bound(sid) or "none")


# ------------------------------------------------------------- init, paths, context

def cmd_init(a):
    pdir = product_dir(a.product)
    if os.path.lexists(pdir):
        raise Refused(f"product {a.product} already exists at {pdir}")
    check_session(a, a.product)
    for sub in ("briefs", "milestones", "evidence", "inputs", "context"):
        (pdir / sub).mkdir(parents=True)
    canary = "pf-canary-" + secrets.token_hex(6)
    data = {"product": a.product, "name": a.name, "client": a.client, "canary": canary, "created": now(),
            "briefs": [], "milestones": {}, "contexts": [], "journal": {}, "audit": []}
    audit(data, "init", vars_of(a))
    save(pdir, data)
    print(f"initialised {pdir}")
    print(f"canary: {canary}")


def cmd_check_path(a, pdir, data):
    print("INSIDE " + str(resolve_in(pdir, a.path)))


def latest_brief_record(data):
    briefs = data.get("briefs") or []
    approved = [b for b in briefs if b.get("approval")]
    return (approved or briefs or [None])[-1]


def cmd_context(a, pdir, data):
    base_real = real(pdir)
    found = set()

    def consider(full):
        r = real(full)
        if not is_inside(r, base_real):
            print(f"EXCLUDED (outside product): {os.path.abspath(full)}", file=sys.stderr)
        elif os.path.isfile(r):
            found.add(r)

    consider(pdir / "product.md")
    b = latest_brief_record(data)
    if b:
        consider(pdir / "briefs" / f"brief-v{b['version']}.md")
    for sub in ("milestones", "inputs", "evidence"):
        for cur, dirs, files in os.walk(str(pdir / sub)):
            for n in list(dirs):
                full = os.path.join(cur, n)
                if os.path.islink(full):
                    dirs.remove(n)
                    if not is_inside(real(full), base_real):
                        print(f"EXCLUDED (outside product): {os.path.abspath(full)}", file=sys.stderr)
            for n in files:
                consider(os.path.join(cur, n))
    for r in sorted(found):
        print(r)


def other_canaries(a):
    root = Path(real(state_root()))
    out = {}
    if root.is_dir():
        for n in sorted(os.listdir(root)):
            if n == a.product or n in RESERVED_PRODUCTS or not (root / n / "product.json").is_file():
                continue
            try:
                canary = json.loads((root / n / "product.json").read_text(encoding="utf-8")).get("canary")
            except (OSError, ValueError):
                continue
            if canary:
                out[n] = canary
    return out


def cmd_context_save(a, pdir, data):
    if not LABEL_RE.fullmatch(a.label):
        raise Refused(f"invalid label '{a.label}'")
    src = Path(a.file)  # may be outside the product: it is the skill's temp file; only the copy is kept
    if not src.is_file():
        raise Refused(f"context file not found: {a.file}")
    raw = src.read_bytes()
    for other, canary in other_canaries(a).items():
        if canary.encode("utf-8") in raw:
            raise Refused(f"the text contains the marker of product {other}; it must not reach this product's worker")
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    name, n = f"{a.label}-{stamp}.txt", 1
    while os.path.lexists(pdir / "context" / name):  # a dangling link is not free either
        n += 1
        name = f"{a.label}-{stamp}-{n}.txt"
    dest = resolve_in(pdir, pdir / "context" / name, "context destination")
    dest.write_bytes(raw)
    data.setdefault("contexts", []).append({"label": a.label, "file": f"context/{name}",
                                            "sha256": sha_bytes(raw), "time": now()})
    print(f"context saved: context/{name}")


# ------------------------------------------------------------------------ briefs

def brief_record(data, v):
    for b in data.get("briefs") or []:
        if b["version"] == v:
            return b
    return None


def brief_file(pdir, v):
    return pdir / "briefs" / f"brief-v{v}.md"


def brief_file_matches(pdir, rec):
    try:
        f = resolve_in(pdir, brief_file(pdir, rec["version"]))
        return f.is_file() and file_sha(f) == rec["sha256"]
    except Refused:
        return False


def brief_valid(pdir, data, v):
    """(True, '') when brief version v is approved and its file still matches its hash."""
    rec = brief_record(data, v) if isinstance(v, int) and not isinstance(v, bool) else None
    if not rec:
        return False, f"there is no brief v{v}"
    if not rec.get("approval"):
        return False, f"brief v{v} is not approved"
    if not brief_file_matches(pdir, rec):
        return False, f"brief v{v} no longer matches its recorded hash"
    return True, ""


def cmd_brief(a, pdir, data):
    src = resolve_in(pdir, a.file, "brief file")
    if not src.is_file():
        raise Refused(f"brief file not found: {a.file}")
    raw = src.read_bytes()
    sha = sha_bytes(raw)
    briefs = data["briefs"]
    if briefs and briefs[-1]["sha256"] == sha:
        raise Refused(f"same content as brief v{briefs[-1]['version']}; nothing new to record")
    n = len(briefs) + 1
    dest = resolve_in(pdir, brief_file(pdir, n), "brief destination")
    dest.write_bytes(raw)
    briefs.append({"version": n, "sha256": sha, "time": now()})
    print(f"brief v{n}")


def cmd_approve_brief(a, pdir, data):
    who = need_name(a.approved_by, "--approved-by")
    rec = brief_record(data, a.version)
    if not rec:
        raise Refused(f"there is no brief v{a.version}")
    if not brief_file_matches(pdir, rec):
        raise Refused(f"brief v{a.version} on disk no longer matches its recorded hash")
    rec["approval"] = {"approved_by": who, "time": now()}
    print(f"brief v{a.version} approved by {who}")


# ----------------------------------------------------------------------- batches

def load_batch(pdir, m):
    need_milestone(m)
    mdir = pdir / "milestones" / m
    f = resolve_in(pdir, mdir / "batch.json", "batch file")
    if not f.is_file():
        raise Refused(f"no batch.json for {m}")
    try:
        batch = json.loads(f.read_text(encoding="utf-8"))
    except ValueError:
        raise Refused(f"batch.json for {m} is not valid JSON")
    if not isinstance(batch, dict):
        raise Refused(f"batch.json for {m} must hold a JSON object")
    return mdir, batch


def draft_file(pdir, mdir, d):
    """The resolved draft file, or None when it is missing, not a file or outside the product."""
    f = d.get("file") if isinstance(d, dict) else None
    if not isinstance(f, str) or not f.strip():
        return None
    try:
        r = resolve_in(pdir, os.path.join(str(mdir), f))
    except Refused:
        return None
    return r if r.is_file() else None


def draft_sha(pdir, mdir, d):
    f = draft_file(pdir, mdir, d)
    return file_sha(f) if f else "missing"


def batch_hash(pdir, mdir, batch):
    text = json.dumps(batch, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    for d in batch.get("drafts") or []:
        did = d.get("id") if isinstance(d, dict) else None
        text += "\n" + str(did) + ":" + draft_sha(pdir, mdir, d)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def draft_by_id(batch, did):
    for d in batch.get("drafts") or []:
        if isinstance(d, dict) and d.get("id") == did:
            return d
    return None


def clarity_status(pdir, data, m, mdir, d):
    """'CLEAR' when the latest verdict is CLEAR for the draft as it is now; else a short reason."""
    recs = (ms_get(data, m, "clarity", {}) or {}).get(d.get("id"), [])
    if not recs:
        return "no verdict recorded"
    last = recs[-1]
    if last["draft_sha"] != draft_sha(pdir, mdir, d):
        return f"{last['verdict']} is stale (the draft changed since)"
    return "CLEAR" if last["verdict"] == "CLEAR" else last["verdict"]


def has_marker(text, key):
    return sum(1 for ln in text.splitlines() if ln.strip() == f"pipeline-id: {key}") == 1


def valid_ref(x, ids):
    return isinstance(x, str) and (x in ids or ISSUE_RE.fullmatch(x) is not None)


def find_cycle(graph):
    state, stack = {}, []

    def visit(n):
        state[n] = 1
        stack.append(n)
        for nxt in graph.get(n, []):
            if state.get(nxt) == 1:
                return stack[stack.index(nxt):] + [nxt]
            if nxt not in state:
                found = visit(nxt)
                if found:
                    return found
        stack.pop()
        state[n] = 2
        return None

    for n in sorted(graph):
        if n not in state:
            found = visit(n)
            if found:
                return found
    return None


def check_batch(pdir, data, m, mdir, batch):
    """Every problem with the batch, one string each. An empty list means the batch is valid."""
    out = []
    if batch.get("milestone") != m:
        out.append(f"batch says milestone {batch.get('milestone')!r}, expected {m}")
    steps, drafts = batch.get("steps"), batch.get("drafts")
    if not isinstance(steps, list):
        out.append("steps must be a list")
        steps = []
    if not any(isinstance(s, dict) and s.get("scope") == "milestone" for s in steps):
        out.append("the batch has no milestone step; a milestone needs at least one workflow step to accept")
    if not isinstance(drafts, list):
        out.append("drafts must be a list")
        drafts = []
    ok, why = brief_valid(pdir, data, batch.get("brief_version"))
    if not ok:
        out.append(f"brief_version {batch.get('brief_version')!r}: {why}")

    ids, dmap, seen = set(), {}, set()
    for i, d in enumerate(drafts):
        if not isinstance(d, dict):
            out.append(f"drafts[{i}] is not an object")
            continue
        did = d.get("id")
        if not isinstance(did, str) or not DRAFT_RE.fullmatch(did):
            out.append(f"draft id {did!r} is malformed (expected T<n>)")
        elif did in seen:
            out.append(f"{did}: duplicate draft id")
        else:
            seen.add(did)
            ids.add(did)
            dmap[did] = d

    step_seen = set()
    for i, s in enumerate(steps):
        if not isinstance(s, dict):
            out.append(f"steps[{i}] is not an object")
            continue
        sid = s.get("id")
        label = sid if isinstance(sid, str) else f"steps[{i}]"
        if not isinstance(sid, str) or not STEP_RE.fullmatch(sid):
            out.append(f"{label}: step id {sid!r} is malformed (expected S<n>)")
        elif sid in step_seen:
            out.append(f"{label}: duplicate step id")
        else:
            step_seen.add(sid)
        scope, cover, ref = s.get("scope"), s.get("cover"), s.get("ref")
        if scope == "milestone":
            if cover not in COVERS:
                out.append(f"{label}: milestone step is not covered (cover {cover!r}; "
                           "must be ticket, issue or existing)")
            if not str(s.get("check") or "").strip():
                out.append(f"{label}: milestone step has no check")
            if cover == "ticket" and ref not in ids:
                out.append(f"{label}: ticket ref {ref!r} is not a draft of this batch")
            elif cover == "issue" and not (isinstance(ref, str) and ISSUE_RE.fullmatch(ref)):
                out.append(f"{label}: issue ref {ref!r} is not an issue key")
            elif cover == "existing":
                if not isinstance(ref, str) or not ref.strip():
                    out.append(f"{label}: existing step has no ref")
                else:
                    try:
                        if not resolve_in(pdir, ref).exists():
                            out.append(f"{label}: existing ref {ref} does not exist in the product folder")
                    except Refused:
                        out.append(f"{label}: existing ref {ref} is outside the product folder")
                if not str(s.get("revision") or "").strip():
                    out.append(f"{label}: existing step has no revision")
        elif scope == "later":
            if cover != "deferred":
                out.append(f"{label}: a later step must be deferred (cover is {cover!r})")
        else:
            out.append(f"{label}: scope {scope!r} must be milestone or later")

    for did, d in dmap.items():
        dtype = d.get("type")
        if dtype not in DRAFT_TYPES:
            out.append(f"{did}: type {dtype!r} must be outcome, enabler or investigation")
        f = d.get("file")
        if not isinstance(f, str) or not f.strip():
            out.append(f"{did}: no file")
        else:
            try:
                r = resolve_in(pdir, os.path.join(str(mdir), f))
            except Refused:
                out.append(f"{did}: draft file {f} is outside the product folder")
            else:
                if not r.is_file():
                    out.append(f"{did}: draft file {f} is missing")
                else:
                    text = r.read_bytes().decode("utf-8", "replace")
                    if not has_marker(text, f"{pdir.name}/{m}/{did}"):
                        out.append(f"{did}: draft file must contain the line "
                                   f"'pipeline-id: {pdir.name}/{m}/{did}' exactly once")
        deps = d.get("depends", [])
        if not isinstance(deps, list):
            out.append(f"{did}: depends must be a list")
            deps = []
        for x in deps:
            if not valid_ref(x, ids):
                out.append(f"{did}: depends entry {x!r} is neither a draft of this batch nor an issue key")
        unblocks = d.get("unblocks", [])
        if not isinstance(unblocks, list):
            out.append(f"{did}: unblocks must be a list")
            unblocks = []
        if dtype in ("enabler", "investigation") and not unblocks:
            out.append(f"{did}: an {dtype} draft needs unblocks")
        for x in unblocks:
            if not valid_ref(x, ids):
                out.append(f"{did}: unblocks entry {x!r} is neither a draft of this batch nor an issue key")
        prov = d.get("provisional_on")
        if prov is not None:
            if prov not in ids or dmap[prov].get("type") != "investigation":
                out.append(f"{did}: provisional_on {prov!r} is not an investigation draft of this batch")
            elif prov not in deps:
                out.append(f"{did}: a provisional_on draft must list {prov} in depends")
        conf = d.get("confirmed_after")
        if conf is not None:
            rec = (ms_get(data, m, "findings", {}) or {}).get(conf)
            fpath = mdir / f"findings-{conf}.md"
            if not (conf in ids and dmap[conf].get("type") == "investigation" and rec
                    and fpath.is_file()):
                out.append(f"{did}: confirmed_after {conf!r} names an investigation with no findings recorded")

    graph = {did: [x for x in (d.get("depends") or []) if isinstance(x, str) and x in ids]
             if isinstance(d.get("depends"), list) else [] for did, d in dmap.items()}
    cyc = find_cycle(graph)
    if cyc:
        out.append("dependency cycle among drafts: " + " -> ".join(cyc))
    return out


def coverage_table(batch):
    rows = ["step | scope | cover | ref | check"]
    for s in batch.get("steps") or []:
        if isinstance(s, dict):
            rows.append(" | ".join(cell(s.get(k)) for k in ("id", "scope", "cover", "ref", "check")))
    return "\n".join(rows)


def problems_text(m, problems):
    return f"batch {m} has {len(problems)} problem(s):\n" + "\n".join(f"- {p}" for p in problems)


def cmd_validate(a, pdir, data):
    mdir, batch = load_batch(pdir, a.milestone)
    print(coverage_table(batch))
    problems = check_batch(pdir, data, a.milestone, mdir, batch)
    if problems:
        raise Refused(problems_text(a.milestone, problems))
    print("VALID")


def cmd_clarity(a, pdir, data):
    mdir, batch = load_batch(pdir, a.milestone)
    if not DRAFT_RE.fullmatch(a.draft):
        raise Refused(f"invalid draft id '{a.draft}'")
    d = draft_by_id(batch, a.draft)
    if not d:
        raise Refused(f"draft {a.draft} is not in the batch for {a.milestone}")
    if not draft_file(pdir, mdir, d):
        raise Refused(f"the file of draft {a.draft} is missing or outside the product folder")
    recs = ms(data, a.milestone).setdefault("clarity", {}).setdefault(a.draft, [])
    if (a.verdict == "NEEDS_CLARIFICATION" and not (a.decided_by or "").strip()
            and sum(1 for r in recs if r["verdict"] == "NEEDS_CLARIFICATION") >= 2):
        raise Refused(f"two rounds used; the lead decides (record it with --decided-by) for {a.draft}")
    recs.append({"verdict": a.verdict, "reason": a.reason, "draft_sha": draft_sha(pdir, mdir, d),
                 "decided_by": (a.decided_by or "").strip() or None, "time": now()})
    print(f"{a.draft}: {a.verdict}")


# ------------------------------------------------------------- intent, destination

def norm_remote(url):
    u = (url or "").strip()
    if "?" in u or "#" in u:  # query strings and fragments can carry tokens; none is echoed or kept
        raise Refused("--repo-remote is not a recognisable remote URL (it must have no query string or fragment)")
    scp = re.fullmatch(r"(?:[^@/\s]+@)?([^:/\s]+):(?!//)/?([^\s]+)", u)
    if scp:
        scheme, host, port, path = "https", scp.group(1), None, scp.group(2)
    else:
        m = re.fullmatch(r"([A-Za-z][A-Za-z0-9+.-]*)://(?:[^/@\s]*@)?([^/:\s]+)(?::([0-9]+))?(/[^\s]*)?", u)
        if not m:
            raise Refused("--repo-remote is not a recognisable remote URL")
        scheme, host, port, path = m.group(1).lower(), m.group(2), m.group(3), m.group(4) or ""
        if scheme in ("ssh", "git", "git+ssh", "ssh+git"):
            scheme, port = "https", None
        elif scheme not in ("http", "https"):
            raise Refused("--repo-remote has a URL scheme that is not supported (use https or ssh)")
    path = path.strip("/")
    if path.endswith(".git"):
        path = path[:-4].rstrip("/")
    if not path:
        raise Refused("--repo-remote names no repository path")
    if "@" in path:  # credentials without a scheme (user:token@host/path) land in the path
        raise Refused("--repo-remote is not a recognisable remote URL (the path must not contain '@')")
    return f"{scheme}://{host.lower()}" + (f":{port}" if port else "") + "/" + path


def norm_remote_loose(url):
    try:
        return norm_remote(url)
    except Refused:
        return url


def cmd_intent(a, pdir, data):
    team = need_name(a.linear_team, "--linear-team")
    repo = [a.repo_owner, a.repo_name, a.visibility]
    if any(repo) and not all(repo):
        raise Refused("a repository intent needs --repo-owner, --repo-name and --visibility together")
    if not any(repo) and not (a.project_name or "").strip():
        raise Refused("an intent must name a project or a repository to create")
    data["intent"] = {"linear_team": team, "project_name": (a.project_name or "").strip() or None,
                      "repo_owner": a.repo_owner, "repo_name": a.repo_name, "visibility": a.visibility,
                      "time": now(), "approval": None}
    print("intent recorded; approval is needed")


def cmd_approve_intent(a, pdir, data):
    who = need_name(a.approved_by, "--approved-by")
    if not data.get("intent"):
        raise Refused("no intent recorded (run intent first)")
    data["intent"]["approval"] = {"approved_by": who, "time": now()}
    print(f"intent approved by {who}")


def dest_values(a):
    team, proj = (a.linear_team_id or "").strip(), (a.project_id or "").strip()
    if not team or not proj or re.search(r"\s", team + proj):
        raise Refused("--linear-team-id and --project-id must be non-empty ids without spaces")
    return team, proj


def cmd_destination(a, pdir, data):
    remote = norm_remote(a.repo_remote)
    team, proj = dest_values(a)
    if a.replace and not (a.approved_by or "").strip():
        raise Refused("--replace needs --approved-by <name>")
    intent = data.get("intent") or {}
    approved = bool(intent.get("approval"))
    journal = data.get("journal") or {}
    if a.repo_how == "created":
        if not (approved and intent.get("repo_owner") and intent.get("repo_name")):
            raise Refused("repo-how created needs an approved intent that covers the repository")
        e = journal.get(f"{a.product}/repo") or {}
        if e.get("state") != "done" or not e.get("remote_id") or norm_remote_loose(e["remote_id"]) != remote:
            raise Refused(f"repo-how created needs journal entry {a.product}/repo in state done "
                          "with a remote_id equal to --repo-remote")
    if a.project_how == "created":
        if not (approved and intent.get("project_name")):
            raise Refused("project-how created needs an approved intent that covers the project")
        e = journal.get(f"{a.product}/project") or {}
        if e.get("state") != "done" or e.get("remote_id") != proj:
            raise Refused(f"project-how created needs journal entry {a.product}/project in state done "
                          "with a remote_id equal to --project-id")
    new = {"repo_remote": remote, "linear_team_id": team, "project_id": proj,
           "repo_how": a.repo_how, "project_how": a.project_how}
    old = data.get("destination")
    if (a.published or a.published_listing or a.progress) and not a.replace:
        raise Refused("--published, --published-listing and --progress go with --replace")
    if old and all(old.get(k) == new[k] for k in DEST_FIELDS):
        print("destination unchanged")
        return NOOP
    if old:
        if not a.replace:
            raise Refused("a different destination is already recorded; to replace it use "
                          "--replace --approved-by <name>")
        replace_destination(a, pdir, data, old, new, a.approved_by.strip())
    new["time"] = now()
    data["destination"] = new
    print("destination recorded")
    return None


PROGRESS_LISTS = ("checks", "acceptance", "signoffs", "operational", "outcomes")


def publication_entries(data):
    """The issue and link entries of every milestone, by key."""
    return {k: e for k, e in sorted((data.get("journal") or {}).items()) if e.get("kind") in ("issue", "link")}


def recorded_progress(data):
    """Facts that came from the repository: the head, the tickets' pull requests, checks, acceptance, sign-offs,
    operational records and outcomes."""
    if data.get("head") or data.get("tickets"):
        return True
    return any(isinstance(rec, dict) and rec.get(k) for rec in (data.get("milestones") or {}).values()
               for k in PROGRESS_LISTS)


def check_published_listing(pdir, a, entries):
    """--published keep: every done issue is in the new project's listing with its marker."""
    if not a.published_listing:
        raise Refused("--published keep needs --published-listing <file>: the issues read from the new project "
                      "(a list of {\"id\", \"title\", \"body\"})")
    cands = read_json_in(pdir, a.published_listing, "--published-listing")
    if not isinstance(cands, list) or not all(isinstance(c, dict) for c in cands):
        raise Refused("--published-listing must hold a JSON list of objects")
    missing = []
    for key, e in entries.items():
        if e["kind"] != "issue" or e.get("state") != "done":
            continue
        marker = f"pipeline-id: {key}"
        if not any(str(c.get("id")) == str(e.get("remote_id")) and isinstance(c.get("body"), str)
                   and marker_in_body(c["body"], marker, False) for c in cands):
            missing.append(key)
    if missing:
        raise Refused("the new project's listing does not hold these published issues with their "
                      "pipeline-id line: " + ", ".join(missing))


def copy_into_place(src, dst):
    """Copy src to dst so that dst only ever holds the whole text: the bytes go into an exclusively created
    temporary file beside dst, and os.replace installs it once the copy has succeeded. The temporary file is
    removed on any failure, so a retry never meets a half-written archive."""
    tmp = dst.with_name(f"{dst.name}.{secrets.token_hex(6)}.tmp")
    fd = os.open(str(tmp), os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o666)
    try:
        with os.fdopen(fd, "wb") as out, open(str(src), "rb") as fh:
            shutil.copyfileobj(fh, out)
        os.replace(str(tmp), str(dst))
    except BaseException:
        try:
            os.remove(str(tmp))
        except OSError:
            pass
        raise


def replace_destination(a, pdir, data, old, new, who):
    """What a replaced destination does to the records that were made for the old one. The lead decides:
    published tickets are kept (verified in the new project) or planned again; progress is kept or reset.
    Every check comes first; nothing is changed until all of them pass."""
    entries = publication_entries(data)
    linear_changed = (old.get("linear_team_id"), old.get("project_id")) != (new["linear_team_id"], new["project_id"])
    repo_changed = old.get("repo_remote") != new["repo_remote"]
    rec = {"destination": old, "replaced_by": who, "time": now(), "published": None, "retained": [],
           "archived_journal": {}, "archived_tickets": {}, "progress": None, "archived_progress": {}}
    replan = False
    if linear_changed and entries:
        open_keys = [k for k, e in entries.items() if e.get("state") in ("pending", "unknown")]
        if open_keys:
            raise Refused("resolve the pending or unknown publication entries first: " + ", ".join(open_keys))
        done = [k for k, e in entries.items() if e.get("state") == "done"]
        if done and not a.published:
            raise Refused(f"{len(done)} issue or link entries are published; pass --published keep (moved to the "
                          "new project, with --published-listing) or --published replan")
        if a.published == "keep":
            if old.get("linear_team_id") != new["linear_team_id"]:
                raise Refused("issues moved between teams get new keys; use --published replan")
            if done:
                check_published_listing(pdir, a, entries)
            rec.update(published="keep", retained=list(entries), verified_by=who)
        elif a.published == "replan":
            rec["published"] = "replan"
            replan = True
    if a.published_listing and rec["published"] != "keep":
        raise Refused("--published-listing goes with --published keep")
    if repo_changed and recorded_progress(data):
        if not a.progress:
            raise Refused(f"progress is recorded for {old.get('repo_remote')}; pass --progress keep (the new remote "
                          "holds the same history) or --progress reset")
        rec["progress"] = a.progress
    moves = []
    if replan:
        n = len(data.get("destination_history") or []) + 1
        for key, e in entries.items():
            if e["kind"] == "issue" and e.get("written_sha"):
                src = written_path(pdir, e)
                if src.is_file():
                    dst = resolve_in(pdir, pdir / "milestones" / e["milestone"] / "written" / f"replaced-{n}"
                                     / f"{e['draft']}.md", "archived written text")
                    rel = os.path.relpath(str(dst), real(pdir)).replace(os.sep, "/")
                    if os.path.lexists(dst) and not (dst.is_file() and file_sha(dst) == e["written_sha"]):
                        raise Refused(f"archive path {rel} already holds a different text")
                    moves.append((key, src, dst, rel))
    # all checks passed: change things. The text is copied, never moved: the original stays at its recorded
    # path until the record that no longer needs it is saved. A copy left by a save that failed is reused.
    if replan:
        for key, src, dst, rel in moves:
            if not dst.is_file():
                dst.parent.mkdir(parents=True, exist_ok=True)
                copy_into_place(src, dst)
            entries[key]["written_file"] = rel
        tickets = data.get("tickets") or {}
        for key in entries:
            rec["archived_journal"][key] = data["journal"].pop(key)
            if key in tickets:
                rec["archived_tickets"][key] = tickets.pop(key)
        print(f"archived {len(rec['archived_journal'])} issue and link entries in the destination history")
    if rec["progress"] == "reset":
        archive = {"head": data.pop("head", None), "tickets": data.pop("tickets", None) or {}, "milestones": {}}
        for m, mrec in (data.get("milestones") or {}).items():
            if isinstance(mrec, dict):
                kept = {k: mrec.pop(k) for k in PROGRESS_LISTS if mrec.get(k)}
                for k in PROGRESS_LISTS:
                    mrec.pop(k, None)
                if kept:
                    archive["milestones"][m] = kept
        rec["archived_progress"] = archive
        print(f"progress recorded for {old.get('repo_remote')} archived in the destination history")
    data.setdefault("destination_history", []).append(rec)


def cmd_check_destination(a, pdir, data):
    dest = data.get("destination")
    if not dest:
        raise Refused("no destination recorded")
    given = {"repo_remote": norm_remote(a.repo_remote), "linear_team_id": a.linear_team_id.strip(),
             "project_id": a.project_id.strip()}
    diffs = [f"{k} (recorded {dest[k]}, given {v})" for k, v in given.items() if dest.get(k) != v]
    if diffs:
        raise Refused("destination differs: " + "; ".join(diffs))
    print("DESTINATION OK")


# --------------------------------------------------------------- batch approval

def dest_key(d):
    return {k: (d or {}).get(k) for k in DEST_FIELDS}


def cmd_approve_batch(a, pdir, data):
    who = need_name(a.approved_by, "--approved-by")
    mdir, batch = load_batch(pdir, a.milestone)
    problems = check_batch(pdir, data, a.milestone, mdir, batch)
    if problems:
        raise Refused(problems_text(a.milestone, problems))
    if not data.get("destination"):
        raise Refused("no destination recorded; record it with destination after create-or-attach")
    unclear = []
    for d in batch["drafts"]:
        if not d.get("provisional_on"):
            st = clarity_status(pdir, data, a.milestone, mdir, d)
            if st != "CLEAR":
                unclear.append(f"{d['id']} ({st})")
    if unclear:
        raise Refused("no current CLEAR clarity verdict for: " + ", ".join(unclear))
    rec = brief_record(data, batch["brief_version"])
    ms(data, a.milestone)["approval"] = {
        "brief_version": batch["brief_version"], "brief_sha": rec["sha256"],
        "batch_sha": batch_hash(pdir, mdir, batch), "destination": copy.deepcopy(data["destination"]),
        "approved_by": who, "time": now()}
    print(f"batch {a.milestone} approved by {who}")


def cmd_approval_status(a, pdir, data):
    check_approval(pdir, data, a.milestone)
    print("APPROVAL MATCHES")


def approval_diff(pdir, data, m):
    """None when no approval is recorded for m; else the list of brief, batch, destination that differ."""
    appr = ms_get(data, m, "approval")
    if not appr:
        return None
    differs = []
    rec = brief_record(data, appr["brief_version"])
    ok, _ = brief_valid(pdir, data, appr["brief_version"])
    if not (ok and rec and rec["sha256"] == appr["brief_sha"]):
        differs.append("brief")
    try:
        mdir, batch = load_batch(pdir, m)
        if batch_hash(pdir, mdir, batch) != appr["batch_sha"]:
            differs.append("batch")
        elif any(clarity_status(pdir, data, m, mdir, d) != "CLEAR"
                 for d in batch["drafts"] if not d.get("provisional_on")):
            # The batch is byte-identical to the validated, approved one, so its drafts are well formed. A later
            # verdict that is not CLEAR (or a stale one) means the approval no longer rests on a clear draft.
            differs.append("clarity")
    except Refused:
        differs.append("batch")
    if dest_key(data.get("destination")) != dest_key(appr.get("destination")):
        differs.append("destination")
    return differs


def check_approval(pdir, data, m):
    """Refuses unless the approval recorded for milestone m still matches brief, batch and destination."""
    m = need_milestone(m)
    differs = approval_diff(pdir, data, m)
    if differs is None:
        raise Refused(f"no approval recorded for {m}")
    if differs:
        raise Refused("approval does not match: " + ", ".join(differs))


# ----------------------------------------------------------- journal helpers (package 1b)

def holder_of(a):
    """--holder, else CLAUDE_CODE_SESSION_ID; with neither the command is refused."""
    h = (getattr(a, "holder", None) or "").strip() or os.environ.get("CLAUDE_CODE_SESSION_ID", "").strip()
    if not h:
        raise Refused("--holder is needed (or CLAUDE_CODE_SESSION_ID in the environment)")
    if not SESSION_RE.fullmatch(h):
        raise Refused(f"invalid holder id '{h}'")
    return h


def read_in(pdir, raw, what):
    """A file the skill staged (normally under reads/): it must lie inside the product folder."""
    try:
        (pdir / "reads").mkdir(exist_ok=True)
    except OSError:
        pass
    f = resolve_in(pdir, raw, what)
    if not f.is_file():
        raise Refused(f"{what} not found: {raw}")
    return f


def read_json_in(pdir, raw, what):
    try:
        return json.loads(read_in(pdir, raw, what).read_text(encoding="utf-8"))
    except ValueError:
        raise Refused(f"{what} {raw} is not valid JSON")


def get_entry(data, entry_key):
    e = (data.get("journal") or {}).get(entry_key)
    if not e:
        raise Refused(f"there is no journal entry '{entry_key}' (run plan-creation or publish-plan first)")
    return e


def new_entry(entry_key, kind, milestone=None, draft=None, depends=()):
    return {"key": entry_key, "kind": kind, "milestone": milestone, "draft": draft, "state": "planned",
            "remote_id": None, "depends": list(depends), "attempts": 0, "written_sha": None,
            "history": [{"time": now(), "from": None, "to": "planned", "note": "planned"}]}


def move(e, new_state, note):
    e["history"].append({"time": now(), "from": e["state"], "to": new_state, "note": note})
    e["state"] = new_state


def need_state(e, *states):
    if e["state"] not in states:
        raise Refused(f"entry {e['key']} is {e['state']}, not {' or '.join(states)}")


def check_remote_id(kind, rid):
    rid = (rid or "").strip()
    if kind == "issue":
        if not ISSUE_RE.fullmatch(rid):
            raise Refused(f"the remote id of an issue is its issue key (like ABC-12), not '{rid}'")
    elif not rid or re.search(r"\s", rid):
        raise Refused("a remote id must be non-empty and contain no spaces")
    return rid


def entry_line(e):
    return f"{e['key']} {e['kind']} {e['state']}"


def dep_order(keys, j):
    """The keys in dependency order (a stable topological sort; dependencies outside the list are ignored)."""
    keys = list(dict.fromkeys(keys))
    waiting, out, done = list(keys), [], set()
    while waiting:
        for k in waiting:
            if all(d in done or d not in keys for d in j[k]["depends"]):
                out.append(k)
                done.add(k)
                waiting.remove(k)
                break
        else:
            raise Refused("the journal has a dependency cycle: " + ", ".join(waiting))
    return out


# ------------------------------------------------------------------------- the lock

def read_lock(pdir):
    f = pdir / ".lock"
    if not os.path.lexists(f):
        return None
    try:
        info = json.loads(Path(resolve_in(pdir, f, "lock file")).read_text(encoding="utf-8"))
        info["holder"]
    except (OSError, ValueError, KeyError, TypeError):
        raise Refused("the lock file is unreadable; the lead can clear it with unlock --force --by <name>")
    return info


def held_by(info):
    return f"the lock is held by {info['holder']} since {info.get('time')}"


def need_lock(pdir, holder):
    info = read_lock(pdir)
    if not info:
        raise Refused("the lock is not held; run lock first")
    if info["holder"] != holder:
        raise Refused(f"{held_by(info)}, not by {holder}")


def not_locked_by_other(pdir, holder):
    info = read_lock(pdir)
    if info and info["holder"] != holder:
        raise Refused(f"{held_by(info)}, not by {holder}")


def cmd_lock(a, pdir, data):
    h = holder_of(a)
    info = read_lock(pdir)
    if info:
        if info["holder"] == h:
            print(f"the lock is already held by {h}")
            return NOOP
        raise Refused(held_by(info))
    try:
        fd = os.open(str(pdir / ".lock"), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    except FileExistsError:
        raise Refused(held_by(read_lock(pdir) or {"holder": "another process"}))
    with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as fh:
        fh.write(json.dumps({"holder": h, "time": now()}) + "\n")
    print(f"locked by {h}")


def cmd_unlock(a, pdir, data):
    if a.force:
        if a.holder:
            raise Refused("use either --holder or --force --by <name>, not both")
        who = need_name(a.by, "--by")
        if not os.path.lexists(pdir / ".lock"):
            print("no lock is held")
            return NOOP
        try:
            was = read_lock(pdir)["holder"]
        except Refused:
            was = "(unreadable lock)"
        os.remove(str(pdir / ".lock"))
        data.setdefault("lock_events", []).append({"time": now(), "event": "force-unlock", "by": who,
                                                   "was_held_by": was})
        print(f"lock of {was} removed by {who}")
        return None
    h = holder_of(a)
    info = read_lock(pdir)
    if not info:
        print("no lock is held")
        return NOOP
    if info["holder"] != h:
        raise Refused(f"{held_by(info)}, not by {h}; only that holder can unlock "
                      "(the lead can use unlock --force --by <name>)")
    os.remove(str(pdir / ".lock"))
    print(f"unlocked by {h}")


# ---------------------------------------------------------------- planning entries

def intent_covers(data, kind):
    intent = data.get("intent") or {}
    if not intent.get("approval"):
        raise Refused(f"creating the {kind} needs an approved intent (intent, then approve-intent)")
    if kind == "repo" and not (intent.get("repo_owner") and intent.get("repo_name")):
        raise Refused("the approved intent does not cover the repository")
    if kind == "project" and not intent.get("project_name"):
        raise Refused("the approved intent does not cover the project")
    return intent


def cmd_plan_creation(a, pdir, data):
    intent = data.get("intent") or {}
    if not intent.get("approval"):
        raise Refused("plan-creation needs an approved intent (intent, then approve-intent)")
    j = data.setdefault("journal", {})
    kinds = [k for k, ok in (("repo", intent.get("repo_owner") and intent.get("repo_name")),
                             ("project", intent.get("project_name"))) if ok]
    added = False
    for kind in kinds:
        ek = f"{a.product}/{kind}"
        if ek not in j:
            j[ek] = new_entry(ek, kind)
            added = True
    for kind in kinds:
        print(entry_line(j[f"{a.product}/{kind}"]))
    return None if added else NOOP


def cmd_publish_plan(a, pdir, data):
    m = need_milestone(a.milestone)
    check_approval(pdir, data, m)
    mdir, batch = load_batch(pdir, m)
    j = data.setdefault("journal", {})
    plain = [d for d in batch["drafts"] if not d.get("provisional_on")]
    plain_ids = {d["id"] for d in plain}
    project_key = f"{a.product}/project"
    order, added = [], False
    for d in plain:
        ek = f"{a.product}/{m}/{d['id']}"
        if ek not in j:
            j[ek] = new_entry(ek, "issue", m, d["id"], [project_key] if project_key in j else [])
            added = True
        order.append(ek)
    for d in plain:
        if getattr(a, "local_dependencies", False):
            # Autonomous ordering uses this canonical batch. Linear's relation mutation can replace
            # concurrent human relations and offers no conditional-create primitive, so do not call it.
            own = j[f"{a.product}/{m}/{d['id']}"]
            own["depends"] = list(dict.fromkeys(own["depends"] +
                [f"{a.product}/{m}/{x}" for x in d.get("depends") or [] if x in plain_ids]))
            continue
        for x in d.get("depends") or []:
            if x in plain_ids or ISSUE_RE.fullmatch(x):
                ek = f"{a.product}/{m}/{d['id']}/blocked-by/{x}"
                if ek not in j:
                    deps = [f"{a.product}/{m}/{d['id']}"] + ([f"{a.product}/{m}/{x}"] if x in plain_ids else [])
                    j[ek] = new_entry(ek, "link", m, d["id"], deps)
                    added = True
                order.append(ek)
    wanted = set(order)
    for ek in sorted(j):
        e = j[ek]
        if (e.get("kind") in ("issue", "link") and e.get("milestone") == m and e.get("state") == "planned"
                and ek not in wanted):
            data.setdefault("journal_dropped", []).append(
                {"key": ek, "entry": j.pop(ek), "time": now(), "reason": "not in the approved batch"})
            print(f"DROPPED {ek} (not in the approved batch; nothing was written for it)", file=sys.stderr)
            added = True
    for ek in dep_order(order, j):
        print(entry_line(j[ek]))
    return None if added else NOOP


def link_ends(data, e):
    """(remote id of the blocked issue, remote id of the blocker) for a link entry."""
    parts = e["key"].split("/")
    own = data["journal"].get("/".join(parts[:3]))
    target = parts[4]
    if not ISSUE_RE.fullmatch(target):
        target = (data["journal"].get("/".join(parts[:2] + [target])) or {}).get("remote_id")
    if not own or not own.get("remote_id") or not target:
        raise Refused(f"the issues at both ends of {e['key']} must be done first")
    return own["remote_id"], target


def print_marker(data, e):
    print(f"pipeline-id: {e['key']}")
    if e["kind"] == "link":
        issue, blocker = link_ends(data, e)
        print(f"issue: {issue}")
        print(f"blocked-by: {blocker}")


def need_approval_for(pdir, data, e):
    if e["kind"] in ("repo", "project"):
        intent_covers(data, e["kind"])
    else:
        check_approval(pdir, data, e["milestone"])
        _, batch = load_batch(pdir, e["milestone"])
        plain = {d["id"]: d for d in batch["drafts"] if not d.get("provisional_on")}
        draft = plain.get(e["draft"])
        if not draft:
            raise Refused(f"{e['key']} is not part of the approved batch for {e['milestone']} "
                          "(its draft was removed or is provisional)")
        if e["kind"] == "link":
            x = e["key"].split("/")[4]
            if x not in (draft.get("depends") or []) or not (x in plain or ISSUE_RE.fullmatch(x)):
                raise Refused(f"{e['key']}: {e['draft']} no longer depends on {x} in the approved batch")


def cmd_begin(a, pdir, data):
    h = holder_of(a)
    e = get_entry(data, a.entry)
    need_state(e, "planned")
    need_lock(pdir, h)
    need_approval_for(pdir, data, e)
    waiting = [f"{d} ({(data['journal'].get(d) or {}).get('state', 'missing')})" for d in e["depends"]
               if (data["journal"].get(d) or {}).get("state") != "done"]
    if waiting:
        raise Refused("dependencies not done: " + ", ".join(waiting))
    print_marker(data, e)
    e["attempts"] += 1
    move(e, "pending", f"begin by {h}")


def cmd_done(a, pdir, data):
    h = holder_of(a)
    e = get_entry(data, a.entry)
    need_state(e, "pending")
    not_locked_by_other(pdir, h)
    rid = check_remote_id(e["kind"], a.remote_id)
    written_sha = None
    if a.written_file:
        if e["kind"] != "issue":
            raise Refused("--written-file is for issue entries only")
        raw = read_in(pdir, a.written_file, "--written-file").read_bytes()
        dest = resolve_in(pdir, pdir / "milestones" / e["milestone"] / "written" / f"{e['draft']}.md")
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(raw)
        written_sha = sha_bytes(raw)
    e["remote_id"] = rid
    if written_sha:
        e["written_sha"] = written_sha
    move(e, "done", f"done by {h}")
    print(f"{a.entry} done: {rid}")


def cmd_unknown(a, pdir, data):
    h = holder_of(a)
    e = get_entry(data, a.entry)
    need_state(e, "pending")
    not_locked_by_other(pdir, h)
    move(e, "unknown", f"unknown, by {h}: {need_name(a.reason, '--reason')}")
    print(f"{a.entry} is unknown; reconcile it, do not repeat the write")


def cmd_failed(a, pdir, data):
    h = holder_of(a)
    e = get_entry(data, a.entry)
    need_state(e, "pending")
    not_locked_by_other(pdir, h)
    move(e, "planned", f"failed ({a.failure_class}), by {h}: {need_name(a.reason, '--reason')}")
    print(f"{a.entry} is planned again")


# ------------------------------------------------------------------ reconciliation

def entry_title(pdir, data, e):
    intent = data.get("intent") or {}
    if e["kind"] == "repo":
        return intent.get("repo_name")
    if e["kind"] == "project":
        return intent.get("project_name")
    if e["kind"] == "issue":
        try:
            return (draft_by_id(load_batch(pdir, e["milestone"])[1], e["draft"]) or {}).get("title")
        except Refused:
            return None
    return None


def marker_in_body(body, marker, trailing_ok):
    """A line equal to the marker. For a repository (a one-line description) the trimmed text may also end with
    it, when it starts the text or follows whitespace (so x/repo never matches y-x/repo or x/repo2)."""
    if any(ln.strip() == marker for ln in body.splitlines()):
        return True
    text = body.strip()
    return bool(trailing_ok and text.endswith(marker)
                and (len(text) == len(marker) or text[-len(marker) - 1].isspace()))


def cmd_reconcile(a, pdir, data):
    h = holder_of(a)
    e = get_entry(data, a.entry)
    need_state(e, "unknown", "pending")
    not_locked_by_other(pdir, h)
    cands = read_json_in(pdir, a.candidates, "--candidates")
    if not isinstance(cands, list) or not all(isinstance(c, dict) for c in cands):
        raise Refused("--candidates must hold a JSON list of objects")
    titles = []
    if e["kind"] == "link":
        issue, blocker = link_ends(data, e)
        hits = [c for c in cands if c.get("from") == issue and c.get("to") == blocker]
        rid = f"{issue}-blocked-by-{blocker}"
        what = f"relations from {issue} to {blocker} found"
    else:
        marker = f"pipeline-id: {a.entry}"
        hits = [c for c in cands if marker_in_body(str(c.get("body") or ""), marker, e["kind"] == "repo")]
        rid = str(hits[0].get("id") or "").strip() if hits else None
        what = f"objects carry pipeline-id {a.entry}"
        want = (entry_title(pdir, data, e) or "").strip()
        titles = [c for c in cands if want and str(c.get("title") or "").strip() == want]
    if len(hits) > 1:
        ids = ", ".join(str(c.get("id", "?")) for c in hits)
        raise Unresolved(f"{len(hits)} {what} ({ids}); nothing was changed; the lead decides which is real")
    if not hits:
        lines = ["not found; the outcome stays unknown. An empty or partial listing does not show that the "
                 "create failed."]
        lines += [f"CANDIDATE (title only, not attached): {c.get('id')} {c.get('title')}" for c in titles]
        raise Unresolved("\n".join(lines))
    rid = check_remote_id(e["kind"], rid)
    e["remote_id"] = rid
    move(e, "done", f"found by identity (reconcile, {h})")
    print(f"FOUND {rid}")


def cmd_resolve(a, pdir, data):
    who = need_name(a.by, "--by")
    note = need_name(a.note, "--note")
    e = get_entry(data, a.entry)
    need_state(e, "unknown")
    if a.absent:
        move(e, "planned", f"lead's finding, by {who}: absent: {note}")
        print(f"{a.entry} is planned again (absent, by {who})")
    else:
        e["remote_id"] = check_remote_id(e["kind"], a.found)
        move(e, "done", f"lead's finding, by {who}: found {e['remote_id']}: {note}")
        print(f"{a.entry} done: {e['remote_id']} (found, by {who})")


def mechanisms_file():
    return Path(real(state_root())) / "verified-mechanisms.json"


def load_mechanisms():
    f = mechanisms_file()
    if not f.is_file():
        return []
    try:
        return list(json.loads(f.read_text(encoding="utf-8"))["mechanisms"])
    except (ValueError, KeyError, TypeError):
        raise Refused(f"{f} is not a valid mechanisms file")


def cmd_verify_mechanism(a):
    name, who = need_name(a.name, "--name"), need_name(a.by, "--by")
    ev = Path(a.evidence)
    if not ev.is_file() or ev.stat().st_size == 0:
        raise Refused(f"evidence file not found or empty: {a.evidence}")
    rec = {"name": name, "provider": a.provider, "evidence": os.path.abspath(str(ev)),
           "evidence_sha256": file_sha(ev), "by": who, "time": now()}
    mechs = [m for m in load_mechanisms() if m.get("name") != name] + [rec]
    mechanisms_file().parent.mkdir(parents=True, exist_ok=True)
    write_text(mechanisms_file(), json.dumps({"mechanisms": mechs}, indent=2) + "\n")
    print(f"mechanism '{name}' recorded as verified for {a.provider} by {who}")


def cmd_safe_repeat(a, pdir, data):
    h = holder_of(a)
    e = get_entry(data, a.entry)
    need_state(e, "unknown")
    not_locked_by_other(pdir, h)
    mech = need_name(a.mechanism, "--mechanism")
    named = [m for m in load_mechanisms() if m.get("name") == mech]
    if not named:
        raise Refused(f"mechanism '{mech}' is not verified; run verify-mechanism with evidence first")
    want = "github" if e["kind"] == "repo" else "linear"
    if not any(m.get("provider") == want for m in named):
        have = ", ".join(sorted({str(m.get("provider")) for m in named}))
        raise Refused(f"mechanism '{mech}' is verified for {have}, not {want} (the provider of {e['key']})")
    need_approval_for(pdir, data, e)
    print_marker(data, e)
    e["attempts"] += 1
    move(e, "pending", f"safe repeat by {h} with verified mechanism {mech}")


def cmd_journal(a, pdir, data):
    for e in (data.get("journal") or {}).values():
        print(f"{e['key']} {e['kind']} {e['state']} {e.get('remote_id') or '-'} {e['attempts']}")


# ------------------------------------------------------- updating a written issue

def text_lines(raw):
    ls = raw.decode("utf-8", "replace").replace("\r\n", "\n").split("\n")
    if ls and ls[-1] == "":
        ls.pop()
    return ls


def dropped_lines(old, new):
    """The lines of old that are not part of the longest common subsequence of old and new."""
    n, m = len(old), len(new)
    t = [[0] * (m + 1) for _ in range(n + 1)]
    for i in range(n - 1, -1, -1):
        for j in range(m - 1, -1, -1):
            t[i][j] = t[i + 1][j + 1] + 1 if old[i] == new[j] else max(t[i + 1][j], t[i][j + 1])
    out, i, j = [], 0, 0
    while i < n:
        if j < m and old[i] == new[j]:
            i, j = i + 1, j + 1
        elif j < m and t[i][j + 1] > t[i + 1][j]:
            j += 1
        else:
            out.append(old[i])
            i += 1
    return out


def shown(line):
    return line if line.strip() else "(blank line)"


def written_path(pdir, e):
    return resolve_in(pdir, pdir / "milestones" / e["milestone"] / "written" / f"{e['draft']}.md")


def done_issue(data, entry_key):
    e = get_entry(data, entry_key)
    if e["kind"] != "issue":
        raise Refused(f"{entry_key} is not an issue entry")
    need_state(e, "done")
    return e


def cmd_update_check(a, pdir, data):
    e = done_issue(data, a.entry)
    who = need_name(a.approved_by, "--approved-by") if a.approved_by is not None else None
    remote = read_in(pdir, a.remote_file, "--remote-file").read_bytes()
    proposed = read_in(pdir, a.proposed_file, "--proposed-file").read_bytes()
    if sha_bytes(remote) != a.base_sha.strip():
        raise Refused("the ticket changed since the update was drafted; read it again")
    removed = dropped_lines(text_lines(remote), text_lines(proposed))
    if removed:
        raise Refused(f"the proposal removes or changes {len(removed)} line(s) of the current ticket text "
                      "(insertions only):\n" + "\n".join(f"- {shown(x)}" for x in removed))
    if sha_bytes(remote) != e.get("written_sha"):
        wf = written_path(pdir, e)
        if e.get("written_sha") is None:
            ours = []
        elif not wf.is_file() or file_sha(wf) != e["written_sha"]:
            raise Refused(f"the record of what the pipeline wrote ({wf}) is missing or changed; ask the lead")
        else:
            ours = text_lines(wf.read_bytes())
        print("HUMAN EDITS PRESENT")
        for x in dropped_lines(text_lines(remote), ours):
            print(f"+ {shown(x)}")
        if not who:
            raise Refused("the ticket was edited by someone else; the lead must approve the update "
                          "(--approved-by <name>)")
        print(f"UPDATE OK (human edits approved by {who})")
    else:
        print("UPDATE OK")


def cmd_written(a, pdir, data):
    e = done_issue(data, a.entry)
    raw = read_in(pdir, a.file, "--file").read_bytes()
    dest = written_path(pdir, e)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_bytes(raw)
    e["written_sha"] = sha_bytes(raw)
    print(f"{a.entry}: written text recorded")


# ------------------------------------------- package 1c: progress, acceptance, next, runs

TICKET_STATUSES = ("todo", "in_progress", "pr_open", "pr_ready", "merged", "closed")
RUN_OUTCOMES = ("first-attempt", "after-recovery", "blocked", "failed")
REV_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
ENV_RE = re.compile(r"^[^\s\x00-\x1f\x7f]{1,200}$")
CHECK_RE = re.compile(r"^(S[0-9]{1,3})=(pass|fail)@(.+)$")
RUN_RE = re.compile(r"^R[0-9]{1,6}$")
LATER = 10 ** 6


def one_line(x):
    return " ".join(str(x).split())


def need_rev(x, flag="--revision"):
    x = (x or "").strip()
    if not REV_RE.fullmatch(x):
        raise Refused(f"{flag} '{x}' is not a revision id (letters, digits, '.', '_' and '-' only)")
    return x


def need_env(x):
    x = (x or "").strip()
    if not ENV_RE.fullmatch(x):
        raise Refused(f"--environment '{x}' must be one word of at most 200 characters without spaces")
    return x


def evidence_in(pdir, raw, what):
    """(path relative to the product folder, sha256) of an existing file inside the product."""
    f = resolve_in(pdir, raw, what)
    if not f.is_file():
        raise Refused(f"{what} not found: {raw}")
    return os.path.relpath(str(f), real(pdir)).replace(os.sep, "/"), file_sha(f)


def draft_key(t):
    return (int(t[1:]) if isinstance(t, str) and DRAFT_RE.fullmatch(t) else LATER, str(t))


def head_rev(data):
    return (data.get("head") or {}).get("revision")


def latest_valid_brief(pdir, data):
    best = None
    for b in data.get("briefs") or []:
        if brief_valid(pdir, data, b["version"])[0]:
            best = b["version"]
    return best


def milestone_steps(batch):
    ids = [s["id"] for s in batch.get("steps") or []
           if isinstance(s, dict) and s.get("scope") == "milestone" and isinstance(s.get("id"), str)]
    return sorted(set(ids), key=lambda x: (int(x[1:]) if STEP_RE.fullmatch(x) else LATER, x))


def issue_entries(data, m):
    out = [e for e in (data.get("journal") or {}).values() if e.get("kind") == "issue" and e.get("milestone") == m]
    return sorted(out, key=lambda e: draft_key(e.get("draft")))


def active_issue_entries(data, m, batch):
    """The issue entries of m whose draft is in the batch and not provisional: the work that counts now."""
    plain = {d["id"] for d in batch.get("drafts") or []
             if isinstance(d, dict) and isinstance(d.get("id"), str) and not d.get("provisional_on")}
    return [e for e in issue_entries(data, m) if e.get("draft") in plain]


def ticket_status(data, e):
    return ((data.get("tickets") or {}).get(e["key"]) or {}).get("status")


def checks_at(data, m, revision):
    return [c for c in ms_get(data, m, "checks", []) or [] if c.get("revision") == revision]


def current_milestone(pdir, data):
    ids = [m for m in milestone_ids(pdir, data) if (pdir / "milestones" / m / "batch.json").is_file()]
    return ids[-1] if ids else None


# ---------------------------------------------------- findings, tickets, head, checks

def cmd_findings(a, pdir, data):
    mdir, batch = load_batch(pdir, a.milestone)
    d = draft_by_id(batch, a.draft) if DRAFT_RE.fullmatch(a.draft) else None
    if not d:
        raise Refused(f"draft {a.draft} is not in the batch for {a.milestone}")
    if d.get("type") != "investigation":
        raise Refused(f"draft {a.draft} is not an investigation draft (type {d.get('type')!r})")
    src = resolve_in(pdir, a.file, "--file")
    if not src.is_file():
        raise Refused(f"findings file not found: {a.file}")
    raw = src.read_bytes()
    if not raw.strip():
        raise Refused("the findings file is empty")
    dest = resolve_in(pdir, mdir / f"findings-{a.draft}.md", "findings file")
    if str(dest) != str(src):
        dest.write_bytes(raw)
    ms(data, a.milestone).setdefault("findings", {})[a.draft] = {"sha256": sha_bytes(raw), "time": now()}
    print(f"findings of {a.draft} recorded; a draft provisional on it stays unpublished until it is revised "
          "or confirmed and the batch is approved again")


def cmd_ticket(a, pdir, data):
    j = data.get("journal") or {}
    if a.key in j:
        e = j[a.key]
    else:
        hits = [x for x in j.values() if x.get("kind") == "issue" and x.get("remote_id") == a.key]
        if len(hits) > 1:
            raise Refused(f"issue key {a.key} belongs to more than one entry; use the journal key")
        if not hits:
            raise Refused(f"'{a.key}' is neither a journal key nor the issue key of a journal entry")
        e = hits[0]
    if e["kind"] != "issue":
        raise Refused(f"{e['key']} is not an issue entry")
    need_state(e, "done")
    if a.pr is not None and a.pr < 1:
        raise Refused("--pr must be a positive pull request number")
    old = (data.get("tickets") or {}).get(e["key"]) or {}
    rec = {"status": a.status, "pr": a.pr if a.pr is not None else old.get("pr"),
           "merge_sha": (a.merge_sha or "").strip() or old.get("merge_sha"), "time": now()}
    data.setdefault("tickets", {})[e["key"]] = rec
    print(f"{e['key']} ({e['remote_id']}): {a.status}")


def cmd_head(a, pdir, data):
    rev = need_rev(a.revision)
    rec = {"revision": rev, "branch": (a.branch or "").strip() or None, "time": now()}
    data.setdefault("head_history", []).append(rec)
    data["head"] = rec
    print(f"head {rev}")


def cmd_checks(a, pdir, data):
    load_batch(pdir, a.milestone)
    rev = need_rev(a.revision)
    rel, sha = evidence_in(pdir, a.evidence, "--evidence")
    ms(data, a.milestone).setdefault("checks", []).append(
        {"revision": rev, "result": a.result, "evidence": rel, "evidence_sha256": sha, "time": now()})
    print(f"checks for {a.milestone} at {rev}: {a.result}")


# ------------------------------------------------------------------- the state ladder

def implementation_reasons(data, m, batch, H):
    """Why implementation is not complete at H (an empty list means it is complete)."""
    reasons = []
    drafts = [d for d in batch.get("drafts") or [] if isinstance(d, dict) and isinstance(d.get("id"), str)]
    prov = sorted((d["id"] for d in drafts if d.get("provisional_on")), key=draft_key)
    if prov:
        reasons.append("provisional drafts remain: " + ", ".join(prov))
    entries = {e["draft"]: e for e in active_issue_entries(data, m, batch)}
    for t in sorted({d["id"] for d in drafts if not d.get("provisional_on")}, key=draft_key):
        e = entries.get(t)
        if not e:
            reasons.append(f"{t} has no issue entry")
        elif e["state"] != "done":
            reasons.append(f"{t} is {e['state']}, not done")
        elif ticket_status(data, e) != "merged":
            reasons.append(f"{t} ({e['remote_id']}) has ticket status {ticket_status(data, e) or 'not recorded'}, "
                           "not merged")
    if not H:
        reasons.append("no head recorded")
    else:
        recs = checks_at(data, m, H)
        if not recs:
            reasons.append(f"no checks recorded at {H}")
        elif recs[-1]["result"] != "pass":
            reasons.append(f"checks at {H} failed")
    return reasons


def env_table(data, m, batch, H, V, impl_ok, B):
    """B is the hash of the batch as it is now; a record without it, or with another, is stale."""
    required, latest = milestone_steps(batch), {}
    for r in ms_get(data, m, "acceptance", []) or []:
        latest[r["environment"]] = r  # the latest record for an environment wins
    out = []
    for env in sorted(latest):
        r = latest[env]
        stale = []
        if r["revision"] != H:
            stale.append(f"(recorded at {r['revision']}, head is {H or 'none'})")
        if r["brief_version"] != V:
            stale.append(f"(brief v{r['brief_version']}, current v{V if V else 'none'})")
        if r.get("batch_sha") != B:
            stale.append("(batch changed since this acceptance)")
        failed = [s for s in required if ((r.get("checks") or {}).get(s) or {}).get("result") != "pass"]
        out.append({"env": env, "rec": r, "stale": stale, "failed": failed,
                    "verified": not stale and not failed and impl_ok})
    return out


def active_blockers(data):
    return [b for b in data.get("blockers") or [] if not b.get("unblocked")]


def milestone_state(pdir, data, m):
    mdir, batch = load_batch(pdir, m)
    H, V = head_rev(data), latest_valid_brief(pdir, data)
    reasons = implementation_reasons(data, m, batch, H)
    envs = env_table(data, m, batch, H, V, not reasons, batch_hash(pdir, mdir, batch))
    verified = [x for x in envs if x["verified"]]
    prod = [x for x in verified if x["rec"].get("env_kind") == "production"]
    prev = [x for x in verified if x["rec"].get("env_kind") == "preview"]
    # Later records count only for the acceptance (or operational record) they name; older ones have no id.
    operational = None
    for x in prod:
        for o in ms_get(data, m, "operational", []) or []:
            if (o["environment"] == x["env"] and o["revision"] == x["rec"]["revision"]
                    and o.get("acceptance") and o.get("acceptance") == x["rec"].get("id")):
                operational = (x["env"], o)
    signoffs = [s for s in ms_get(data, m, "signoffs", []) or []
                if any(x["env"] == s["environment"] and x["rec"]["revision"] == s["revision"]
                       and s.get("acceptance") and s.get("acceptance") == x["rec"].get("id") for x in verified)]
    outcome = None
    if operational and operational[1].get("id"):
        for o in ms_get(data, m, "outcomes", []) or []:
            if o.get("operational") == operational[1]["id"]:
                outcome = o
    return {"head": H, "brief": V, "reasons": reasons, "impl": not reasons, "envs": envs, "prod": prod,
            "prev": prev, "operational": operational, "signoffs": signoffs, "outcome": outcome}


def summary_text(st, data):
    if st["outcome"]:
        return f"Outcome measured; operational (production {st['operational'][0]})"
    if st["operational"]:
        return f"Operational (production {st['operational'][0]})"
    if st["prod"]:
        text = "Workflow verified (production " + ", ".join(x["env"] for x in st["prod"]) + ")"
        return text + ("; acceptance recorded" if st["signoffs"] else "")
    if st["prev"]:
        text = ("Workflow verified (preview " + ", ".join(x["env"] for x in st["prev"])
                + "); production: pending deployment")
        for b in active_blockers(data):
            if b["action"] == "deploy-production":
                return text + f" (blocker: {one_line(b['reason'])})"
        return text
    if st["impl"]:
        return f"Implemented at {st['head']}; workflow not verified"
    return "Not implemented: " + st["reasons"][0]


def state_lines(st, data):
    out = [f"implementation: complete at {st['head']}" if st["impl"]
           else "implementation: not complete (" + "; ".join(st["reasons"]) + ")"]
    if not st["envs"]:
        out.append("workflow verified: none")
    for x in st["envs"]:
        r = x["rec"]
        if x["stale"]:
            out += [f"stale: {x['env']} {w}" for w in x["stale"]]
        elif x["failed"]:
            out.append(f"not verified: {x['env']} (failed: {', '.join(x['failed'])})")
        elif not st["impl"]:
            out.append(f"not verified: {x['env']} (implementation is not complete at {st['head']})")
        else:
            out.append(f"workflow verified: {x['env']} ({r['env_kind']}) at {r['revision']}")
    if st["operational"]:
        out.append(f"operational: yes ({st['operational'][0]} at {st['operational'][1]['revision']})")
    else:
        out.append("operational: no")
    out.append("acceptance recorded: " + ("yes (" + "; ".join(
        f"{s['role']} by {s['by']} on {s['environment']} at {s['revision']}" for s in st["signoffs"]) + ")"
        if st["signoffs"] else "no"))
    out.append("outcome measured: " + (f"yes ({one_line(st['outcome']['measure'])}: {one_line(st['outcome']['value'])})"
                                       if st["outcome"] else "no"))
    out.append("summary: " + summary_text(st, data))
    return out


def cmd_state(a, pdir, data):
    print("\n".join(state_lines(milestone_state(pdir, data, a.milestone), data)))


def verified_env(st, env, revision):
    """The environment's entry when it is Workflow verified now at that revision; otherwise a refusal."""
    x = next((e for e in st["envs"] if e["env"] == env), None)
    if not x:
        raise Refused(f"no acceptance record for environment {env}")
    if x["stale"]:
        raise Refused(f"the acceptance for {env} is stale " + " ".join(x["stale"]))
    if x["failed"]:
        raise Refused(f"the acceptance for {env} is not verified (failed: {', '.join(x['failed'])})")
    if not st["impl"]:
        raise Refused(f"implementation is not complete at {st['head']}: " + "; ".join(st["reasons"]))
    if x["rec"]["revision"] != revision:
        raise Refused(f"the acceptance for {env} is at {x['rec']['revision']}, not {revision}")
    return x


# --------------------------------------------------------------------------- acceptance

def cmd_accept(a, pdir, data):
    mdir, batch = load_batch(pdir, a.milestone)
    rev, env = need_rev(a.revision), need_env(a.environment)
    if a.env_kind == "production" and env.lower() == "local":
        raise Refused("a production acceptance needs a deployed environment, not local")
    if a.brief_version < 1:
        raise Refused("--brief-version must be a positive number")
    required, given, problems = milestone_steps(batch), {}, []
    for raw in a.check:
        mt = CHECK_RE.fullmatch(raw.strip())
        if not mt:
            raise Refused(f"--check '{raw}' must look like S1=pass@evidence/s1.txt")
        sid, result, path = mt.group(1), mt.group(2), mt.group(3)
        if sid in given:
            problems.append(f"given more than once: {sid}")
        elif sid not in required:
            problems.append(f"not a milestone step of {a.milestone}: {sid}")
        else:
            rel, sha = evidence_in(pdir, path, f"evidence of {sid}")
            given[sid] = {"result": result, "evidence": rel, "sha256": sha}
    missing = [s for s in required if s not in given]
    if missing:
        problems.append("missing checks for: " + ", ".join(missing))
    if problems:
        raise Refused("; ".join(problems))
    recs = ms(data, a.milestone).setdefault("acceptance", [])
    recs.append({
        "id": f"A{len(recs) + 1}", "revision": rev, "environment": env, "env_kind": a.env_kind,
        "brief_version": a.brief_version, "batch_sha": batch_hash(pdir, mdir, batch),
        "checks": {s: given[s] for s in required}, "limitation": (a.limitation or "").strip() or None,
        "time": now()})
    failed = [s for s in required if given[s]["result"] != "pass"]
    print(f"acceptance recorded for {a.milestone} at {rev} in {env} ({a.env_kind}): "
          f"{len(required) - len(failed)} passed, {len(failed)} failed")


def cmd_signoff(a, pdir, data):
    who = need_name(a.by, "--by")
    x = verified_env(milestone_state(pdir, data, a.milestone), need_env(a.environment), need_rev(a.revision))
    ms(data, a.milestone).setdefault("signoffs", []).append(
        {"revision": a.revision.strip(), "environment": a.environment.strip(), "by": who, "role": a.role,
         "acceptance": x["rec"]["id"], "time": now()})
    print(f"sign-off by {who} ({a.role}) recorded for {a.environment} at {a.revision}")


def cmd_operational(a, pdir, data):
    owner = need_name(a.owner, "--owner")
    env, rev = need_env(a.environment), need_rev(a.revision)
    st = milestone_state(pdir, data, a.milestone)
    x = next((e for e in st["envs"] if e["env"] == env), None)
    if not x:
        raise Refused(f"no acceptance record for environment {env}")
    if x["rec"].get("env_kind") != "production":
        raise Refused(f"{env} is not a production environment (it was accepted as {x['rec'].get('env_kind')})")
    x = verified_env(st, env, rev)
    access, _ = evidence_in(pdir, a.access_evidence, "--access-evidence")
    recovery, _ = evidence_in(pdir, a.recovery_evidence, "--recovery-evidence")
    recs = ms(data, a.milestone).setdefault("operational", [])
    recs.append(
        {"id": f"O{len(recs) + 1}", "acceptance": x["rec"]["id"], "revision": rev, "environment": env,
         "owner": owner, "access_evidence": access, "recovery_evidence": recovery, "time": now()})
    print(f"{a.milestone} is operational in {env} at {rev}, owned by {owner}")


def cmd_outcome(a, pdir, data):
    measure, value = need_name(a.measure, "--measure"), need_name(a.value, "--value")
    st = milestone_state(pdir, data, a.milestone)
    if not st["operational"]:
        raise Refused(f"{a.milestone} is not Operational; an outcome is recorded only for an operational milestone")
    rel, _ = evidence_in(pdir, a.evidence, "--evidence")
    ms(data, a.milestone).setdefault("outcomes", []).append(
        {"operational": st["operational"][1]["id"], "measure": measure, "value": value, "evidence": rel,
         "time": now()})
    print(f"outcome recorded for {a.milestone}: {one_line(measure)}")


# ------------------------------------------------------------- blockers and attempts

def need_action(x):
    x = one_line(x or "")
    if not x or len(x) > 200:
        raise Refused("--action needs a non-empty name of at most 200 characters")
    return x


def cmd_block(a, pdir, data):
    action = need_action(a.action)
    reason, clears = need_name(a.reason, "--reason"), need_name(a.clears_when, "--clears-when")
    if any(b["action"] == action for b in active_blockers(data)):
        raise Refused(f"{action} is already blocked; unblock it first")
    data.setdefault("blockers", []).append(
        {"action": action, "reason": reason, "clears_when": clears,
         "independent": (a.independent or "").strip() or None, "time": now(), "unblocked": None})
    print(f"{action} is blocked: {one_line(reason)}")


def cmd_unblock(a, pdir, data):
    action = need_action(a.action)
    who, note = need_name(a.by, "--by"), need_name(a.note, "--note")
    for b in active_blockers(data):
        if b["action"] == action:
            b["unblocked"] = {"by": who, "note": note, "time": now()}
            print(f"{action} is unblocked by {who}")
            return None
    raise Refused(f"there is no active blocker on {action}")


def cmd_attempt(a, pdir, data):
    action = need_action(a.action)
    if not (a.inputs or "").strip():
        raise Refused("--inputs needs a non-empty description of what the action used")
    rec = {"action": action, "inputs_sha256": hashlib.sha256(a.inputs.encode("utf-8")).hexdigest(),
           "result": a.result, "class": a.failure_class, "retry_when": (a.retry_when or "").strip() or None,
           "time": now()}
    if a.result == "fail":
        if not a.failure_class:
            raise Refused("a failed attempt needs --class transient|prerequisite|defect")
        if not rec["retry_when"]:
            raise Refused("a failed attempt needs --retry-when <the condition under which a retry makes sense>")
    data.setdefault("attempt_log", []).append(rec)
    print(f"{action}: {a.result} recorded")


def stopped_attempts(data, only=None):
    """(action, retry condition) for the first action with two failures of the same inputs and no pass since.
    `only` limits the check to one action."""
    by = {}
    for r in data.get("attempt_log") or []:
        by.setdefault(r["action"], []).append(r)
    for action in sorted(by):
        if only is not None and action != only:
            continue
        run, counts, stopped = [], {}, None
        for r in by[action]:
            if r["result"] == "pass":
                run, counts, stopped = [], {}, None
                continue
            run.append(r)
            counts[r["inputs_sha256"]] = counts.get(r["inputs_sha256"], 0) + 1
            if stopped is None and counts[r["inputs_sha256"]] >= 2:
                stopped = r["inputs_sha256"]
        if stopped:
            last = [r for r in run if r["inputs_sha256"] == stopped][-1]
            return action, last.get("retry_when") or "none recorded"
    return None


# ---------------------------------------------------------------------------- next

def four(action, reason, prerequisite, done):
    return [f"Action: {one_line(action)}", f"Reason: {one_line(reason)}",
            f"Prerequisite: {one_line(prerequisite)}", f"Done when: {one_line(done)}"]


def compute_next(pdir, data):
    """The four lines of `next`: the first rule that applies. Reads only; deterministic."""
    j = data.get("journal") or {}
    locked = os.path.lexists(str(pdir / ".lock"))
    for k in sorted(j):
        e = j[k]
        if e["state"] == "unknown":
            why = f"{k} is unknown: the outcome of its last write is not known"
        elif e["state"] == "pending" and not locked:
            why = f"{k} is pending and no lock is held: the holder stopped before recording the result"
        else:
            continue
        return four(f"reconcile {k}", why, "hold the lock and stage the destination listing under reads/",
                    f"{k} is done (reconcile says FOUND), or the lead has recorded a finding with resolve")
    stop = stopped_attempts(data)
    if stop:
        return four(f"ask the lead how to proceed with {stop[0]}",
                    f"{stop[0]} failed twice with the same inputs and has no pass since",
                    f"retry only when: {stop[1]}",
                    f"the lead has decided how to proceed and {stop[0]} has a recorded pass")
    blockers = active_blockers(data)
    if blockers:
        b = blockers[0]
        action = (f"do the independent work: {b['independent']} ({b['action']} stays blocked)" if b.get("independent")
                  else f"report the blocker on {b['action']} to the lead")
        return four(action, f"{b['action']} is blocked: {b['reason']}", b["clears_when"],
                    f"{b['action']} is unblocked (unblock records who cleared it)")

    product = data.get("product") or pdir.name
    cur = current_milestone(pdir, data)
    mdir = batch = None
    problems = []
    if cur:
        try:
            mdir, batch = load_batch(pdir, cur)
            problems = check_batch(pdir, data, cur, mdir, batch)
        except Refused as e:
            problems = [str(e)]
    H = head_rev(data)
    if cur and H:
        recs = checks_at(data, cur, H)
        if recs and recs[-1]["result"] == "fail":
            return four(f"diagnose the failed checks for {cur} at {H} before advancing",
                        f"the latest checks record for {cur} at {H} is fail (evidence {recs[-1]['evidence']})",
                        f"read {recs[-1]['evidence']}", "checks at the head are recorded as pass")

    intent = data.get("intent")
    if intent and not intent.get("approval"):
        return four("ask the lead to approve the creation intent", "a creation intent is recorded and not approved",
                    "the lead has read what would be created", "approve-intent is recorded")
    briefs = data.get("briefs") or []
    if briefs:
        last = briefs[-1]
        v = last["version"]
        if not last.get("approval") or not brief_file_matches(pdir, last):
            why = (f"the latest brief (v{v}) is not approved" if not last.get("approval")
                   else f"brief v{v} no longer matches its recorded hash")
            return four(f"ask the lead to approve brief v{v}", why, f"the lead has read brief v{v}",
                        f"approve-brief records v{v}")
    if cur and not data.get("destination"):
        return four("create or attach the repository and Linear project",
                    f"a batch exists for {cur} and no destination is recorded",
                    "an approved creation intent, or the lead's decision to attach existing ones",
                    "destination is recorded after a read-back")
    if cur and problems:
        return four(f"finish shaping {cur}: {problems[0]}",
                    f"validate lists {len(problems)} problem(s) in the batch for {cur}", "none",
                    "validate prints VALID")
    if cur:
        plain = sorted((d for d in batch["drafts"] if not d.get("provisional_on")), key=lambda d: draft_key(d["id"]))
        unclear = [(d["id"], clarity_status(pdir, data, cur, mdir, d)) for d in plain]
        unclear = [(t, s) for t, s in unclear if s != "CLEAR"]
        if unclear:
            return four("run the clarity check on " + ", ".join(t for t, _ in unclear),
                        "no current CLEAR verdict: " + "; ".join(f"{t} ({s})" for t, s in unclear), "none",
                        "every draft has a current CLEAR verdict, or the lead's decision (clarity)")
        diff = approval_diff(pdir, data, cur)
        if diff is None:
            return four(f"approve the batch for {cur}",
                        f"the batch for {cur} is valid and every draft is clear, but no approval is recorded",
                        "the lead has seen every draft in full and the destination",
                        "approval-status prints APPROVAL MATCHES")
        if diff:
            return four(f"approve the batch for {cur} (changed: {', '.join(diff)})",
                        f"the approval recorded for {cur} no longer matches: {', '.join(diff)}",
                        "the lead has seen every draft in full and the destination",
                        "approval-status prints APPROVAL MATCHES")
        findings = ms_get(data, cur, "findings", {}) or {}
        waiting = sorted(((d["id"], d["provisional_on"]) for d in batch["drafts"] if d.get("provisional_on")),
                         key=lambda p: draft_key(p[0]))
        revise = [(t, x) for t, x in waiting if x in findings]
        if revise:
            ts = [t for t, _ in revise]
            xs = sorted({x for _, x in revise}, key=draft_key)
            each = "; ".join(f"{t} has confirmed_after: {x} and no provisional_on" for t, x in revise)
            return four(f"revise or confirm {', '.join(ts)} after the findings of {', '.join(xs)}",
                        f"{', '.join(ts)} {'is' if len(ts) == 1 else 'are'} provisional on {', '.join(xs)} and the "
                        "findings are recorded (" + ", ".join(f"milestones/{cur}/findings-{x}.md" for x in xs) + ")",
                        f"the findings of {', '.join(xs)} are recorded (findings)",
                        f"{each}, {'its' if len(ts) == 1 else 'their'} clarity is CLEAR, and the batch is "
                        "approved again")
        unpublished = [d["id"] for d in plain
                       if (j.get(f"{product}/{cur}/{d['id']}") or {}).get("state") != "done"]
        if unpublished:
            names = ", ".join(unpublished)
            return four(f"publish the approved drafts of {cur}: {names}", f"no done issue entry for {names}",
                        "approval-status prints APPROVAL MATCHES; take the lock before the first write",
                        "every approved draft has an issue entry in state done (journal)")
        bdrafts = {d["id"]: d for d in batch["drafts"]}
        entries = [e for e in active_issue_entries(data, cur, batch) if e["state"] == "done"]

        def desc(e):
            return f"{e['remote_id']} ({e['draft']})"
        for e in entries:
            st_ = ticket_status(data, e)
            if st_ in ("in_progress", "pr_open"):
                return four(f"/work {e['remote_id']}", f"ticket {desc(e)} is {st_}", "none",
                            f"ticket {e['remote_id']} reaches pr_ready or merged (record it with ticket)")
        by_draft = {e["draft"]: e for e in entries}
        for e in entries:
            if ticket_status(data, e) in (None, "todo"):
                deps = [x for x in (bdrafts[e["draft"]].get("depends") or []) if x in bdrafts] \
                    if e["draft"] in bdrafts else []
                if all(x in by_draft and ticket_status(data, by_draft[x]) == "merged" for x in deps):
                    return four(f"/work {e['remote_id']}",
                                f"ticket {desc(e)} is todo and every draft it depends on is merged",
                                "draft dependencies merged: " + ", ".join(deps) if deps else "none",
                                f"ticket {e['remote_id']} reaches pr_ready or merged (record it with ticket)")
        for e in entries:
            if ticket_status(data, e) == "pr_ready":
                pr = ((data.get("tickets") or {}).get(e["key"]) or {}).get("pr")
                return four(f"awaiting owner review and merge of {desc(e)}",
                            f"ticket {desc(e)} is pr_ready" + (f" (pull request #{pr})" if pr else ""),
                            "this action is the owner's: review and merge the pull request",
                            f"ticket {e['remote_id']} is recorded as merged")
        ask = [(t, x) for t, x in waiting if x not in findings and x in by_draft
               and ticket_status(data, by_draft[x]) == "merged"]
        if ask:
            ts = [t for t, _ in ask]
            xs = sorted({x for _, x in ask}, key=draft_key)
            many = len(xs) > 1
            return four(f"record the findings of {', '.join(xs)} (its ticket is merged)" if not many
                        else f"record the findings of {', '.join(xs)} (their tickets are merged)",
                        f"{', '.join(ts)} {'is' if len(ts) == 1 else 'are'} provisional on {', '.join(xs)}, whose "
                        f"{'tickets are' if many else 'ticket is'} merged and has no findings recorded",
                        "the investigation's findings are written to a file inside the product folder",
                        f"findings is recorded for {', '.join(xs)}")
        st = milestone_state(pdir, data, cur)
        all_entries = active_issue_entries(data, cur, batch)
        if not waiting and all(e["state"] == "done" and ticket_status(data, e) == "merged" for e in all_entries):
            current = [x for x in st["envs"] if not x["stale"]]
            if not any(not x["failed"] for x in current):
                why = (f"all {len(all_entries)} issue entries of {cur} are merged and there is no current "
                       "acceptance record" + (" that passes every check" if current else ""))
                return four(f"run accept-milestone for {cur}", why,
                            "the integration branch head is read (head) and the profile's checks run at it",
                            "accept records every milestone step and state reports Workflow verified")
        if st["prev"] and not st["prod"]:
            return four("deploy to production, or record why not",
                        "Workflow verified in preview " + ", ".join(x["env"] for x in st["prev"])
                        + "; no production environment is verified",
                        "this action is the lead's: the lead deploys, or records why not "
                        "(block --action deploy-production)",
                        "a production environment is verified (accept), or the reason is recorded")
        nxt = f"M{int(cur[1:]) + 1}"
        why = f"no earlier rule applies ({cur}: {summary_text(st, data)})"
        if waiting:
            why += "; drafts waiting on an investigation: " + ", ".join(f"{t} (on {x})" for t, x in waiting)
    else:
        nxt, why = "M1", "no milestone has a batch yet"
    if not briefs:
        return four("shape the brief", "no brief is recorded",
                    "an idea, a client message or an audit saved under inputs/",
                    "a brief is recorded (brief) and approved (approve-brief)")
    return four(f"shape the next milestone ({nxt})", why, f"an approved brief (v{latest_valid_brief(pdir, data)})",
                f"a valid batch for {nxt} exists (validate prints VALID)")


def cmd_next(a, pdir, data):
    print("\n".join(compute_next(pdir, data)))


# ----------------------------------------------------------------------------- runs

def cmd_run_start(a, pdir, data):
    need_milestone(a.milestone)
    limits, who = need_name(a.limits, "--limits"), need_name(a.by, "--by")
    runs = data.setdefault("runs", [])
    rid = f"R{len(runs) + 1}"
    runs.append({"id": rid, "milestone": a.milestone, "eligible": a.eligible == "yes", "limits": limits, "by": who,
                 "started": now(), "outcome": None, "note": None, "ended": None})
    print(rid)


def cmd_run_end(a, pdir, data):
    note = need_name(a.note, "--note")
    run = next((r for r in data.get("runs") or [] if r["id"] == a.run), None)
    if not run:
        raise Refused(f"there is no run {a.run}")
    if run.get("ended"):
        raise Refused(f"run {a.run} already ended ({run['outcome']}); runs are never changed or deleted")
    run.update(outcome=a.outcome, note=note, ended=now())
    print(f"{a.run}: {a.outcome}")


def cmd_runs(a, pdir, data):
    runs = data.get("runs") or []
    for r in runs:
        print(f"{r['id']} {r['milestone']} eligible={'yes' if r['eligible'] else 'no'} by={r['by']} "
              f"started={r['started']} outcome={r['outcome'] or 'not ended'} limits={one_line(r['limits'])}")
    if not runs:
        print("no runs recorded")
    counted = [r for r in runs if r["eligible"]]
    print("eligible runs:")
    for o in RUN_OUTCOMES:
        print(f"  {o}: {sum(1 for r in counted if r['outcome'] == o)}")
    print(f"  not ended: {sum(1 for r in counted if not r['outcome'])}")
    print(f"ineligible runs (listed, not counted): {len(runs) - len(counted)}")


# --------------------------------------------------------------------------- status

def cmd_status(a, pdir, data):
    print(f"folder: {real(pdir)}")
    print(f"canary: {data.get('canary')}")
    print(f"name: {data.get('name')}")
    print(f"client: {data.get('client') or 'none'}")
    print(f"destination: {dest_text(data.get('destination'))}")
    briefs = data.get("briefs") or []
    print("briefs: " + ("; ".join(f"v{b['version']} " + (f"approved by {b['approval']['approved_by']}"
                                                           if b.get("approval") else "not approved")
                                  for b in briefs) or "none"))
    ids = milestone_ids(pdir, data)
    for m in ids:
        try:
            desc = f"{len(load_batch(pdir, m)[1]['drafts'])} drafts"
        except (Refused, KeyError, TypeError):
            desc = "no readable batch"
        diff = approval_diff(pdir, data, m)
        desc += (", batch not approved" if diff is None else ", batch approved (matches)" if not diff
                 else f", batch approved (does not match: {', '.join(diff)})")
        print(f"milestone {m}: {desc}")
    if not ids:
        print("milestones: none")
    print("journal: " + ", ".join(f"{k} {v}" for k, v in journal_counts(data).items()))
    print("\n".join(compute_next(pdir, data)))


# ------------------------------------------------------------------------- main

def build_parser():
    p = argparse.ArgumentParser(prog="portfolio.py", description="Product record for fahmad-pipeline")
    sub = p.add_subparsers(dest="cmd", required=True)

    def prod(name, session=True, **kw):
        s = sub.add_parser(name, **kw)
        s.add_argument("product")
        if session:
            s.add_argument("--session", default=None)
        return s

    s = prod("init")
    s.add_argument("--name", required=True)
    s.add_argument("--client", default="")
    s = prod("bind", session=False)
    s.add_argument("--session", default=None)
    s = sub.add_parser("bound")
    s.add_argument("--session", default=None)
    s = prod("check-path")
    s.add_argument("path")
    prod("context")
    s = prod("context-save")
    s.add_argument("--label", required=True)
    s.add_argument("--file", required=True)
    s = prod("brief")
    s.add_argument("--file", required=True)
    s = prod("approve-brief")
    s.add_argument("--version", required=True, type=int)
    s.add_argument("--approved-by", required=True, dest="approved_by")
    s = prod("validate")
    s.add_argument("--milestone", required=True)
    s = prod("clarity")
    s.add_argument("--milestone", required=True)
    s.add_argument("--draft", required=True)
    s.add_argument("--verdict", required=True, choices=["CLEAR", "NEEDS_CLARIFICATION", "NOT_ACTIONABLE"])
    s.add_argument("--reason", required=True)
    s.add_argument("--decided-by", dest="decided_by", default=None)
    s = prod("intent")
    s.add_argument("--linear-team", required=True, dest="linear_team")
    s.add_argument("--project-name", dest="project_name", default=None)
    s.add_argument("--repo-owner", dest="repo_owner", default=None)
    s.add_argument("--repo-name", dest="repo_name", default=None)
    s.add_argument("--visibility", choices=["private", "public"], default=None)
    s = prod("approve-intent")
    s.add_argument("--approved-by", required=True, dest="approved_by")
    s = prod("destination")
    s.add_argument("--repo-remote", required=True, dest="repo_remote")
    s.add_argument("--linear-team-id", required=True, dest="linear_team_id")
    s.add_argument("--project-id", required=True, dest="project_id")
    s.add_argument("--repo-how", required=True, dest="repo_how", choices=["created", "attached"])
    s.add_argument("--project-how", required=True, dest="project_how", choices=["created", "attached"])
    s.add_argument("--replace", action="store_true")
    s.add_argument("--approved-by", dest="approved_by", default=None)
    s.add_argument("--published", choices=["keep", "replan"], default=None)
    s.add_argument("--published-listing", dest="published_listing", default=None)
    s.add_argument("--progress", choices=["keep", "reset"], default=None)
    s = prod("check-destination")
    s.add_argument("--repo-remote", required=True, dest="repo_remote")
    s.add_argument("--linear-team-id", required=True, dest="linear_team_id")
    s.add_argument("--project-id", required=True, dest="project_id")
    s = prod("approve-batch")
    s.add_argument("--milestone", required=True)
    s.add_argument("--approved-by", required=True, dest="approved_by")
    s = prod("approval-status")
    s.add_argument("--milestone", required=True)

    def holder(s):
        s.add_argument("--holder", default=None)
        return s

    holder(prod("lock"))
    s = holder(prod("unlock"))
    s.add_argument("--force", action="store_true")
    s.add_argument("--by", default=None)
    prod("plan-creation")
    s = prod("publish-plan")
    s.add_argument("--milestone", required=True)
    s = holder(prod("begin"))
    s.add_argument("entry")
    s = holder(prod("done"))
    s.add_argument("entry")
    s.add_argument("--remote-id", required=True, dest="remote_id")
    s.add_argument("--written-file", dest="written_file", default=None)
    s = holder(prod("unknown"))
    s.add_argument("entry")
    s.add_argument("--reason", required=True)
    s = holder(prod("failed"))
    s.add_argument("entry")
    s.add_argument("--reason", required=True)
    s.add_argument("--class", required=True, dest="failure_class", choices=["transient", "prerequisite", "defect"])
    s = holder(prod("reconcile"))
    s.add_argument("entry")
    s.add_argument("--candidates", required=True)
    s = prod("resolve")
    s.add_argument("entry")
    s.add_argument("--by", required=True)
    s.add_argument("--note", required=True)
    g = s.add_mutually_exclusive_group(required=True)
    g.add_argument("--found", default=None)
    g.add_argument("--absent", action="store_true")
    s = sub.add_parser("verify-mechanism")
    s.add_argument("--name", required=True)
    s.add_argument("--provider", required=True, choices=["linear", "github"])
    s.add_argument("--evidence", required=True)
    s.add_argument("--by", required=True)
    s = holder(prod("safe-repeat"))
    s.add_argument("entry")
    s.add_argument("--mechanism", required=True)
    prod("journal")
    s = prod("update-check")
    s.add_argument("entry")
    s.add_argument("--remote-file", required=True, dest="remote_file")
    s.add_argument("--base-sha", required=True, dest="base_sha")
    s.add_argument("--proposed-file", required=True, dest="proposed_file")
    s.add_argument("--approved-by", dest="approved_by", default=None)
    s = prod("written")
    s.add_argument("entry")
    s.add_argument("--file", required=True)

    # package 1c
    s = prod("findings")
    s.add_argument("--milestone", required=True)
    s.add_argument("--draft", required=True)
    s.add_argument("--file", required=True)
    s = prod("ticket")
    s.add_argument("key")
    s.add_argument("--status", required=True, choices=list(TICKET_STATUSES))
    s.add_argument("--pr", type=int, default=None)
    s.add_argument("--merge-sha", dest="merge_sha", default=None)
    s = prod("head")
    s.add_argument("--revision", required=True)
    s.add_argument("--branch", default=None)
    s = prod("checks")
    s.add_argument("--milestone", required=True)
    s.add_argument("--revision", required=True)
    s.add_argument("--result", required=True, choices=["pass", "fail"])
    s.add_argument("--evidence", required=True)
    s = prod("accept")
    s.add_argument("--milestone", required=True)
    s.add_argument("--revision", required=True)
    s.add_argument("--environment", required=True)
    s.add_argument("--env-kind", required=True, dest="env_kind", choices=["preview", "production"])
    s.add_argument("--brief-version", required=True, dest="brief_version", type=int)
    s.add_argument("--check", action="append", required=True)
    s.add_argument("--limitation", default=None)
    s = prod("signoff")
    s.add_argument("--milestone", required=True)
    s.add_argument("--revision", required=True)
    s.add_argument("--environment", required=True)
    s.add_argument("--by", required=True)
    s.add_argument("--role", required=True, choices=["lead", "client"])
    s = prod("operational")
    s.add_argument("--milestone", required=True)
    s.add_argument("--revision", required=True)
    s.add_argument("--environment", required=True)
    s.add_argument("--owner", required=True)
    s.add_argument("--access-evidence", required=True, dest="access_evidence")
    s.add_argument("--recovery-evidence", required=True, dest="recovery_evidence")
    s = prod("outcome")
    s.add_argument("--milestone", required=True)
    s.add_argument("--measure", required=True)
    s.add_argument("--value", required=True)
    s.add_argument("--evidence", required=True)
    s = prod("state")
    s.add_argument("--milestone", required=True)
    s = prod("block")
    s.add_argument("--action", required=True)
    s.add_argument("--reason", required=True)
    s.add_argument("--clears-when", required=True, dest="clears_when")
    s.add_argument("--independent", default=None)
    s = prod("unblock")
    s.add_argument("--action", required=True)
    s.add_argument("--by", required=True)
    s.add_argument("--note", required=True)
    s = prod("attempt")
    s.add_argument("--action", required=True)
    s.add_argument("--inputs", required=True)
    s.add_argument("--result", required=True, choices=["pass", "fail"])
    s.add_argument("--class", dest="failure_class", choices=["transient", "prerequisite", "defect"], default=None)
    s.add_argument("--retry-when", dest="retry_when", default=None)
    prod("next")
    s = prod("run-start")
    s.add_argument("--milestone", required=True)
    s.add_argument("--eligible", required=True, choices=["yes", "no"])
    s.add_argument("--limits", required=True)
    s.add_argument("--by", required=True)
    s = prod("run-end")
    s.add_argument("--run", required=True)
    s.add_argument("--outcome", required=True, choices=list(RUN_OUTCOMES))
    s.add_argument("--note", required=True)
    prod("runs")
    prod("status")
    return p


# Commands that change the record: they get (args, product dir, data); the audit entry and the save follow.
WRITERS = {
    "bind": cmd_bind, "context-save": cmd_context_save, "brief": cmd_brief, "approve-brief": cmd_approve_brief,
    "clarity": cmd_clarity, "intent": cmd_intent, "approve-intent": cmd_approve_intent,
    "destination": cmd_destination, "approve-batch": cmd_approve_batch,
    "lock": cmd_lock, "unlock": cmd_unlock, "plan-creation": cmd_plan_creation, "publish-plan": cmd_publish_plan,
    "begin": cmd_begin, "done": cmd_done, "unknown": cmd_unknown, "failed": cmd_failed,
    "reconcile": cmd_reconcile, "resolve": cmd_resolve, "safe-repeat": cmd_safe_repeat, "written": cmd_written,
    "findings": cmd_findings, "ticket": cmd_ticket, "head": cmd_head, "checks": cmd_checks, "accept": cmd_accept,
    "signoff": cmd_signoff, "operational": cmd_operational, "outcome": cmd_outcome, "block": cmd_block,
    "unblock": cmd_unblock, "attempt": cmd_attempt, "run-start": cmd_run_start, "run-end": cmd_run_end,
}
# Commands that only read.
READERS = {
    "check-path": cmd_check_path, "context": cmd_context, "validate": cmd_validate,
    "check-destination": cmd_check_destination, "approval-status": cmd_approval_status,
    "journal": cmd_journal, "update-check": cmd_update_check,
    "state": cmd_state, "next": cmd_next, "runs": cmd_runs, "status": cmd_status,
}


def main(argv=None):
    a = build_parser().parse_args(argv)
    try:
        check_root()
        if a.cmd == "bound":
            cmd_bound(a)
        elif a.cmd == "init":
            product_dir(a.product)  # a bad id is refused before any lock file exists
            with file_lock(lock_path(a.product), f"product {a.product}"):
                cmd_init(a)
        elif a.cmd == "verify-mechanism":
            with file_lock(lock_path(), "the mechanisms registry"):
                cmd_verify_mechanism(a)
        else:
            pdir = product_dir(a.product)
            if a.cmd in WRITERS:
                record_file(pdir)  # refuse an uninitialised or linked product before taking a lock
                with file_lock(lock_path(a.product), f"product {a.product}"):
                    data = load(pdir)
                    check_session(a, a.product)
                    if WRITERS[a.cmd](a, pdir, data) != NOOP:
                        audit(data, a.cmd, vars_of(a))
                        save(pdir, data)
            else:
                data = load(pdir)
                check_session(a, a.product)
                READERS[a.cmd](a, pdir, data)
    except Refused as e:
        print(f"REFUSED: {e}")
        return EXIT_REFUSED
    except Unresolved as e:
        print(f"UNRESOLVED: {e}")
        return EXIT_UNRESOLVED
    return 0


if __name__ == "__main__":
    sys.exit(main())
