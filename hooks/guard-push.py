#!/usr/bin/env python3
"""guard-push.py - works out where a `git push` would send commits, for guard-git.sh.

Input : the PreToolUse hook JSON on stdin (uses tool_input.command and cwd).
Output: nothing and exit 0 = allow; a plain reason on stdout and exit 0 = deny.
        Any other outcome (crash, non-zero exit) is treated by the caller as a deny: the check fails closed.
Env   : GUARD_PROTECTED = space-separated branch names nobody pushes to directly (default "main dev").

Why this is a program and not a regular expression: whether `git push origin HEAD` is safe depends on which
branch HEAD is, in which repository. That repository may be named by `git -C <dir>`, `--git-dir`, `GIT_DIR=`,
a `cd <dir> &&` earlier in the command, or `bash -c '...'`. Read-only git commands are run to resolve it.
It only reads command text and repository settings; it never pushes.

Rule of thumb throughout: when something that decides the destination cannot be known from the command text
(an unresolved variable, a repository that cannot be found, an earlier command that may change the branch or the
push settings, settings injected by -c or GIT_CONFIG_*), the push is denied rather than guessed.

Repository setting `pipeline.localonly` (multi-valued) lists branches that must never be pushed from that clone,
for example `git config --add pipeline.localonly my-private-branch`.
"""
import json
import os
import re
import shlex
import subprocess
import sys

PROTECTED = os.environ.get("GUARD_PROTECTED", "main dev").split()
SHELLS = {"bash", "sh", "zsh", "dash", "ksh"}
WRAPPERS = {"sudo", "env", "command", "exec", "time", "nohup", "builtin", "xargs", "nice",
            "if", "while", "until", "then", "do", "else", "elif", "!", "{", "}"}
GIT_VALUE_OPTS = {"-C", "-c", "--git-dir", "--work-tree", "--namespace", "--exec-path", "--super-prefix",
                  "--config-env", "--attr-source"}
PUSH_VALUE_OPTS = {"-o", "--push-option", "--repo", "--receive-pack", "--exec"}
PUNCT = set("();<>|&")
PIPES = {"|", "|&"}
# git does not let an alias shadow these, so there is no alias to look up for them
BUILTINS = {"add", "am", "apply", "archive", "bisect", "blame", "branch", "bundle", "cat-file", "checkout",
            "cherry", "cherry-pick", "clean", "clone", "commit", "commit-tree", "config", "count-objects", "describe",
            "diff", "diff-tree", "difftool", "fetch", "for-each-ref", "format-patch", "fsck", "gc", "grep", "hash-object",
            "help", "init", "log", "ls-files", "ls-remote", "ls-tree", "maintenance", "merge", "merge-base", "mv",
            "name-rev", "notes", "pull", "range-diff", "rebase", "reflog", "remote", "repack", "reset", "restore",
            "rev-list", "rev-parse", "revert", "rm", "shortlog", "show", "show-ref", "sparse-checkout", "stash", "status",
            "submodule", "switch", "symbolic-ref", "tag", "update-index", "update-ref", "var", "version", "worktree",
            "write-tree"}
HEAD_MUTATORS = {"checkout", "switch", "symbolic-ref", "branch", "bisect", "clone", "init"}   # may change which branch HEAD is
CONFIG_MUTATORS = {"config", "remote", "init", "clone"}                                       # may change push settings


class Deny(Exception):
    pass


class Unknown(Exception):
    """The repository or branch a push refers to cannot be determined from the command text."""


class State:
    """What earlier commands on the same line may already have changed in the repository (shared by subshells)."""
    def __init__(self):
        self.head = False
        self.config = False


class Ctx:
    def __init__(self, cwd):
        self.cwd = cwd
        self.unknown = cwd is None

    def copy(self):
        c = Ctx(self.cwd)
        c.unknown = self.unknown
        return c


class Repo:
    def __init__(self, directory, gitdir, unknown, overrides):
        self.directory, self.gitdir, self.unknown, self.overrides = directory, gitdir, unknown, overrides

    @property
    def base(self):
        return (["git"] + (["-C", self.directory] if self.directory and not self.unknown else [])
                + (["--git-dir=" + self.gitdir] if self.gitdir else []))


# ---------------------------------------------------------------- command text -> simple commands

def strip_comments(cmd):
    """Remove # comments (outside quotes), so `git push ... # --dry-run` does not look like a dry run."""
    out, i, n, quote = [], 0, len(cmd), None
    while i < n:
        c = cmd[i]
        if quote:
            out.append(c)
            if c == "\\" and quote == '"' and i + 1 < n:
                out.append(cmd[i + 1])
                i += 2
                continue
            if c == quote:
                quote = None
        elif c == "\\" and i + 1 < n:
            out.append(c + cmd[i + 1])
            i += 2
            continue
        elif c in "'\"":
            quote = c
            out.append(c)
        elif c == "#" and (i == 0 or cmd[i - 1] in " \t\n;&|()"):
            while i < n and cmd[i] != "\n":
                i += 1
            continue
        else:
            out.append(c)
        i += 1
    return "".join(out)


def command_substitutions(text, heredoc=False):
    """Contents of $( ... ) and `...` that the shell would run, wherever they sit (also inside double quotes).
    Single quotes make text literal, except in a heredoc body, where a quote character is only a character."""
    found, i, n, quote = [], 0, len(text), None
    while i < n:
        c = text[i]
        if c == "\\" and quote != "'" and i + 1 < n:
            i += 2
            continue
        if quote == "'":
            if c == "'":
                quote = None
        elif c == "'" and not heredoc and quote is None:
            quote = "'"
        elif c == '"' and not heredoc:
            quote = None if quote == '"' else '"'
        elif c == "$" and text[i + 1:i + 2] == "(":
            depth, j = 1, i + 2
            while j < n and depth:
                depth += (text[j] == "(") - (text[j] == ")")
                j += 1
            found.append(text[i + 2:j - 1] if depth == 0 else text[i + 2:])
            i = j
            continue
        elif c == "`":
            j = text.find("`", i + 1)
            found.append(text[i + 1:j] if j != -1 else text[i + 1:])
            i = j + 1 if j != -1 else n
            continue
        i += 1
    return found


def strip_heredocs(cmd):
    """Return (command without heredoc bodies, substitutions that the shell runs inside unquoted heredoc bodies).
    A quoted heredoc body is only text; an unquoted one still runs $( ) and backticks."""
    kept, pending, extras = [], [], []
    for line in cmd.split("\n"):
        if pending:
            delimiter, quoted = pending[0]
            if line.strip() == delimiter:
                pending.pop(0)
            elif not quoted:
                extras.extend(command_substitutions(line, heredoc=True))
            continue
        kept.append(line)
        pending.extend(heredoc_starts(line))
    return "\n".join(kept), extras


HEREDOC_START = re.compile(r"(?<!<)<<(?!<)-?\s*(['\"]?)([A-Za-z_][A-Za-z0-9_]*)\1")


def heredoc_starts(line):
    """(delimiter, quoted) for each heredoc the shell really starts on this line: not one inside a comment or quotes."""
    line = strip_comments(line)

    def mask(m):      # a quoted span hides any << inside it, unless it is the delimiter itself (<<'EOF')
        return m.group(0) if re.search(r"<<-?\s*$", line[:m.start()]) else "Q"

    masked = re.sub(r"'[^']*'|\"(?:\\.|[^\"\\])*\"", mask, line)
    return [(m.group(2), bool(m.group(1))) for m in HEREDOC_START.finditer(masked)]


def tokenize(cmd):
    cmd = cmd.replace("`", " ; ").replace("\n", " ; ")
    lex = shlex.shlex(cmd, posix=True, punctuation_chars=True)
    lex.whitespace_split = True
    lex.commenters = ""
    return list(lex)


def segments(tokens):
    """Yield (kind, words, terminator): kind is None for a simple command, or '(' / ')' so cd can be scoped.
    terminator is the operator that ended the command ('|', '&&', ';', ...; '' at the end)."""
    words, i = [], 0
    while i < len(tokens):
        tok = tokens[i]
        if tok and set(tok) <= PUNCT:
            if "<" in tok or ">" in tok:            # a redirection: skip its target (and a file-descriptor digit before it)
                if words and words[-1].isdigit():
                    words.pop()
                i += 2
                continue
            if words:
                yield None, words, tok
                words = []
            for ch in tok:                           # a token such as ");" holds a paren and a separator
                if ch in "()":
                    yield ch, [], tok
        else:
            words.append(tok)
        i += 1
    if words:
        yield None, words, ""


# ---------------------------------------------------------------- git and configuration

def run_git(base, *args):
    """Run a read-only git command. If git cannot be run at all, stop: guessing 'not a repository' would fail open."""
    try:
        return subprocess.run(base + list(args), capture_output=True, text=True, timeout=10)
    except Exception:
        raise Unknown("git could not be run, so the repository cannot be checked")


def cfg_values(repo, key):
    """All values of a setting: the repository's files, then -c overrides from this command (which win)."""
    r = run_git(repo.base, "config", "--get-all", key)
    values = [v for v in r.stdout.split("\n") if v] if r.returncode == 0 else []
    return values + [v for k, v in repo.overrides if k == key.lower()]


def cfg_last(repo, key):
    values = cfg_values(repo, key)
    return values[-1] if values else None


def configured_push_specs(repo, remote):
    """Refspecs from remote.<name>.push (all remotes when none is named), including -c overrides."""
    pattern = r"^remote\..*\.push$" if remote is None else r"^remote\.%s\.push$" % re.escape(remote)
    r = run_git(repo.base, "config", "--get-regexp", pattern)
    specs = [line.split(" ", 1)[1] for line in r.stdout.split("\n") if " " in line] if r.returncode == 0 else []
    return specs + [v for k, v in repo.overrides if re.match(pattern, k, re.I)]


def git_bool(value):
    """Git's boolean rules: true/yes/on, false/no/off/empty, or an integer (any nonzero is true).
    Anything else is a configuration error in git; treat it as true so the push is not waved through."""
    v = value.strip().lower()
    if v in ("true", "yes", "on"):
        return True
    if v in ("false", "no", "off", ""):
        return False
    m = re.match(r"^([+-]?\d+)[kmg]?$", v)
    return bool(int(m.group(1))) if m else True


def mirror_remote(repo, remote):
    """Name of a selected remote whose effective remote.<name>.mirror is true (then a plain push mirrors every ref).
    The last setting wins, and -c overrides come after the files."""
    pattern = r"^remote\..*\.mirror$" if remote is None else r"^remote\.%s\.mirror$" % re.escape(remote)
    r = run_git(repo.base, "config", "--type=bool", "--get-regexp", pattern)
    if r.returncode not in (0, 1):
        raise Deny("a remote's mirror setting is not a valid boolean, so the push cannot be checked.")
    effective = {}
    for line in r.stdout.split("\n") if r.returncode == 0 else []:
        key, _, value = line.partition(" ")           # --type=bool prints a canonical true or false
        if key:
            effective[key.lower()] = value.strip() == "true"
    for key, value in repo.overrides:
        if re.match(pattern, key, re.I):
            effective[key.lower()] = git_bool(value)
    for key, on in effective.items():
        if on:
            return key[len("remote."):-len(".mirror")]
    return None


def short(ref):
    for prefix in ("refs/heads/", "heads/"):
        if ref.startswith(prefix):
            return ref[len(prefix):]
    return ref


def current_branch(repo):
    """Branch name HEAD points to in the target repository; None when detached or not a repository."""
    r = run_git(repo.base, "symbolic-ref", "-q", "--short", "HEAD")
    return r.stdout.strip() if r.returncode == 0 and r.stdout.strip() else None


# ---------------------------------------------------------------- paths (Windows)

def msys_to_drive(path):
    """/c/Users/x -> C:/Users/x (how Git Bash on Windows writes a drive path); anything else is returned as is."""
    m = re.match(r"^/([A-Za-z])(/.*)?$", path)
    return m.group(1).upper() + ":" + (m.group(2) or "/") if m else path


def to_native(path):
    """Git Bash on Windows writes /c/Users/x or /tmp/x, but native Python and git need C:/Users/x."""
    if os.name != "nt" or not path.startswith("/"):
        return path
    converted = msys_to_drive(path)
    if converted != path:
        return converted
    try:
        r = subprocess.run(["cygpath", "-m", path], capture_output=True, text=True, timeout=10)
        if r.returncode == 0 and r.stdout.strip():
            return r.stdout.strip()
    except Exception:
        pass
    return path


def say(message):
    """Write a line with a plain newline; print() would write \\r\\n on Windows and corrupt the hook's JSON."""
    sys.stdout.buffer.write((message + "\n").encode("utf-8", "replace"))
    sys.stdout.flush()


def resolve_dir(base_dir, path, base_unknown):
    """Directory a cd or -C leads to; None when it cannot be known from the text (variables, `cd -`)."""
    if path is None or re.search(r"[$`]", path) or path == "-":
        return None
    path = to_native(os.path.expanduser(path))
    if os.path.isabs(path):
        return path
    return None if base_unknown or base_dir is None else os.path.join(base_dir, path)


# ---------------------------------------------------------------- the push itself

def local_only_names(repo):
    return set(cfg_values(repo, "pipeline.localonly"))


def check_spec(spec, repo, local_only, where):
    """One refspec from the command line or from remote.<name>.push."""
    spec = spec.lstrip("+")
    if spec == ":":
        raise Deny("the matching refspec ':' pushes every branch that exists on both sides, including protected ones.")
    if re.search(r"[$`*?\[]", spec):
        raise Deny("the refspec %r has a variable or wildcard, so where it pushes cannot be checked." % spec)
    src, colon, dst = spec.partition(":")
    if colon and not src:
        raise Deny("deleting a remote branch is not allowed.")
    head = None
    if "HEAD" in (src, dst) or "@" in (src, dst):
        head = current_branch(repo) or ""            # "" = detached or not a repository
    if src in ("HEAD", "@"):
        src = head
    if not colon or dst == "":
        dst = src
    elif dst in ("HEAD", "@"):
        dst = head
    for name in (short(src or ""), short(dst or "")):
        if name and name in local_only:
            raise Deny("branch %s is marked local-only (git config pipeline.localonly) and is never pushed." % name)
    if short(dst or "") in PROTECTED:
        raise Deny("direct push to protected branch %s%s. Changes reach it through a pull request."
                   % (short(dst), where))


def check_push(rest, repo, st):
    positional, dry, j = [], False, 0
    while j < len(rest):
        a = rest[j]
        if a == "--":
            positional += rest[j + 1:]
            break
        if a.startswith("--"):
            name = a.partition("=")[0]
            if name == "--dry-run":
                dry = True
            elif name == "--no-dry-run":
                dry = False
            elif name in ("--all", "--mirror", "--branches"):
                raise Deny("%s pushes every branch, including protected ones." % name)
            elif name in ("--delete", "--prune"):
                raise Deny("%s deletes remote branches, which is not allowed." % name)
            elif name in PUSH_VALUE_OPTS and "=" not in a:
                j += 1
        elif a.startswith("-") and len(a) > 1:
            for k, ch in enumerate(a[1:]):
                if ch == "n":
                    dry = True
                elif ch == "d":
                    raise Deny("-d deletes a remote branch, which is not allowed.")
                elif ch == "o":
                    if k == len(a) - 2:
                        j += 1
                    break
        else:
            positional.append(a)
        j += 1
    if dry:
        return
    if repo.unknown:
        raise Unknown("the repository this push runs in cannot be determined from the command")
    remote = positional[0] if positional else None
    refspecs = positional[1:]
    needs_head = (not refspecs) or any(s.lstrip("+").split(":")[0] in ("HEAD", "@") or s.rpartition(":")[2] in ("HEAD", "@")
                                       for s in refspecs)
    if st.config:
        raise Unknown("an earlier command on this line may change the push settings")
    if needs_head and st.head:
        raise Unknown("an earlier command on this line may change the current branch")
    local_only = local_only_names(repo)
    where = " (repository %s)" % repo.directory if repo.directory else ""
    mirrored = mirror_remote(repo, remote)
    if mirrored:
        raise Deny("remote %s has mirror enabled, so a push to it updates every ref, including protected branches." % mirrored)

    if refspecs:
        for spec in refspecs:
            check_spec(spec, repo, local_only, where)
        if any(":" not in s for s in refspecs):      # a source-only refspec is mapped by remote.<name>.push too
            for spec in configured_push_specs(repo, remote):
                check_spec(spec, repo, local_only, where)
        return
    # No refspec on the command line: git uses the push refspecs set in the configuration, then the current branch.
    for spec in configured_push_specs(repo, remote):
        check_spec(spec, repo, local_only, where)
    cur = current_branch(repo)
    if cur is None:
        return
    if cur in local_only:
        raise Deny("branch %s is marked local-only (git config pipeline.localonly) and is never pushed." % cur)
    if cur in PROTECTED:
        raise Deny("you are on protected branch %s%s and this push names no other branch." % (cur, where))
    push_default = cfg_last(repo, "push.default") or "simple"
    if push_default == "matching":
        raise Deny("push.default=matching pushes every branch that exists on both sides, including protected ones.")
    if push_default in ("upstream", "tracking"):
        merge = cfg_last(repo, "branch.%s.merge" % cur)
        if merge and short(merge) in PROTECTED:
            raise Deny("branch %s tracks protected branch %s and push.default=%s would push there."
                       % (cur, short(merge), push_default))
        if merge and short(merge) in local_only:
            raise Deny("branch %s tracks local-only branch %s and push.default=%s would push there."
                       % (cur, short(merge), push_default))


def check_git(args, ctx, env_gitdir, st):
    """args = words after `git`."""
    directory, gitdir, unknown, overrides, i = ctx.cwd, env_gitdir, ctx.unknown, [], 0
    sub = None
    while i < len(args):
        a = args[i]
        if a.startswith("-"):
            name, eq, val = a.partition("=")
            if name in GIT_VALUE_OPTS:
                if not eq:
                    i += 1
                    val = args[i] if i < len(args) else ""
                if name == "-C":
                    new = resolve_dir(directory, val, unknown)
                    unknown = new is None            # an absolute -C path is known even after cd "$VAR"
                    directory = new
                elif name == "--git-dir":
                    gitdir = val
                elif name == "-c":
                    key, _, value = val.partition("=")
                    overrides.append((key.lower(), value))
                elif name == "--config-env":
                    raise Deny("--config-env injects settings from the environment, so the destination cannot be checked.")
            i += 1
            continue
        sub = a
        i += 1
        break
    rest = args[i:]
    if directory and not unknown and not os.path.isdir(directory):
        unknown = True          # a directory that does not resolve here may still be real to git: do not guess
    repo = Repo(directory, gitdir, unknown, overrides)
    if sub is None:
        return
    if sub != "push" and sub not in BUILTINS:
        if unknown:
            raise Unknown("the git command %s may be an alias for push and its repository cannot be determined" % sub)
        alias = cfg_last(repo, "alias." + sub)
        if alias is not None and re.search(r"\bpush\b", alias):
            if alias.startswith("!") or alias.split()[:1] != ["push"]:
                raise Deny("the git alias %s runs push indirectly, so the destination cannot be checked." % sub)
            sub, rest = "push", shlex.split(alias)[1:] + rest
    if sub == "push":
        check_push(rest, repo, st)
    if sub in HEAD_MUTATORS:
        st.head = True
    if sub in CONFIG_MUTATORS:
        st.config = True


# ---------------------------------------------------------------- walking the command line

def peel(words):
    """Drop leading VAR=value assignments and wrappers (sudo, env, time ...).
    Returns (GIT_DIR value or None, words, whether a wrapper was dropped)."""
    gitdir, wrapped = None, False
    while words:
        w = words[0]
        if re.match(r"^[A-Za-z_][A-Za-z0-9_]*=", w):
            name, _, val = w.partition("=")
            if name == "GIT_DIR":
                gitdir = val
            elif name.startswith("GIT_CONFIG"):
                raise Deny("%s changes git's settings from the environment, so the destination cannot be checked." % name)
            words = words[1:]
            continue
        prog = os.path.basename(w).lower()
        prog = prog[:-4] if prog.endswith(".exe") else prog
        if prog in WRAPPERS or (w.startswith("-") and len(words) > 1):
            wrapped = wrapped or prog in WRAPPERS
            words = words[1:]
            continue
        break
    return gitdir, words, wrapped


def walk(text, ctx, st, depth):
    stack, prev_term = [], ""
    for kind, words, term in segments(tokenize(text)):
        if kind == "(":
            stack.append(ctx.copy())
            continue
        if kind == ")":
            ctx = stack.pop() if stack else ctx
            continue
        in_pipe = term in PIPES or term == "&" or prev_term in PIPES      # such a command runs in a subshell
        prev_term = term
        env_gitdir, words, wrapped = peel(words)
        if not words:
            continue
        prog = os.path.basename(words[0]).lower()
        prog = prog[:-4] if prog.endswith(".exe") else prog
        if wrapped and prog not in ("cd", "pushd", "set-location", "sl", "eval", "git") and prog not in SHELLS:
            # a wrapper's own operands (nice -n 0, sudo -u root ...) are not known, so look for git further along
            for k, w in enumerate(words):
                base = os.path.basename(w).lower()
                if (base[:-4] if base.endswith(".exe") else base) == "git":
                    words, prog = words[k:], "git"
                    break
        if prog in ("cd", "pushd", "set-location", "sl"):
            if not in_pipe:
                target = words[1] if len(words) > 1 else os.path.expanduser("~")
                new = resolve_dir(ctx.cwd, target, ctx.unknown)
                ctx.unknown = new is None
                ctx.cwd = new if new else ctx.cwd
        elif prog in SHELLS:
            for k, w in enumerate(words[1:], 1):
                if re.match(r"^-[A-Za-z]*c[A-Za-z]*$", w) and k + 1 < len(words):
                    analyse(words[k + 1], ctx.copy(), st, depth + 1)
                    break
        elif prog == "eval":
            analyse(" ".join(words[1:]), ctx.copy(), st, depth + 1)
        elif prog == "git":
            check_git(words[1:], ctx, env_gitdir, st)


def analyse(cmd, ctx, st, depth=0):
    if depth > 4:
        raise Deny("commands are nested too deeply to check.")
    text, heredoc_subs = strip_heredocs(cmd)
    text = strip_comments(text)
    before = ctx.copy()
    walk(text, ctx, st, depth)
    # A substitution runs where the shell is when it expands it, which may be before or after a cd on the same line:
    # judge it in both directories.
    for inner in command_substitutions(text) + heredoc_subs:
        analyse(inner, before.copy(), st, depth + 1)
        if (ctx.cwd, ctx.unknown) != (before.cwd, before.unknown):
            analyse(inner, ctx.copy(), st, depth + 1)


def main():
    data = json.loads(sys.stdin.buffer.read())
    cmd = data["tool_input"]["command"]
    for continuation in ("\\\r\n", "\\\n"):          # bash joins a backslash-newline without a space: ma\<newline>in is main
        cmd = cmd.replace(continuation, "")
    for continuation in ("`\r\n", "`\n"):            # PowerShell: a backtick at the end of a line continues the command
        cmd = cmd.replace(continuation, " ")
    cwd = to_native(data.get("cwd") or os.getcwd())
    try:
        analyse(cmd, Ctx(cwd), State())
    except Deny as e:
        say(str(e))
    except Unknown as e:
        say("%s. Name the branch explicitly, or run `git -C <dir> push <remote> <branch>` as its own command." % e)
    except ValueError:
        if re.search(r"\bgit\b[\s\S]*\bpush\b", cmd):
            say("this command mentions git push but its quoting could not be parsed, so the destination cannot be checked.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:          # the caller treats a non-zero exit as a deny and shows this text
        sys.stderr.write("%s: %s\n" % (type(exc).__name__, exc))
        sys.exit(1)
