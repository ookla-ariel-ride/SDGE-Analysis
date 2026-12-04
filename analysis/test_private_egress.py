#!/usr/bin/env python3
"""The census of code that copies raw private data, and the proof that the two
destination guards agree (issue #186).

Three things live here, and they answer different questions.

1. THE CENSUS. MOVERS below is a registry of every code path that copies this
   household's raw private files. Each entry names THE TEST CASE that proves
   its guard, or states in words why it has none -- never a boolean, because a
   boolean rots into a claim nobody re-reads. Discovery runs INDEPENDENTLY of
   the registry (an AST pass for python, a scan for shell), so deleting an
   entry cannot delete its own check: an unregistered mover fails
   case_every_discovered_mover_is_registered, a registered mover that no longer
   exists fails case_every_registered_mover_still_exists, and a named guard
   that does not exist -- or exists but never runs -- fails
   case_every_named_guard_case_exists_and_runs.

2. THE AGREEMENT. private_egress.check_write_set() and stage-private-data.sh
   enforce the same rule in two languages. Both are run over ONE shared table
   of destination fixtures and must return identical verdicts. That is stronger
   than sharing code and needs no refactor of a guard that is now well tested;
   it also catches either one drifting. The table is one list, so a case cannot
   be added to one side only, and the WRITE SET the python side checks is
   PARSED OUT OF THE SHELL SCRIPT rather than retyped -- a new `cp` line there
   changes what this suite checks, or fails case_the_write_set_matches_the_
   shell_script.

3. THE PREDICATE'S OWN CASES: what it accepts and refuses on this checkout.

WITHOUT THE PRIVATE ARCHIVE. Nothing here needs it. The census is static; the
agreement table stages a SYNTHETIC source (empty files with the right names)
into throwaway `git worktree add` worktrees of this checkout. What it does need
is a git checkout with a worktree register, so the handful of cases that build
one raise SkipCase where that is impossible.

Run from the repo root:  ./.venv/bin/python analysis/test_private_egress.py
"""
import ast
import contextlib
import inspect
import io
import os
import pathlib
import re
import shlex
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import unicodedata

ANALYSIS = pathlib.Path(__file__).resolve().parent
ROOT = ANALYSIS.parent
sys.path.insert(0, str(ANALYSIS))
import suite_runner  # noqa: E402

import private_egress as PE  # noqa: E402

SCRIPT = ROOT / "stage-private-data.sh"

CASES = []


def case(fn):
    CASES.append(fn)
    return fn


class SkipCase(Exception):
    """Raised by a case whose preconditions this checkout cannot meet."""


# ===========================================================================
# 1. DISCOVERY -- independent of the registry below
#
# WHAT COUNTS AS A MOVER, and it is deliberately narrower than "writes a file".
# The ~120 sites that write de-identified aggregates into data/ are the
# product, not egress. The incident class is a FILE-LEVEL COPY OF RAW PRIVATE
# DATA, or a write of private-derived content at a fixed private path -- which
# is a dozen or so sites in this tree, not the ~120 that write anything:
#
#   python   a copy call (shutil.copy/copy2/copyfile/copytree/copyfileobj/move,
#            os.link, os.symlink, tarfile extraction, shutil.unpack_archive) any
#            of whose arguments is a path ANCHORED AT THE REPO ROOT that names
#            private/, or a write call (write_text/write_bytes/mkdir) AT such a
#            path. Root-anchoring is what separates the real archive from the
#            many test fixtures built under a temp directory whose own path
#            contains the word "private".
#   python   an ORDINARY WRITE of a file at such a path, which is the way a
#            mover would most likely be written by somebody not thinking about
#            this registry at all: open(p, "wb") or Path.open("w") or
#            os.open(p, O_WRONLY) in any write-capable mode, os.write() to a
#            descriptor opened that way, and the rename/replace family
#            (os.replace, os.rename, os.renames, Path.replace, Path.rename,
#            Path.symlink_to, Path.hardlink_to) -- which is how an atomic write
#            lands, and how a `tmp` file written anywhere becomes the archive.
#            A read-mode open is NOT a mover: reading the archive is what the
#            whole pipeline does. The mode decides, and it is read out of the
#            slot that call shape really puts it in, never out of any string
#            that happens to be an argument. An open whose mode is a variable
#            counts as a write -- fail closed, like the SyntaxError branch.
#            For the rename family and for Path.open the RECEIVER counts as
#            well as the arguments: `tmp.replace(ROOT/"private"/x)` taints
#            through the argument, `(ROOT/"private"/x).replace(elsewhere)`
#            through the receiver, and both move the archive.
#   python   a tempfile.mkstemp/mkdtemp/NamedTemporaryFile with NO dir= in a
#            SHIPPED module that handles private data. That is not a copy, it
#            is worse: the destination is whatever TMPDIR says, so the file
#            lands somewhere no guard here has an opinion about.
#   python   a subprocess call whose argv reaches a discovered SHELL mover.
#            Running a mover is moving.
#   shell    a copy command (cp/rsync/install/ln/tar/scp/ditto) at the start of
#            a command in a script that mentions private/ at all. There is no
#            AST for shell, so the file-level condition is the conservative
#            shape -- the same choice privacy_tiers.scan_script_reads() makes
#            for the same reason.
#
# The taint pass is SCOPED (a name bound inside one function does not taint the
# same name in another) and binds only what an assignment really rebinds --
# walking the target blindly binds the `self` in `self.x = <private path>` and
# taints every expression in the class. Both were real false-positive sources,
# found by running this against the tree; before they were fixed, adding the
# write rule above returned 21 python sites, most of them tests writing a
# fixture into their own temp directory. With them fixed the same rule adds
# three sites and no false positives -- measured, both times, on this tree.
#
# The ordinary-write rules above were added the same way and measured the same
# way: on this tree they add ZERO sites -- no new movers and no false positives
# -- so what they buy is entirely prospective. That is the point. The census
# existed for two review rounds while recognising only a hard-coded set of copy
# calls, so a mover written the ordinary way (open(p, "wb"), copyfileobj, an
# atomic replace) would never have appeared in it and the census would have
# stayed green with an unguarded egress path shipping. A census with a blind
# spot is worse than no census, because it is what a reviewer trusts instead of
# looking. Every pattern claimed here has a planted positive control in
# case_discovery_finds_every_supported_write_pattern, which fails if the rule is
# removed -- "supported" is proved, not asserted.
#
# WHAT IT MISSES, stated rather than discovered later. Two of these were
# MEASURED and deliberately left open, with the numbers, because the rule that
# would close them costs more than it buys on this tree:
#   * a private path that arrives as a bare function PARAMETER. The pass
#     propagates through assignments, for-targets, with-targets and parameter
#     DEFAULTS within a scope, and through a function's return value; it does
#     not do interprocedural analysis, so `def save_cache(cache_dir, ...)`
#     looks like any other function. That is a registry row with
#     kind="declared", so the blind spot is enumerated rather than admitted.
#   * a path assembled at runtime from an environment variable or read out of a
#     config file. The census found none in this tree -- no shell=True, no
#     eval, no env-derived destination anywhere in analysis/ -- which is the
#     property that makes static discovery tractable here at all, and it is a
#     property of today's tree, not a guarantee.
#   * anything in an untracked-and-gitignored file. The scan reads git's list
#     of tracked files plus untracked-not-ignored ones, so a mover added but
#     not yet committed IS seen; one hidden inside private/ is not, and that is
#     deliberate: private/ is not published.
#   * CONTENT taint: private bytes read into a variable and written at a
#     destination that is not itself a private path --
#     `dest.write_bytes((ROOT/"private"/x).read_bytes())`. Every rule here
#     taints PATHS, never payloads. MEASURED: extending write_text/write_bytes
#     to fire on a tainted ARGUMENT rather than a tainted receiver finds exactly
#     one site in this tree, parse_bills.main writing
#     data/bill_corpus_boundary.json -- a de-identified artifact, which is the
#     product and not egress. One false positive, no true positives, so the
#     rule is not adopted. The same measurement on the serialiser family
#     (to_csv/to_json/json.dump with a tainted argument) finds four sites, all
#     four of them generators writing committed artifacts into data/. A rule
#     whose whole yield on the real tree is the thing the census explicitly
#     excludes would teach people to suppress it.
#   * a serialiser handed the private path directly: `df.to_csv(ROOT/"private"/
#     x)`, `np.save`, `fig.savefig`. Not in any call set above, and not addable
#     without the false positives just measured. Narrower than it looks:
#     `json.dump(obj, fh)` IS discovered, because the handle it needs comes from
#     a write-capable open of a private path and that open is a rule above. A
#     serialiser that opens the file itself is what stays invisible.
#   * a file written by neither python nor a shell script: a Makefile, a
#     CI workflow's `cp` step, an editor task, a git hook that is not a shell
#     script. discover_shell() reads .sh files and shebang-sh files only.
#   * a mover reached through a name this cannot resolve: getattr(shutil, name),
#     a dispatch table of functions, a subprocess argv built from a glob rather
#     than from the script's literal name.
#     ... and to the same rule in SHELL. SHELL_COPY now reads a command that is
#     not the first on its line (after `&&`, `;`, `|`, `then`, `do`, a subshell),
#     but it still matches a LITERAL command NAME in a position a command can
#     start. MEASURED against the regex, these four stay invisible:
#         CP=cp; $CP -R "$SRC/private" "$d"          the name is a variable
#         find "$SRC/private" -exec cp {} "$d" \;    the copy is an argument
#         ls "$SRC/private" | xargs cp -t "$d"       ... to another command
#         eval "cp -R $SRC/private $d"               the command is a string
#     A line CONTINUATION is not among them: the continued line begins with the
#     command, so `mkdir -p "$d" && \` + `cp -R ...` is found on the second line.
#     There is no AST for shell; resolving any of the four would be a shell
#     parser. The scan also keys on the FILE rather than the symbol, so a copy
#     inside a shell function is found as a hit on the script, which is all this
#     half of the census ever claims.
# ===========================================================================
COPY_CALLS = {"copy", "copy2", "copyfile", "copytree", "copyfileobj", "move",
              "unpack_archive", "extractall", "extract", "link", "symlink"}
WRITE_CALLS = {"write_text", "write_bytes", "mkdir"}
# The rename/replace family, matched on the RECEIVER as well as the arguments:
# os.replace(tmp, private) taints through an argument, tmp.replace(private)
# through both, (ROOT/"private"/x).rename(elsewhere) through the receiver.
MOVE_METHODS = {"replace", "rename", "renames", "symlink_to", "hardlink_to",
                "link_to"}
# Write-capable open modes. Checked against the mode STRING, whose meaning is
# the same for open() and Path.open(); os.open() is checked against its flags.
WRITE_MODE = re.compile(r"[wax+]")
OS_WRITE_FLAGS = {"O_WRONLY", "O_RDWR", "O_CREAT", "O_APPEND", "O_TRUNC", "O_EXCL"}
TEMP_CALLS = {"mkstemp", "mkdtemp", "NamedTemporaryFile", "TemporaryFile"}
RUN_CALLS = {"run", "Popen", "call", "check_call", "check_output"}
SCOPE_NODES = (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)
ROOT_NAMES = {"ROOT"}          # the repo-root constant every module here uses
ROOT_ATTRS = {"root"}          # ... and dry_run's Sandbox.root

# WHERE A COMMAND CAN START on a line of shell: at the beginning, or after a
# separator (`;` `&&` `||` `|` `&`), a subshell/group opener, or one of the
# keywords that introduce a command body (`then` `else` `do`). Anchoring at the
# start of the LINE only -- which is what this was -- made
#
#     mkdir -p "$d" && cp -R "$SRC/private" "$d"
#     if [ -d "$SRC/private" ]; then cp -R "$SRC/private" "$d"; fi
#     cd "$d" && rsync -a "$SRC/private/" .
#
# invisible to the census, so case_every_discovered_mover_is_registered stayed
# green with an unregistered mover shipping. These are ordinary shell, not exotic
# ones. No such line exists in this tree today, which is the same footing the
# python ordinary-write rules stand on: the value is prospective, and a census
# with a blind spot is worse than no census because it is what a reviewer trusts
# instead of looking. What is still missed is enumerated in WHAT IT MISSES above.
SHELL_CMD_START = r"(?:^|[;&|(){}]|\b(?:then|else|do)\s)"
SHELL_COPY = re.compile(
    SHELL_CMD_START + r"\s*(?:[\w.]+=\S*\s+)*(cp|rsync|install|ln|tar|scp|ditto)\s")


def source_files(root=ROOT):
    """Tracked files, plus untracked ones git would not ignore.

    Untracked-not-ignored is included on purpose: a mover added in the working
    tree fails this suite BEFORE it is committed, which is the point of a build
    gate. Ignored files (private/ itself) are excluded -- they are not published
    and cannot be reviewed here.
    """
    out = []
    for args in (["ls-files"], ["ls-files", "--others", "--exclude-standard"]):
        r = subprocess.run(["git", "-C", str(root)] + args,
                           capture_output=True, text=True)
        if r.returncode != 0:
            raise SkipCase(f"{root} is not a git checkout, so the file list is unavailable")
        out += [ln for ln in r.stdout.splitlines() if ln]
    return sorted(set(out))


def _private_string(node):
    return (isinstance(node, ast.Constant) and isinstance(node.value, str)
            and (node.value == "private" or node.value.startswith("private/")
                 or "/private/" in node.value))


def _root_anchored(node):
    for sub in ast.walk(node):
        if isinstance(sub, ast.Name) and sub.id in ROOT_NAMES:
            return True
        if isinstance(sub, ast.Attribute) and sub.attr in ROOT_ATTRS:
            return True
    return False


def _archive_expr(node):
    """A path anchored at the REPO ROOT that names private/ -- the real archive,
    as opposed to a fixture built under a directory the code created itself."""
    return any(_private_string(s) for s in ast.walk(node)) and _root_anchored(node)


def _own_nodes(scope):
    """Every descendant of `scope` that is not inside a NESTED scope."""
    out = []

    def walk(n):
        for c in ast.iter_child_nodes(n):
            out.append(c)
            if not isinstance(c, SCOPE_NODES):
                walk(c)
    walk(scope)
    return out


def _bind(target, names):
    """Bind only what the assignment really rebinds: the Name inside
    `self.x = <private path>` is not a rebinding of `self`."""
    if isinstance(target, ast.Name):
        names.add(target.id)
    elif isinstance(target, (ast.Tuple, ast.List)):
        for el in target.elts:
            _bind(el, names)
    elif isinstance(target, ast.Starred):
        _bind(target.value, names)


def _tainted(node, names):
    if _archive_expr(node):
        return True
    return any(isinstance(s, ast.Name) and s.id in names for s in ast.walk(node))


def _scope_taint(scope, inherited, seed=_archive_expr):
    names = set(inherited)
    nodes = _own_nodes(scope)
    for _ in range(6):                       # fixpoint; six rounds is slack
        before = len(names)
        for node in nodes:
            if isinstance(node, ast.Assign) and _taints(node.value, names, seed):
                for t in node.targets:
                    _bind(t, names)
            elif isinstance(node, (ast.AnnAssign, ast.AugAssign)) and \
                    node.value is not None and _taints(node.value, names, seed):
                _bind(node.target, names)
            elif isinstance(node, (ast.For, ast.AsyncFor)) and _taints(node.iter, names, seed):
                _bind(node.target, names)
            elif isinstance(node, ast.With):
                for item in node.items:
                    if item.optional_vars is not None and \
                            _taints(item.context_expr, names, seed):
                        _bind(item.optional_vars, names)
        if len(names) == before:
            break
    return names


def _taints(node, names, seed):
    if seed(node):
        return True
    return any(isinstance(s, ast.Name) and s.id in names for s in ast.walk(node))


def _scopes(tree, seed=_archive_expr, params=True):
    """[(scope, qualified name, tainted names)], module first.

    Two propagations beyond plain assignment, each earning its place on a real
    site in this tree and each measured for what it costs:

    * a function whose RETURN value is a private path taints its own NAME, so
      `path = _dry_run_dir() / f"{stamp}.json"` is seen. This was removed once,
      during development, because it appeared to taint half of dry_run.py --
      the real cause was the target-binding defect in _bind(), and with that
      fixed it costs nothing.
    * `params=True` seeds a function's locals from its parameter DEFAULTS,
      which is how test_stage_private_data.py's `_run_script(..., script=SCRIPT)`
      carries a mover script into a subprocess call.
    """
    module = _scope_taint(tree, set(), seed)
    for _ in range(2):          # a returns-tainted name can taint another return
        for node in ast.walk(tree):
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
                local = _scope_taint(node, module, seed)
                for sub in _own_nodes(node):
                    if isinstance(sub, ast.Return) and sub.value is not None \
                            and _taints(sub.value, local, seed):
                        module.add(node.name)
        module = _scope_taint(tree, module, seed)
    out = [(tree, "<module>", module)]

    def walk(node, prefix, inherited):
        for c in ast.iter_child_nodes(node):
            if isinstance(c, SCOPE_NODES):
                qn = f"{prefix}.{c.name}" if prefix else c.name
                start = set(inherited)
                if params and isinstance(c, (ast.FunctionDef, ast.AsyncFunctionDef)):
                    args = c.args
                    # POSITIONAL-ONLY PARAMETERS COUNT, and leaving them out did
                    # not merely miss them -- it MISALIGNED the whole pairing.
                    # ast puts one `defaults` list behind posonlyargs + args
                    # together, so for `def f(script=SCRIPT, /, *, dst=None)` the
                    # padding `len(args.args) - len(args.defaults)` went negative,
                    # collapsed to [], and the zip paired `dst` with SCRIPT's
                    # default: a false negative on the parameter that really
                    # carries the mover and a false positive on one that does not.
                    # Pad against the combined positional length, which is what
                    # `defaults` is really indexed from.
                    positional = list(args.posonlyargs) + list(args.args)
                    slots = positional + list(args.kwonlyargs)
                    defaults = ([None] * (len(positional) - len(args.defaults))
                                + list(args.defaults) + list(args.kw_defaults))
                    for a, d in zip(slots, defaults):
                        if d is not None and _taints(d, start, seed):
                            start.add(a.arg)
                names = _scope_taint(c, start, seed)
                out.append((c, qn, names))
                walk(c, qn, names)
            else:
                walk(c, prefix, inherited)
    walk(tree, "", module)
    return out


def _call_name(node):
    f = node.func
    if isinstance(f, ast.Attribute):
        return f.attr
    return f.id if isinstance(f, ast.Name) else ""


def _is_os(node):
    return isinstance(node, ast.Name) and node.id == "os"


def _mode_writes(node):
    """Can a file opened with this mode/flags argument be written through?

    None is a READ: both open() and Path.open() default to "r", and reading the
    archive is what this pipeline does all day. A literal is read literally. An
    os.open() flags expression is read for the O_* names it mentions. Anything
    else -- a mode held in a variable, an f-string, a conditional -- counts as a
    write: a rule that cannot see the mode must not answer "read", for the same
    reason discover_python() refuses to skip a file it cannot parse.
    """
    if node is None:
        return False
    if isinstance(node, ast.Constant):
        return isinstance(node.value, str) and bool(WRITE_MODE.search(node.value))
    for sub in ast.walk(node):
        if isinstance(sub, ast.Attribute) and sub.attr in OS_WRITE_FLAGS:
            return True
        if isinstance(sub, ast.Name) and sub.id in OS_WRITE_FLAGS:
            return True
    if any(isinstance(sub, ast.Attribute) and sub.attr == "O_RDONLY"
           for sub in ast.walk(node)):
        return False
    return True


def _write_open(node, tainted):
    """A write-capable open OF a repo-root private path -> the evidence line.

    The mode is taken from the slot the CALL SHAPE puts it in, never from "any
    string argument": open(file, mode) and os.open(path, flags) carry it
    second, Path.open(mode) carries it first and the path as the receiver. A
    looser reading would call open(p, "r", encoding="utf-8") a write on the
    strength of some unrelated argument.
    """
    f = node.func
    kw = {k.arg: k.value for k in node.keywords}
    pos = list(node.args)
    if isinstance(f, ast.Name) and f.id == "open":
        path = pos[0] if pos else kw.get("file")
        mode, label = (pos[1] if len(pos) > 1 else kw.get("mode")), "open()"
    elif isinstance(f, ast.Attribute) and _is_os(f.value) and f.attr in ("open", "fdopen"):
        path = pos[0] if pos else None
        slot = "flags" if f.attr == "open" else "mode"
        mode, label = (pos[1] if len(pos) > 1 else kw.get(slot)), f"os.{f.attr}()"
    elif isinstance(f, ast.Attribute) and f.attr == "open":
        path = f.value
        mode, label = (pos[0] if pos else kw.get("mode")), "Path.open()"
    else:
        return None
    if path is None or not _tainted(path, tainted) or not _mode_writes(mode):
        return None
    return f"{label} in a write mode AT a repo-root private path"


def _move_call(node, tainted):
    """A rename/replace/link of a repo-root private path -> the evidence line.

    Read by ARITY as well as by name, because `str.replace` shares a name with
    `Path.replace` and this pass has no types. os.replace(src, dst) and
    os.rename(src, dst) take two paths; every method form here --
    Path.replace/rename/symlink_to/hardlink_to -- takes exactly one positional
    path, and a two-positional `s.replace(old, new)` on a string built from a
    private path is a string edit, not a move. Widening the CALL SET must not
    widen the taint rule, and this is where it would have.
    """
    f = node.func
    if not isinstance(f, ast.Attribute) or f.attr not in MOVE_METHODS:
        return None
    if _is_os(f.value):
        if f.attr not in ("replace", "rename", "renames"):
            return None
    elif len(node.args) != 1:
        return None
    args = list(node.args) + [k.value for k in node.keywords]
    if not (_tainted(f.value, tainted) or any(_tainted(a, tainted) for a in args)):
        return None
    where = "os." if _is_os(f.value) else "Path."
    return f"{where}{f.attr}() of a repo-root private path"


def discover_shell(root=ROOT, files=None):
    """{(relpath, "<script>"): [evidence]} for shell scripts that copy.

    Keyed on the FILE, not on a line: shell has no symbol a reviewer would
    recognise, and every copy in a shell script here is at the top level of the
    same run.
    """
    found = {}
    for rel in (files if files is not None else source_files(root)):
        p = pathlib.Path(root) / rel
        if not p.is_file():
            continue
        try:
            text = p.read_text(errors="replace")
        except OSError:
            continue
        first = text.splitlines()[0] if text else ""
        if not (rel.endswith(".sh") or (first.startswith("#!") and "sh" in first)):
            continue
        body = "\n".join(ln.split("#", 1)[0] for ln in text.splitlines())
        if "private" not in body:
            continue
        hits = [f"line {i + 1}: {ln.strip()[:60]}"
                for i, ln in enumerate(body.splitlines()) if SHELL_COPY.search(ln)]
        if hits:
            found[(rel, "<script>")] = hits
    return found


def discover_python(root=ROOT, files=None, shell_scripts=()):
    """{(relpath, qualified symbol): [evidence]} -- see the block comment above."""
    names = {pathlib.Path(f).name for f, _ in shell_scripts}
    found = {}
    for rel in (files if files is not None else source_files(root)):
        if not rel.endswith(".py"):
            continue
        p = pathlib.Path(root) / rel
        if not p.is_file():
            continue
        text = p.read_text(errors="replace")
        try:
            tree = ast.parse(text)
        except SyntaxError:
            # Fail closed, like privacy_tiers.scan_script_reads(): a file this
            # cannot read is a file whose movers are invisible.
            raise AssertionError(f"{rel} does not parse, so it cannot be scanned for movers")
        is_test = pathlib.Path(rel).name.startswith("test_")
        module_private = any(_private_string(n) for n in ast.walk(tree))

        def script_seed(node, _names=names):
            return any(isinstance(s, ast.Constant) and isinstance(s.value, str)
                       and s.value in _names for s in ast.walk(node))

        script_taint = {qn: nm for _, qn, nm in _scopes(tree, script_seed, params=True)}
        for scope, qn, tainted in _scopes(tree):
            scripts = script_taint.get(qn, set())
            for node in _own_nodes(scope):
                if not isinstance(node, ast.Call):
                    continue
                nm = _call_name(node)
                args = list(node.args) + [k.value for k in node.keywords]
                recv = node.func.value if isinstance(node.func, ast.Attribute) else None
                opened = _write_open(node, tainted)
                moved = _move_call(node, tainted)
                why = None
                if nm in COPY_CALLS and any(_tainted(a, tainted) for a in args):
                    why = f"{nm}() of a repo-root private path"
                elif (nm in WRITE_CALLS and isinstance(node.func, ast.Attribute)
                      and _tainted(node.func.value, tainted)):
                    why = f"{nm}() AT a repo-root private path"
                elif opened:
                    why = opened
                elif moved:
                    why = moved
                elif (nm == "write" and _is_os(recv) and args
                      and _tainted(args[0], tainted)):
                    why = "os.write() to a descriptor opened at a repo-root private path"
                elif nm in RUN_CALLS and any(
                        _taints(a, scripts, script_seed) for a in args):
                    why = "invokes a mover script"
                elif (nm in TEMP_CALLS and module_private and not is_test
                      and not any(k.arg == "dir" for k in node.keywords)):
                    why = f"{nm}() with no dir=, in a module that handles private data"
                if why:
                    # "runs a mover script" is keyed at the FILE, not the symbol:
                    # a suite that drives stage-private-data.sh calls it from
                    # every case, and six registry rows saying the same sentence
                    # about the same script make the census harder to read
                    # without making it more complete.
                    sym = "<invokes a mover script>" if nm in RUN_CALLS else qn
                    found.setdefault((rel, sym), []).append(f"line {node.lineno}: {why}")
    return found


def discover(root=ROOT):
    files = source_files(root)
    sh = discover_shell(root, files)
    py = discover_python(root, files, sh)
    out = dict(sh)
    out.update(py)
    return out


# ===========================================================================
# 2. THE REGISTRY
#
# KEYED ON file + SYMBOL, and neither alone.
#   * file alone is too coarse: dry_run.py has three distinct movers with three
#     different destinations, and a registry that said "dry_run.py is fine"
#     would not notice a fourth.
#   * file:LINE is stale within a week -- one module here is 6,000 lines and
#     several are edited most days; a registry whose keys move every time
#     something above them is edited teaches people to regenerate it rather
#     than read it.
#   * destination CLASS is what a reviewer actually reasons about, so it is a
#     FIELD rather than the key: two movers can share a class ("a throwaway
#     TemporaryDirectory") and still need separate guards.
#   A function name is what a reviewer names, survives edits inside the
#   function, and changes exactly when the mover is really moved or removed.
#
# kind="discovered" entries must be re-found by the pass above on every run.
# kind="declared" entries name a site the heuristic CANNOT see, with the reason
# it cannot; their file and symbol are still verified to exist. Every discovered
# mover must be classified, INCLUDING the ones that legitimately need no guard:
# a registry that only admits guarded things gets the awkward ones quietly
# omitted and becomes aspirational.
# ===========================================================================
class Mover:
    def __init__(self, moves, destination, kind="discovered", guard=None, unguarded=None,
                 invisible=None):
        self.moves = moves                # what raw private data it copies
        self.destination = destination    # the destination CLASS, in words
        self.kind = kind
        self.guard = guard                # "analysis/test_x.py::case_y", or None
        self.unguarded = unguarded        # why it has no guard, if it has none
        self.invisible = invisible        # why discovery cannot see it (declared only)


MOVERS = {
    ("stage-private-data.sh", "<script>"): Mover(
        moves="the whole raw archive: household.yaml, the Green Button and SAM "
              "exports, gas.csv, the bill PDF directories, the billing-history "
              "export and (when present) caiso_raw",
        destination="a REGISTERED worktree of this checkout, supplied as argv[2]",
        guard="analysis/test_stage_private_data.py::"
              "case_refuses_a_plain_directory_whose_git_gitfile_forges_membership"),

    ("analysis/coverage_runner.py", "_run_gate"): Mover(
        moves="requests a complete private input copy through dry_run.Sandbox.build; "
              "does not implement a second raw-data copier",
        destination="the guarded disposable snapshot outside the checkout, with "
                    "copied inputs and an inherited marker lock",
        kind="declared",
        invisible="the copy occurs inside Sandbox.build, not at this delegating call",
        guard="analysis/test_dry_run.py::"
              "case_the_sandbox_is_outside_the_repo_and_holds_no_path_back_into_private"),

    ("analysis/coverage_runner.py", "Task.start"): Mover(
        moves="full child stdout and stderr, which can contain private household "
              "input diagnostics, into this run's retained log",
        destination="a checked directory directly inside this checkout private/; "
                    "public paths and symlink escapes are refused before a write",
        kind="declared",
        invisible="the log destination arrives through a constructor parameter",
        guard="analysis/test_private_egress.py::"
              "case_coverage_logs_refuse_public_or_symlinked_destinations"),

    ("analysis/dry_run.py", "Sandbox._copy_private"): Mover(
        moves="the entire private/ tree, copied (never symlinked) into the sandbox",
        destination="a mkdtemp() sandbox under TMPDIR, refused if it is entangled "
                    "with the checkout",
        guard="analysis/test_dry_run.py::"
              "case_a_generator_that_writes_under_private_cannot_reach_the_real_archive"),

    ("analysis/dry_run.py", "Sandbox._copy_cwd_fixtures"): Mover(
        moves="private/verify/usage.csv and the SAM fixtures the generators read "
              "from their working directory",
        destination="the same mkdtemp() sandbox",
        guard="analysis/test_dry_run.py::"
              "case_a_generator_that_overwrites_a_cwd_fixture_cannot_reach_the_real_one"),

    ("analysis/dry_run.py", "Sandbox.build"): Mover(
        moves="nothing itself -- it CREATES the directory the two movers above "
              "fill, with mkdtemp() and no dir=, so TMPDIR chooses the location",
        destination="TMPDIR, checked only for entanglement with the checkout",
        guard="analysis/test_dry_run.py::"
              "case_the_sandbox_is_outside_the_repo_and_holds_no_path_back_into_private"),

    ("analysis/privacy_tiers.py", "index_items"): Mover(
        moves="no file content: the newline-separated list of git INDEX PATH NAMES "
              "it asks `git cat-file --batch` for. The paths are tracked or staged "
              "files, which are public by definition; the blobs come back on "
              "stdout into memory and are never written",
        destination="tempfile.TemporaryFile() with no dir=: an anonymous, "
                    "already-unlinked file under TMPDIR, closed before return",
        unguarded="the request list is a file because a pipe on both stdin and "
                  "stdout deadlocked the commit gate on a large staged batch. "
                  "Nothing private is in it: a path name of a tracked file is "
                  "published by the repository itself, and private/ paths are "
                  "excluded by staged_items before this function is called. No "
                  "guard asserts the destination, because there is no household "
                  "value to keep inside private/."),

    ("analysis/llm_providers.py", "_gitleaks_scan"): Mover(
        moves="the assembled outbound request body -- private-DERIVED text, not a "
              "raw file, written to a real temp file because gitleaks's "
              "path-scoped rules do not run on --pipe",
        destination="mkstemp() with no dir=: a TMPDIR-controlled path, outside "
                    "every worktree and outside every guard in this repo",
        unguarded="test_egress_preflight.py guards WHAT may be sent and refuses any "
                  "path under private/; nothing asserts where this scratch copy "
                  "lands. It is removed in a finally, including on timeout, so the "
                  "window is the scan's duration -- but on a shared TMPDIR the "
                  "content is a household's data on a world-readable path for that "
                  "window. Wiring check_destination() in here is the first thing "
                  "the follow-up change should do; see this module's docstring on "
                  "why the wiring is not part of #186."),

    ("analysis/test_parse_bills.py", "_build"): Mover(
        moves="every electric (and gas) bill PDF in the real corpus",
        destination="a tempfile.TemporaryDirectory() the case creates and deletes",
        unguarded="The destination is not argument-derived and not caller-supplied: "
                  "it is a TemporaryDirectory() created two frames up and removed on "
                  "exit. There is nothing for a destination guard to check that "
                  "TMPDIR does not already decide, which is the same exposure "
                  "llm_providers._gitleaks_scan has and the reason both are listed "
                  "rather than one of them."),

    ("analysis/test_scripts_runnable.py", "_build_throwaway_root"): Mover(
        moves="private/household.yaml, the whole of private/1-raw-data, and the "
              "private/verify CWD fixtures",
        destination="a tempfile.TemporaryDirectory() the case creates and deletes",
        unguarded="Same shape as test_parse_bills._build: a TemporaryDirectory the "
                  "test owns. The copy exists precisely so a generator cannot "
                  "corrupt the real archive (its own comment says so), and that "
                  "direction -- protecting the source -- is guarded by the "
                  "byte-identity assertions in its own suite. Where the copy lands "
                  "is guarded by nothing."),

    ("analysis/llm_providers.py", "_dry_run_dir"): Mover(
        moves="nothing itself -- it CREATES private/llm_dry_run/, the directory "
              "preflight() then writes assembled request bodies into",
        destination="ROOT/private/llm_dry_run, inside this checkout, with "
                    "parents=True and exist_ok=True",
        unguarded="mkdir(parents=True) follows a symlink at any component and "
                  "writes straight through it, and nothing asks whether the "
                  "directory it creates is ignored in this checkout. Both are one "
                  "check_destination() call. The exposure is small today because "
                  "the path is ROOT-anchored and this repo ignores private/, which "
                  "is exactly the assumption 2026-08-13 showed is worth checking "
                  "rather than assuming."),

    ("analysis/llm_providers.py", "preflight"): Mover(
        moves="the assembled request body, written under private/llm_dry_run/ for "
              "inspection before any real API call",
        destination="the directory _dry_run_dir() just created",
        unguarded="Same as _dry_run_dir, one level down: the write itself asks "
                  "nothing about where it lands. Listed separately because it is a "
                  "separate call that a later edit could point elsewhere."),

    ("analysis/generate_report.py", "run"): Mover(
        moves="the generation manifest: which blocks were produced, from which "
              "inputs, with which provider",
        destination="--manifest-path, ARGUMENT-DERIVED, defaulting to "
                    "ROOT/private/report_generation_manifest.json",
        unguarded="The 2026-08-13 shape exactly: a caller hands a path and the code "
                  "writes private-derived content there, with nothing checking what "
                  "it was handed -- including mkdir(parents=True) on its parent. "
                  "This is the first call site check_destination() was written for."),

    ("analysis/test_stage_private_data.py", "<invokes a mover script>"): Mover(
        moves="whatever the real stage-private-data.sh copies -- this runs it, "
              "against the real archive in the archive-present cases",
        destination="linked worktrees of this checkout, created and removed by the "
                    "case, plus deliberately hostile fixtures the script must "
                    "refuse; the archive-present case's worktree lives inside a "
                    "sdge-stage-private-* $TMPDIR sandbox whose lifecycle is "
                    "guarded -- marker-locked while live, swept when stale, and a "
                    "removal failure raised rather than stranded (issue #187)",
        guard="analysis/test_stage_private_data.py::"
              "case_accepts_a_registered_linked_worktree_and_the_register_names_it"),

    ("analysis/test_marginal_capacity_value.py", "_stage_root"): Mover(
        moves="household.yaml plus usage.csv, samA.csv and samB.csv from the "
              "staged private/verify sandbox, in the archive-present cases only",
        destination="a private/verify tree inside a tempfile.TemporaryDirectory "
                    "created and removed by the calling case's context manager, "
                    "so the copies live only for one subprocess run of the "
                    "generator and are deleted with the directory on exit",
        unguarded="The destination is a per-case TemporaryDirectory the standard "
                  "library removes when the with-block closes; no path outside "
                  "it is written, and the no-archive case stages no private "
                  "file at all."),

    ("analysis/test_private_egress.py", "<invokes a mover script>"): Mover(
        moves="a SYNTHETIC source only -- empty files with the archive's names. "
              "This suite never stages the real archive anywhere",
        destination="throwaway worktrees of this checkout, created and removed per "
                    "case by _worktree()",
        guard="analysis/test_private_egress.py::"
              "case_the_shell_and_the_python_predicate_agree_on_every_destination"),

    # -- declared: a real mover the discovery pass cannot see ---------------
    ("analysis/generate_report.py", "save_cache"): Mover(
        kind="declared",
        moves="LLM response fragments, keyed by prompt hash -- derived from "
              "private inputs, one file per block",
        destination="cache_dir, a PARAMETER, reaching it from --cache-dir "
                    "(default ROOT/private/report_cache) through two call frames",
        invisible="the destination is a bare function PARAMETER with no default: "
                  "`def save_cache(cache_dir, ...)` then `d.mkdir(parents=True)`. "
                  "Nothing in the file says the path is private, and the pass does "
                  "not do interprocedural analysis, so no rule short of tracing "
                  "every call site would see it. Its sibling generate_report.run IS "
                  "discovered, because it rebinds its own manifest_path parameter "
                  "from the module-level private default -- which is the whole "
                  "difference, and a fair measure of how thin this blind spot is.",
        unguarded="The 2026-08-13 shape: a caller hands a directory and the code "
                  "mkdirs and writes private-derived files into it, with nothing "
                  "checking what it was handed."),
}

# The anti-narrowing floor, in the shape _SEAM_VOCABULARY_FLOOR uses in
# test_report_tokens.py: deleting an entry from MOVERS above fails against this,
# so shrinking the census is a deliberate TWO-PLACE edit with a reviewer's name
# on it instead of one line quietly removed from a dict. Adding a mover stays a
# one-place edit -- the direction that should be easy.
#
# WRITTEN OUT, never `frozenset(MOVERS)`. A floor derived from the thing it
# guards agrees with it by construction and can never fail; that version of this
# constant was here first, and it passed while an entry was being deleted.
MOVERS_FLOOR = frozenset({
    ("stage-private-data.sh", "<script>"),
    ("analysis/coverage_runner.py", "_run_gate"),
    ("analysis/coverage_runner.py", "Task.start"),
    ("analysis/dry_run.py", "Sandbox._copy_private"),
    ("analysis/dry_run.py", "Sandbox._copy_cwd_fixtures"),
    ("analysis/dry_run.py", "Sandbox.build"),
    ("analysis/privacy_tiers.py", "index_items"),
    ("analysis/llm_providers.py", "_gitleaks_scan"),
    ("analysis/llm_providers.py", "_dry_run_dir"),
    ("analysis/llm_providers.py", "preflight"),
    ("analysis/generate_report.py", "save_cache"),
    ("analysis/generate_report.py", "run"),
    ("analysis/test_parse_bills.py", "_build"),
    ("analysis/test_scripts_runnable.py", "_build_throwaway_root"),
    ("analysis/test_stage_private_data.py", "<invokes a mover script>"),
    ("analysis/test_private_egress.py", "<invokes a mover script>"),
})


# ===========================================================================
# 3. THE SHELL'S WRITE SET, parsed from the shell
#
# The python side of the agreement table must ask about the SAME paths
# stage-private-data.sh writes. Retyping them here would drift on the first new
# `cp` line, so they are parsed out of the script and only then compared with
# the declared constants below -- which is what makes adding a case to one side
# impossible without the other.
# ===========================================================================
DECLARED_IGNORE_PATHS = ("private/1-raw-data", "private/verify", "private/household.yaml")
DECLARED_SUBTREES = ("electric-bills", "sdge-downloads-20261022", "gas-bills", "caiso_raw", "service-telemetry")
DECLARED_LEAVES = (
    "private/household.yaml",
    "private/verify/usage.csv",
    "private/verify/samA.csv",
    "private/verify/samB.csv",
    "private/1-raw-data/gas.csv",
    "private/1-raw-data/electric_billing_history_2024-2026.csv",
    "private/1-raw-data/Electric_15_Minute_*.csv",
    "private/1-raw-data/enphase_sam8760_*.csv",
    "private/1-raw-data/sdge-downloads-20261022/Electric_15_Minute_*.csv",
    "private/1-raw-data/service-telemetry/manifest.json",
    "private/1-raw-data/service-telemetry/meter.csv",
    "private/1-raw-data/service-telemetry/mirror.csv",
    "private/1-raw-data/service-telemetry/eagle.csv",
    "private/1-raw-data/service-telemetry/generation.csv",
    "private/1-raw-data/service-telemetry/weather.csv",
)

_RE_UNCOMMITTABLE = re.compile(r'^_require_uncommittable\s+"([^"]+)"', re.M)
_RE_SUBTREES = re.compile(r'_scanned_subtrees="(?:\$_scanned_subtrees )?([\w-]+)"')
_RE_LEAF_ARRAY = re.compile(r'^_dst_leaves=\((.*?)\)\s*$', re.M | re.S)
# The two glob families are read from the `for _srcfile in ... ; do` loop that
# builds them, not from anywhere the pattern happens to appear: the STAGE_CAISO
# probe elsewhere in the script globs caiso_co2_*.csv without ever writing it,
# and a looser scan silently added a file the copies never touch.
_RE_LEAF_GLOB_LOOP = re.compile(r'for _srcfile in (.*?);\s*do', re.S)
_RE_LEAF_GLOB = re.compile(r'"\$SRC"/private/1-raw-data/([^\s"\\;]+\*[^\s"\\;]*)')


def _shell_fixed_snapshot(text):
    """Read the conditional fixed-file loop, and tie it to the real copy loop.

    A new filename changes the census. A different guard/copy list, destination,
    or condition fails closed here instead of silently checking fewer paths.
    """
    guarded = re.search(
        r'if \[ "\$(\w+)" = 1 \]; then\s+'
        r'for _file in \$(\w+); do\s+'
        r'_dst_leaves\[\$\{#_dst_leaves\[@\]\}\]="\$DST_REAL/([^"\n]+)/\$_file"',
        text)
    assert guarded, "the conditional fixed-file destination loop could not be found"
    appends = re.findall(r'^\s*_dst_leaves\[\$\{#_dst_leaves\[@\]\}\]=', text, re.M)
    assert len(appends) == 2, (
        "the leaf append sites changed; classify each glob or fixed-file loop before comparing paths")
    flag, variable, prefix = guarded.groups()
    declaration = re.search(r'^' + re.escape(variable) + r'="([^"\n]+)"$', text, re.M)
    assert declaration, f"the fixed-file list {variable} could not be read"
    files = shlex.split(declaration.group(1))
    assert files and len(files) == len(set(files))
    assert all(re.fullmatch(r'[\w.-]+', name) for name in files), files
    # Find the function whose body uses the SAME fixed-file list. Other copy
    # helpers precede it, so selecting the first _copy_* function is too broad.
    copies = [(name, body) for name, body in re.findall(
        r'^(_copy_\w+)\(\) \{[^\n]*\n(.*?)^\}', text, re.M | re.S)
        if f'for file in ${variable}; do' in body]
    assert len(copies) == 1, f"the fixed-file copy loop no longer uses {variable} once"
    function, body = copies[0]
    assert 'cp -P -- "$SRC/private/1-raw-data/$sub/$file" "$_STAGE_RAW/$sub/$file"' in body, (
        "the fixed-file copy loop no longer writes the guarded relative paths")
    subtree = prefix.removeprefix("private/1-raw-data/")
    assert prefix == f"private/1-raw-data/{subtree}" and "/" not in subtree
    assert re.search(r'if \[ "\$' + re.escape(flag) + r'" = 1 \]; then\s+'
                     + re.escape(function) + r' "' + re.escape(subtree) + r'"\s+fi', text), (
        "the fixed-file copies no longer use the destination loop's condition and subtree")
    assert f'_telemetry="$SRC/{prefix}"' in text
    assert 'if [ -e "$_telemetry" ] || [ -L "$_telemetry" ]; then' in text
    assert f'  {flag}=1' in text
    return subtree, [f"{prefix}/{name}" for name in files]


def _shell_write_set(text, source=None):
    ignore = _RE_UNCOMMITTABLE.findall(text)
    subtrees = _RE_SUBTREES.findall(text)
    m = _RE_LEAF_ARRAY.search(text)
    leaves = []
    if m:
        for tok in re.findall(r'"([^"]+)"', m.group(1)):
            leaves.append(tok.replace("$DST_REAL/", ""))
    loop = _RE_LEAF_GLOB_LOOP.search(text)
    assert loop, "stage-private-data.sh: the leaf-glob loop could not be found"
    globs = sorted({f"private/1-raw-data/{g}" for g in _RE_LEAF_GLOB.findall(loop.group(1))})
    subtree, fixed = _shell_fixed_snapshot(text)
    if source is not None:
        # These agreement sources already passed the shell's source guard:
        # gas-bills presence matches has_gas, while CAISO also needs a day file.
        raw = pathlib.Path(source) / "private" / "1-raw-data"
        subtrees = [s for s in subtrees if (raw / s).is_dir()
                    and (s != "caiso_raw" or any((raw / s).glob("caiso_co2_*.csv")))]
        if not (raw / subtree).exists() and not (raw / subtree).is_symlink():
            fixed = []
    return ignore, subtrees, leaves + globs + fixed


# ===========================================================================
# 4. FIXTURES for the agreement table
# ===========================================================================
def _synthetic_src(td, telemetry=False):
    """A SOURCE tree stage-private-data.sh accepts, holding no real data: empty
    files with the names the copies look for, a household.yaml with has_gas
    false, optional empty telemetry files, and a .venv/bin/python standing in
    for the source's interpreter.

    The stand-in points at sys.executable rather than at ROOT/.venv, which CI
    never creates (tests.yml pip-installs into the runner's interpreter).
    """
    src = pathlib.Path(td) / "src"
    (src / "analysis").mkdir(parents=True)
    (src / "data").mkdir(parents=True)
    raw = src / "private" / "1-raw-data"
    raw.mkdir(parents=True)
    (src / "analysis" / "household.py").write_bytes(
        (ANALYSIS / "household.py").read_bytes())
    (src / ".venv" / "bin").mkdir(parents=True)
    (src / ".venv" / "bin" / "python").symlink_to(sys.executable)
    (src / "private" / "household.yaml").write_text(
        "household:\n  has_gas: false\n")
    for name in ("gas.csv", "electric_billing_history_2024-2026.csv",
                 "Electric_15_Minute_test.csv", "enphase_sam8760_2025.csv",
                 "enphase_sam8760_2026.csv"):
        (raw / name).touch()
    (raw / "electric-bills").mkdir()
    (raw / "sdge-downloads-20261022").mkdir()
    (raw / "sdge-downloads-20261022" / "Electric_15_Minute_october.csv").touch()
    if telemetry:
        subtree, leaves = _shell_fixed_snapshot(SCRIPT.read_text())
        (raw / subtree).mkdir()
        for rel in leaves:
            (src / rel).touch()
    return src


@contextlib.contextmanager
def _worktree(td, name="dst"):
    """A REAL registered worktree of this checkout, handed back to git after.

    WHY A WORKTREE OF THIS CHECKOUT, NOT A THROWAWAY CLONE (issue #206's own
    "the stronger fix" suggestion, round 1 /review): a throwaway clone's
    --git-common-dir is its OWN, not this checkout's. This module's
    `case_refuses_a_different_clone_of_the_same_remote` (test_stage_private_
    data.py) specifically needs a worktree that IS this checkout to prove
    the guard tells "the checkout I think it is" apart from "a clone that
    shares its remote", and every "accepts" case here needs that same
    identity to prove the guard doesn't refuse a legitimate destination -- a
    throwaway clone would only ever exercise the refused path. The
    confinement below is what makes registering against the real checkout
    safe rather than something to avoid.

    THE HANDBACK IS CONFINED, not just attempted (issue #206): nine call
    sites of this fixture relied on wrapping themselves in
    _register_entries_confined_to() separately, and nine had not, so a case
    among them whose plain `git worktree remove --force` below was refused
    (a real ownership-check or GIT_CONFIG_* variable a case sets in
    os.environ for its own `with` block, still there when this teardown
    runs) left an admin husk in the developer's real .git/worktrees with no
    caller positioned to catch it. The confinement now lives HERE, where an
    omission cannot happen, and a caller that also wraps this finds nothing
    left to sweep -- its own sweep runs after this one and sees an empty
    diff."""
    path = pathlib.Path(td) / name
    assert path.parent == pathlib.Path(td), "the worktree must live in the case's tempdir"
    if subprocess.run(["git", "-C", str(ROOT), "rev-parse", "--git-common-dir"],
                      capture_output=True).returncode != 0:
        raise SkipCase("this checkout is not a git repository")
    with _register_entries_confined_to(td):
        added = subprocess.run(
            ["git", "-C", str(ROOT), "worktree", "add", "--detach", str(path), "HEAD"],
            capture_output=True, text=True)
        if added.returncode != 0:
            raise SkipCase(f"could not create a worktree of this checkout: "
                           f"{added.stderr[:200]}")
        try:
            yield path
        finally:
            # A clean environment for this one housekeeping call: a case may
            # have really set GIT_TEST_ASSUME_DIFFERENT_OWNER or a
            # GIT_CONFIG_* override in os.environ for the duration of its own
            # `with` block, and this teardown must not inherit the very
            # forgery the case built it to exercise. The confined sweep this
            # is nested inside is what actually guarantees no residue (it
            # reads the filesystem directly and needs no git call to
            # succeed); this just means it is rarely needed.
            clean_env = {k: v for k, v in os.environ.items()
                        if not k.startswith(("GIT_TEST_", "GIT_CONFIG_"))}
            subprocess.run(["git", "-C", str(ROOT), "worktree", "remove", "--force",
                            str(path)], capture_output=True, text=True, env=clean_env)


def _register_admin_dir():
    """`<common dir>/worktrees` -- the directory holding one ADMIN ENTRY per
    linked worktree of this checkout. None when there is no common dir."""
    common = PE.self_common_git_dir()
    return pathlib.Path(common) / "worktrees" if common else None


def _register_entry_names(admin):
    if admin is None:
        return set()
    try:
        return {p.name for p in admin.iterdir() if p.is_dir()}
    except OSError:
        return set()


@contextlib.contextmanager
def _register_entries_confined_to(td):
    """Hand back ONLY the register entries this block creates for worktrees
    inside `td`, and leave every other entry exactly as it was found.

    `git worktree prune` was here, and prune is not scoped: it removes EVERY
    entry whose directory is missing, not only the ones a fixture left behind.
    A developer with a worktree on an unmounted volume, a network share, or a
    directory mid-rebuild loses that registration by running this suite -- or
    check_coverage.sh, which runs it -- and has to `git worktree repair` or add
    it again. "Prune removes what these fixtures left" is true; "and all it
    removes" does not follow from it, and that was the argument the comment made.

    Git has no per-entry prune, so the scope is built here, and an entry is
    removed only when BOTH hold: it appeared while this block was running, and
    the `gitdir` file git wrote in it names a directory inside `td` -- the
    case's own TemporaryDirectory. An entry that fails either test, including
    every entry that predates the block, is left alone. `finally`, so a case
    that raises mid-way still hands its own entries back.
    """
    admin = _register_admin_dir()
    before = _register_entry_names(admin)
    fence = os.path.realpath(str(td))
    try:
        yield
    finally:
        for name in sorted(_register_entry_names(admin) - before):
            entry = admin / name
            try:
                # git writes '<worktree>/.git' here; its dirname is the worktree.
                owner = os.path.realpath(
                    os.path.dirname((entry / "gitdir").read_text().strip()))
            except OSError:
                continue        # not ours to read, so not ours to remove
            if owner == fence or owner.startswith(fence + os.sep):
                shutil.rmtree(entry, ignore_errors=True)


@case
def case_a_worktree_fixture_hands_back_its_admin_entry_even_when_the_case_forges_ownership_and_dies():
    """issue #206 AC3/AC4, reproduced directly rather than inferred.

    GIT_TEST_ASSUME_DIFFERENT_OWNER=1, set for real in os.environ (not
    handed to one subprocess call) is git's own test hook for "every
    repository is dubiously owned" -- measured on this machine's git:
    `git worktree remove --force` under it exits 128, 'detected dubious
    ownership'. A case in this suite that sets this to exercise
    _git_calls_it_dubiously_owned() or the ambient safe.directory guard, and
    then dies before unsetting it, would leave _worktree's plain removal
    call in exactly that state.

    The case body here raises DELIBERATELY, after forging the variable,
    which stands in for 'dies mid-case' -- and the admin entry must still be
    gone afterward, with the variable restored so this case cannot leak the
    forgery into whatever runs after it."""
    admin = _register_admin_dir()
    if admin is None:
        raise SkipCase("this checkout has no git common dir, so it has no register")
    before = _register_entry_names(admin)
    prior = os.environ.get("GIT_TEST_ASSUME_DIFFERENT_OWNER")
    died = False
    try:
        with tempfile.TemporaryDirectory() as td:
            with _worktree(td) as wt:
                assert wt.is_dir(), "the worktree must exist before the case dies"
                os.environ["GIT_TEST_ASSUME_DIFFERENT_OWNER"] = "1"
                raise RuntimeError("simulated case failure mid-block")
    except RuntimeError:
        died = True
    finally:
        if prior is None:
            os.environ.pop("GIT_TEST_ASSUME_DIFFERENT_OWNER", None)
        else:
            os.environ["GIT_TEST_ASSUME_DIFFERENT_OWNER"] = prior
    assert died, "the simulated failure did not propagate -- this case proves nothing"
    leftover = sorted(_register_entry_names(admin) - before)
    assert not leftover, (
        f"a case that forges ownership and dies mid-block left {leftover} in "
        f"{admin}")
    return ("a worktree fixture hands back its own admin entry even when the "
            "case forged an ownership variable and died before unsetting it")


@case
def case_a_worktree_fixture_hands_back_its_admin_entry_even_when_git_dir_and_cwd_are_tampered_with():
    """issue #206 AC4, a second forcing vector (round 1 /review finding 3):
    GIT_DIR and GIT_WORK_TREE, set for real in os.environ, point every git
    invocation that does not carry an explicit -C at another repository
    entirely, and a changed process cwd changes what a bare relative path
    means to anything that does not pass one. Either could plausibly make
    the admin-entry handback go looking in the wrong place.

    It does not: `_register_entries_confined_to`'s `admin` and its "before"
    snapshot are both resolved via `git -C ROOT` -- an explicit, absolute
    -C -- before the case body can tamper with anything, and its teardown
    sweep never calls git again at all; it reads each new entry's `gitdir`
    file directly and `shutil.rmtree`s by absolute path. Only the PRIMARY
    `git worktree remove --force` call (best-effort, in _worktree's own
    finally) is exposed to GIT_DIR/GIT_WORK_TREE at all -- its stripped-env
    only removes GIT_TEST_*/GIT_CONFIG_* -- so this case also proves the
    confined sweep catches what that call cannot."""
    admin = _register_admin_dir()
    if admin is None:
        raise SkipCase("this checkout has no git common dir, so it has no register")
    before = _register_entry_names(admin)
    prior_git_dir = os.environ.get("GIT_DIR")
    prior_work_tree = os.environ.get("GIT_WORK_TREE")
    prior_cwd = os.getcwd()
    died = False
    try:
        with tempfile.TemporaryDirectory() as td:
            with _worktree(td) as wt:
                assert wt.is_dir(), "the worktree must exist before the case dies"
                elsewhere = pathlib.Path(td) / "nonexistent-elsewhere"
                os.environ["GIT_DIR"] = str(elsewhere / ".git")
                os.environ["GIT_WORK_TREE"] = str(elsewhere)
                os.chdir(tempfile.gettempdir())
                raise RuntimeError("simulated case failure mid-block, "
                                   "GIT_DIR/GIT_WORK_TREE/cwd tampered")
    except RuntimeError:
        died = True
    finally:
        os.chdir(prior_cwd)
        if prior_git_dir is None:
            os.environ.pop("GIT_DIR", None)
        else:
            os.environ["GIT_DIR"] = prior_git_dir
        if prior_work_tree is None:
            os.environ.pop("GIT_WORK_TREE", None)
        else:
            os.environ["GIT_WORK_TREE"] = prior_work_tree
    assert died, "the simulated failure did not propagate -- this case proves nothing"
    leftover = sorted(_register_entry_names(admin) - before)
    assert not leftover, (
        f"a case that tampered with GIT_DIR/GIT_WORK_TREE/cwd and died "
        f"mid-block left {leftover} in {admin}")
    return ("a worktree fixture hands back its own admin entry even when the "
            "case forged GIT_DIR/GIT_WORK_TREE and changed cwd, then died "
            "before restoring any of them")


def _run_shell(src, dst, cwd, env=None, timeout=120):
    """Run the REAL script and read its exit status DIRECTLY.

    `cwd` is the case's own tempdir, never this checkout: household.py resolves
    the repo root from the CWD FIRST and only then from its own location, so a
    run standing in this checkout validates the SOURCE's has_gas against THIS
    household's real intake file. (Reproduced while building this suite; noted
    in the issue report, not worked around here beyond standing somewhere
    neutral -- stage-private-data.sh is not this change's to edit.)

    Never piped: a pipeline's status is its LAST command's, which is exactly the
    bug behind issue #186 -- `git worktree add ... | tail -2` failed, `tail`
    returned 0, and the archive was staged against a directory this repo does
    not own. Nothing in this suite may infer a verdict from output text alone.

    Bounded and killed by PROCESS GROUP, because one fixture plants a FIFO: if
    the guard ever regressed, the blocked process would be a `cp` GRANDCHILD
    that subprocess's own timeout would leave running with the FIFO open.
    """
    argv = ["bash", str(SCRIPT), str(src), str(dst)]
    proc = subprocess.Popen(argv, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                            text=True, cwd=str(cwd), env=env, start_new_session=True)
    try:
        out, err = proc.communicate(timeout=timeout)
    except subprocess.TimeoutExpired:
        with contextlib.suppress(ProcessLookupError, PermissionError):
            os.killpg(proc.pid, signal.SIGKILL)
        out, err = proc.communicate()
        raise AssertionError(
            f"stage-private-data.sh did not finish within {timeout}s -- it blocked "
            f"opening a destination path instead of refusing it. stderr: {err[-400:]!r}")
    return subprocess.CompletedProcess(argv, proc.returncode, out, err)


# stage-private-data.sh's REFUSED headline -> private_egress's reason code. The
# mapping is explicit because the two vocabularies were written independently;
# an unmapped headline is a FAILURE, never a silent "they disagree".
SHELL_HEADLINES = {
    "destination is not an existing directory": "no_such_destination",
    "destination is not a git working tree": "not_a_worktree",
    "destination belongs to a DIFFERENT repository": "different_repository",
    "destination has no working tree of its own": "no_worktree_of_its_own",
    "destination is a subdirectory, not a worktree root": "not_worktree_root",
    "this checkout's worktrees could not be listed": "register_unavailable",
    "destination is not a REGISTERED worktree of this checkout": "not_registered",
    "the destination TRACKS a path this script writes": "tracked_path",
    "the destination does not gitignore a path this script writes": "not_ignored",
    "the destination does not gitignore the path a write to it actually reaches":
        "aliased_not_ignored",
    "the destination's on-disk spelling of a path this script writes could not be "
    "resolved": "spelling_unresolved",
    "the destination could not say whether it ignores a path this script writes":
        "ignore_unanswerable",
    "the destination could not be asked which paths it tracks": "tracked_unanswerable",
    "this git could not be isolated from the operator's own configuration":
        "isolation_unproven",
    "a destination path is a symbolic link": "symlink_component",
    "a destination directory does not resolve to itself": "symlink_component",
    "a destination path exists and is not a directory": "not_a_directory",
    "a destination file is not a regular file": "special_file",
    "a destination file is a HARD link": "hard_link",
    "the destination contains symbolic link(s)": "symlink_under",
    "the destination contains special file(s)": "special_under",
    "the destination contains hard-linked file(s)": "hardlink_under",
    "the destination could not be scanned for symbolic links": "scan_unreadable",
    "the destination could not be scanned for special files": "scan_unreadable",
    "the destination could not be scanned for hard links": "scan_unreadable",
    "a destination file's link count could not be read": "scan_unreadable",
}


def _shell_verdict(res):
    """None when the script accepted the destination, else the reason code."""
    if res.returncode == 0:
        return None
    m = re.search(r"stage-private-data\.sh: REFUSED -- (.*?) \(nothing was written\)",
                  res.stderr)
    if not m:
        raise AssertionError(
            f"the script exited {res.returncode} with no parsable REFUSED headline; "
            f"stderr: {res.stderr[-600:]!r}")
    headline = m.group(1)
    assert headline in SHELL_HEADLINES, (
        f"unmapped REFUSED headline {headline!r} -- add it to SHELL_HEADLINES with "
        "the private_egress reason it corresponds to, or the two implementations "
        "are being compared on a refusal nobody has classified")
    return SHELL_HEADLINES[headline]


def _python_verdict(root, src, env=None):
    """private_egress's verdict on the same question, over the write set parsed
    from the shell script itself.

    env=None -- the ordinary case, where a forged environment is really SET in
    this process rather than handed over as a parameter the module could ignore
    -- goes through the public check_write_set(). A forged environment passed as
    a PARAMETER goes through the private _check_write_set(), because `env=` can
    manufacture the "ignored" verdict and therefore sits on no public signature
    (PUBLIC_PARAMS). The agreement case asks both ways and requires the same
    answer: a parameter that produced a different verdict from the real
    environment would make every env fixture in this table a test of the wrong
    thing.
    """
    ignore, subtrees, leaves = _shell_write_set(SCRIPT.read_text(), source=src)
    # A managed path that the copies also write as a FILE is a leaf, not a
    # directory -- derived from the two parsed lists rather than re-typed, so a
    # fourth managed path arrives correctly classified.
    dirs = [p for p in ignore if p not in leaves]
    # The parser applies the same source conditions to subtrees AND fixed
    # leaves. An absent optional snapshot must not gain a six-file write set.
    recursive = [f"private/1-raw-data/{s}" for s in subtrees]
    try:
        if env is None:
            PE.check_write_set(root, dirs=dirs, leaves=leaves,
                               recursive=recursive, glob_source=src)
        else:
            PE._check_write_set(root, dirs=dirs, leaves=leaves,
                                recursive=recursive, glob_source=src, env=env)
        return None
    except PE.DestinationRefused as e:
        return e.reason


# ===========================================================================
# 5. THE SHARED TABLE. One list, two runners: a case cannot exist for one
# implementation only. Each builder returns the destination to hand both.
# ===========================================================================
class DestCase:
    """One destination fixture, asked of the shell AND of BOTH python entry
    points.

    The first version of this table ran the shell against check_write_set()
    only. Both defects found in review afterwards were in check_destination(),
    the OTHER public entry point -- the one the argument-derived writers call --
    and the table could not have caught either, because it never called it. So
    every row now carries a `probe`: the path (relative to the destination) and
    the destination KIND the single-path API is asked about, and its own
    expected verdict.

    The two python answers are allowed to differ, and some rows do differ, but
    never silently: a row whose `single` verdict is not its `expect` must say
    why in `asymmetry`, and a row that cannot be asked of the single-path API at
    all must say why in `single_na`. Enforced by
    case_every_table_case_is_asked_of_both_public_apis.
    """

    def __init__(self, name, build, expect, why, probe=None, single=None,
                 asymmetry=None, single_na=None, teardown=None, telemetry=False):
        self.name = name
        self.build = build          # (td, worktree_or_None) -> (dest, env|None)
        self.expect = expect        # None to accept, else a reason code
        self.why = why
        self.probe = probe          # (relpath_under_dest, kind) or None
        self.single = single        # check_destination's verdict on that probe
        self.asymmetry = asymmetry  # required when single != expect
        self.single_na = single_na  # required when probe is None
        # Undo whatever the builder did that would otherwise outlive the case.
        # Exactly one row needs it: a fixture that makes a directory unreadable
        # leaves a tree that neither `git worktree remove` nor TemporaryDirectory
        # can clear, so the run's own cleanup would fail for a reason unrelated
        # to what it was testing. Called in a `finally`, so a case that raises
        # mid-way still hands the tree back.
        self.teardown = teardown    # (dest) -> None, or None
        self.telemetry = telemetry  # add the optional six-file synthetic source
        # Every builder takes (td, worktree_or_None); the ones that need a real
        # worktree name that second parameter `wt` and the ones that do not name
        # it `_wt`. Exact equality, not a substring test: a rename that silently
        # flipped a case to "no worktree needed" would hand the builder None and
        # test nothing.
        self.needs_worktree = build.__code__.co_varnames[1] == "wt"


def _plain_dir(td, _wt=None):
    d = pathlib.Path(td) / "plain"
    d.mkdir()
    return d, None


def _missing_dir(td, _wt=None):
    return pathlib.Path(td) / "never-created", None


def _unrelated_repo(td, _wt=None):
    d = pathlib.Path(td) / "other-repo"
    d.mkdir()
    subprocess.run(["git", "init", "-q", str(d)], capture_output=True, check=True)
    return d, None


def _gitfile_forgery(td, _wt=None):
    """A plain directory whose one-line .git gitfile answers --git-common-dir
    and --show-toplevel exactly like a real worktree. Reachable by accident: a
    directory rsynced or restored from a backup of a linked worktree carries
    that file with it."""
    d = pathlib.Path(td) / "forged"
    d.mkdir()
    common = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True, text=True, check=True).stdout.strip()
    (d / ".git").write_text(f"gitdir: {common}\n")
    return d, None


def _env_forged_plain_dir(td, _wt=None):
    """The environment, not the disk: GIT_COMMON_DIR alone makes any directory
    answer the identity probe with this checkout's own common dir."""
    d = pathlib.Path(td) / "env-forged"
    d.mkdir()
    common = subprocess.run(
        ["git", "-C", str(ROOT), "rev-parse", "--path-format=absolute", "--git-common-dir"],
        capture_output=True, text=True, check=True).stdout.strip()
    env = dict(os.environ)
    env["GIT_COMMON_DIR"] = common
    env["GIT_DIR"] = common
    env["GIT_WORK_TREE"] = str(d)
    return d, env


def _registered_worktree(td, wt):
    return wt, None


def _worktree_subdirectory(td, wt):
    sub = wt / "analysis"
    return sub, None


def _worktree_not_ignoring_private(td, wt):
    gi = wt / ".gitignore"
    kept = [ln for ln in gi.read_text().splitlines()
            if ln.strip() not in ("private/", "*/private/")]
    gi.write_text("\n".join(kept) + "\n")
    return wt, None


def _worktree_tracking_a_staged_path(td, wt):
    (wt / "private" / "household.yaml").write_text("household: {}\n")
    subprocess.run(["git", "-C", str(wt), "add", "-f", "private/household.yaml"],
                   capture_output=True, check=True)
    return wt, None


def _make_case_folding(wt):
    """Make `wt` a worktree whose CASE measurement answers yes, on any
    filesystem -- and say whether anything had to be done to it.

    The ROOT half of _fs_folds_case()/`_dest_folds_case` asks whether
    `<root>/.git` and `<root>/.GIT` are one file. On a case-insensitive
    filesystem they already are and this does nothing, so the fixture below is
    the REAL defect, unforced. On a case-sensitive one a symlink `.GIT -> .git`
    makes stat() and `-ef` answer the same way, which is what lets one table row
    exercise the alias probe on both kinds of machine instead of skipping on CI.

    Its counterpart one level down is _make_directory_case_folding(), which does
    the same thing for a DIRECTORY on the path -- the half that stands in for a
    folding volume mounted below the root.

    The symlink is at the worktree ROOT and on no path either implementation
    walks (the component walk runs root -> private -> the leaf, and the
    recursive scan runs under private/1-raw-data), so it changes nothing but
    the measurement it is there to move.
    """
    try:
        (wt / ".GIT").symlink_to(".git")
        return "forced with a .GIT -> .git symlink"
    except FileExistsError:
        return "already case-insensitive"


def _worktree_tracking_a_case_aliased_staged_path(td, wt):
    """The index holds private/HOUSEHOLD.yaml; the copies write
    private/household.yaml (issue #204).

    Nothing is tracked under the name either implementation asks about, and on
    a case-folding filesystem the two names are ONE FILE -- reproduced on macOS
    before the fix: `git status` reported the tracked path MODIFIED after a
    write to the other spelling, while `git ls-files -- ./private/household.yaml`
    listed nothing and `git check-ignore` said "ignored". Both questions
    answered in the admitting direction over a committed file.
    """
    _make_case_folding(wt)
    (wt / "private" / "HOUSEHOLD.yaml").write_text("household: {}\n")
    subprocess.run(["git", "-C", str(wt), "add", "-f", "private/HOUSEHOLD.yaml"],
                   capture_output=True, check=True)
    # AND private/ ITSELF HAS TO FOLD, not just the root. Forcing the root alone
    # was enough while one boolean answered for the whole path; it stopped being
    # enough when the answer became per component (issue #231), because the leaf
    # alias is only a match where the leaf's OWN directory folds. On a
    # case-folding filesystem private/ folds for free, so the fixture kept
    # passing here and could not pass on a case-sensitive CI runner. Planted
    # away from HOUSEHOLD.yaml: aliasing that name would create the
    # private/household.yaml this fixture needs to stay absent.
    _make_directory_case_folding(wt / "private", avoid="HOUSEHOLD.yaml")
    return wt, None


def _worktree_holding_an_on_disk_case_alias(td, wt):
    """The ACCEPTING half of issues #223/#224, and the control the refusing
    fixtures need: the destination already holds `private/1-RAW-DATA` on disk,
    so on a case-folding filesystem the copies land there rather than in the
    `private/1-raw-data` both implementations were asked about.

    It must still be ACCEPTED, because this destination really is safe: the
    tree's own git states core.ignoreCase=true (git wrote it when it detected
    the folding), so its `private/` rule covers the other spelling too, and
    `git status` reports nothing. On a case-SENSITIVE filesystem the two are two
    directories, the copies create the lowercase one, and it is ignored for the
    ordinary reason. Same verdict on both kinds of machine, for two different
    correct reasons -- which is what makes it a control the on-disk walk cannot
    pass by refusing everything it cannot spell.
    """
    (wt / "private" / "1-RAW-DATA").mkdir(parents=True, exist_ok=True)
    return wt, None


def _worktree_whose_private_directory_cannot_be_read(td, wt):
    """A directory ON THE WAY to every path the copies write, with no read and
    no search permission (issue #223).

    The new failure mode the on-disk walk creates, and the reason it gets a code
    of its own. Neither implementation can say WHICH path a write to
    `private/1-raw-data` lands on -- the folded spelling is decided by an entry
    of `private/`, and `private/` cannot be listed -- and "somewhere under
    there" is not a property to write a private archive on. It is not
    `not_ignored`: that says the tree would commit the path, and here the
    question of which path it is has not been answered yet.

    Platform-independent, unlike the case-fold fixtures around it: a directory
    with no permissions is unreadable on every filesystem this runs on, so this
    is the row that exercises the code on CI as well.
    """
    (wt / "private").chmod(0o000)
    return wt, None


def _restore_private_directory(dest):
    """Give the mode back, or neither `git worktree remove` nor the case's own
    TemporaryDirectory can clear the tree."""
    with contextlib.suppress(OSError):
        (pathlib.Path(dest) / "private").chmod(0o755)


def _symlink_at_raw_data(td, wt):
    outside = pathlib.Path(td) / "outside"
    outside.mkdir()
    (wt / "private" / "1-raw-data").symlink_to(outside, target_is_directory=True)
    return wt, None


def _symlink_at_private(td, wt):
    """The link is at private/ itself -- one level ABOVE anything the script
    names, so an lstat of the paths it writes never sees it.

    The only fixture here that has to REMOVE anything (a link cannot be planted
    over an existing directory), so it is fenced: the directory must be the
    committed placeholder inside the throwaway worktree this case just created,
    and only regular files directly inside it are unlinked. CLAUDE.md sec.4 is
    about exactly this shape -- a cleanup step invented inside a fixture that
    turned out to be pointed at something real.
    """
    outside = pathlib.Path(td) / "outside-private"
    (outside / "1-raw-data").mkdir(parents=True)
    (outside / "verify").mkdir()
    real = wt / "private"
    assert pathlib.Path(td) in real.parents, f"refusing to touch {real}: outside the fixture"
    assert real.is_dir() and not real.is_symlink()
    contents = sorted(p.name for p in real.iterdir())
    assert contents == ["README.md"], (
        f"a fresh worktree's private/ should hold only the committed placeholder, "
        f"found {contents} -- refusing to delete anything else")
    (real / "README.md").unlink()
    real.rmdir()
    real.symlink_to(outside, target_is_directory=True)
    return wt, None


def _symlink_deep_inside_a_scanned_subtree(td, wt):
    outside = pathlib.Path(td) / "target.pdf"
    outside.write_text("not a statement\n")
    bills = wt / "private" / "1-raw-data" / "electric-bills"
    bills.mkdir(parents=True)
    (bills / "2026-01.pdf").symlink_to(outside)
    return wt, None


def _fifo_at_a_written_leaf(td, wt):
    verify = wt / "private" / "verify"
    verify.mkdir(parents=True)
    os.mkfifo(verify / "usage.csv")
    return wt, None


def _hard_link_at_a_written_leaf(td, wt):
    outside = pathlib.Path(td) / "elsewhere.yaml"
    outside.write_text("someone else's file\n")
    os.link(outside, wt / "private" / "household.yaml")
    return wt, None


def _regular_file_where_a_directory_belongs(td, wt):
    (wt / "private").mkdir(exist_ok=True)
    (wt / "private" / "1-raw-data").write_text("not a directory\n")
    return wt, None


def _directory_where_a_file_belongs(td, wt):
    """The reverse of the case above: a DIRECTORY sitting where one of the
    copied files goes. `cp` neither truncates it nor writes through it -- it
    writes INSIDE it, under a name the operator never asked for, and the file
    the run was supposed to produce is not there."""
    (wt / "private" / "household.yaml").mkdir(parents=True)
    return wt, None


def _telemetry_destination(name, kind):
    """A fixed snapshot slot with the requested wrong kind or unsafe inode."""
    def build(td, wt):
        snapshot = wt / "private" / "1-raw-data" / "service-telemetry"
        snapshot.mkdir(parents=True)
        leaf = snapshot / name
        if kind == "directory":
            leaf.mkdir()
        else:
            outside = pathlib.Path(td) / "outside-snapshot"
            outside.touch()
            if kind == "symlink":
                leaf.symlink_to(outside)
            elif kind == "hardlink":
                os.link(outside, leaf)
            else:
                raise AssertionError(f"unknown snapshot fixture kind: {kind}")
        return wt, None
    return build


TABLE = [
    DestCase("a registered worktree of this checkout", _registered_worktree, None,
             "the accepting half: a guard that refuses correct input is the shape "
             "that gets guards disabled",
             probe=("private/verify/usage.csv", "file"), single=None),
    DestCase("the same root, asked as an ordinary destination", _registered_worktree,
             None,
             "FINDING 1's fixture, and the row the old table had no column for. "
             "The shell's only question is 'stage the archive into this root', "
             "which this root answers yes to; an argument-derived writer asking "
             "'may I write files AT this path' must be told no, because the root "
             "is the one path in the tree that its own git does not ignore",
             probe=("", "dir"), single="worktree_root_itself",
             asymmetry="the same fixture, two different questions. kind='root' is "
                       "'stage into this worktree' and the ignore question is not "
                       "asked of a root; every other kind is 'write files at this "
                       "path', and at the root that is a path one `git add -A` "
                       "from a commit. Before the fix the ordinary question "
                       "returned ACCEPTED here"),
    DestCase("a destination that does not exist", _missing_dir, "no_such_destination",
             "the incident's own shape -- a failed `git worktree add` whose failure "
             "was swallowed by a pipe, followed by a write to the path anyway",
             probe=("", "dir"), single="not_a_worktree",
             asymmetry="a path that does not exist yet is ordinary for the "
                       "single-path API -- writers create their own directories -- "
                       "so it reports why the nearest EXISTING ancestor is "
                       "ineligible instead. Both refuse; only the root question "
                       "can say 'this is not an existing directory', because only "
                       "it requires the destination to already be a worktree"),
    DestCase("a plain directory in no repository", _plain_dir, "not_a_worktree", "",
             probe=("", "dir"), single="not_a_worktree"),
    DestCase("a different repository", _unrelated_repo, "different_repository",
             "what the archive was actually written into on 2026-08-13",
             probe=("", "dir"), single="different_repository"),
    DestCase("a plain directory with a forged .git gitfile", _gitfile_forgery,
             "not_registered",
             "answers --git-common-dir and --show-toplevel like a real worktree; "
             "only git's own register tells them apart",
             probe=("", "dir"), single="not_registered"),
    DestCase("a plain directory dressed up by the environment", _env_forged_plain_dir,
             "not_a_worktree",
             "GIT_COMMON_DIR/GIT_DIR/GIT_WORK_TREE set: both implementations must "
             "clear them before probing, or the caller supplies the answer",
             probe=("", "dir"), single="not_a_worktree"),
    DestCase("a subdirectory of a legitimate worktree", _worktree_subdirectory,
             "not_worktree_root", "",
             probe=("", "dir"), single="tracked_path",
             asymmetry="a subdirectory is the single-path API's ORDINARY input, so "
                       "it does not refuse for being one -- it asks the question "
                       "that actually matters about analysis/, which is that this "
                       "checkout tracks it. Both refuse; the codes differ because "
                       "the remedies do (the shell wants the worktree root, the "
                       "writer wants an ignored path)"),
    DestCase("a worktree that does not gitignore private/",
             _worktree_not_ignoring_private, "not_ignored",
             "the half of the incident a repository check cannot see: the data sat "
             "one `git add -A` from a commit into an unrelated public repo",
             probe=("private/verify/usage.csv", "file"), single="not_ignored"),
    DestCase("a worktree that already tracks a staged path",
             _worktree_tracking_a_staged_path, "tracked_path",
             "a tracked file stays in the index whatever .gitignore says",
             probe=("private/household.yaml", "file"), single="tracked_path"),
    DestCase("a worktree tracking a CASE-ALIASED staged path",
             _worktree_tracking_a_case_aliased_staged_path, "tracked_path",
             "issue #204: nothing is tracked under the name either implementation "
             "asks about, and on a case-folding filesystem the write lands on a "
             "committed file anyway. The literal pathspec cannot see it at any "
             "value of core.ignoreCase -- all three were measured identical -- so "
             "both sides ask a second time with git's own ':(icase)' fold. That "
             "fold is ASCII-only (issue #224); the non-ASCII half is carried by "
             "the on-disk spelling walk wherever the path exists on disk, and by "
             "enumerating the index where it does not (issue #230). Its fixtures "
             "are in case_the_two_implementations_resolve_the_same_on_disk_"
             "spelling and case_both_implementations_decide_case_per_component_"
             "the_same_way",
             probe=("private/household.yaml", "file"), single="tracked_path"),
    DestCase("a worktree holding an ON-DISK case alias", _worktree_holding_an_on_disk_case_alias,
             None,
             "issues #223/#224's accepting control: the copies land in "
             "private/1-RAW-DATA where the filesystem folds, and that is fine "
             "here because this tree's own git folds the same way. The on-disk "
             "walk must not turn a correct destination into a refusal -- a "
             "guard that refuses correct input is the shape that gets guards "
             "switched off",
             probe=("private/1-raw-data", "dir"), single=None),
    DestCase("a worktree whose private/ cannot be read",
             _worktree_whose_private_directory_cannot_be_read, "spelling_unresolved",
             "issue #223's new failure mode: with private/ unlistable neither "
             "implementation can say which spelling a write to "
             "private/1-raw-data reaches, so neither may ask git about it. Fails "
             "closed under its own code, because 'I cannot name the path' is not "
             "'that path is committable'",
             probe=("private/1-raw-data", "dir"), single="spelling_unresolved",
             teardown=_restore_private_directory),
    DestCase("a symlink at private/1-raw-data", _symlink_at_raw_data,
             "symlink_component", "",
             probe=("private/1-raw-data/gas.csv", "file"), single="symlink_component"),
    DestCase("a symlink at private/ itself", _symlink_at_private, "ignore_unanswerable",
             "one level above every path either implementation names. Both refuse, "
             "and both refuse for the same measured reason rather than the obvious "
             "one: `git check-ignore private/1-raw-data` in a tree where private/ "
             "is a link exits 128 ('beyond a symbolic link'), and the ignore "
             "question is asked before any path is inspected -- in both "
             "implementations, which is why the phase order in check_write_set() "
             "matches the script's. Fail-closed either way; the case is here so "
             "the shared answer is a recorded decision and not a coincidence",
             probe=("private/verify/usage.csv", "file"), single="symlink_component",
             asymmetry="PHASE ORDER, and it is the whole of the difference. The "
                       "whole-set API settles 'could this tree commit any of what "
                       "I am about to write' for the DECLARED SET before inspecting "
                       "any path, and git answers that question 128 here; the "
                       "single-path API has one path, so it walks that path's "
                       "components first and sees the link itself. Both refuse, "
                       "neither writes"),
    DestCase("a symlink deep inside a scanned subtree",
             _symlink_deep_inside_a_scanned_subtree, "symlink_under", "",
             probe=("private/1-raw-data/electric-bills", "tree"), single="symlink_under"),
    DestCase("a FIFO at a file the copies write", _fifo_at_a_written_leaf,
             "special_file",
             "neither a link nor a multiply-linked regular file; opening it blocks "
             "the run or hands the archive to whatever is reading",
             probe=("private/verify/usage.csv", "file"), single="special_file"),
    DestCase("a hard link at a file the copies write", _hard_link_at_a_written_leaf,
             "hard_link",
             "`[ -L ]` cannot see it and cp rewrites the shared inode in place",
             probe=("private/household.yaml", "file"), single="hard_link"),
    DestCase("a regular file where a staged directory belongs",
             _regular_file_where_a_directory_belongs, "not_a_directory", "",
             probe=("private/1-raw-data", "dir"), single="not_a_directory"),
    DestCase("a directory where a staged file belongs", _directory_where_a_file_belongs,
             "special_file",
             "the reverse mismatch: `cp` writes INSIDE it rather than over it, so "
             "the run reports success and the file it was supposed to write is not "
             "there",
             probe=("private/household.yaml", "file"), single="special_file"),
    DestCase("a registered worktree with the fixed snapshot", _registered_worktree,
             None, "the optional snapshot must stage all six ordinary files",
             probe=("private/1-raw-data/service-telemetry/manifest.json", "file"),
             single=None, telemetry=True),
    *[DestCase(f"a directory in the snapshot {name} slot",
               _telemetry_destination(name, "directory"), "special_file",
               "the recursive scan allows directories; the fixed-file guard must refuse this slot",
               probe=(f"private/1-raw-data/service-telemetry/{name}", "file"),
               single="special_file", telemetry=True)
      for name in ("manifest.json", "meter.csv", "mirror.csv", "eagle.csv",
                   "generation.csv", "weather.csv")],
    DestCase("a symlink inside the fixed snapshot",
             _telemetry_destination("meter.csv", "symlink"), "symlink_under",
             "the optional snapshot gets the same recursive link guard as the other staged trees",
             probe=("private/1-raw-data/service-telemetry", "tree"),
             single="symlink_under", telemetry=True),
    DestCase("a hard link inside the fixed snapshot",
             _telemetry_destination("weather.csv", "hardlink"), "hardlink_under",
             "the optional snapshot must not write through another name for an outside inode",
             probe=("private/1-raw-data/service-telemetry", "tree"),
             single="hardlink_under", telemetry=True),
]

# Anti-narrowing for the table, same shape as MOVERS_FLOOR: every refusal
# #184 added stays exercised, and dropping one is a two-place edit.
TABLE_FLOOR = frozenset({
    "no_such_destination", "not_a_worktree", "different_repository", "not_registered",
    "not_worktree_root", "not_ignored", "tracked_path", "symlink_component",
    "symlink_under", "special_file", "hard_link", "not_a_directory",
})

# The same floor for the OTHER public entry point. It is a separate constant
# because it is a separate claim: TABLE_FLOOR says the shell's refusals stay
# exercised, this says the single-path API reaches them too. The four leaf and
# tree refusals in it were reachable only through check_write_set() until the
# fix, which is exactly how the FIFO and hard-link holes survived a table that
# looked complete.
SINGLE_FLOOR = frozenset({
    "worktree_root_itself", "special_file", "hard_link", "not_a_directory",
    "symlink_under", "symlink_component", "tracked_path", "not_ignored",
    "not_a_worktree", "different_repository", "not_registered",
})

# ---------------------------------------------------------------------------
# WHICH REFUSAL IS REACHABLE THROUGH WHICH API
#
# check_write_set() raises nothing of its own any more: it asks
# check_destination() about the root with kind="root" and about every path below
# it with the kind that path will be written as, and asks _require_uncommittable
# for the declared set -- which check_destination also asks. That is asserted
# structurally by case_check_write_set_owns_no_refusal_of_its_own, and it is
# what makes "reachable through one API and not the other" a question about the
# KIND argument rather than about the two functions.
#
# So this maps each reason to the kinds that can produce it, with the reason for
# every restriction. Everything unrestricted is reachable through both public
# entry points; everything restricted is restricted by the destination kind the
# caller declared, which is the point of making the kind mandatory.
# ---------------------------------------------------------------------------
ALL_KINDS = frozenset(PE.KINDS)
API_REACH = {
    "self_unlocatable":     (ALL_KINDS, ""),
    "register_unavailable": (ALL_KINDS, ""),
    "unnormalized_path":    (ALL_KINDS, ""),
    "no_such_destination":  (ALL_KINDS,
                             "kind='root' produces it for a destination that is not "
                             "an existing directory; the other kinds produce it only "
                             "for a path whose nearest existing ancestor is not a "
                             "directory, because a path that does not exist YET is "
                             "what a writer is about to create"),
    "not_a_worktree":       (ALL_KINDS, ""),
    "different_repository": (ALL_KINDS, ""),
    "no_worktree_of_its_own": (ALL_KINDS, ""),
    "not_registered":       (ALL_KINDS, ""),
    "not_worktree_root":    (frozenset({"root"}),
                             "only the root question can be answered 'this is a "
                             "subdirectory'; for every other kind a subdirectory is "
                             "the ordinary input"),
    "worktree_root_itself": (ALL_KINDS - {"root"},
                             "the mirror image: only an ordinary write can be "
                             "refused for landing ON a root. kind='root' is asking "
                             "to stage INTO one"),
    "symlink_component":    (ALL_KINDS - {"root"},
                             "the walk runs from the worktree root DOWN, and a "
                             "kind='root' destination has nothing below it to walk. "
                             "A link that NAMES a registered worktree is a "
                             "legitimate way to say where it is -- the shell "
                             "resolves DST to DST_REAL for the same reason"),
    "not_a_directory":      (ALL_KINDS - {"root"},
                             "a claim about a DIRECTORY SLOT, and there are two: the "
                             "leaf when the caller says it will write a directory "
                             "there ('dir'/'tree'), and every existing component above "
                             "the last, which the caller's own mkdir must walk through "
                             "whatever the leaf is -- so a 'file' destination reaches "
                             "it too. kind='root' has no components below it to walk, "
                             "and has already been required to be a directory"),
    "special_file":         (frozenset({"file"}),
                             "a FIFO or a directory found where a regular file goes; "
                             "asked of a directory slot the same path is "
                             "not_a_directory"),
    "hard_link":            (frozenset({"file"}), "only a regular file has a link count "
                                                  "a copy would write through"),
    "symlink_under":        (frozenset({"tree"}), "only a recursive copy descends"),
    "special_under":        (frozenset({"tree"}), "only a recursive copy descends"),
    "hardlink_under":       (frozenset({"tree"}), "only a recursive copy descends"),
    "scan_unreadable":      (frozenset({"tree"}), "only a recursive copy descends"),
    "isolation_unproven":   (ALL_KINDS - {"root"},
                             "raised at the top of _require_uncommittable, so it "
                             "reaches exactly the kinds that ask the committability "
                             "question: a kind='root' destination is never asked "
                             "whether it is ignored, so no answer about it depends "
                             "on the isolation being in force"),
    "tracked_path":         (ALL_KINDS - {"root"},
                             "no checkout ignores its own root, so the question is "
                             "not asked of one"),
    "not_ignored":          (ALL_KINDS - {"root"},
                             "as tracked_path: the ignore question is asked of a "
                             "path INSIDE a worktree, never of the worktree"),
    "aliased_not_ignored":  (ALL_KINDS - {"root"},
                             "as not_ignored, which it is a sharpening of: the "
                             "ignore question is asked of a path inside a worktree, "
                             "and this is the answer when the path the write "
                             "REACHES is not the path it was asked about"),
    "spelling_unresolved":  (ALL_KINDS - {"root"},
                             "raised while resolving a RELATIVE path to the spelling "
                             "its filesystem holds, which is the first thing "
                             "_require_uncommittable does -- so it reaches exactly "
                             "the kinds that ask the committability question. A "
                             "kind='root' destination has no relative path to walk"),
    "ignore_unanswerable":  (ALL_KINDS - {"root"},
                             "as tracked_path; check_write_set() also reaches it for "
                             "the declared set, which is how a link at private/ is "
                             "refused there while the single-path walk sees the link"),
    "tracked_unanswerable": (ALL_KINDS - {"root"},
                             "as tracked_path: 'git ls-files' is asked about a "
                             "relative path, and a root has none"),
}

# The refusals no destination KIND can produce, because they are not about a
# destination path at all: they are about the whole-set API's own input, the leaf
# PATTERNS and the tree they are expanded against. check_destination() takes no
# pattern and no source, so a (kind, reason) row for either would be a fiction.
#
# This is a separate table rather than an API_REACH entry with an invented kind
# set, because the invariant below stays total either way -- every reason is
# classified in exactly one of the two -- while the classification stays true.
# Each entry says why no kind reaches it AND names the case that produces it, so
# "unreachable" cannot be used to park a refusal nothing exercises.
WRITE_SET_ONLY_REASONS = {
    "glob_source_unlistable":
        "raised while EXPANDING a leaf pattern, before any destination path "
        "exists to ask a kind question about. check_destination() has no "
        "glob_source, so no kind can produce it -- proved by "
        "case_a_leaf_pattern_whose_source_cannot_be_listed_is_refused",
    "pattern_names_a_directory":
        "the same seam: a pattern where a directory is named picks out no "
        "definite path, so there is nothing to ask a kind about. Proved by "
        "case_a_pattern_where_a_directory_is_named_is_refused",
}

# (reason) codes this run really produced through check_write_set()'s expansion,
# filled by the cases below. The reach case asserts every WRITE_SET_ONLY_REASONS
# entry is in here, so a reason declared unreachable-by-kind must still be
# reachable by SOMETHING.
WRITE_SET_OBSERVED = set()

# (kind, reason) pairs this run actually observed through check_destination.
# Filled by the cases below and checked against API_REACH, so the map above is
# measured where the suite reaches and declared only where it does not.
OBSERVED = set()


def _git_shim(td, name="git-shim"):
    """A directory holding an executable `git` that answers check-ignore with 0
    -- "ignored" -- and execs the REAL git for everything else.

    The reproduction for the one thing `env=` can still manufacture (issue #193
    closed the HOME/core.excludesFile route): `env` replaces PATH, and PATH
    decides which `git` answers. Everything but check-ignore passes through, so
    the register, the identity and the tracked question all give their real
    answers and the acceptance turns on the forged half alone.
    """
    real = shutil.which("git")
    if not real:
        raise SkipCase("no git on PATH to shim")
    d = pathlib.Path(td) / name
    d.mkdir()
    (d / "git").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do\n'
        '  if [ "$a" = "check-ignore" ]; then exit 0; fi\n'
        'done\n'
        f'exec {shlex.quote(real)} "$@"\n')
    (d / "git").chmod(0o755)
    return d


def _single_verdict(path, kind):
    """check_destination()'s verdict on one path, as a reason code or None."""
    try:
        PE.check_destination(path, kind=kind)
        return None
    except PE.DestinationRefused as e:
        OBSERVED.add((kind, e.reason))
        return e.reason


def _private_verdict(path, *, kind, require_ignored=True, worktrees=None, env=None):
    """The same verdict through the PRIVATE _check_destination().

    Every parameter that can weaken a check lives there and on no public
    signature (PUBLIC_PARAMS below), so a case that needs one -- an empty
    register, a forged environment, the committability exemption -- has to be an
    in-module caller rather than an ordinary one, exactly like check_write_set().
    Kept as one helper so the cases below cannot each invent their own way past
    the public door.
    """
    try:
        PE._check_destination(path, kind=kind, require_ignored=require_ignored,
                              worktrees=worktrees, env=env)
        return None
    except PE.DestinationRefused as e:
        OBSERVED.add((kind, e.reason))
        return e.reason


# ===========================================================================
# CASES -- the census
# ===========================================================================
@case
def case_coverage_logs_refuse_public_or_symlinked_destinations():
    """The real log writer refuses before it creates anything outside private/."""
    import coverage_runner as runner
    with tempfile.TemporaryDirectory() as td:
        fixture = pathlib.Path(td).resolve() / "checkout"
        (fixture / "private").mkdir(parents=True)
        (fixture / "analysis").mkdir()
        (fixture / "analysis" / "fixture.py").write_text("VALUE = 1\n")
        (fixture / ".coveragerc").write_text("[run]\nparallel = false\n")
        outside = pathlib.Path(td).resolve() / "public"
        outside.mkdir()
        (fixture / "private" / "linked").symlink_to(outside, target_is_directory=True)
        for destination in (outside, fixture / "private", fixture / "private" / "linked"):
            task = runner.Task("fixture", fixture / "analysis" / "fixture.py",
                               fixture, destination, fixture, {})
            try:
                task.start()
            except runner.GateError:
                pass
            else:
                task.stop()
                raise AssertionError("the coverage log writer accepted a non-private destination")
        assert not list(outside.iterdir()), "the refused writer left files in public/"
        assert runner.checked_run_dir(fixture, fixture / "private" / "fresh") == fixture / "private" / "fresh"
        (fixture / "private").rename(fixture / "old-private")
        (fixture / "private").symlink_to(outside, target_is_directory=True)
        task = runner.Task("fixture", fixture / "analysis" / "fixture.py",
                           fixture, fixture / "private" / "fresh", fixture, {})
        try:
            task.start()
        except runner.GateError:
            pass
        else:
            task.stop()
            raise AssertionError("the coverage log writer accepted a symlinked private/ root")
        assert not list(outside.iterdir()), "the refused writer followed the private/ symlink"
    return "coverage logs refuse public and symlinked destinations before any write"


@case
def case_every_discovered_mover_is_registered():
    """The half that makes the set enforced rather than declared: a new copy of
    raw private data fails the build until somebody classifies it."""
    found = discover()
    missing = sorted(k for k in found if k not in MOVERS)
    assert not missing, (
        "these copy raw private data and are in no registry entry -- add each to "
        "MOVERS with the test case that proves its guard, or with the reason it "
        f"needs none: {[f'{f}::{s}' for f, s in missing]}")
    return f"all {len(found)} discovered movers are classified in MOVERS"


@case
def case_every_registered_mover_still_exists():
    """The other direction. A registry entry for code that has been deleted or
    renamed is worse than no entry: it reads as coverage."""
    found = discover()
    stale, absent = [], []
    for (rel, symbol), m in sorted(MOVERS.items()):
        if m.kind == "discovered":
            if (rel, symbol) not in found:
                stale.append(f"{rel}::{symbol}")
            continue
        path = ROOT / rel
        if not path.is_file():
            absent.append(f"{rel} (file is gone)")
        elif symbol != "<script>" and not _defines(path, symbol):
            absent.append(f"{rel}::{symbol} (symbol is gone)")
    assert not stale, (
        "registered as discoverable but the scan no longer finds them -- either the "
        f"mover is gone (delete the entry AND its MOVERS_FLOOR member) or the "
        f"discovery pass has been narrowed: {stale}")
    assert not absent, f"declared movers whose code no longer exists: {absent}"
    return (f"all {len(MOVERS)} registry entries still describe live code "
            f"({sum(1 for m in MOVERS.values() if m.kind == 'declared')} declared)")


def _defines(path, symbol):
    """Is `symbol` (dotted, class-qualified) defined in this file?"""
    tree = ast.parse(path.read_text())
    for _, qn, _ in _scopes(tree):
        if qn == symbol:
            return True
    return False


@case
def case_every_named_guard_case_exists_and_runs():
    """A named guard must be a real case that a real suite really runs.

    Checked structurally, not by trusting the string: the function must be
    defined in the named file AND registered to run there -- either by the
    @case decorator this repo uses or by membership in a CASES list literal. A
    guard that exists but is not wired in proves nothing.
    """
    checked = []
    for key, m in sorted(MOVERS.items()):
        if not m.guard:
            continue
        assert "::" in m.guard, f"{key}: guard {m.guard!r} is not 'file::case_name'"
        rel, name = m.guard.split("::", 1)
        path = ROOT / rel
        assert path.is_file(), f"{key}: guard file {rel} does not exist"
        tree = ast.parse(path.read_text())
        defined = [n for n in ast.walk(tree)
                   if isinstance(n, ast.FunctionDef) and n.name == name]
        assert defined, f"{key}: {rel} defines no case named {name}"
        decorated = any(isinstance(d, ast.Name) and d.id == "case"
                        for n in defined for d in n.decorator_list)
        in_list = any(isinstance(t, ast.Name) and t.id == "CASES"
                      for node in ast.walk(tree) if isinstance(node, ast.Assign)
                      for t in node.targets
                      if isinstance(node.value, (ast.List, ast.Tuple))
                      and any(isinstance(e, ast.Name) and e.id == name
                              for e in node.value.elts))
        assert decorated or in_list, (
            f"{key}: {rel} defines {name} but never runs it -- a guard that is not "
            "wired into its suite proves nothing")
        checked.append(m.guard)
    assert checked, "no registry entry names a guard at all"
    return f"{len(checked)} named guard cases exist and are wired into their suites"


@case
def case_every_unguarded_mover_states_why():
    """Every discovered mover is classified, including the ones that need no
    guard. A registry that only admits guarded things gets the awkward entries
    quietly omitted and becomes aspirational."""
    bad = []
    for key, m in sorted(MOVERS.items()):
        if m.guard and m.unguarded:
            bad.append(f"{key}: names a guard AND a no-guard reason")
        if not m.guard and len(m.unguarded or "") < 80:
            bad.append(f"{key}: no guard and no real reason given")
        if m.kind == "declared" and len(m.invisible or "") < 20:
            bad.append(f"{key}: declared but does not say why discovery misses it")
        if len(m.moves) < 20 or len(m.destination) < 20:
            bad.append(f"{key}: 'moves'/'destination' must describe, not label")
    assert not bad, bad
    n = sum(1 for m in MOVERS.values() if not m.guard)
    return f"{len(MOVERS)} movers classified; {n} state in words why they have no guard"


@case
def case_the_registry_cannot_be_narrowed_by_one_edit():
    """_SEAM_VOCABULARY_FLOOR's shape: deleting a mover from MOVERS fails here
    until the floor is edited too, so shrinking the census is a deliberate
    two-place edit rather than one line quietly removed."""
    gone = sorted(f"{f}::{s}" for f, s in MOVERS_FLOOR - set(MOVERS))
    assert not gone, (
        f"these movers were dropped from MOVERS: {gone}. If the code really is "
        "gone, remove the MOVERS_FLOOR member in the same commit and say so in "
        "the message.")
    return f"the census floor holds all {len(MOVERS_FLOOR)} entries"


@case
def case_discovery_finds_an_unregistered_mover():
    """Behavioral, on a synthetic tree: the pass must FAIL on the defect it
    names. A discovery function that quietly found nothing would let every case
    above pass forever."""
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        subprocess.run(["git", "init", "-q", str(root)], capture_output=True, check=True)
        (root / "analysis").mkdir()
        (root / "analysis" / "planted.py").write_text(
            "import pathlib, shutil\n"
            "ROOT = pathlib.Path(__file__).resolve().parent.parent\n"
            "def stage(dest):\n"
            "    archive = ROOT / 'private' / '1-raw-data'\n"
            "    shutil.copytree(archive, dest)\n")
        (root / "stage.sh").write_text("#!/bin/bash\ncp -R \"$1\"/private/1-raw-data \"$2\"\n")
        found = discover(root)
        assert ("analysis/planted.py", "stage") in found, (
            f"the AST pass missed a plain copytree of ROOT/private: {sorted(found)}")
        assert ("stage.sh", "<script>") in found, (
            f"the shell scan missed a plain `cp -R` of private/: {sorted(found)}")
        # ... and the same tree with the copy removed must come back clean, or
        # the pass is just matching the word "private".
        (root / "analysis" / "planted.py").write_text(
            "import pathlib\n"
            "ROOT = pathlib.Path(__file__).resolve().parent.parent\n"
            "def stage(dest):\n"
            "    return (ROOT / 'private' / '1-raw-data').exists()\n")
        again = discover(root)
        assert ("analysis/planted.py", "stage") not in again, (
            "a function that only READS a private path was reported as a mover")
    return "a planted copy is discovered in both languages; a mere read is not"


# One planted control per write pattern the discovery pass claims to support,
# and one per shape it must keep OUT. Each positive is a mover written the way
# somebody who never read this registry would write it; each negative is a
# shape the widened call set could have swallowed. Written as data so that
# "supported" is a row here rather than a sentence in a comment: deleting a
# rule from discover_python() fails on its own row, naming the pattern.
#
# Every body is planted at ROOT/private/..., because ROOT-ANCHORING IS THE
# TAINT RULE and widening the call set must not widen it. The third negative is
# the same builtin open() as the first positive, at a path that merely contains
# the word "private" -- the fixture shape this whole tree is full of.
PLANTED_WRITE_PATTERNS = (
    ("builtin_open_wb", "open() in a write mode",
     '    with open(ROOT / "private" / "cache.json", "wb") as fh:\n'
     "        fh.write(payload)\n"),
    ("path_open_w", "Path.open() in a write mode",
     '    fh = (ROOT / "private" / "cache.json").open("w")\n'
     "    fh.close()\n"),
    ("open_with_the_mode_in_a_variable", "open() in a write mode",
     '    fh = open(ROOT / "private" / "cache.json", mode)\n'
     "    fh.close()\n"),
    ("os_open_then_os_write", "os.write()",
     '    fd = os.open(str(ROOT / "private" / "cache.json"),\n'
     "                 os.O_WRONLY | os.O_CREAT)\n"
     "    os.write(fd, payload)\n"
     "    os.close(fd)\n"),
    # The descriptor, not the open: this one is opened READ-ONLY, so the
    # os.open() rule does not fire and only the os.write() rule can see it.
    # Without it, removing the os.write() rule would still leave the row above
    # discovered by its own os.open(), and the control would prove nothing.
    ("os_write_to_a_read_opened_descriptor", "os.write()",
     '    fd = os.open(str(ROOT / "private" / "cache.json"), os.O_RDONLY)\n'
     "    os.write(fd, payload)\n"
     "    os.close(fd)\n"),
    ("copyfileobj_from_the_archive", "copyfileobj()",
     '    with open(ROOT / "private" / "1-raw-data" / "usage.csv", "rb") as src, \\\n'
     '            open(dest, "wb") as dst:\n'
     "        shutil.copyfileobj(src, dst)\n"),
    ("atomic_replace_onto_the_archive", "os.replace()",
     '    tmp = pathlib.Path(str(dest) + ".tmp")\n'
     "    tmp.write_bytes(payload)\n"
     '    os.replace(tmp, ROOT / "private" / "cache.json")\n'),
    ("path_replace_of_the_archive", "Path.replace()",
     '    (ROOT / "private" / "cache.json").replace(dest)\n'),
    ("os_rename_of_the_archive", "os.rename()",
     '    os.rename(ROOT / "private" / "cache.json", dest)\n'),
    ("symlink_to_the_archive", "Path.symlink_to()",
     '    dest.symlink_to(ROOT / "private" / "1-raw-data")\n'),
)

PLANTED_NON_MOVERS = (
    ("reads_the_archive_in_binary",
     '    with open(ROOT / "private" / "1-raw-data" / "usage.csv", "rb") as fh:\n'
     "        return fh.read()\n"),
    ("reads_the_archive_with_path_open",
     '    return (ROOT / "private" / "cache.json").open().read()\n'),
    ("writes_a_fixture_under_a_temp_path_containing_private",
     '    p = os.path.join(tmpdir, "private", "usage.csv")\n'
     '    with open(p, "wb") as fh:\n'
     "        fh.write(payload)\n"),
    ("edits_a_string_built_from_an_archive_path",
     '    return str(ROOT / "private" / "cache.json").replace("private", "public")\n'),
)


@case
def case_discovery_finds_every_supported_write_pattern():
    """A planted positive control for EVERY pattern this pass claims to read,
    and a negative for every shape it must not read.

    The census recognised a hard-coded set of copy calls for two review rounds.
    A mover written the ordinary way -- open(p, "wb"), copyfileobj, an atomic
    os.replace -- would never have appeared in MOVERS, and every case above
    would have gone on passing while an unguarded egress path shipped. The
    single planted control that existed exercised shutil.copytree only, so the
    hole was invisible to the suite that was supposed to prove there was none.

    Each row is planted in its own function so a failure names the pattern that
    broke rather than "discovery found fewer things".
    """
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        subprocess.run(["git", "init", "-q", str(root)], capture_output=True, check=True)
        (root / "analysis").mkdir()
        body = ["import os\nimport pathlib\nimport shutil\n",
                "ROOT = pathlib.Path(__file__).resolve().parent.parent\n"]
        for name, _, code in PLANTED_WRITE_PATTERNS:
            body.append(f"\n\ndef {name}(dest, payload, mode, tmpdir):\n{code}")
        for name, code in PLANTED_NON_MOVERS:
            body.append(f"\n\ndef {name}(dest, payload, mode, tmpdir):\n{code}")
        (root / "analysis" / "planted.py").write_text("".join(body))
        found = discover(root)

    missed, mislabelled, spurious = [], [], []
    for name, evidence, _ in PLANTED_WRITE_PATTERNS:
        hits = found.get(("analysis/planted.py", name))
        if not hits:
            missed.append(name)
        elif not any(evidence in h for h in hits):
            mislabelled.append(f"{name}: expected {evidence!r}, got {hits}")
    for name, _ in PLANTED_NON_MOVERS:
        if ("analysis/planted.py", name) in found:
            spurious.append(f"{name}: {found[('analysis/planted.py', name)]}")
    assert not missed, (
        "discovery does not see these ordinary ways to write a file, so a mover "
        f"written that way would never reach MOVERS: {missed}")
    assert not mislabelled, (
        "discovered, but by a rule that does not describe what it found -- the "
        f"evidence line is what a reviewer reads: {mislabelled}")
    assert not spurious, (
        "discovery reported a non-mover. Widening the CALL set must not widen "
        "the TAINT rule: a read is not a move, a two-argument str.replace is not "
        f"a rename, and a fixture under a temp path is not the archive: {spurious}")
    return (f"all {len(PLANTED_WRITE_PATTERNS)} supported write patterns are "
            f"discovered on planted controls, and all {len(PLANTED_NON_MOVERS)} "
            "near-miss shapes are not")


# The shell half of the same idea, and the same reason for it: SHELL_COPY was
# anchored at the start of a LINE, so a copy that is not the first command on
# its own line was invisible. Each positive is an ordinary way to write the
# stage-private-data.sh copy that would have shipped unregistered; each negative
# is a shape the widened anchor could have swallowed.
PLANTED_SHELL_COPIES = (
    ("a copy after &&", 'mkdir -p "$d" && cp -R "$SRC/private" "$d"'),
    ("a copy after `then` on a one-line if",
     'if [ -d "$SRC/private" ]; then cp -R "$SRC/private" "$d"; fi'),
    ("an rsync after cd &&", 'cd "$d" && rsync -a "$SRC/private/" .'),
    ("a copy after a semicolon", 'echo staging; cp "$SRC/private/household.yaml" "$d"'),
    ("a copy after `do` in a loop body",
     'for f in "$SRC"/private/*; do cp "$f" "$d"; done'),
    ("a copy after a pipeline", 'printf x | cat; scp "$SRC/private/gas.csv" "$h:/t"'),
    ("a copy inside a subshell", '(cd "$SRC/private" && tar cf - .) > "$d/a.tar"'),
    ("an env-prefixed copy after a separator",
     'true && LC_ALL=C cp "$SRC/private/gas.csv" "$d"'),
    ("a copy after ||", 'test -e "$d/private" || cp -R "$SRC/private" "$d"'),
)

PLANTED_SHELL_NON_COPIES = (
    ("a command name that is only the tail of a word",
     'echo "$SRC/private" | grep -c scp foo'),
    ("a copy named only in prose", 'echo "this does not cp anything from private/"'),
    ("a flag whose value contains a command name",
     'helper --install-prefix=/opt "$SRC/private"'),
    ("a command whose name merely starts with one",
     'cpio -o < "$SRC/private/list" > "$d/a.cpio"'),
)


@case
def case_discovery_finds_a_shell_copy_that_is_not_first_on_its_line():
    """FINDING: SHELL_COPY matched only at the START of a line.

        mkdir -p "$d" && cp -R "$SRC/private" "$d"

    is an ordinary way to write the copy this whole census exists for, and the
    scan could not see it -- so case_every_discovered_mover_is_registered stayed
    green while an unregistered mover shipped. Prospective, like the python
    ordinary-write rules: no line in this tree has this shape today.

    One planted script per form, because discover_shell() keys on the FILE: all
    nine in one script would pass on any single match and prove nothing about
    the other eight.
    """
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        subprocess.run(["git", "init", "-q", str(root)], capture_output=True, check=True)
        planted = {}
        for i, (label, line) in enumerate(PLANTED_SHELL_COPIES + PLANTED_SHELL_NON_COPIES):
            rel = f"planted-{i:02d}.sh"
            (root / rel).write_text(f'#!/bin/bash\nSRC="$1"; d="$2"\n{line}\n')
            planted[label] = rel
        found = discover_shell(root, files=sorted(planted.values()))

    missed = [f"{label}: {planted[label]}" for label, _ in PLANTED_SHELL_COPIES
              if (planted[label], "<script>") not in found]
    spurious = [f"{label}: {found[(planted[label], '<script>')]}"
                for label, _ in PLANTED_SHELL_NON_COPIES
                if (planted[label], "<script>") in found]
    assert not missed, (
        "the shell scan cannot see a copy that is not the first command on its "
        f"line, so a mover written that way would never reach MOVERS: {missed}")
    assert not spurious, (
        "widening WHERE a command may start must not widen WHAT counts as one: "
        f"{spurious}")
    return (f"all {len(PLANTED_SHELL_COPIES)} compound-command copy forms are "
            f"discovered, and all {len(PLANTED_SHELL_NON_COPIES)} near-miss "
            "shapes are not")


@case
def case_the_taint_pass_reads_a_positional_only_parameter():
    """FINDING: `slots` left out `posonlyargs`, and ast indexes `args.defaults`
    from `posonlyargs + args` together.

    For `def f(script=SCRIPT, /, *, dst=None)` the padding
    `len(args.args) - len(args.defaults)` was -1, so the padding collapsed to []
    and the zip paired `dst` with SCRIPT's default: SCRIPT's taint landed on the
    wrong name. Both halves are asserted, because the misalignment is worse than
    the omission -- a false negative on the parameter that carries the mover AND
    a false positive on one that does not.
    """
    src = ('SCRIPT = "stage-private-data.sh"\n'
           'def f(script=SCRIPT, /, *, dst=None):\n'
           '    return script, dst\n')

    def seed(node):
        return any(isinstance(s, ast.Constant) and s.value == "stage-private-data.sh"
                   for s in ast.walk(node))

    names = {qn: nm for _, qn, nm in _scopes(ast.parse(src), seed, params=True)}
    assert "script" in names["f"], (
        "the positional-only parameter carrying the mover's default is not "
        f"tainted: {sorted(names['f'])}")
    assert "dst" not in names["f"], (
        "a keyword-only parameter with an inert default was tainted -- the "
        f"defaults are being paired with the wrong slots: {sorted(names['f'])}")

    # ... and behaviorally, through the discovery pass: a mover whose archive
    # path arrives as a positional-only DEFAULT and is used nowhere else.
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        subprocess.run(["git", "init", "-q", str(root)], capture_output=True, check=True)
        (root / "analysis").mkdir()
        (root / "analysis" / "planted.py").write_text(
            "import pathlib, shutil\n"
            "ROOT = pathlib.Path(__file__).resolve().parent.parent\n"
            "def stage(archive=ROOT / 'private' / '1-raw-data', /, *, quiet=False):\n"
            "    shutil.copytree(archive, '/tmp/somewhere')\n")
        found = discover(root)
    assert ("analysis/planted.py", "stage") in found, (
        "a copytree of a repo-root private path reached through a positional-only "
        f"parameter default is invisible to discovery: {sorted(found)}")
    return ("a positional-only parameter's default taints the parameter it "
            "belongs to, and not its neighbour")


@case
def case_discovery_reads_the_working_tree_not_only_the_index():
    """A mover added but not yet committed must fail the build. Checked by
    asking the file list itself, not by planting a file in this checkout: a
    suite that writes into analysis/ can leave one behind on a crash."""
    with tempfile.TemporaryDirectory() as td:
        root = pathlib.Path(td)
        subprocess.run(["git", "init", "-q", str(root)], capture_output=True, check=True)
        (root / "committed.py").write_text("x = 1\n")
        subprocess.run(["git", "-C", str(root), "add", "committed.py"],
                       capture_output=True, check=True)
        (root / "uncommitted.py").write_text("y = 2\n")
        (root / ".gitignore").write_text("ignored.py\n")
        (root / "ignored.py").write_text("z = 3\n")
        files = source_files(root)
    assert "uncommitted.py" in files, "an untracked new file is invisible to discovery"
    assert "committed.py" in files
    assert "ignored.py" not in files, "a gitignored file must not be scanned"
    return "discovery scans tracked + untracked-not-ignored files, never ignored ones"


# ===========================================================================
# CASES -- the two implementations agree
# ===========================================================================
def _shell_cleared_vars(text):
    """The names stage-private-data.sh's sanitizing loop clears, the GIT_CONFIG*
    prefix form removed after asserting it is still there."""
    m = re.search(r"^for _v in (.*?); do$", text, re.M | re.S)
    assert m, "stage-private-data.sh: the sanitizing loop could not be found"
    shell = set(m.group(1).replace("\\\n", " ").split())
    prefix_form = "${!GIT_CONFIG*}"
    assert prefix_form in shell, (
        "the shell no longer clears the GIT_CONFIG* family by prefix")
    shell.discard(prefix_form)
    return shell


def _shell_forced_config(text):
    """The NAME=VALUE pairs stage-private-data.sh forces into its environment,
    parsed from its own loop (issue #193)."""
    m = re.search(r"^for _kv in (.*?); do$", text, re.M | re.S)
    assert m, ("stage-private-data.sh: the configuration-isolation loop could "
               "not be found -- the shell no longer forces the values that keep "
               "the ignore verdict repository-local")
    pairs = []
    for tok in m.group(1).replace("\\\n", " ").split():
        assert "=" in tok, f"not a NAME=VALUE pair in the shell's forcing loop: {tok!r}"
        name, _, value = tok.partition("=")
        pairs.append((name, value))
    return tuple(pairs)


def _shell_wrapper_body(text):
    """stage-private-data.sh's _git function body."""
    m = re.search(r"^_git\(\) \{\n(.*?)\n\}$", text, re.M | re.S)
    assert m, ("stage-private-data.sh: the _git wrapper could not be found -- "
               "every git invocation in that script is supposed to go through it")
    return m.group(1)


def _shell_config_overrides(text):
    """The `-c NAME=VALUE` options stage-private-data.sh puts on EVERY git
    command, parsed from the ARRAY its _git wrapper expands (issue #193,
    adversarial review).

    This is the half that does not depend on the git version, so it is the half
    a comparison against the python module most needs to be honest about: the
    six environment variables are read by git 2.31 and newer, and a shell script
    and a python module that agreed only about those would agree about a
    mechanism that is inert on an older git in both.

    Parsed from `_GIT_FORCED_CONFIG=(...)` rather than from the wrapper's own
    line, because that is now the script's single statement of what it forces:
    the wrapper expands it and _require_isolation_proven reads back exactly the
    same array, so a third forced key is checked by the proof without a second
    edit. A literal -c written into the wrapper instead would be back outside
    both, which is asserted here rather than left to review.
    """
    m = re.search(r"^_GIT_FORCED_CONFIG=\((.*?)\)$", text, re.M)
    assert m, ("stage-private-data.sh: _GIT_FORCED_CONFIG could not be found, so "
               "the configuration isolation is back to environment variables "
               "alone, which an older git ignores in silence")
    body = _shell_wrapper_body(text)
    assert '"${_GIT_FORCED_CONFIG[@]}"' in body, (
        "the _git wrapper does not expand _GIT_FORCED_CONFIG, so what the script "
        "forces and what its proof reads back are two lists again")
    stray = re.search(r"-c \S+=\S+", body)
    assert not stray, (
        f"the _git wrapper names a -c option of its own ({stray.group(0)!r}) -- a "
        "forced key outside _GIT_FORCED_CONFIG is passed on every command and "
        "verified by nothing")
    pairs = []
    for tok in m.group(1).split():
        if tok == "-c":
            continue
        name, sep, value = tok.partition("=")
        assert sep, f"not a NAME=VALUE pair in _GIT_FORCED_CONFIG: {tok!r}"
        pairs.append((name, value))
    assert pairs, "_GIT_FORCED_CONFIG is empty: the wrapper forces nothing"
    return tuple(pairs)


def _shell_destination_config_keys(text):
    """The keys stage-private-data.sh takes FROM THE DESTINATION rather than
    switching off, with the value it uses when the destination states none --
    both parsed from _adopt_destination_config, which is the one place that
    states either.

    Separate from _shell_config_overrides because the two halves are different
    kinds of fact: those values are constants the script can write down, these
    are read out of the repository being written to, and only the KEY and the
    DEFAULT can be compared against the python module's table.

    The default used to be read from the seed the wrapper's array started life
    with, which was a COPY of the `value=` line below -- the same restatement
    this file's other parser exists to prevent. The array now starts empty (the
    python module's shape: nothing destination-derived on a probe that has not
    asked the destination yet), so the adoption is the single source and this
    reads it there.
    """
    fn = re.search(r"^_adopt_destination_config\(\) \{\n(.*?)\n\}$", text, re.M | re.S)
    assert fn, ("stage-private-data.sh: _adopt_destination_config could not be "
                "found -- the script no longer takes the matching configuration "
                "from the destination, so an ambient core.ignoreCase decides how "
                "its own rules match")
    loop = re.search(r"^\s*for key in (.+); do$", fn.group(1), re.M)
    assert loop, "_adopt_destination_config no longer loops over any key"
    defaults = set(re.findall(r"^\s*value=(\S+)$", fn.group(1), re.M))
    assert len(defaults) == 1, (
        f"_adopt_destination_config uses more than one absent-default ({defaults}) "
        "-- which key gets which is then decided by reading the control flow")
    default = defaults.pop()
    return tuple((key, default) for key in loop.group(1).split())


@case
def case_the_environment_this_module_clears_matches_the_shell_script():
    """Both implementations must blind themselves to the same variables AND
    force the same configuration. Parsed from the shell's own loops, because a
    variable added there and not here leaves the python predicate answering a
    question the caller -- or the caller's ~/.gitconfig -- controls.

    THREE lists now, and they are the three halves of one rule (issues #193,
    #194). CLEARED covers what an inherited environment supplies: which
    repository answers (GIT_DIR and friends), what a bare relative path means
    (CDPATH), and what a PATHSPEC means (the four GIT_*_PATHSPECS). FORCED and
    OVERRIDDEN both cover what is simply there without anybody supplying it --
    the operator's global, XDG and system git configuration, and the default
    global ignore file the first three do not reach -- by two mechanisms of
    different ages: the environment variables git 2.31 and newer read, and the
    `-c` option every git since 1.7.2 reads. All three are compared against the
    SHELL SCRIPT'S OWN TEXT, never against a second python constant -- a second
    constant would make this case agree with itself while the implementation that
    actually handles the archive drifted.
    """
    text = SCRIPT.read_text()
    shell = _shell_cleared_vars(text)
    ours = (set(PE.GIT_IDENTITY_VARS) | set(PE.PATH_MEANING_VARS)
            | set(PE.PATHSPEC_MEANING_VARS))
    assert shell == ours, (
        f"the two sanitizers disagree -- only the shell clears {sorted(shell - ours)}, "
        f"only private_egress clears {sorted(ours - shell)}")
    for name in PE.PATHSPEC_MEANING_VARS:
        assert name in shell, f"{name} is not cleared by the shell script"

    forced = _shell_forced_config(text)
    assert forced == PE.GIT_CONFIG_ISOLATION, (
        f"the two implementations force different configuration --\n"
        f"  shell:  {list(forced)}\n  python: {list(PE.GIT_CONFIG_ISOLATION)}")
    # The forcing must survive the clearing, not be eaten by it: every forced
    # name starts with GIT_CONFIG, which is exactly the prefix the loop above
    # drops, so ORDER is the whole correctness of sanitized_env().
    assert all(n.startswith(PE.GIT_CONFIG_PREFIX) for n, _ in forced), (
        "a forced value outside the GIT_CONFIG* family -- this case's order "
        "argument below no longer covers it")

    overrides = _shell_config_overrides(text)
    assert overrides == PE.GIT_CONFIG_OVERRIDES, (
        f"the two implementations put different -c options on their git commands "
        f"--\n  shell:  {list(overrides)}\n  python: {list(PE.GIT_CONFIG_OVERRIDES)}")
    # The two mechanisms must force the SAME KEY to the SAME VALUE, or the older
    # git and the newer one are being isolated differently by the same script and
    # only one of them was ever measured.
    forced_map = dict(forced)
    for name, value in overrides:
        assert forced_map.get("GIT_CONFIG_KEY_0") == name, (
            f"the -c forces {name} and the environment half forces "
            f"{forced_map.get('GIT_CONFIG_KEY_0')!r} -- an older git and a newer "
            "one would then be isolated from different configuration")
        assert forced_map.get("GIT_CONFIG_VALUE_0") == value, (
            f"the two mechanisms force {name} to different values: "
            f"{value!r} on the command line, "
            f"{forced_map.get('GIT_CONFIG_VALUE_0')!r} in the environment")
    # And the proof reads back the key the isolation actually forces, rather than
    # a key someone typed twice.
    assert (PE.ISOLATION_PROOF_KEY, PE.ISOLATION_PROOF_VALUE) in overrides, (
        "_require_isolation_proven checks a key/value pair the isolation does not "
        "force, so it would pass while proving nothing")

    # THE THIRD HALF (adversarial review, round two): the keys neither
    # implementation switches off, because switching them off refuses correct
    # callers -- they are read from the destination's own configuration instead.
    # Only the KEY and the ABSENT-DEFAULT can be compared as text; the value is
    # whatever the repository being written to says. A key one implementation
    # forces and the other does not is a machine on which the shell and the
    # python predicate answer differently about the same destination, which the
    # agreement table would then have to catch by luck.
    derived = _shell_destination_config_keys(text)
    assert derived == PE.DESTINATION_CONFIG_KEYS, (
        f"the two implementations take different configuration from the "
        f"destination --\n  shell:  {list(derived)}\n  "
        f"python: {list(PE.DESTINATION_CONFIG_KEYS)}")
    assert not (set(dict(derived)) & set(dict(overrides))), (
        "a key is both switched off and read from the destination: the last -c "
        "on the command line wins, so which one applies is decided by argument "
        "order rather than by anything measured")
    assert all(v in ("true", "false") for _, v in derived), (
        f"a destination-derived default is not git's own boolean spelling "
        f"({derived}) -- the readback in _require_isolation_proven compares it "
        "against what `git config --get` prints, which is 'true' or 'false'")
    # And both read those values from the same SCOPES, in the same order. The
    # order is git's own precedence, and the scoping is what stops the read
    # seeing anything but the destination: an effective `config --get` here
    # would read back the -c the implementation has already added, confirming
    # its own value and never consulting the repository at all.
    scoped = re.findall(r"^\s*for scope in (.+); do$", text, re.M)
    assert scoped and tuple(scoped[0].split()) == PE.DESTINATION_CONFIG_SCOPES, (
        f"the two implementations read the destination's configuration from "
        f"different scopes --\n  shell:  {scoped}\n  "
        f"python: {list(PE.DESTINATION_CONFIG_SCOPES)}")
    assert all(s in ("--worktree", "--local") for s in PE.DESTINATION_CONFIG_SCOPES), (
        f"a scope outside the repository's own two config files: "
        f"{list(PE.DESTINATION_CONFIG_SCOPES)} -- the value would then come from "
        "somewhere the destination does not control")

    env = PE.sanitized_env({"GIT_DIR": "/x", "GIT_CONFIG_KEY_0": "core.worktree",
                            "GIT_CONFIG_COUNT": "9", "GIT_NOGLOB_PATHSPECS": "1",
                            "GIT_ICASE_PATHSPECS": "1", "CDPATH": "/y",
                            "GIT_EXEC_PATH": "/keep", "PATH": "/bin"})
    assert env == dict({"GIT_EXEC_PATH": "/keep", "PATH": "/bin"},
                       **dict(PE.GIT_CONFIG_ISOLATION)), env
    return (f"both implementations clear the same {len(ours)} variables plus the "
            f"GIT_CONFIG* family, force the same {len(forced)} configuration "
            f"values, put the same {len(overrides)} -c override on every git "
            f"command, read the same {len(derived)} matching key(s) from the "
            "destination, and keep GIT_EXEC_PATH")


# ===========================================================================
# 4b. THE AMBIENT ENVIRONMENT (issues #193, #194). Everything above asks what
# a CALLER can supply. These ask what is simply THERE -- the operator's own
# git configuration, and the pathspec variables a shell can be left holding --
# and they are behavioural: the process environment is really mutated and the
# PUBLIC API is called, and the shell script is really run.
# ===========================================================================
@contextlib.contextmanager
def _environ(**kw):
    """Really set these in os.environ for the block, and put it back after.

    Really, because the whole point of both issues is what happens when the
    variable is in the PROCESS rather than handed over as an `env=` parameter
    the module could be trusted to sanitize. A value of None means "unset".
    """
    before = {k: os.environ.get(k) for k in kw}
    try:
        for k, v in kw.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
        yield
    finally:
        for k, v in before.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v


def _probe_repo(td, name="probe-repo"):
    """A standalone repository with one ignore rule of each LOCAL kind: a
    tracked .gitignore, and its own .git/info/exclude. Neither is configuration,
    and both must survive the isolation."""
    d = pathlib.Path(td) / name
    (d / "keep").mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(d)], capture_output=True, check=True)
    (d / ".gitignore").write_text("ignored-by-gitignore/\n")
    (d / ".git" / "info" / "exclude").write_text("excluded-by-info.json\n")
    return d


def _raw_git(args, cwd, **env):
    """git, run with the environment as given -- NOT through private_egress, so
    the fixture's own potency can be established before the guard is asked.

    A value of None UNSETS the variable, exactly as _environ() does, and the two
    have to agree: a fixture whose potency is measured with one environment and
    whose verdict is then taken with another is measuring the wrong thing. That
    was not a hypothetical -- the ambient-excludes fixtures ask for
    XDG_CONFIG_HOME unset (git looks in $XDG_CONFIG_HOME/git/ignore when it is
    set, and $HOME/.config/git/ignore when it is not), this function inherited it
    instead, and on any machine that exports XDG_CONFIG_HOME -- as CI runners
    do -- the default-ignore spelling measured inert and skipped the case.
    """
    e = dict(os.environ)
    for k, v in env.items():
        if v is None:
            e.pop(k, None)
        else:
            e[k] = v
    return subprocess.run(["git", "-C", str(cwd)] + list(args),
                          capture_output=True, text=True, env=e)


@case
def case_a_global_excludes_file_cannot_make_a_committable_destination_acceptable():
    """ISSUE #193, both implementations. The guards ask the destination's own
    git whether a path is ignored. `core.excludesFile` is a supported, ordinary
    git mechanism, so a path the REPOSITORY does not ignore can answer "ignored"
    because of a file in the operator's home directory -- and both guards used
    to accept it.

    This is not primarily a forgery. A contributor with a global excludes file
    gets a different verdict about the same repository from the same script,
    with nothing announcing it, and private data must be uncommittable for
    everyone rather than for whoever happened to run the staging.

    THREE spellings, because closing one is not closing the mechanism, and the
    third is the one the obvious fix misses:

      1. $HOME/.gitconfig            [core] excludesFile = ...
      2. $XDG_CONFIG_HOME/git/config the same key, the other file
      3. $HOME/.config/git/ignore    NO configuration key at all -- git's
                                     hardcoded default excludes path, which
                                     GIT_CONFIG_GLOBAL=/dev/null does NOT reach
                                     (measured: with all of GIT_CONFIG_GLOBAL,
                                     GIT_CONFIG_SYSTEM and GIT_CONFIG_NOSYSTEM
                                     set, this one still returned "ignored").
                                     It is closed by forcing core.excludesFile
                                     to an empty file instead

    Each fixture's POTENCY is established against raw git first, so a git that
    stopped honouring one of these makes this case say so rather than pass
    against a forgery that no longer forges anything. Then the process
    environment is really mutated and the PUBLIC API is called -- no env=
    parameter, which is a door no writer can reach anyway.
    """
    target = ROOT / "data" / "leak.json"
    assert _single_verdict(target, "file") == "not_ignored", (
        "the premise is gone: this checkout now ignores or tracks data/leak.json")

    with tempfile.TemporaryDirectory() as td:
        home = pathlib.Path(td) / "home"
        (home / ".config" / "git").mkdir(parents=True)
        xdg = pathlib.Path(td) / "xdg"
        (xdg / "git").mkdir(parents=True)
        (home / "excludes").write_text("data/leak.json\n")

        spellings = {}
        cfg = f"[core]\n\texcludesFile = {home / 'excludes'}\n"
        (home / ".gitconfig").write_text(cfg)
        spellings["$HOME/.gitconfig core.excludesFile"] = {
            "HOME": str(home), "XDG_CONFIG_HOME": None}
        (xdg / "git" / "config").write_text(cfg)
        spellings["$XDG_CONFIG_HOME/git/config core.excludesFile"] = {
            "HOME": str(td), "XDG_CONFIG_HOME": str(xdg)}
        (home / ".config" / "git" / "ignore").write_text("data/leak.json\n")
        spellings["$HOME/.config/git/ignore (git's default, no config key)"] = {
            "HOME": str(home), "XDG_CONFIG_HOME": None}

        proven, inert = [], []
        for what, forged in sorted(spellings.items()):
            raw = _raw_git(["check-ignore", "-q", "--", "./data/leak.json"], ROOT,
                           **forged)
            if raw.returncode != 0:
                # This spelling cannot manufacture the verdict on this git, so
                # there is nothing here to refuse. Recorded and stepped over
                # rather than skipping the whole case: one spelling going inert
                # on one machine used to take the other two with it.
                inert.append(what)
                continue
            with _environ(**forged):
                assert PE.refusal(target, kind="file") == "not_ignored", (
                    f"{what} made a committable destination acceptable through "
                    "check_destination()")
                try:
                    PE.check_write_set(ROOT, leaves=("data/leak.json",))
                except PE.DestinationRefused as e:
                    assert e.reason == "not_ignored", e.reason
                else:
                    raise AssertionError(
                        f"{what} made a committable destination acceptable through "
                        "check_write_set()")
            proven.append(what)

        # ... and the implementation that actually handles the archive. The
        # destination is a real worktree with private/ taken OUT of its
        # .gitignore, so the only thing that could call it ignored is the
        # ambient excludes file.
        #
        # Through XDG_CONFIG_HOME rather than HOME, and the reason is the
        # FIXTURE, not the guard: _synthetic_src's stand-in interpreter is a
        # symlink, and python resolves it to the system interpreter plus the
        # real HOME's user site-packages rather than into this checkout's venv.
        # Forging HOME there makes `import yaml` fail inside the script's
        # has_gas step, so the run would refuse for a reason that has nothing to
        # do with this case. XDG_CONFIG_HOME reaches the same git mechanism --
        # the python half above proves all three spellings, in-process, where no
        # stand-in interpreter is involved.
        src = _synthetic_src(td)
        with _register_entries_confined_to(td), _worktree(td, "excludes-dst") as wt:
            _worktree_not_ignoring_private(td, wt)
            (home / "excludes").write_text("data/leak.json\nprivate/\n")
            shell_env = dict(os.environ, XDG_CONFIG_HOME=str(xdg))
            # The first path the script asks about. `./private` itself is not
            # the question: private/README.md is committed, and check-ignore
            # reports a directory holding a tracked file as NOT ignored.
            raw = _raw_git(["check-ignore", "-q", "--", "./private/1-raw-data"], wt,
                           XDG_CONFIG_HOME=str(xdg))
            if raw.returncode != 0:
                raise SkipCase("the ambient excludes file no longer makes this "
                               "worktree call private/1-raw-data ignored")
            res = _run_shell(src, wt, cwd=td, env=shell_env)
            assert res.returncode != 0, (
                "stage-private-data.sh staged the archive into a worktree that "
                "does NOT gitignore private/, because the operator's global "
                "excludes file said it did")
            assert _shell_verdict(res) == "not_ignored", res.stderr[-600:]
            assert not (wt / "private" / "household.yaml").exists(), (
                "the guard refused and the archive was written anyway")

    assert proven, (
        "none of the three ambient spellings could manufacture the verdict on "
        f"this git, so nothing was proven: {inert}")
    return ("a global excludes file cannot make a committable destination "
            f"acceptable, in either implementation, through {len(proven)} of 3 "
            "spellings including git's default ignore path"
            + (f" ({len(inert)} inert on this git: {inert})" if inert else ""))


@case
def case_the_destinations_own_ignore_rules_survive_the_configuration_isolation():
    """The other half of #193, and the one a careless fix breaks: switching the
    ambient configuration off must not throw away the answer it is protecting.

    A destination's own rules are the two that live INSIDE it -- its tracked
    .gitignore files and its .git/info/exclude -- and both must still be
    honoured with global, XDG and system configuration switched off and
    core.excludesFile forced empty. A path covered by neither must still be
    refused, or this case would pass against a predicate that accepted
    everything.

    Asked through the module rather than of raw git, and of a standalone
    repository handed in as the register, because .git/info/exclude is read from
    the COMMON dir: a linked worktree of this checkout has no info/exclude of
    its own, and writing one would edit the developer's real repository. The
    .gitignore half is additionally proven for the SHELL by the accepting row of
    the agreement table, whose destination is ignored by nothing but this
    checkout's own committed .gitignore.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _probe_repo(td)
        reg = [str(repo)]
        expect = {
            "ignored-by-gitignore/dest": (None, "the repository's own .gitignore"),
            "excluded-by-info.json": (None, "the repository's own .git/info/exclude"),
            "not-covered-by-anything.json": ("not_ignored", "covered by neither"),
        }
        for rel, (want, what) in sorted(expect.items()):
            kind = "dir" if rel.endswith("dest") else "file"
            got = _private_verdict(repo / rel, kind=kind, worktrees=reg)
            assert got == want, (
                f"{what}: expected {want!r}, got {got!r} -- the configuration "
                "isolation is answering with more or less than the destination's "
                "own rules")
    return ("with the ambient configuration off, a destination's own .gitignore "
            "and .git/info/exclude still decide, and a path covered by neither "
            "is still refused")


# ===========================================================================
# 4c. THE VERSION QUESTION (issue #193, adversarial review). Everything above
# measures the isolation on the git installed here. These two ask what it is
# worth on a git that does not read the variables it is written in.
#
# The GIT_CONFIG_COUNT/KEY/VALUE family arrived in git 2.31 (Mar 2021) and
# GIT_CONFIG_GLOBAL/GIT_CONFIG_SYSTEM in git 2.32 (Jun 2021). An older git does
# not reject them: the name appears nowhere in its config.c, so it is never read
# and nothing is reported, and an isolation written in those variables alone is
# INERT there while looking exactly like one that works. Both implementations
# already carry deliberate fallbacks for older git -- --path-format is git 2.31
# and `worktree list -z` is git 2.36 -- so this is not a version nobody claims
# to support.
#
# HOW THAT IS TESTED WITHOUT AN OLD GIT: a PATH shim whose `git` removes those
# variables from the environment and then execs the real git. A process that
# never reads a variable and a process that never receives it cannot tell each
# other apart -- there is no third behaviour an old git could have -- so the
# shim reproduces "a git that ignores them" exactly rather than approximately.
# The second shim additionally strips the `-c` options, which models a git older
# than 1.7.2 (Jul 2010) or one whose precedence has moved: not a version worth
# supporting, but the case that decides whether the guard notices.
# ===========================================================================
# Every forced variable except the 2008 one. Derived rather than typed out, so a
# variable added to the isolation is hidden by the shim too and this case keeps
# asking the question it was written to ask.
NEW_GIT_CONFIG_VARS = tuple(name for name, _ in PE.GIT_CONFIG_ISOLATION
                            if name != "GIT_CONFIG_NOSYSTEM")


def _version_shim(td, name, *, hide_vars=(), hide_dash_c=False,
                  hide_dash_c_pair=None):
    """A directory holding a `git` that hides things from the real git.

    `hide_vars` are unset before the exec, which is what a git that has never
    heard of them does. `hide_dash_c` strips leading `-c NAME=VALUE` pairs from
    the argument vector, which is what a git predating the option does (it would
    actually fail to parse them; stripping is the SAFER model, because it lets
    the run continue and therefore lets the guard be caught accepting something).
    `hide_dash_c_pair` is the same idea aimed at ONE pair: everything else
    applies, so a readback that passed only because some other -c happened to
    supply the same value is caught. Walked argument by argument rather than by
    re-splitting a string, so a value containing a space survives it.

    Everything else passes through untouched, so every other answer -- identity,
    register, tracked -- is the real git's.
    """
    real = shutil.which("git")
    if not real:
        raise SkipCase("no git on PATH to shim")
    d = pathlib.Path(td) / name
    d.mkdir()
    body = ["#!/bin/sh"]
    if hide_vars:
        body.append("unset " + " ".join(hide_vars))
    if hide_dash_c:
        body.append('while [ "$1" = "-c" ]; do shift; shift; done')
    if hide_dash_c_pair is not None:
        body += [
            "n=$#; i=0",
            "while [ $i -lt $n ]; do",
            "  a=$1; shift; i=$((i+1))",
            '  if [ "$a" = "-c" ] && [ $i -lt $n ]; then',
            "    b=$1; shift; i=$((i+1))",
            f'    if [ "$b" = {shlex.quote(hide_dash_c_pair)} ]; then continue; fi',
            '    set -- "$@" "$a" "$b"; continue',
            "  fi",
            '  set -- "$@" "$a"',
            "done",
        ]
    body.append(f'exec {shlex.quote(real)} "$@"')
    (d / "git").write_text("\n".join(body) + "\n")
    (d / "git").chmod(0o755)
    return d


def _ambient_excludes_homes(td, patterns):
    """Fixtures for every way ambient configuration can name an excludes file,
    as {label: environment overrides}. `patterns` is what the excludes file
    lists. None means "unset this variable".

    Five spellings, because closing one is not closing the mechanism: two write
    core.excludesFile into a config file git reads by default, one uses no
    configuration key at all (git's hardcoded default ignore path), and two
    reach the key through an INCLUDE -- which is how a global config sets a key
    without naming it, and the case a fix aimed at file-reading rather than at
    precedence would miss.
    """
    base = pathlib.Path(td)
    ex = base / "the-excludes-file"
    ex.write_text("".join(p + "\n" for p in patterns))
    cfg = f"[core]\n\texcludesFile = {ex}\n"
    out = {}

    h = base / "h-gitconfig"; h.mkdir()
    (h / ".gitconfig").write_text(cfg)
    out["$HOME/.gitconfig core.excludesFile"] = {"HOME": str(h), "XDG_CONFIG_HOME": None}

    x = base / "xdg"; (x / "git").mkdir(parents=True)
    (x / "git" / "config").write_text(cfg)
    out["$XDG_CONFIG_HOME/git/config core.excludesFile"] = {
        "HOME": str(base / "h-empty"), "XDG_CONFIG_HOME": str(x)}
    (base / "h-empty").mkdir()

    d = base / "h-default"; (d / ".config" / "git").mkdir(parents=True)
    (d / ".config" / "git" / "ignore").write_text("".join(p + "\n" for p in patterns))
    out["$HOME/.config/git/ignore (git's default, no config key)"] = {
        "HOME": str(d), "XDG_CONFIG_HOME": None}

    i = base / "h-include"; i.mkdir()
    (i / "included.cfg").write_text(cfg)
    (i / ".gitconfig").write_text(f"[include]\n\tpath = {i / 'included.cfg'}\n")
    out["$HOME/.gitconfig include.path -> core.excludesFile"] = {
        "HOME": str(i), "XDG_CONFIG_HOME": None}

    c = base / "h-includeif"; c.mkdir()
    (c / "included.cfg").write_text(cfg)
    (c / ".gitconfig").write_text(
        f'[includeIf "gitdir/i:**/"]\n\tpath = {c / "included.cfg"}\n')
    out["$HOME/.gitconfig includeIf gitdir: -> core.excludesFile"] = {
        "HOME": str(c), "XDG_CONFIG_HOME": None}
    return out


@case
def case_a_git_that_ignores_the_config_variables_cannot_be_told_a_committable_path_is_ignored():
    """ISSUE #193, adversarial review, both implementations. The reproduction and
    the fix, on a git that reads none of the 2021 GIT_CONFIG_* variables.

    Under the shim the environment half of the isolation does exactly nothing,
    and that is MEASURED here rather than argued: with all six variables set, raw
    git still calls a committable path ignored, through all five ambient
    spellings. That is the state the finding describes -- the guard's
    security-critical probe answering from ~/.gitconfig with nothing forged.

    What closes it on every version is `-c core.excludesFile=<devnull>` on the
    command line: git 1.7.2 (Jul 2010), and it outranks every configuration file
    rather than suppressing the reading of one, which is why it also closes the
    two include routes. The same run with the -c is measured beside it.

    THIS CASE FAILS IF THE ISOLATION IS REVERTED to environment variables alone.
    Empty GIT_CONFIG_OVERRIDES, or take the -c out of the shell's _git wrapper,
    and the module and the script go back to accepting a committable destination
    here while every other case in this suite still passes.
    """
    target = ROOT / "data" / "leak.json"
    assert _single_verdict(target, "file") == "not_ignored", (
        "the premise is gone: this checkout now ignores or tracks data/leak.json")

    with tempfile.TemporaryDirectory() as td:
        shim = _version_shim(td, "old-git", hide_vars=NEW_GIT_CONFIG_VARS)
        spellings = _ambient_excludes_homes(td, ["data/leak.json"])
        oldpath = f"{shim}{os.pathsep}{os.environ['PATH']}"
        dashc = [tok for name, value in PE.GIT_CONFIG_OVERRIDES
                 for tok in ("-c", f"{name}={value}")]
        assert dashc, ("GIT_CONFIG_OVERRIDES is empty, so the version-independent "
                       "half of the isolation is gone")

        proven, inert = [], []
        for what, forged in sorted(spellings.items()):
            env = dict(forged)
            # 1. the shim really does model an old git: with the six variables
            #    set, the ambient excludes file still decides.
            potent = _raw_git(["check-ignore", "-q", "--", "./data/leak.json"], ROOT,
                              PATH=oldpath, **dict(PE.GIT_CONFIG_ISOLATION), **env)
            if potent.returncode != 0:
                # Recorded and stepped over, not skipped: this loop used to
                # abandon the whole case on the first spelling that could not
                # manufacture the verdict, and since the spellings are walked in
                # sorted order that was always the default-ignore one -- which
                # goes inert wherever XDG_CONFIG_HOME is exported and the fixture
                # asks for it unset. On CI that skipped the guard for old-git
                # behaviour entirely, on the machine that has no such git.
                inert.append(what)
                continue
            # 2. and the -c is what takes it away, on that same git.
            fixed = _raw_git(dashc + ["check-ignore", "-q", "--", "./data/leak.json"],
                             ROOT, PATH=oldpath, **dict(PE.GIT_CONFIG_ISOLATION), **env)
            assert fixed.returncode == 1, (
                f"{what}: with the -c override on the command line, a git that "
                f"ignores the GIT_CONFIG_* variables still exits "
                f"{fixed.returncode} -- the version-independent half does not work")
            # 3. so the module must refuse, through the PUBLIC doors, with the
            #    forged values really in this process's environment.
            with _environ(PATH=oldpath, **forged):
                assert PE.refusal(target, kind="file") == "not_ignored", (
                    f"{what} made a committable destination acceptable through "
                    "check_destination() on a git that ignores the GIT_CONFIG_* "
                    "variables -- the isolation is environment-only again")
                try:
                    PE.check_write_set(ROOT, leaves=("data/leak.json",))
                except PE.DestinationRefused as e:
                    assert e.reason == "not_ignored", e.reason
                else:
                    raise AssertionError(
                        f"{what} made a committable destination acceptable through "
                        "check_write_set() on a git that ignores the variables")
            proven.append(what)

        # ... and the implementation that actually handles the archive, on the
        # same shim. XDG_CONFIG_HOME rather than HOME for the reason the case
        # above gives: _synthetic_src's stand-in interpreter resolves through the
        # real HOME, and forging it breaks `import yaml` inside the run for a
        # reason that has nothing to do with this check.
        src = _synthetic_src(td)
        xdg = pathlib.Path(td) / "xdg"
        (xdg / "git").mkdir(parents=True, exist_ok=True)
        (xdg / "git" / "config").write_text(
            f"[core]\n\texcludesFile = {pathlib.Path(td) / 'shell-excludes'}\n")
        (pathlib.Path(td) / "shell-excludes").write_text("private/\n")
        with _register_entries_confined_to(td), _worktree(td, "old-git-dst") as wt:
            _worktree_not_ignoring_private(td, wt)
            shell_env = dict(os.environ, XDG_CONFIG_HOME=str(xdg), PATH=oldpath)
            raw = _raw_git(["check-ignore", "-q", "--", "./private/1-raw-data"], wt,
                           PATH=oldpath, XDG_CONFIG_HOME=str(xdg),
                           **dict(PE.GIT_CONFIG_ISOLATION))
            if raw.returncode != 0:
                raise SkipCase("the ambient excludes file no longer makes this "
                               "worktree call private/1-raw-data ignored")
            res = _run_shell(src, wt, cwd=td, env=shell_env)
            assert res.returncode != 0, (
                "stage-private-data.sh staged the archive into a worktree that does "
                "NOT gitignore private/, because on a git that ignores the "
                "GIT_CONFIG_* variables the operator's excludes file still decided")
            assert _shell_verdict(res) == "not_ignored", res.stderr[-800:]
            assert not (wt / "private" / "household.yaml").exists(), (
                "the guard refused and the archive was written anyway")

    assert proven, (
        "none of the five ambient spellings could manufacture the verdict on this "
        f"git even under the shim, so nothing was proven: {inert}")
    return ("on a git that reads none of the 2021 GIT_CONFIG_* variables, the "
            f"command-line override still refuses a committable destination "
            f"through {len(proven)} of 5 ambient spellings, in both "
            "implementations"
            + (f" ({len(inert)} inert on this git: {inert})" if inert else ""))


# The uid a fixture gives a directory away to when it needs git's ownership
# refusal for real. 65534 is `nobody` on the Linux runners, and it is the NUMBER
# that chown writes and that git compares against geteuid(), so a machine
# without that account still produces the refusal. Never 0: a directory owned by
# root is one this suite could not take back.
FOREIGN_UID = 65534


class _DubiousOwnership:
    """How THIS machine was made to produce git's `detected dubious ownership`,
    and what every probe about it must carry.

    `hook` decides both: the test-hook way needs the variable really set in the
    environment of every git the case drives, and the real-ownership way needs
    it really UNSET, so an inherited one cannot be what produced a refusal the
    case is about to attribute to a uid.
    """

    def __init__(self, name, hook, measured):
        self.name = name
        self.hook = hook
        self.measured = measured
        # Set by _git_calls_it_dubiously_owned's `finally`, never here: the
        # take-back happens after this object has already been yielded, so
        # the case that receives it can carry a failed give-it-back into its
        # own printed result instead of it being swallowed (issue #207
        # /review round one, finding 1).
        self.takeback_failure = None

    def environ(self, **extra):
        """kwargs for _environ(): None unsets, exactly as that helper reads it."""
        return dict(extra,
                    GIT_TEST_ASSUME_DIFFERENT_OWNER="1" if self.hook else None)

    def subprocess_env(self, **extra):
        """A full environment for a child process, the same way round."""
        env = dict(os.environ, **extra)
        if self.hook:
            env["GIT_TEST_ASSUME_DIFFERENT_OWNER"] = "1"
        else:
            env.pop("GIT_TEST_ASSUME_DIFFERENT_OWNER", None)
        return env


def _protected_safe_directories(cwd, **env):
    """How many safe.directory entries this machine's PROTECTED configuration
    declares, and whether one of them is the `*` that makes every path safe.

    The measured answer to "why did the ownership refusal not happen", since
    that list is consulted BEFORE the refusal is issued and an entry covering
    the fixture's path silences it. Counts and scopes only, never the values:
    they are paths on the operator's machine and this string is printed by a
    run that skipped.
    """
    r = _raw_git(["config", "--show-scope", "-z", "--get-all", "safe.directory"],
                 cwd, **env)
    if r.returncode != 0:
        return "git could not be asked which directories are declared safe"
    fields = r.stdout.split("\0")
    scoped = [v for s, v in zip(fields[0::2], fields[1::2])
              if s in PE.PROTECTED_SCOPES]
    # An empty value is git's RESET entry, and the fixture writes one itself, so
    # it is counted apart from the declarations rather than as one of them.
    resets = sum(1 for v in scoped if not v)
    entries = [v for v in scoped if v]
    return (f"protected configuration declares {len(entries)} safe.directory "
            f"entr{'y' if len(entries) == 1 else 'ies'} "
            f"({sum(1 for v in entries if v == '*')} of them '*') and "
            f"{resets} reset entr{'y' if resets == 1 else 'ies'}")


def _hand_directory_to_another_uid(path):
    """Give `path` away to FOREIGN_UID, keeping it writable by this suite, and
    return None -- or, where this machine will not do it, the MEASURED reason.

    Order matters: the mode is widened while we still own the directory, because
    afterwards we cannot change it. World-writable is what lets the fixture go
    on creating files in a directory it no longer owns, and git's ownership
    check reads st_uid and has no opinion about the mode.

    This is the FALLBACK for a git that does not honour the test hook (see
    _git_calls_it_dubiously_owned) -- root does it itself; anyone else needs
    passwordless sudo, which some CI runner images provide and a laptop
    generally does not. That is a statement about what this needs, not a claim
    that any particular runner takes this path; measure that separately (see
    _git_calls_it_dubiously_owned's docstring). `-n` so a machine whose sudo
    wants a password says so immediately instead of waiting for a person who
    is not there.
    """
    try:
        os.chmod(path, 0o777)
    except OSError as e:
        return f"its mode could not be widened first ({e.strerror})"
    if os.geteuid() == 0:
        try:
            os.chown(path, FOREIGN_UID, -1)
            return None
        except OSError as e:
            return f"this suite runs as root and os.chown still failed ({e.strerror})"
    try:
        r = subprocess.run(["sudo", "-n", "chown", str(FOREIGN_UID), str(path)],
                           capture_output=True, text=True)
    except OSError as e:
        return ("this suite does not run as root and sudo could not be run "
                f"({e.strerror})")
    if r.returncode != 0:
        said = " ".join(r.stderr.split())[:120] or "nothing on stderr"
        return ("this suite does not run as root and `sudo -n chown` exited "
                f"{r.returncode}: {said}")
    return None


def _take_directory_back(path, mode, owner_uid=None):
    """Undo _hand_directory_to_another_uid, and say so when it does not work.

    `owner_uid` is who `path` should belong to when this returns -- always
    this process's own euid in the real fixture, overridable so a test can
    make this helper believe the directory is still foreign-owned without a
    real chown to another uid, which would need root this suite does not have.

    ISSUE #207 /review round one, finding 1. The ORIGINAL code restored the
    ORIGINAL (narrow) mode unconditionally after attempting the chown-back,
    whether or not that attempt actually gave the directory back -- and it
    trusted `sudo`'s exit code, which is not proof: a sudoers policy can
    permit the invocation and still not perform it. Either way, a chown-back
    that does not take used to leave the directory foreign-owned AND narrow --
    the opposite of world-writable, and worse than the leftover the old
    docstring promised, because this process could then no longer write into
    or remove it -- with no message anywhere.

    So: verify the uid is really back (re-stat, never the exit code alone)
    BEFORE narrowing the mode. On any failure -- the chown-back itself, or the
    verification -- the mode is left WIDE (as _hand_directory_to_another_uid
    left it) rather than narrowed onto a directory this process cannot prove
    it owns, and the exact command and path that failed are printed to stderr
    (a fixture's `finally` is not somewhere a caller is watching a return
    value) and returned, so the caller can carry the failure into its own
    printed result.

    Returns None on success, or the failure message on report.
    """
    if owner_uid is None:
        owner_uid = os.geteuid()

    def _fail(msg):
        full = f"_take_directory_back({str(path)!r}): {msg}"
        print(full, file=sys.stderr)
        return full

    try:
        current_uid = os.stat(path).st_uid
    except OSError as e:
        return _fail(f"could not stat it back ({e.strerror})")

    if current_uid != owner_uid:
        if os.geteuid() == 0:
            attempted = f"os.chown({str(path)!r}, {owner_uid}, -1)"
            try:
                os.chown(path, owner_uid, -1)
            except OSError as e:
                return _fail(f"{attempted} failed ({e.strerror}); left "
                             "foreign-owned and WORLD-WRITABLE, mode not "
                             "narrowed")
        else:
            cmd = ["sudo", "-n", "chown", str(owner_uid), str(path)]
            attempted = " ".join(cmd)
            try:
                r = subprocess.run(cmd, capture_output=True, text=True)
            except OSError as e:
                return _fail(f"`{attempted}` could not even run "
                             f"({e.strerror}); left foreign-owned and "
                             "WORLD-WRITABLE, mode not narrowed")
            if r.returncode != 0:
                said = " ".join(r.stderr.split())[:120] or "nothing on stderr"
                return _fail(f"`{attempted}` exited {r.returncode}: {said}; "
                             "left foreign-owned and WORLD-WRITABLE, mode not "
                             "narrowed")
        # The exit code is not proof by itself -- re-stat before trusting it.
        try:
            took = os.stat(path).st_uid == owner_uid
        except OSError as e:
            return _fail(f"{attempted} ran but the result could not be "
                         f"verified ({e.strerror}); left WORLD-WRITABLE, mode "
                         "not narrowed")
        if not took:
            return _fail(f"{attempted} exited 0 but did not change the "
                         "owner; left foreign-owned and WORLD-WRITABLE, mode "
                         "not narrowed")

    try:
        os.chmod(path, mode)
    except OSError as e:
        return _fail(f"the owner is back but the mode could not be restored "
                     f"({e.strerror})")
    return None


def _sudo_shim(td, *, lies=False):
    """A directory holding an executable `sudo` that intercepts `chown` and
    refuses it, execing the real `sudo` for anything else.

    `lies=True` models a sudoers policy that permits the invocation and exits
    0 without actually changing the owner -- the exact shape the ORIGINAL
    _take_directory_back trusted blindly, because it never looked past the
    exit code. Otherwise the shim exits 1 with a message on stderr, modelling
    an outright refusal (an expired sudo token, a policy that does not cover
    this uid, ...). Either way it never really touches the filesystem, so
    this needs no privilege to run.
    """
    d = pathlib.Path(td) / "sudo-shim"
    d.mkdir()
    real = shutil.which("sudo") or "/usr/bin/sudo"
    if lies:
        intercept = 'if [ "$a" = "chown" ]; then exit 0; fi\n'
    else:
        intercept = ('if [ "$a" = "chown" ]; then\n'
                     '    echo "sudo: a password is required" 1>&2\n'
                     '    exit 1\n'
                     '  fi\n')
    (d / "sudo").write_text(
        "#!/bin/sh\n"
        'for a in "$@"; do\n'
        f'  {intercept}'
        'done\n'
        f'exec {shlex.quote(real)} "$@"\n')
    (d / "sudo").chmod(0o755)
    return d


@case
def case_take_directory_back_reports_a_chown_back_that_does_not_take():
    """ISSUE #207 /review round one, finding 1. The ORIGINAL
    _take_directory_back restored the ORIGINAL (narrow) mode unconditionally
    after attempting the chown-back, whether or not that attempt actually gave
    the directory back -- so a chown-back that failed left a directory this
    process no longer owned AND could no longer write into (the opposite of
    the world-writable leftover its own docstring promised), and reported it
    nowhere.

    Two ways the chown-back can fail to take, both manufactured here with a
    fake `sudo` on PATH -- no real root and no second uid needed, because
    `owner_uid=` overrides who the helper checks for, so the mismatch this
    case is about is real without the directory's actual ownership ever
    changing:

      1. sudo refuses outright (nonzero exit) -- what a person sees when
         their sudo token has expired or the policy does not cover this uid.
      2. sudo exits 0 but the owner does not really change -- what a sudoers
         policy that "permits" the command without performing it would
         produce, and the shape the ORIGINAL code could not have caught,
         because it trusted the exit code and never re-checked.

    Both must, and this is what the fix is: (a) leave the mode UNCHANGED --
    still wide, never narrowed onto a directory this process cannot prove it
    owns; (b) return a message naming the path and the command that failed;
    (c) print that same message to stderr, since a fixture's own `finally` is
    not somewhere a caller is watching a return value.

    THIS CASE FAILS ON THE ORIGINAL CODE: with the unconditional `os.chmod`
    restored (drop the take/verify logic from _take_directory_back and go
    back to `contextlib.suppress(OSError)` around an unchecked chown), both
    iterations below observe the mode narrowed to 0o700 despite the chown-back
    never taking, and the "not narrowed" assertion fails.
    """
    if os.geteuid() == 0:
        raise SkipCase(
            "this case targets the sudo branch specifically; running as root "
            "takes _take_directory_back's os.chown branch instead, which this "
            "fixture does not model")
    wide, narrow = 0o777, 0o700
    for lies, label in ((False, "sudo refuses outright"),
                        (True, "sudo exits 0 without changing the owner")):
        with tempfile.TemporaryDirectory() as td:
            d = pathlib.Path(td) / "handed-away"
            d.mkdir()
            d.chmod(wide)
            shim = _sudo_shim(td, lies=lies)
            fake_owner = os.geteuid() + 1  # never real; no chown needed to prove it
            captured = io.StringIO()
            with _environ(PATH=f"{shim}{os.pathsep}{os.environ.get('PATH', '')}"), \
                 contextlib.redirect_stderr(captured):
                result = _take_directory_back(d, narrow, owner_uid=fake_owner)
            assert result is not None, (
                f"{label}: a chown-back that did not take was reported as "
                "success")
            assert str(d) in result and "chown" in result, (
                f"{label}: the failure message does not name the path or the "
                f"command that failed: {result}")
            assert stat.S_IMODE(os.stat(d).st_mode) == wide, (
                f"{label}: the mode was narrowed even though the chown-back "
                f"did not take -- this process may no longer own {d} and the "
                "fix just made it unwritable too")
            assert captured.getvalue().strip(), (
                f"{label}: the failure was returned but never printed, so a "
                "caller that discards the return value (a bare `finally:` "
                "cleanup, exactly how the real fixture calls this) never "
                "sees it")
    return ("a chown-back that refuses outright, and one that lies with exit "
            "0 but does not change the owner, are both reported by message "
            "and by stderr, and neither narrows the mode onto a directory "
            "this process can no longer prove it owns")


@contextlib.contextmanager
def _git_calls_it_dubiously_owned(wt, xdg):
    """Make git refuse `wt` for OWNERSHIP, by the cheapest means this machine
    allows, and yield which one worked -- or raise SkipCase saying what was
    MEASURED about each one that did not.

    ISSUE #207. There used to be one way, git's own test hook
    GIT_TEST_ASSUME_DIFFERENT_OWNER, and on the CI runner the case that used it
    skipped: the guard below ran on the maintainer's machine only, so
    reintroducing the regression it is about would have left the build green.
    Two ways now, tried in order, each one measured on the machine in front of
    it rather than assumed from its name:

      1. THE HOOK, which needs no privileges. It short-circuits exactly the
         check this is about (`ensure_valid_ownership`) and nothing else, so the
         refusal is git's real one, word for word. What it cannot do is outrank
         the safe.directory list: an entry that already covers the path -- a `*`
         in the machine's system configuration, say -- is consulted first and
         the refusal never happens. That is a property of the MACHINE, so it is
         measured here and reported, not inferred.
      2. A REAL DIRECTORY OWNED BY ANOTHER UID, which is the thing the hook
         stands in for. It is the FALLBACK, tried only when the hook does not
         produce a refusal, for a git that does not honour the hook at all --
         it needs root or passwordless sudo, available on some CI images and
         not guaranteed on any of them. It is taken back in `finally`.
         Measured against both implementations before it was written: with
         `wt` handed to uid 65534 on a Linux runner's git, the module refuses
         with git's ownership message and accepts once the operator's global
         configuration declares the path, and stage-private-data.sh does the
         same.

    WHICH ONE RAN IS MEASURED, NEVER ASSUMED FROM A RUNNER'S NAME. On the
    runner image this workflow uses today, git's own test hook already
    produces the refusal (confirmed from CI's own logs, both runs of PR #291:
    the case's printed result named the hook, not the fallback) -- so the
    sudo/chown path exists for whichever git stops honouring the hook (a
    future runner image, a contributor's machine), and has not been observed
    to run in CI. Neither this docstring nor the workflow's own comment claims
    otherwise. `yield` hands back which one worked (`.name`), and the case
    below folds that into the string it returns, so every run's own printed
    result -- not a comment -- says which path CI exercised that day.

    `xdg` is the config home the case is about to drive its measurements
    through, and every probe here runs with it, for the reason _raw_git's
    docstring gives: a fixture whose potency is measured in one environment and
    whose verdict is taken in another is measuring the wrong thing.
    """
    probe = ["rev-parse", "--git-common-dir"]
    hooked = _raw_git(probe, wt, XDG_CONFIG_HOME=str(xdg),
                      GIT_TEST_ASSUME_DIFFERENT_OWNER="1")
    if hooked.returncode != 0 and "ownership" in hooked.stderr:
        yield _DubiousOwnership("git's own ownership hook", True,
                                "GIT_TEST_ASSUME_DIFFERENT_OWNER=1 makes this git "
                                "refuse the fixture worktree")
        return
    hook_note = (f"GIT_TEST_ASSUME_DIFFERENT_OWNER=1 left `git rev-parse` exiting "
                 f"{hooked.returncode} ("
                 + _protected_safe_directories(wt, XDG_CONFIG_HOME=str(xdg)) + ")")

    mode = stat.S_IMODE(os.stat(wt).st_mode)
    why_not = _hand_directory_to_another_uid(wt)
    if why_not is not None:
        raise SkipCase(
            "neither way of making git call a directory dubiously owned works on "
            f"this machine, so the repair cannot be exercised: {hook_note}; and "
            f"the worktree could not be given to uid {FOREIGN_UID} because "
            f"{why_not}")
    dubious = None
    try:
        owned = _raw_git(probe, wt, XDG_CONFIG_HOME=str(xdg),
                         GIT_TEST_ASSUME_DIFFERENT_OWNER=None)
        if owned.returncode == 0 or "ownership" not in owned.stderr:
            raise SkipCase(
                "neither way of making git call a directory dubiously owned works "
                f"on this machine, so the repair cannot be exercised: {hook_note}; "
                f"and a worktree really owned by uid {FOREIGN_UID} left `git "
                f"rev-parse` exiting {owned.returncode} ("
                + _protected_safe_directories(wt, XDG_CONFIG_HOME=str(xdg)) + ")")
        dubious = _DubiousOwnership(f"a worktree really owned by uid {FOREIGN_UID}",
                                    False,
                                    f"{hook_note}, so the fixture gave the worktree "
                                    f"away to uid {FOREIGN_UID} instead")
        yield dubious
    finally:
        # ISSUE #207 /review round one, finding 1: a take-back that does not
        # take must not vanish silently. _take_directory_back already prints
        # it; fold it onto the object the case already holds (`dubious` is
        # None only if a SkipCase fired before it was ever created, in which
        # case there is no printed case result left to carry it into).
        failure = _take_directory_back(wt, mode)
        if failure is not None and dubious is not None:
            dubious.takeback_failure = failure


@case
def case_an_operators_safe_directory_is_not_taken_away_by_the_isolation():
    """ISSUE #193, /review round three. The isolation empties the operator's
    global and system configuration -- and `safe.directory` is honoured from
    NOWHERE ELSE (git's protected configuration: system, global, command line).

    So a worktree git considers dubiously owned, which the operator fixed once
    with `git config --global --add safe.directory ...` and uses every day --
    one on an SMB or NFS share, in a container bind-mount, or created under
    sudo -- answered every probe with `fatal: detected dubious ownership` under
    this branch's isolation and nowhere else. A guard that refuses correct
    callers is one that gets switched off, which is this branch's own argument.

    FOUR measurements, in both implementations, and the third and fourth are
    what keep the repair from being a hole:

      1. WITHOUT the operator's entry, the destination is refused -- and the
         refusal quotes git, so it names ownership instead of reporting "not
         inside a git working tree" with a `git worktree add` remedy that cannot
         fix it.
      2. WITH the entry in the operator's global configuration, the same
         destination is accepted and staged: the repair works.
      3. With the entry ONLY in the DESTINATION's own .git/config, it is refused
         again. git ignores a repository-local safe.directory on purpose, and a
         repair that read the effective value would have promoted it to the
         command line, where git counts it -- letting a directory declare itself
         trustworthy. The read is scope-filtered for exactly this.
      4. The entry does not disturb the verdict it is not about: the same
         accepted worktree, with private/ NOT ignored, is still refused
         not_ignored. safe.directory decides whether git will read a repository,
         not what that repository ignores.

    THIS CASE FAILS IF THE REPAIR IS REVERTED. Drop the retry from _git()
    (private_egress.py, the `if r.returncode != GIT_FATAL: return r` branch and
    the `run(ambient)` below it), or the `command git ... "${_GIT_AMBIENT_
    CONFIG[@]}"` half of the shell's wrapper, and measurement 2 goes back to a
    refusal in that implementation while every other case in this suite still
    passes.

    AND IT HAS TO RUN WHERE THAT MATTERS (issue #207). The ownership refusal is
    manufactured by _git_calls_it_dubiously_owned(), which tries git's test hook
    and then a directory really owned by another uid, and MEASURES each on the
    machine in front of it. The hook alone used to be the whole fixture, and on
    the CI runner it produced no refusal and the case skipped -- so the guard ran
    on one laptop, and the regression it is about could have shipped green. A
    machine where neither way works still skips, but says what it measured about
    both rather than naming a variable and leaving the reader to infer the rest.
    """
    with tempfile.TemporaryDirectory() as td:
        with _register_entries_confined_to(td), _worktree(td, "owned-elsewhere") as wt:
            root_real, wt_real = os.path.realpath(ROOT), os.path.realpath(wt)
            plain = _raw_git(["rev-parse", "--git-common-dir"], wt)
            if plain.returncode != 0:
                raise SkipCase("this checkout cannot answer rev-parse at all")
            # The DESTINATION's own configuration file, resolved while the
            # destination can still be asked: measurement 3 writes into it, and
            # a git run inside a dubiously-owned worktree will not say where it
            # is. `--local` is that file for a linked worktree too.
            local_config = _raw_git(["rev-parse", "--git-path", "config"],
                                    wt).stdout.strip()

            xdg = pathlib.Path(td) / "xdg"
            (xdg / "git").mkdir(parents=True)
            # Everything git names in `repository at '...'` for the probes both
            # guards make: this worktree, the checkout the running copy lives in,
            # and the COMMON DIR the register is listed from -- which belongs to
            # the main checkout when the running copy is itself a linked
            # worktree, and is a repository of its own to git's ownership check.
            common = PE.self_common_git_dir()
            safe = [root_real, wt_real, common, os.path.dirname(common)]
            # A RESET first, in every spelling below. `safe.directory =` with an
            # empty value empties the list git has read so far, which is git's
            # own way of saying it, so an entry in the machine's system
            # configuration -- a runner image's `*`, say -- cannot decide any of
            # the four measurements. Written to XDG_CONFIG_HOME because that is
            # the one route into protected configuration the module's own
            # sanitizer leaves alone; it drops the GIT_CONFIG* family on purpose.
            reset = "[safe]\n\tdirectory =\n"
            declared = reset + "".join(f"\tdirectory = {d}\n" for d in safe)
            target = wt / "private" / "1-raw-data"

            (xdg / "git" / "config").write_text(reset)
            with _git_calls_it_dubiously_owned(wt, xdg) as how:
                # 1. no entry anywhere: refused, and the refusal says why.
                with _environ(**how.environ(XDG_CONFIG_HOME=str(xdg))):
                    try:
                        PE.check_destination(str(target), kind="dir")
                    except PE.DestinationRefused as e:
                        refusal = e
                    else:
                        raise AssertionError(
                            "a repository git will not read was accepted")
                assert "ownership" in refusal.detail, (
                    f"the refusal [{refusal.reason}] does not name the real cause, "
                    "so it sends the operator to the wrong remedy: "
                    f"{refusal.detail[:300]}")
                assert "safe.directory" in refusal.detail, (
                    "the refusal quotes git but not the remedy git printed with "
                    f"it: {refusal.detail[:300]}")

                # 2. the operator's own declaration, in the scope git honours.
                (xdg / "git" / "config").write_text(declared)
                with _environ(**how.environ(XDG_CONFIG_HOME=str(xdg))):
                    assert PE.refusal(target, kind="dir") is None, (
                        "a worktree the operator has declared safe is still "
                        "refused: the isolation is deleting the only scope git "
                        "reads safe.directory from")
                    # 4. and it moves nothing else: the ignore verdict is
                    #    untouched.
                    assert PE.refusal(ROOT / "data" / "leak.json", kind="file") == \
                        "not_ignored", (
                            "re-injecting safe.directory changed a verdict it has "
                            "no business reaching")

                # 3. the destination's OWN config must not be able to say it.
                #    Written with `config --file`, which needs no repository:
                #    `config --local` has to discover the destination first, and
                #    a destination this case has just made unreadable cannot be
                #    discovered.
                (xdg / "git" / "config").write_text(
                    reset + f"\tdirectory = {root_real}\n")
                subprocess.run(["git", "config", "--file", local_config,
                                "safe.directory", wt_real],
                               capture_output=True, check=True)
                try:
                    with _environ(**how.environ(XDG_CONFIG_HOME=str(xdg))):
                        assert PE.refusal(target, kind="dir") is not None, (
                            "a safe.directory in the DESTINATION's own .git/config "
                            "was promoted to the command line, so a directory can "
                            "declare itself trustworthy -- exactly what git's "
                            "protected-scope rule for this key prevents")
                finally:
                    subprocess.run(["git", "config", "--file", local_config,
                                    "--unset", "safe.directory"],
                                   capture_output=True)

                # ... and the implementation that actually handles the archive.
                src = _synthetic_src(td)
                (xdg / "git" / "config").write_text(reset)
                refused = _run_shell(src, wt, cwd=td, env=how.subprocess_env(
                    XDG_CONFIG_HOME=str(xdg)))
                assert refused.returncode != 0, (
                    "stage-private-data.sh staged the archive into a repository "
                    "its own git refuses to read")
                assert "ownership" in refused.stderr \
                    and "safe.directory" in refused.stderr, (
                        "the script's refusal does not name the cause or the "
                        f"remedy: {refused.stderr[-700:]}")
                assert not (wt / "private" / "household.yaml").exists(), (
                    "the guard refused and the archive was written anyway")

                (xdg / "git" / "config").write_text(declared)
                staged = _run_shell(src, wt, cwd=td, env=how.subprocess_env(
                    XDG_CONFIG_HOME=str(xdg)))
                assert staged.returncode == 0, (
                    "stage-private-data.sh refuses a worktree the operator "
                    f"declared safe: {staged.stderr[-700:]}")
                for name in ("private/household.yaml", "private/1-raw-data/gas.csv"):
                    assert (wt / name).is_file(), f"{name} was not staged"
    return ("a worktree git considers dubiously owned is refused with git's own "
            "words when the operator has not declared it safe, accepted and "
            "staged when they have, and refused again when only the destination's "
            f"own config says so -- in both implementations, on {how.name}"
            + (f"; WARNING -- the fixture could not give the worktree back "
               f"afterwards: {how.takeback_failure}"
               if how.takeback_failure else ""))


# The MATCHING keys, and what makes each one a lever: a rule the destination
# really has, spelled differently from the path being asked about, in the one
# dimension the key widens. Read as (key, .gitignore rule, the directory the
# path is under). NFC in the rule and NFD on disk for the unicode row -- the
# spelling a mac filesystem hands back for a name typed as one code point.
AMBIENT_MATCHING_KEYS = (
    ("core.ignoreCase", "Private/", "private"),
    ("core.precomposeUnicode", unicodedata.normalize("NFC", "café") + "/",
     unicodedata.normalize("NFD", "café")),
)


def _matching_repo(td, name, rule, holder, key, local):
    """A standalone repository that ignores `rule` and holds `holder`/leak.json,
    with its own repository-local `key` set to `local` -- or REMOVED, which is
    what `None` means and what the whole finding turns on.

    Removed is not a contrived state: `git init` writes core.ignoreCase and
    core.precomposeUnicode only where the filesystem calls for them, so a
    repository whose .git/config was written on a case-sensitive filesystem, or
    edited by hand, simply has no local value -- and until this fix, the
    operator's ~/.gitconfig then decided how that repository's own rules matched.
    """
    d = pathlib.Path(td) / name
    (d / holder).mkdir(parents=True)
    subprocess.run(["git", "init", "-q", str(d)], capture_output=True, check=True)
    (d / ".gitignore").write_text(rule + "\n")
    (d / holder / "leak.json").write_text("{}\n")
    scope = ["git", "-C", str(d), "config", "--local"]
    subprocess.run(scope + ["--unset", key.lower()], capture_output=True)
    if local is not None:
        subprocess.run(scope + [key, local], capture_output=True, check=True)
    return d


def _worktree_scoped_repo(td, name, rule, holder, key):
    """The same fixture with the value in the PER-WORKTREE config file instead
    of .git/config: `extensions.worktreeConfig` on, the key set with `git config
    --worktree` in a linked worktree, and no local value at all.

    It exists because `--local` does not see that file, so a guard that read the
    local scope alone would force git's default over a value the destination
    really is using -- refusing a correct caller in the one shape where the
    repository stated its answer in the other of git's two repository-internal
    scopes. Returns the linked worktree, which is the destination.
    """
    main = pathlib.Path(td) / name
    main.mkdir()
    run = lambda args, cwd: subprocess.run(["git", "-C", str(cwd)] + args,
                                           capture_output=True, text=True)
    subprocess.run(["git", "init", "-q", str(main)], capture_output=True, check=True)
    (main / ".gitignore").write_text(rule + "\n")
    run(["add", "-f", ".gitignore"], main)
    run(["-c", "user.email=t@example.invalid", "-c", "user.name=t",
         "commit", "-qm", "initial"], main)
    linked = pathlib.Path(td) / f"{name}-linked"
    added = run(["worktree", "add", "--detach", str(linked), "HEAD"], main)
    if added.returncode != 0:
        raise SkipCase(f"could not add a worktree to the fixture: {added.stderr[:200]}")
    (linked / holder).mkdir(parents=True)
    (linked / holder / "leak.json").write_text("{}\n")
    run(["config", "extensions.worktreeConfig", "true"], main)
    run(["config", "--local", "--unset", key.lower()], main)
    set_it = run(["config", "--worktree", key, "true"], linked)
    if set_it.returncode != 0:
        raise SkipCase("this git has no per-worktree configuration scope: "
                       + set_it.stderr[:160])
    return linked


@case
def case_ambient_matching_configuration_cannot_widen_the_destinations_own_rules():
    """ISSUE #193, adversarial review round two. Switching the ambient
    configuration OFF was not the whole rule, because two keys must not be
    switched off at all.

    core.excludesFile names an alternative FILE of rules, so emptying it leaves
    the destination's own rules to answer. core.ignoreCase and
    core.precomposeUnicode are not rules: they are the MATCHING the
    destination's own rules are read with, and an ambient one widens that
    matching until a rule the destination does not have covers the path anyway.
    Measured on the old-git shim, with this branch's -c core.excludesFile
    already in place, against a repository that ignores `Private/` and is asked
    about `./private/leak.json`:

        local core.ignoreCase absent                  ->  1  not ignored
        ... + core.ignoreCase=true in ~/.gitconfig    ->  0  IGNORED
        ... + -c core.excludesFile=/dev/null          ->  0  STILL IGNORED

    THE PREVIOUS ROUND MEASURED THIS AND CALLED IT SAFE, and the reason it was
    wrong is the reason this case exists: the fixture it measured had been built
    by `git init`, which had written core.ignoreCase into its .git/config, where
    it outranks the operator's global. Local does outrank global -- but only
    where a local value EXISTS, and on a case-sensitive filesystem git writes
    none. So every row below is asked TWICE, with the destination's own value
    present and with it removed.

    AND THE OBVIOUS FIX IS REFUSED HERE TOO. Forcing core.ignoreCase=false
    outright closes the hole and breaks correct callers: a repository whose own
    config says ignorecase=true -- what git init writes on macOS and Windows --
    ignoring `private/` and asked about `./Private/leak.json` answers 0
    unforced and 1 forced-false, which is the guard refusing a destination whose
    git really would refuse the path. The accepting rows below are that half,
    and they are not decoration: a guard that refuses ordinary correct callers
    is one that gets switched off.

    So the value is taken FROM the destination's own repository configuration
    and forced to that -- _destination_overrides() -- and the proof that the
    running git applied it reads back every key rather than the first.

    THIS CASE FAILS IF THE DESTINATION-DERIVED HALF IS REVERTED: empty
    DESTINATION_CONFIG_KEYS, or take the array out of the shell's _git wrapper,
    and the refusing rows go back to accepting while every other case in this
    suite still passes.
    """
    with tempfile.TemporaryDirectory() as td:
        shim = _version_shim(td, "old-git", hide_vars=NEW_GIT_CONFIG_VARS)
        oldpath = f"{shim}{os.pathsep}{os.environ['PATH']}"
        home = pathlib.Path(td) / "ambient-home"
        home.mkdir()
        levers, inert, kept = [], [], []
        for key, rule, holder in AMBIENT_MATCHING_KEYS:
            section, _, bare_key = key.partition(".")
            (home / ".gitconfig").write_text(f"[{section}]\n\t{bare_key} = true\n")
            forged = {"HOME": str(home), "XDG_CONFIG_HOME": None, "PATH": oldpath}

            # 1. LOCAL ABSENT -- the hole. Its potency is established against raw
            #    git first, with the six variables AND the -c this branch already
            #    passes, so a git or a platform where the key is not a lever
            #    (precompose is compiled in on macOS only) says so rather than
            #    letting the assertion below pass against a forgery that no
            #    longer forges anything.
            repo = _matching_repo(td, f"absent-{key}", rule, holder, key, None)
            leak = repo / holder / "leak.json"
            dashc = [tok for name, value in PE.GIT_CONFIG_OVERRIDES
                     for tok in ("-c", f"{name}={value}")]
            raw = _raw_git(dashc + ["check-ignore", "-q", "--",
                                    f"./{holder}/leak.json"], repo,
                           PATH=oldpath, HOME=str(home),
                           **dict(PE.GIT_CONFIG_ISOLATION))
            if raw.returncode != 0:
                inert.append(f"{key} (this git or platform does not honour it)")
                continue
            with _environ(**forged):
                got = _private_verdict(leak, kind="file", worktrees=[str(repo)])
            assert got == "not_ignored", (
                f"an ambient {key} made a destination whose own .gitignore says "
                f"{rule!r} accept ./{holder}/leak.json (verdict "
                f"{got or 'ACCEPTED'}) -- the matching is back on the operator's "
                "own configuration")
            levers.append(key)

            # 2. LOCAL PRESENT AND FALSE -- the ambient one must stay beaten by
            #    the repository, which is what it was already doing and what
            #    this fix must not have broken.
            repo = _matching_repo(td, f"false-{key}", rule, holder, key, "false")
            with _environ(**forged):
                got = _private_verdict(repo / holder / "leak.json", kind="file",
                                       worktrees=[str(repo)])
            assert got == "not_ignored", (
                f"the destination's own {key}=false was overridden by an ambient "
                f"true (verdict {got or 'ACCEPTED'})")

            # 3. LOCAL PRESENT AND TRUE -- the legitimate caller, and the same
            #    destination as row 1 with one line added to its .git/config.
            #    Its git really does cover this path, so it must still be
            #    ACCEPTED -- with the ambient value absent as well as present,
            #    since the guard is now forcing a value of its own either way.
            #    This is the row a blanket -c core.ignoreCase=false fails, and
            #    the ordinary state of every repository git init built on macOS
            #    or Windows.
            legit = _matching_repo(td, f"true-{key}", rule, holder, key, "true")
            target = legit / holder / "leak.json"
            empty_home = pathlib.Path(td) / "empty-home"
            empty_home.mkdir(exist_ok=True)
            plain = _raw_git(dashc + ["check-ignore", "-q", "--",
                                      f"./{holder}/leak.json"], legit,
                             PATH=oldpath, HOME=str(empty_home))
            assert plain.returncode == 0, (
                f"the premise of the accepting row is gone: with its own "
                f"{key}=true this repository no longer ignores "
                f"./{holder}/leak.json (raw git exited {plain.returncode}), so "
                "the assertion below would prove nothing")
            for label, amb in (("with no ambient value", empty_home),
                               ("with the ambient value set", home)):
                with _environ(HOME=str(amb), XDG_CONFIG_HOME=None, PATH=oldpath):
                    got = _private_verdict(target, kind="file",
                                           worktrees=[str(legit)])
                assert got is None, (
                    f"a destination whose own {key}=true really does ignore "
                    f"./{holder}/leak.json was REFUSED {got!r} {label} -- the "
                    "guard is refusing a correct caller, which is how guards get "
                    "switched off")
            kept.append(key)

            # 4. THE SAME ANSWER, STATED IN THE OTHER REPOSITORY-INTERNAL SCOPE.
            #    git has two, worktree and local, and `git config --local` does
            #    not read the first. A guard that read the local scope alone
            #    would force git's default over a value this destination really
            #    is using, so this row is the one that keeps the read at
            #    DESTINATION_CONFIG_SCOPES rather than at --local.
            try:
                scoped = _worktree_scoped_repo(td, f"wtscope-{key}", rule, holder, key)
            except SkipCase as e:
                inert.append(f"{key} per-worktree scope ({e})")
                continue
            probe = _raw_git(dashc + ["check-ignore", "-q", "--",
                                      f"./{holder}/leak.json"], scoped,
                             PATH=oldpath, HOME=str(empty_home))
            assert probe.returncode == 0, (
                f"the premise is gone: a per-worktree {key}=true no longer makes "
                f"this destination ignore ./{holder}/leak.json (raw git exited "
                f"{probe.returncode})")
            with _environ(HOME=str(empty_home), XDG_CONFIG_HOME=None, PATH=oldpath):
                got = _private_verdict(scoped / holder / "leak.json", kind="file",
                                       worktrees=[str(scoped)])
            assert got is None, (
                f"a destination that states {key}=true in its PER-WORKTREE "
                f"configuration was REFUSED {got!r} -- the read is looking at "
                "--local only, which does not see that file")

    assert levers, (
        "no ambient matching key could be made to move a verdict on this git, so "
        f"this case proved nothing: {inert}")
    return (f"an ambient {' and '.join(levers)} cannot widen a destination's own "
            f"ignore rules on a git that reads none of the 2021 GIT_CONFIG_* "
            f"variables, and a destination that really does ask for the wider "
            f"matching ({', '.join(kept)}) is still accepted"
            + (f" [not a lever here: {'; '.join(inert)}]" if inert else ""))


@case
def case_every_git_invocation_carries_the_configuration_override():
    """Structural, and the reason it is here rather than left to the two
    behavioural cases: those prove the funnel is isolated, not that everything
    goes through the funnel. A probe a later edit adds with its own
    subprocess.run(["git", ...]) would answer from the operator's ~/.gitconfig
    while every case in this suite still passed.

    So the module's AST is read: every argument vector whose first element is
    "git" must be _git()'s own, and _git()'s must start with the overrides. The
    other implementation is checked the same way, against the shell's own text,
    by test_stage_private_data.case_every_git_invocation_carries_the_
    configuration_override.
    """
    module = ast.parse((ANALYSIS / "private_egress.py").read_text())
    # ONE exception, allowlisted by name and checked for what makes it safe:
    # _ambient_protected_config() reads the operator's own safe.directory
    # entries, so it cannot run under the isolation (that is what empties the
    # files it reads) and cannot run through _git() (it would recurse). What
    # keeps it from being a hole is the scope filter -- it takes values from the
    # system and global scopes only, never from the destination's own config --
    # so the vector it builds is required to be that read and nothing else.
    ALLOWED_RAW = "_ambient_protected_config"
    inside = {n for fn in ast.walk(module)
              if isinstance(fn, ast.FunctionDef) and fn.name in ("_git", ALLOWED_RAW)
              for n in ast.walk(fn)}
    raw = [n for fn in ast.walk(module)
           if isinstance(fn, ast.FunctionDef) and fn.name == ALLOWED_RAW
           for n in ast.walk(fn)
           if isinstance(n, ast.List) and n.elts
           and isinstance(n.elts[0], ast.Constant) and n.elts[0].value == "git"]
    assert len(raw) == 1, (
        f"{ALLOWED_RAW}() builds {len(raw)} git argument vectors, not 1 -- the "
        "allowance below is for its one scope-filtered read")
    words = [e.value for e in raw[0].elts if isinstance(e, ast.Constant)]
    for required in ("config", "--show-scope", "--get-all"):
        assert required in words, (
            f"{ALLOWED_RAW}() runs git without {required}: the allowance for it "
            "is that it reads the operator's protected scopes and filters on the "
            "scope git itself reports")
    assert not any(w.startswith("--local") or w.startswith("--worktree")
                   for w in words), (
        f"{ALLOWED_RAW}() reads a repository-internal scope, which would promote "
        "a value the DESTINATION wrote into protected configuration")
    strays = []
    for node in ast.walk(module):
        if not isinstance(node, ast.List) or not node.elts:
            continue
        head = node.elts[0]
        if isinstance(head, ast.Constant) and head.value == "git" and node not in inside:
            strays.append(getattr(node, "lineno", "?"))
    assert not strays, (
        f"private_egress.py builds a git argument vector outside _git() at line(s) "
        f"{strays} -- that probe runs without the -c override and answers from the "
        "operator's own configuration")

    # And _git() really puts them there, ahead of -C, so they are read as written
    # whatever the working directory turns out to be.
    argv = []
    real_run = subprocess.run

    def spy(cmd, *a, **kw):
        argv.append(list(cmd))
        return real_run(cmd, *a, **kw)

    PE.subprocess.run = spy
    try:
        PE._git(["rev-parse", "--git-dir"], ROOT)
    finally:
        PE.subprocess.run = real_run
    expect = ["git"] + [tok for name, value in PE.GIT_CONFIG_OVERRIDES
                        for tok in ("-c", f"{name}={value}")] + ["-C", str(ROOT)]
    assert argv and argv[0][:len(expect)] == expect, (
        f"_git() ran {argv[0][:6]}, not {expect}")
    return (f"every git this module runs is _git()'s, and _git() prepends all "
            f"{len(PE.GIT_CONFIG_OVERRIDES)} -c override(s) before -C")


@case
def case_a_git_that_cannot_apply_the_isolation_is_refused_rather_than_believed():
    """The fail-closed half. A guard that cannot prove its own isolation must not
    go on to copy private data.

    The comment blocks in both implementations can cite the version each
    mechanism arrived in. Neither can know which git is installed on the machine
    in front of it, and that gap is the whole finding: a git that silently
    ignores half the isolation gives an answer indistinguishable from a git that
    applied it. So the answer is not reasoned about, it is read back --
    `git config --get core.excludesFile` must return what the isolation forces --
    and a git that reports anything else is refused.

    Modelled with a shim that strips the -c options as well as the variables:
    a git older than 1.7.2, or a future one that reorders precedence. The
    refusal must arrive with NOTHING forged, because the failure is the guard's
    own and not the destination's -- asserted first, on a destination this
    checkout ignores perfectly well.
    """
    with tempfile.TemporaryDirectory() as td:
        shim = _version_shim(td, "ancient-git", hide_vars=NEW_GIT_CONFIG_VARS,
                             hide_dash_c=True)
        blindpath = f"{shim}{os.pathsep}{os.environ['PATH']}"

        # 1. no forgery at all: the isolation cannot be applied, so nothing is
        #    believed -- including about a path this checkout really does ignore.
        with _environ(PATH=blindpath):
            for rel, kind in (("private/1-raw-data", "dir"), ("data/leak.json", "file")):
                assert PE.refusal(ROOT / rel, kind=kind) == "isolation_unproven", (
                    f"{rel}: a git the isolation cannot be applied to was believed")
            try:
                PE.check_write_set(ROOT, leaves=("private/household.yaml",))
            except PE.DestinationRefused as e:
                assert e.reason == "isolation_unproven", e.reason
            else:
                raise AssertionError("check_write_set() believed an unisolated git")
        OBSERVED.update({("dir", "isolation_unproven"), ("file", "isolation_unproven")})

        # 2. and with a forgery, the refusal is still the guard's own: the
        #    ambient excludes file is what leaks back in, and it is named.
        spellings = _ambient_excludes_homes(td, ["data/leak.json"])
        forged = spellings["$HOME/.gitconfig core.excludesFile"]
        with _environ(PATH=blindpath, **forged):
            try:
                PE.check_destination(ROOT / "data" / "leak.json", kind="file")
            except PE.DestinationRefused as e:
                assert e.reason == "isolation_unproven", e.reason
                assert "the-excludes-file" in e.detail, (
                    "the refusal does not say what core.excludesFile read back as, "
                    f"so the operator cannot see what is in charge: {e.detail}")
                # SELF-DIAGNOSING (/review round three). The message used to end
                # in "upgrade git" whatever had happened, which is right only for
                # the case it was written for -- the -c ignored. It must say what
                # git itself said, so a `config --get` that failed for some other
                # reason is not reported as an ancient git.
                assert "git said" in e.detail or "nothing on stderr" in e.detail, (
                    "the refusal does not report the failing command's stderr, so "
                    f"it cannot tell its own causes apart: {e.detail}")
            else:
                raise AssertionError(
                    "an unisolated git called a committable path ignored and was "
                    "believed")

        # 2b. ... and the remedy is the one for THIS key. The two
        #     destination-derived keys reach the same refusal by a route the -c
        #     mechanism is not on trial in: their value was read from the
        #     destination moments earlier, and an operator sent to upgrade git
        #     for a config file that changed underneath the run fixes nothing.
        remedies = {key: PE._isolation_remedy(key)
                    for key, _ in PE.GIT_CONFIG_OVERRIDES + PE.DESTINATION_CONFIG_KEYS}
        for key, _ in PE.DESTINATION_CONFIG_KEYS:
            assert "upgrade git" not in remedies[key].lower(), (
                f"the refusal for {key} still sends the operator to upgrade git, "
                f"and that key is taken FROM the destination: {remedies[key]}")
            assert "not the remedy" in remedies[key].lower(), (
                f"the refusal for {key} does not rule the upgrade out, so an "
                f"operator who read the old message will still reach for it")
            assert "destination" in remedies[key], (
                f"the refusal for {key} does not say where its value came from")
        for key, _ in PE.GIT_CONFIG_OVERRIDES:
            assert "1.7.2" in remedies[key], (
                f"the refusal for {key} no longer names the version the -c "
                f"mechanism arrived in: {remedies[key]}")
        assert len(set(remedies.values())) > 1, (
            "every key gets the same remedy again, so one of them is being told "
            "to do something that cannot help")

        # 3. the script that actually handles the archive, on a destination it
        #    would otherwise accept.
        src = _synthetic_src(td)
        with _register_entries_confined_to(td), _worktree(td, "ancient-git-dst") as wt:
            ok = _run_shell(src, wt, cwd=td, env=dict(os.environ))
            assert ok.returncode == 0, (
                "this destination is refused for some other reason, so the case "
                f"below would prove nothing: {ok.stderr[-600:]}")
            shutil.rmtree(wt / "private", ignore_errors=True)
            res = _run_shell(src, wt, cwd=td,
                             env=dict(os.environ, PATH=blindpath))
            assert res.returncode != 0, (
                "stage-private-data.sh staged the archive using a git it could not "
                "isolate from the operator's own configuration")
            assert _shell_verdict(res) == "isolation_unproven", res.stderr[-800:]
            assert "git version" in res.stderr, (
                "the refusal does not name the git version, so the operator is "
                f"told to upgrade without being told from what: {res.stderr[-600:]}")
            assert "git said:" in res.stderr, (
                "the script's refusal does not report the failing command's "
                f"stderr, so it cannot tell its own causes apart: {res.stderr[-600:]}")
            assert not (wt / "private" / "household.yaml").exists(), (
                "the guard refused and the archive was written anyway")

    return ("a git the configuration isolation cannot be applied to is refused by "
            "both implementations, before any write, with the git version and the "
            "value that leaked back in named")


# ===========================================================================
# ISSUE #204 -- the alias probe: the tracked question asked a second time under
# the filesystem's own idea of which spellings are one file.
# ===========================================================================
def _alias_scratch_repo(td, name, entry):
    """A standalone repository -- NOT a worktree of this checkout -- that
    gitignores private/ and holds `entry` in its index.

    Standalone, and that is the point rather than a convenience: the two
    destination-derived keys are read from --worktree/--local, and every
    worktree of this checkout SHARES this checkout's --local config, which
    states core.precomposeUnicode=true. A destination that already forces the
    unicode fold on the literal probe cannot show what the alias probe adds, and
    the alternative -- setting the key in a worktree -- would write into this
    repository's own configuration.
    """
    repo = pathlib.Path(td) / name
    (repo / "private").mkdir(parents=True)
    for args in (["init", "-q", "."],
                 ["config", "core.precomposeUnicode", "false"],
                 ["config", "core.ignoreCase", "false"]):
        subprocess.run(["git", "-C", str(repo)] + args, capture_output=True, check=True)
    (repo / ".gitignore").write_text("private/\n")
    (repo / entry).parent.mkdir(parents=True, exist_ok=True)
    (repo / entry).write_text("committed\n")
    subprocess.run(["git", "-C", str(repo), "add", "-f", "--", entry],
                   capture_output=True, check=True)
    return repo


@case
def case_the_filesystem_case_measurement_is_taken_from_the_filesystem():
    """_fs_folds_case() must report what the filesystem does, measured against
    an instrument that shares none of its machinery.

    The measurement is `.git` and `.GIT` resolving to one inode. The instrument
    here is a different pair of names, written and read back through open()
    rather than stat(): if `CASE-PROBE` yields what was written to `case-probe`,
    the filesystem folds case. Two ways of asking, and they must agree, or the
    guard's pathspec is being decided by something other than the filesystem.

    THE NEGATIVE CONTROL IS THE SAME INSTRUMENT: the second half plants a
    `.GIT -> .git` symlink and requires the answer to flip to folding on a
    filesystem where it was not folding already. A measurement that answered
    "folds" for everything would pass the first half and fail nothing.
    """
    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td) / "probe"
        d.mkdir()
        (d / "case-probe").write_text("written under the lowercase name\n")
        try:
            observed = (d / "CASE-PROBE").read_text() == "written under the lowercase name\n"
        except OSError:
            observed = False
        (d / ".git").write_text("gitdir: /nowhere\n")
        measured = PE._fs_folds_case(d)
        assert measured == observed, (
            f"_fs_folds_case said {measured} where open()ing the other spelling "
            f"said {observed} -- the alias probe's pathspec is not being decided "
            "by the filesystem the destination is on")

        # An unmeasurable root folds, because folding is the additive answer.
        bare = pathlib.Path(td) / "no-git-here"
        bare.mkdir()
        assert PE._fs_folds_case(bare) is True, (
            "a root whose .git cannot be stat'd answered 'case is significant', "
            "which is the ACCEPTING direction for an unanswered question")

        # AND IT REALLY ASKS, which is the half the comparison above cannot see
        # on a filesystem that folds: `return True` agrees with every folding
        # filesystem while measuring nothing. Both names must be stat'd, under
        # the root it was handed.
        seen, real_stat = [], PE.os.stat

        def spy(path, *a, **kw):
            seen.append(str(path))
            return real_stat(path, *a, **kw)

        PE.os.stat = spy
        try:
            PE._fs_folds_case(d)
        finally:
            PE.os.stat = real_stat
        for name in (PE.CASE_PROBE_NAME, PE.CASE_PROBE_ALIAS):
            assert str(d / name) in seen, (
                f"_fs_folds_case did not stat {d / name} -- it is not measuring "
                f"the filesystem, it is answering from something else: {seen}")

        # And the fixture the table uses really moves the answer where it has to.
        forced = pathlib.Path(td) / "forced"
        forced.mkdir()
        (forced / ".git").write_text("gitdir: /nowhere\n")
        how = _make_case_folding(forced)
        assert PE._fs_folds_case(forced) is True, (
            f"_make_case_folding ({how}) did not make the measurement answer "
            "'folds', so the agreement table's alias row would prove nothing on "
            "a case-sensitive filesystem")
    return (f"_fs_folds_case agrees with open()ing the other spelling "
            f"(this filesystem folds case: {observed}), folds when it cannot "
            f"measure, and follows a planted .GIT")


def _scratch_repo_tracking_an_absent_alias(td, name):
    """A standalone repository that gitignores private/, whose INDEX holds
    private/HOUSEHOLD.yaml, and for which no working-tree file of that name has
    ever existed.

    TRACKED BUT ABSENT is the whole fixture, and it is why the index entry is
    written with `update-index --cacheinfo` instead of being added and then
    deleted: nothing has to be removed to make the file absent, and the on-disk
    walk therefore has NOTHING to resolve -- `private/household.yaml` is not
    there under either spelling. That is the state in which the two alias probes
    stop covering for each other: the walk cannot see an index entry with no
    file, so only the ':(icase)' pathspec can, and that one is switched on by the
    case measurement alone. The alias here is ASCII on purpose: in this same
    state a NON-ASCII cased alias is seen by neither of those two and is caught
    by the index enumeration instead, which is issue #230 and is asserted by
    case_a_tracked_but_absent_non_ascii_case_alias_is_refused rather than here.

    Standalone rather than a worktree of this checkout, for the reason
    _alias_scratch_repo() gives: every worktree here shares a --local config
    stating core.precomposeUnicode=true.
    """
    repo = pathlib.Path(td) / name
    (repo / "private").mkdir(parents=True)
    for args in (["init", "-q", "."],
                 ["config", "core.precomposeUnicode", "false"],
                 ["config", "core.ignoreCase", "false"]):
        subprocess.run(["git", "-C", str(repo)] + args, capture_output=True, check=True)
    (repo / ".gitignore").write_text("private/\n")
    blob = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
                          input="household: {}\n", capture_output=True, text=True,
                          check=True).stdout.strip()
    subprocess.run(["git", "-C", str(repo), "update-index", "--add", "--cacheinfo",
                    f"100644,{blob},private/HOUSEHOLD.yaml"],
                   capture_output=True, check=True)
    assert not (repo / "private" / "HOUSEHOLD.yaml").exists(), (
        "the fixture wrote the file it is supposed to leave absent")
    return repo


def _make_directory_case_folding(d, avoid=None):
    """Make the directory `d` itself measure as case-folding, on any filesystem
    -- and say whether anything had to be done to it.

    The same instrument _make_case_folding() uses one level up, for the same
    reason: on a case-insensitive filesystem the entry already answers, and on a
    case-sensitive one a symlink under the flipped spelling makes stat() and
    `-ef` answer the same way, so ONE fixture exercises the per-directory probe
    on both kinds of machine instead of skipping on CI.

    It stands in for a case-insensitive volume MOUNTED at this directory, which
    is the real shape and cannot be built inside a test: attaching a disk image
    at a path inside another attached image is refused by macOS outright
    (`hdiutil attach` exits 13), and mounting anything at all is not a thing a
    test suite may leave behind. The real shape was reproduced by hand instead --
    see _fs_folds_case()'s docstring for the measurement, which this fixture
    reproduces the OBSERVABLE of: the root says "case is significant" and the
    directory the write lands in folds.
    """
    # AIMED AT THE ENTRY THE PROBE WILL ACTUALLY DECIDE ON, which is not
    # whatever this helper happens to add. _dir_folds_case() returns on the
    # FIRST sorted entry it can flip and stat -- one entry answers the real
    # question, because a filesystem folds or it does not -- so planting a
    # `SEED`/`seed` pair forces nothing when the directory already holds an
    # entry sorting ahead of it. `private/` holds `README.md`, and 'R' sorts
    # before 'S' in the C collation both implementations use, so the probe
    # measured README.md against a readme.md that does not exist and answered
    # NO. On a case-folding filesystem every entry answers yes, so the helper
    # looked sound on this machine and could not work on CI.
    # `avoid` is the entry a caller cannot let this touch: the fixture that
    # tracks private/HOUSEHOLD.yaml while private/household.yaml stays ABSENT
    # would have its premise destroyed by an alias planted on that very name.
    # Where the probe would decide on it, a decoy sorting ahead of it is planted
    # instead, and the self-check below is what proves the decoy really does
    # sort ahead on this filesystem.
    chosen = None
    for name in sorted(os.listdir(d)):
        if name.endswith("\n"):
            continue                     # the shell cannot carry it; see the probe
        flipped = PE._ascii_case_flip(name)
        if flipped == name:
            continue
        try:
            os.stat(str(d / name))
        except OSError:
            continue                     # a dangling link measures nothing
        if name == avoid or flipped == avoid:
            break                        # decoy below; this one may not be aliased
        chosen = (name, flipped)
        break
    if chosen:
        name, flipped = chosen
        try:
            (d / flipped).symlink_to(name)
            how = f"forced with a {flipped} -> {name} symlink"
        except FileExistsError:
            how = "already case-insensitive"
    else:
        # Nothing here the probe may decide on: give it one, under a name that
        # sorts ahead of the entries already here. '0' precedes every ASCII
        # letter in the C collation both implementations sort by.
        (d / "0seed").write_text("something to measure\n")
        try:
            (d / "0SEED").symlink_to("0seed")
            how = "forced with a 0SEED -> 0seed symlink"
        except FileExistsError:
            how = "already case-insensitive"
    # AND THE INSTRUMENT CHECKS ITSELF. A forcing helper that quietly fails to
    # force is worth less than no helper: it turns "this filesystem does not
    # fold" into "the case under test proved nothing", and every caller then
    # asserts against a measurement that was never moved.
    assert PE._dir_folds_case(str(d)) is True, (
        f"_make_directory_case_folding({d}) ran ({how}) and the directory still "
        f"does not measure as folding. Entries: {sorted(os.listdir(d))[:8]}. The "
        f"probe decides on the first of those it can flip and stat, so the alias "
        f"has to be planted on THAT entry.")
    return how


@case
def case_the_case_measurement_follows_the_path_below_the_worktree_root():
    """A case-folding volume mounted BELOW a case-sensitive worktree root used to
    bypass the tracked-path guard entirely.

    THE DEFECT. The fold measurement was one pair of stats at the worktree root,
    and it decided whether the tracked question was asked a second time with
    git's ':(icase)'. Where the root is case-sensitive and the directory the
    write lands in is not, that answer is wrong about the filesystem that
    matters, and the OTHER alias probe cannot cover for it: the on-disk walk
    resolves a path only as far as it exists, so a tracked-but-ABSENT
    `private/HOUSEHOLD.yaml` has no on-disk spelling to find. Both probes miss
    it, check-ignore says `private/household.yaml` is ignored, the destination is
    ACCEPTED -- and the copy then writes bytes that the destination's own git
    reports as a modification of the committed file.

    REPRODUCED FOR REAL, once, by hand, because a test may not mount anything:
    two attached disk images on macOS 15, a case-sensitive APFS volume holding
    the worktree and a case-insensitive HFS+ volume mounted at `<root>/private`.
    The guard accepted `private/household.yaml`; after the write `git status`
    reported `AM private/HOUSEHOLD.yaml` and `git add -A` staged the private
    bytes under the committed name.

    WHAT THIS CASE DOES INSTEAD, and what it therefore proves. It builds the same
    OBSERVABLE without a mount: the directory the write lands in really folds
    (measured, forced with a symlink only where the filesystem does not fold on
    its own), and the ROOT's answer is forced to "case is significant" -- which is
    what a case-sensitive root volume produces, and is the one half no fixture can
    build on a filesystem that folds. So this proves the guard's REACTION to the
    two answers disagreeing; the disk images proved that a real mount makes them
    disagree.

    THE POSITIVE CONTROLS ARE IN THE SAME RUN, both of them, because the fix
    could otherwise be "refuse more":
      * a path with no aliased index entry, in the same repository, still accepted;
      * an ORDINARY destination on ONE filesystem, with the measurement NOT
        forced, must get exactly the answer the root probe gives on its own --
        the walk must not turn a single-filesystem destination into a refusal.

    THOSE CONTROLS ARE SCOPED TO ONE FILESYSTEM, which is the honest limit of
    what THIS case proves. The inverse nesting -- a case-SENSITIVE volume mounted
    under a folding directory, where the OR along the path used to turn
    ':(icase)' on for a component that does not fold -- was issue #231, and the
    OR is no longer what decides: every entry the pathspec returns is filtered
    against a per-component fold vector. Asserted in
    case_case_folding_is_decided_per_component_and_not_path_wide, which supplies
    the three per-directory answers the way this case supplies the root's.
    """
    real_root_probe = PE._root_folds_case
    with tempfile.TemporaryDirectory() as td:
        repo = _scratch_repo_tracking_an_absent_alias(td, "submount")
        how = _make_directory_case_folding(repo / "private")
        root_says = real_root_probe(str(repo))
        assert PE._dir_folds_case(str(repo / "private")) is True, (
            f"_make_directory_case_folding ({how}) did not make private/ measure "
            "as folding, so this case would prove nothing")

        # The literal question finds nothing, which is the premise: the defect is
        # only reachable where the plain pathspec has already said "untracked".
        overrides = PE._destination_overrides(str(repo))
        literal = PE._git(["ls-files", "--", PE._pathspec("private/household.yaml")],
                          str(repo), None, overrides)
        assert literal.returncode == 0 and not literal.stdout.strip(), (
            f"the literal pathspec found the aliased entry: {literal.stdout!r}")
        assert PE._ondisk_relpath(str(repo), "private/household.yaml") == \
            "private/household.yaml", (
                "the on-disk walk resolved a path that is absent under both "
                "spellings, so this fixture no longer isolates the probe under test")

        PE._root_folds_case = lambda worktree: False
        try:
            assert PE._fs_folds_case(str(repo)) is False, (
                "the forced root answer did not take, so the case below is "
                "measuring the ordinary root probe and not the path walk")
            assert PE._fs_folds_case(str(repo), "private/household.yaml") is True, (
                "the fold measurement stopped at the worktree root: a directory "
                "on the path that resolves two case spellings to one file was "
                "measured as case-sensitive")
            try:
                PE._require_uncommittable(str(repo), "private/household.yaml")
            except PE.DestinationRefused as e:
                assert e.reason == "tracked_path", e.reason
                assert "HOUSEHOLD" in e.detail, (
                    "the refusal does not name the committed spelling the write "
                    f"would land on: {e.detail}")
            else:
                raise AssertionError(
                    "private/household.yaml was ACCEPTED in a repository whose "
                    "index holds private/HOUSEHOLD.yaml, with no file on disk for "
                    "either spelling, and whose private/ directory resolves the "
                    "two to one file -- the copy lands on a committed path")

            # POSITIVE CONTROL 1: same repository, same forced root, a path with
            # no aliased entry is still accepted.
            PE._require_uncommittable(str(repo), "private/verify")

            # AND AN UNMEASURABLE DIRECTORY ON THE PATH COUNTS AS FOLDING, by the
            # same argument the root probe already used for an unstattable .git:
            # a volume mounted at an EMPTY private/ holds nothing to measure, and
            # that is the shape the finding describes -- tracked, absent, nothing
            # on disk under either spelling.
            blank = _scratch_repo_tracking_an_absent_alias(td, "unmeasurable")
            assert PE._dir_folds_case(str(blank / "private")) is None, (
                "the fixture's private/ is measurable, so the branch under test "
                "is not the one being exercised")
            assert PE._fs_folds_case(str(blank), "private/household.yaml") is True, (
                "an unmeasurable directory on the path answered 'case is "
                "significant', which is the ACCEPTING direction for a question "
                "that was never answered")
            try:
                PE._require_uncommittable(str(blank), "private/household.yaml")
            except PE.DestinationRefused as e:
                assert e.reason == "tracked_path", e.reason
            else:
                raise AssertionError(
                    "a destination whose private/ cannot be measured, and whose "
                    "index holds private/HOUSEHOLD.yaml with no file on disk, was "
                    "ACCEPTED")
        finally:
            PE._root_folds_case = real_root_probe

        # POSITIVE CONTROL 2: an ORDINARY destination, nothing forced anywhere.
        # The walk must return exactly what the root probe returns on its own, or
        # this change refuses destinations it used to accept.
        ordinary = _scratch_repo_tracking_an_absent_alias(td, "ordinary")
        (ordinary / "private" / "README.md").write_text("a placeholder\n")
        for path in ("private/1-raw-data", "private/verify", "private/notes.txt"):
            assert PE._fs_folds_case(str(ordinary), path) is \
                real_root_probe(str(ordinary)), (
                    f"the path walk changed the fold answer for {path!r} on a "
                    "destination that is all one filesystem -- an ordinary "
                    "destination is about to be refused for a mount it does not have")
            PE._require_uncommittable(str(ordinary), path)
    return ("a tracked-but-absent case alias below a case-sensitive root is "
            f"refused as tracked_path ({how}; this filesystem's own root probe "
            f"says folds={root_says}), and both an unaliased path in the same "
            "repository and every path of a single-filesystem destination are "
            "still accepted")


# The shell's own per-directory measurement, lifted out of the file rather than
# described, in the same way _ONDISK_HARNESS lifts the on-disk walk.
_DIRFOLDS_FN = re.compile(r"^_dir_folds_case\(\) \{[^\n]*\n(.*?)\n\}$", re.M | re.S)
_FLIP_FN = re.compile(r"^_ascii_case_flip\(\) \{[^\n]*\n(.*?)\n\}$", re.M | re.S)
_DIRFOLDS_HARNESS = """set -uo pipefail
_ascii_case_flip() {
%s
}
_dir_folds_case() {
%s
}
_dir_folds_case "$1"
printf '\\n'
"""


def _shell_dir_folds(directory):
    text = SCRIPT.read_text()
    flip, body = _FLIP_FN.search(text), _DIRFOLDS_FN.search(text)
    assert flip and body, (
        "stage-private-data.sh no longer defines _ascii_case_flip/_dir_folds_case, "
        "so its case measurement cannot follow the path below the worktree root "
        "and a folding volume mounted there is measured as case-sensitive")
    r = subprocess.run(["/bin/bash", "-c",
                        _DIRFOLDS_HARNESS % (flip.group(1), body.group(1)),
                        "bash", str(directory)], capture_output=True, text=True)
    assert r.returncode == 0, (
        f"the shell probe exited {r.returncode} on {directory}: {r.stderr[-400:]!r}")
    return r.stdout.strip()


def _python_dir_folds(directory):
    return {True: "yes", False: "no", None: "unknown"}[PE._dir_folds_case(str(directory))]


@case
def case_both_implementations_measure_case_folding_per_directory():
    """THE AGREEMENT TABLE for the measurement that follows the path.

    The destination table cannot carry a mounted volume and neither can any test
    in this file, so the mechanism the two implementations now share is compared
    directly, directory by directory, with the shell's own function lifted out of
    the file. A difference here is a difference in which destinations the two
    accept, and it would show up on a machine nobody ran the table on.

    Every row's expectation is taken from the filesystem, measured once with an
    instrument that shares no machinery with either implementation -- a file
    written under one spelling and read back under the other -- so the table
    asserts on a case-sensitive filesystem as well as on a folding one.

    THE INSTRUMENT HAS ITS OWN POSITIVE CONTROLS: the forced row must answer
    'yes' and the two permission rows must answer 'unknown' on EVERY filesystem,
    so a harness that quietly ran nothing could not pass this case.
    """
    rows, bad = [], []
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)

        def fixture(name):
            d = base / name
            d.mkdir()
            return d

        probe = fixture("instrument")
        (probe / "case-probe").write_text("written under the lowercase name\n")
        try:
            fs_folds = (probe / "CASE-PROBE").read_text() == \
                "written under the lowercase name\n"
        except OSError:
            fs_folds = False
        natural = "yes" if fs_folds else "no"

        ordinary = fixture("ordinary")
        (ordinary / "README.md").write_text("x\n")
        (ordinary / "data.csv").write_text("x\n")
        forced = fixture("forced")
        how = _make_directory_case_folding(forced)
        empty = fixture("empty")
        digits = fixture("no-ascii-letters")
        (digits / "12345").write_text("x\n")
        (digits / "-").write_text("x\n")
        newline = fixture("trailing-newline")
        (newline / "Ab\n").write_text("x\n")
        dangling = fixture("dangling-first")
        (dangling / "AAA").symlink_to("/no-such-target-anywhere")
        (dangling / "bbb").write_text("x\n")
        unreadable = fixture("unreadable")
        (unreadable / "README.md").write_text("x\n")
        (unreadable).chmod(0o000)
        unsearchable = fixture("unsearchable")
        (unsearchable / "README.md").write_text("x\n")
        (unsearchable).chmod(0o444)
        # The KNOWN IMPRECISION, as a row rather than a sentence (issue #231,
        # AC4): two hard links to one inode under case-aliased names measure as
        # folding on a case-sensitive filesystem, because device and inode are
        # what folding looks like. It is not fixed, and _dir_folds_case() says
        # why -- distinguishing it (both spellings present as separate entries)
        # would take away the only instrument a test has for building a folding
        # directory on a machine that does not fold, which is what
        # _make_directory_case_folding() and the `forced` row above are. On a
        # folding filesystem the link cannot be made and the single entry
        # answers 'yes' on its own, so the row expects 'yes' either way.
        hardlink = fixture("hard-linked-alias")
        (hardlink / "README").write_text("x\n")
        try:
            os.link(str(hardlink / "README"), str(hardlink / "readme"))
            hardlink_how = "two hard links, one inode"
        except OSError:
            hardlink_how = "already case-insensitive: one entry"

        table = [
            ("an ordinary directory", ordinary, natural),
            ("a directory that folds", forced, "yes"),
            ("an EMPTY directory", empty, "unknown"),
            ("no entry with an ASCII letter", digits, "unknown"),
            ("only a name ending in a newline", newline, "unknown"),
            ("a dangling case alias FIRST", dangling, natural),
            ("a HARD-LINKED case alias pair", hardlink, "yes"),
            ("an unreadable directory", unreadable, "unknown"),
            ("readable but UNSEARCHABLE", unsearchable, "unknown"),
        ]
        try:
            for label, d, expected in table:
                sh, py = _shell_dir_folds(d), _python_dir_folds(d)
                rows.append(f"  {label:<32} shell={sh:<9} python={py:<9} "
                            f"expected={expected}")
                if sh != py:
                    bad.append(f"{label}: shell={sh!r} python={py!r}")
                elif sh != expected:
                    bad.append(f"{label}: both said {sh!r}, this filesystem makes "
                               f"{expected!r} the right answer")
        finally:
            unreadable.chmod(0o755)
            unsearchable.chmod(0o755)

    assert not bad, "; ".join(bad)
    print(f"  {'fixture':<32} the two per-directory probes")
    print("\n".join(rows))
    unmeasurable = [t for t in table if t[2] == "unknown"]
    return (f"the shell's own _dir_folds_case and _dir_folds_case() agree on all "
            f"{len(table)} fixtures (this filesystem folds case: {fs_folds}; the "
            f"folding row was {how}, the hard-linked row {hardlink_how}), "
            f"including {len(unmeasurable)} that are unmeasurable and therefore "
            "count as folding")


# The shell's own per-component fold vector and its classifier, lifted out of
# the file the same way _dir_folds_case and _ondisk_spelling are. Four functions
# come across because they call each other; nothing is described.
_FOLDVEC_FN = re.compile(r"^_dest_folds_vector\(\) \{[^\n]*\n(.*?)\n\}$", re.M | re.S)
_CLASSIFY_FN = re.compile(r"^_classify_alias\(\) \{[^\n]*\n(.*?)\n\}$", re.M | re.S)
_SPLIT_FN = re.compile(r"^_split_components\(\) \{[^\n]*\n(.*?)\n\}$", re.M | re.S)
_CASEFOLD_FN = re.compile(r"^_case_fold\(\) \{[^\n]*\n(.*?)\n\}$", re.M | re.S)
# The GENERATED table the shell's _case_fold runs, lifted as the literal it is.
# Lifted rather than substituted from private_egress.CASE_FOLD_SED, which would
# make every comparison below tautological: the whole point is that the shell's
# own copy is what answers. That the two copies are the same text is a separate
# assertion, in case_the_case_fold_table_is_generated_from_pythons_own_fold.
_CASEFOLD_SED = re.compile(r"^_CASE_FOLD_SED='\n(.*?)\n'$", re.M | re.S)
_PERCOMP_HARNESS = """set -uo pipefail
DST_REAL=$1
_ascii_case_flip() {
%(flip)s
}
_dir_folds_case() {
%(dirfolds)s
}
_CASE_FOLD_SED='
%(foldsed)s
'
_case_fold() {
%(casefold)s
}
_split_components() {
%(split)s
}
_FOLDS_VEC=()
_dest_folds_vector() {
%(vector)s
}
_classify_alias() {
%(classify)s
}
if [ -n "${4:-}" ]; then _FOLDS_VEC=($4); else _dest_folds_vector "$2"; fi
if [ "${#_FOLDS_VEC[@]}" -gt 0 ]; then printf '%%s' "${_FOLDS_VEC[*]}"; fi
printf '|'
if [ -n "${3:-}" ]; then _classify_alias "$2" "$3"; fi
printf '\\n'
"""


def _shell_per_component(root, relpath, entry=None, vector=None):
    """(the shell's fold vector, its classification of `entry`) -- from the
    shell script's own functions, lifted verbatim.

    `vector`, when given, is SUPPLIED to both implementations instead of
    measured, and that is not a shortcut: a directory that does not fold cannot
    be built on a filesystem that does, so the arrangement issue #231 is about
    -- a case-SENSITIVE descendant under a folding ancestor -- would otherwise
    be asserted on a case-sensitive machine and skipped on a folding one. The
    measurement has its own rows above; these are about the classifier.
    """
    text = SCRIPT.read_text()
    parts = {
        "flip": _FLIP_FN.search(text), "dirfolds": _DIRFOLDS_FN.search(text),
        "casefold": _CASEFOLD_FN.search(text), "split": _SPLIT_FN.search(text),
        "vector": _FOLDVEC_FN.search(text), "classify": _CLASSIFY_FN.search(text),
        "foldsed": _CASEFOLD_SED.search(text),
    }
    missing = sorted(k for k, v in parts.items() if not v)
    assert not missing, (
        f"stage-private-data.sh no longer defines {missing} -- its case answer "
        "is back to one boolean for the whole path, so a folding ancestor folds "
        "every component below it (issue #231) and a tracked-but-absent "
        "non-ASCII alias is seen by nothing (issue #230)")
    script = _PERCOMP_HARNESS % {k: v.group(1) for k, v in parts.items()}
    r = subprocess.run(["/bin/bash", "-c", script, "bash", str(root), relpath,
                        entry or "",
                        "" if vector is None
                        else " ".join("yes" if v else "no" for v in vector)],
                       capture_output=True, text=True)
    assert r.returncode == 0, (
        f"the shell probe exited {r.returncode} on {relpath!r}: {r.stderr[-400:]!r}")
    vec, _, cls = r.stdout.strip().partition("|")
    return tuple(v == "yes" for v in vec.split()), (cls or None)


@case
def case_both_implementations_decide_case_per_component_the_same_way():
    """THE AGREEMENT TABLE for the two mechanisms issues #231 and #230 added.

    The destination table cannot carry either arrangement: it cannot mount a
    volume, and stage-private-data.sh's three declared paths are pure ASCII, so
    no non-ASCII alias of them exists to build. That is exactly how the last
    shared defect survived a green table. So the two implementations' own
    functions are compared directly -- the shell's lifted out of the file, not
    described -- on fixtures chosen for the two arrangements:

      * FOLDING ANCESTOR / CASE-SENSITIVE DESCENDANT (issue #231): a directory
        forced to measure as folding with a case-aliased pair, holding an
        ordinary subdirectory that does not fold on a case-sensitive machine.
        The vector must differ between the two components, and an index entry
        differing only in case at the deeper one must classify as 'spurious'.
      * TRACKED-BUT-ABSENT NON-ASCII LEAF (issue #230): a leaf that is not on
        disk, compared against an index entry differing only in non-ASCII case,
        which must classify as 'match' where the parent folds -- and against a
        near-twin that is not a case pair, which must not.

    THE INSTRUMENT HAS ITS OWN POSITIVE CONTROLS: an identical entry must
    classify as 'match' and a plainly different one as 'keep' on EVERY
    filesystem, so a harness that quietly ran nothing could not pass.
    """
    rows, bad = [], []
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td) / "wt"
        (base / "private" / "sensitive").mkdir(parents=True)
        (base / ".git").mkdir()
        (base / "private" / "sensitive" / "Keep.txt").write_text("measurable\n")
        (base / "private" / "README.md").write_text("x\n")
        forced = _make_directory_case_folding(base / "private")
        root_folds = PE._root_folds_case(str(base))
        deep_folds = PE._dir_folds_case(str(base / "private" / "sensitive"))

        # (label, relpath, index entry or None, supplied vector or None). A row
        # with no vector MEASURES this filesystem on both sides; a row with one
        # asserts the classifier on every machine.
        ancestor = (False, True, False)      # issue #231's arrangement, exactly
        folding = (True, True)
        sensitive = (False, False)
        table = [
            ("the fold vector, three components", "private/sensitive/foo", None, None),
            ("the fold vector, absent leaf", "private/household.yaml", None, None),
            ("identical entry", "private/household.yaml",
             "private/household.yaml", folding),
            ("ASCII case alias, folding parent", "private/household.yaml",
             "private/HOUSEHOLD.yaml", folding),
            ("FOLDING ANCESTOR, case-sensitive descendant", "private/sensitive/foo",
             "private/sensitive/FOO", ancestor),
            ("the same path, folding descendant", "private/sensitive/foo",
             "private/sensitive/FOO", (False, True, True)),
            ("a case alias at a case-sensitive root", "private/household.yaml",
             "Private/household.yaml", sensitive),
            ("NON-ASCII case alias, folding parent", "private/househöld.yaml",
             "private/HOUSEHÖLD.yaml", folding),
            ("NON-ASCII case alias, NOT folding", "private/househöld.yaml",
             "private/HOUSEHÖLD.yaml", sensitive),
            ("NON-ASCII near-twin, not a case pair", "private/bílls.csv",
             "private/bålls.csv", folding),
            ("a plainly different entry", "private/household.yaml",
             "private/notes.txt", folding),
            ("an entry DEEPER than the candidate", "private/verify",
             "private/VERIFY/usage.csv", folding),
            ("an entry SHORTER than the candidate", "private/verify/usage.csv",
             "private/verify", (True, True, True)),
            ("composition, not case", "private/houséhold.yaml",
             "private/" + unicodedata.normalize("NFD", "houséhold.yaml"), folding),
            # ISSUE #234: the full-casefold class. U+00B5 MICRO SIGN and U+03BC
            # GREEK SMALL LETTER MU are two code points str.lower() leaves apart
            # and str.casefold() joins; 'ß' casefolds to 'ss', a fold that
            # changes the LENGTH of the name. APFS joins both pairs (measured,
            # see case_a_tracked_but_absent_full_casefold_alias_is_refused).
            ("FULL-CASEFOLD alias, folding parent", "private/μdata.yaml",
             "private/µdata.yaml", folding),
            ("FULL-CASEFOLD alias, NOT folding", "private/μdata.yaml",
             "private/µdata.yaml", sensitive),
            ("LENGTH-CHANGING casefold alias, folding parent", "private/strasse.csv",
             "private/straße.csv", folding),
            ("casefold near-twin, not a fold pair", "private/μdata.yaml",
             "private/νdata.yaml", folding),
            ("dotted capital I against plain i, not a fold pair", "private/idata.yaml",
             "private/İdata.yaml", folding),
        ]
        expected = {
            "identical entry": "match",
            "ASCII case alias, folding parent": "match",
            "FOLDING ANCESTOR, case-sensitive descendant": "spurious",
            "the same path, folding descendant": "match",
            "a case alias at a case-sensitive root": "spurious",
            "NON-ASCII case alias, folding parent": "match",
            "NON-ASCII case alias, NOT folding": "spurious",
            "NON-ASCII near-twin, not a case pair": "keep",
            "a plainly different entry": "keep",
            "an entry DEEPER than the candidate": "match",
            "an entry SHORTER than the candidate": "keep",
            "composition, not case": "keep",
            "FULL-CASEFOLD alias, folding parent": "match",
            "FULL-CASEFOLD alias, NOT folding": "spurious",
            "LENGTH-CHANGING casefold alias, folding parent": "match",
            "casefold near-twin, not a fold pair": "keep",
            "dotted capital I against plain i, not a fold pair": "keep",
        }
        for label, rel, entry, vector in table:
            sh_vec, sh_cls = _shell_per_component(base, rel, entry, vector)
            py_vec = vector if vector is not None else PE._fold_vector(str(base), rel)
            py_cls = None if entry is None else PE._classify_alias(rel, entry, py_vec)
            rows.append(f"  {label:<44} {rel:<28} "
                        f"vec={''.join('YN'[not v] for v in py_vec):<4} "
                        f"shell={sh_cls or '-':<9} python={py_cls or '-'}")
            if tuple(sh_vec) != tuple(py_vec):
                bad.append(f"{label}: fold vector shell={sh_vec} python={py_vec}")
            elif sh_cls != py_cls:
                bad.append(f"{label}: shell={sh_cls!r} python={py_cls!r}")
            elif label in expected and py_cls != expected[label]:
                bad.append(f"{label}: both said {py_cls!r}, expected "
                           f"{expected[label]!r}")

        assert not bad, "; ".join(bad)
        # THE MEASURED ROWS REALLY MEASURED SOMETHING, or the two rows with no
        # supplied vector are agreement about nothing.
        vec = PE._fold_vector(str(base), "private/sensitive/foo")
        assert vec[1] is True, (
            f"private/ did not measure as folding ({forced}), so the measured "
            f"rows carry no folding ancestor at all: {vec}")
    print(f"  {'fixture':<38} {'asked':<28} the two per-component mechanisms")
    print("\n".join(rows))
    return (f"the shell's own _dest_folds_vector/_classify_alias and "
            f"_fold_vector()/_classify_alias() agree on all {len(table)} "
            f"fixtures (root folds: {root_folds}; private/ forced {forced}; the "
            f"case-sensitive descendant measures folds={deep_folds}), covering "
            "the folding-ancestor and tracked-but-absent-non-ASCII arrangements")


def _scratch_repo_tracking_absent_entries(td, name, entries):
    """_scratch_repo_tracking_an_absent_alias() with the index entries named by
    the caller: each is written with `update-index --cacheinfo`, so no
    working-tree file for any of them ever exists and the on-disk walk has
    nothing to resolve.
    """
    repo = pathlib.Path(td) / name
    (repo / "private").mkdir(parents=True)
    for args in (["init", "-q", "."],
                 ["config", "core.precomposeUnicode", "false"],
                 ["config", "core.ignoreCase", "false"]):
        subprocess.run(["git", "-C", str(repo)] + args, capture_output=True, check=True)
    (repo / ".gitignore").write_text("private/\n")
    blob = subprocess.run(["git", "-C", str(repo), "hash-object", "-w", "--stdin"],
                          input="committed\n", capture_output=True, text=True,
                          check=True).stdout.strip()
    for entry in entries:
        subprocess.run(["git", "-C", str(repo), "update-index", "--add",
                        "--cacheinfo", f"100644,{blob},{entry}"],
                       capture_output=True, check=True)
        assert not os.path.lexists(str(repo / entry)), (
            f"the fixture wrote {entry!r}, which it is supposed to leave absent")
    return repo


@case
def case_case_folding_is_decided_per_component_and_not_path_wide():
    """ISSUE #231: a folding ANCESTOR used to make every component below it fold.

    THE DEFECT. _fs_folds_case() returns at the FIRST directory on the path that
    folds, and _alias_pathspec() then applies ':(icase)' to the WHOLE path --
    which is all a pathspec can express, because git applies the magic path-wide.
    So a case-insensitive volume mounted at `private/` turned the fold on for
    `private/sensitive/` as well, whatever THAT directory does.

    REPRODUCED FOR REAL, before the fix, on three nested mounts (a test may not
    leave a mount behind, so this is recorded rather than repeated here): a
    case-sensitive APFS image holding the worktree, a case-insensitive one
    mounted at <root>/private, a case-sensitive one at <root>/private/sensitive,
    and an index holding `private/sensitive/FOO` with no working-tree file --

        _root_folds_case(wt)                 -> False
        _dir_folds_case(private/)            -> True
        _dir_folds_case(private/sensitive/)  -> False
        _fs_folds_case(private/sensitive/foo)-> True   (the OR)
        ls-files ':(icase)./private/sensitive/foo' -> private/sensitive/FOO
        VERDICT -> REFUSED [tracked_path]

    and `private/sensitive/FOO` is a genuinely different file from
    `private/sensitive/foo` on that volume. A wrong refusal, not a hole -- which
    is why it shipped -- but the equivalence relation was wrong.

    WHAT THIS CASE DOES INSTEAD. The three per-directory answers are supplied
    directly, which is the same instrument
    case_the_case_measurement_follows_the_path_below_the_worktree_root uses for
    the root: what is under test is the guard's REACTION to a folding ancestor
    and a non-folding descendant, and the mounts proved that a real arrangement
    produces those answers. On the real mounts, after the fix, the same three
    fixtures gave ACCEPTED / REFUSED / ACCEPTED exactly as below.

    BOTH POSITIVE CONTROLS ARE IN THE SAME RUN, because a fix that refuses less
    has to be shown not to refuse less than it should:
      * the #232 submount bypass -- `private/household.yaml` against a tracked
        `private/HOUSEHOLD.yaml`, differing in a component whose own parent DOES
        fold -- must still be REFUSED;
      * an ordinary path with no aliased entry must still be ACCEPTED.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _scratch_repo_tracking_absent_entries(
            td, "per-component",
            ("private/HOUSEHOLD.yaml", "private/sensitive/FOO"))
        (repo / "private" / "sensitive").mkdir()
        (repo / "private" / "sensitive" / "Keep.txt").write_text("measurable\n")

        # The arrangement: root case-sensitive, private/ folding, and the volume
        # mounted at private/sensitive/ case-sensitive.
        arrangement = {str(repo / "private"): True,
                       str(repo / "private" / "sensitive"): False}
        real_root, real_dir = PE._root_folds_case, PE._dir_folds_case
        PE._root_folds_case = lambda worktree: False
        PE._dir_folds_case = lambda d: arrangement.get(str(d), real_dir(d))
        try:
            assert PE._fold_vector(str(repo), "private/sensitive/foo") == \
                (False, True, False), PE._fold_vector(str(repo), "private/sensitive/foo")
            # The premise: git still matches the entry path-wide, so the filter
            # is the only thing that can be doing the work below.
            overrides = PE._alias_overrides(PE._destination_overrides(str(repo)))
            matched = PE._git(
                ["ls-files", "--", PE._alias_pathspec("private/sensitive/foo", True)],
                str(repo), None, overrides).stdout.strip()
            assert matched == "private/sensitive/FOO", (
                "the path-wide pathspec no longer matches the entry, so this case "
                f"is not exercising the filter: {matched!r}")
            assert PE._fs_folds_case(str(repo), "private/sensitive/foo") is True, (
                "the OR along the path no longer says 'folds', so the ':(icase)' "
                "this filter exists to narrow is not being applied at all")

            # THE FIX: a component whose own parent does not fold is not folded.
            try:
                PE._require_uncommittable(str(repo), "private/sensitive/foo")
            except PE.DestinationRefused as e:
                raise AssertionError(
                    "private/sensitive/foo was REFUSED on a destination whose "
                    "private/sensitive/ does NOT fold case: the index holds "
                    "private/sensitive/FOO, which is a different file there, and "
                    f"only a folding ANCESTOR says otherwise ({e.reason}: "
                    f"{e.detail[:200]})")

            # POSITIVE CONTROL 1 -- the #232 submount bypass still refuses. Same
            # repository, same run, same forced arrangement: the difference is
            # that `household.yaml`'s parent is the folding private/.
            try:
                PE._require_uncommittable(str(repo), "private/household.yaml")
            except PE.DestinationRefused as e:
                assert e.reason == "tracked_path", e.reason
                assert "HOUSEHOLD" in e.detail, e.detail
            else:
                raise AssertionError(
                    "the per-component filter dropped a real alias: "
                    "private/household.yaml differs from the tracked "
                    "private/HOUSEHOLD.yaml in a component whose own parent "
                    "directory folds, and the write lands on the committed file")

            # POSITIVE CONTROL 2 -- an ordinary path with nothing aliased.
            try:
                PE._require_uncommittable(str(repo), "private/verify")
            except PE.DestinationRefused as e:
                raise AssertionError(
                    f"an ordinary path was refused ({e.reason}): {e.detail[:200]}")
        finally:
            PE._root_folds_case, PE._dir_folds_case = real_root, real_dir
    return ("a tracked entry differing only in case in a component whose own "
            "parent does NOT fold is no longer treated as an alias, while the "
            "same run still refuses one whose parent DOES fold and still accepts "
            "an ordinary path")


@case
def case_a_tracked_but_absent_non_ascii_case_alias_is_refused():
    """ISSUE #230: the combination both alias probes missed.

    An index entry that is tracked, has NO working-tree file, and differs from
    the path only in NON-ASCII case is invisible to both:

      * ':(icase)' is byte-oriented, so it folds ASCII case pairs and no others;
      * the on-disk walk resolves a path only as far as it EXISTS, and a leaf
        that is not there has nothing to resolve.

    REPRODUCED FIRST, and the end state recorded, on macOS 15 (APFS
    case-insensitive, git 2.50.1) with an index holding `private/HOUSEHÖLD.yaml`
    written by `update-index --cacheinfo`:

        guard verdict for private/househöld.yaml  ->  ACCEPTED
        (the copy runs)
        git status --porcelain  ->  AM "private/HOUSEH\\303\\226LD.yaml"
        git diff --cached       ->  the private bytes, under the tracked name

    THE FIX IS NOT A THIRD PROBE OF THE SAME KIND. There is no write-free way to
    ask a filesystem whether it would collide two names that are BOTH absent, so
    the question is put to the side that does hold something -- the index is
    enumerated and each entry compared against the candidate component by
    component, under the generated fold and the per-component fold vector.

    MEASURED ON BOTH KINDS OF MACHINE, not skipped on one. The two measurements
    are FORCED here, with the instruments the neighbouring cases use, so what is
    asserted is the guard's reaction to "this directory folds" rather than the
    filesystem this suite happens to run on. The reproduction above says a real
    folding volume gives those answers.

    THE POSITIVE CONTROLS ARE IN THE SAME RUN: the ASCII alias must still be
    refused (it is the probe this one does not replace), and an ordinary path in
    the same repository must still be accepted.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _scratch_repo_tracking_absent_entries(
            td, "wide-absent",
            ("private/HOUSEHÖLD.yaml", "private/HOUSEHOLD.yaml"))
        how_root = _make_case_folding(repo)
        how_dir = _make_directory_case_folding(repo / "private")
        folds = PE._fold_vector(str(repo), "private/househöld.yaml")
        assert folds == (True, True), (
            f"the fold measurement was not forced ({how_root}; {how_dir}): {folds}")

        # THE REPRODUCTION, taken before the guard is asked, in this fixture.
        overrides = PE._alias_overrides(PE._destination_overrides(str(repo)))
        byte_fold = PE._git(
            ["ls-files", "--", PE._alias_pathspec("private/househöld.yaml", True)],
            str(repo), None, overrides).stdout.strip()
        assert not byte_fold, (
            "':(icase)' now folds non-ASCII case on this git, so issue #230's "
            f"premise no longer holds: {byte_fold!r}")
        walked = PE._ondisk_relpath(str(repo), "private/househöld.yaml")
        assert walked == "private/househöld.yaml", (
            f"the walk resolved an absent leaf to {walked!r}; if it can do that, "
            "the claim above needs re-measuring")

        try:
            PE._require_uncommittable(str(repo), "private/househöld.yaml")
        except PE.DestinationRefused as e:
            assert e.reason == "tracked_path", (
                f"the write lands on a COMMITTED file and the guard said "
                f"{e.reason!r}: {e.detail[:200]}")
            assert "HOUSEH" in e.detail, (
                f"the refusal does not name the committed spelling: {e.detail}")
        else:
            raise AssertionError(
                "private/househöld.yaml was ACCEPTED in a repository whose index "
                "holds private/HOUSEHÖLD.yaml with no working-tree file, on a "
                "destination measured to fold case -- 'git add -A' then stages "
                "the private bytes under the committed name")

        # POSITIVE CONTROL 1: the ASCII alias, which ':(icase)' does see, is
        # still refused -- the enumeration did not replace the probe it joins.
        try:
            PE._require_uncommittable(str(repo), "private/household.yaml")
        except PE.DestinationRefused as e:
            assert e.reason == "tracked_path", e.reason
        else:
            raise AssertionError("#204's ASCII case stopped being refused")

        # POSITIVE CONTROL 2: an ordinary path in the same repository, whose
        # index holds two near-miss entries, is still accepted.
        try:
            PE._require_uncommittable(str(repo), "private/verify")
        except PE.DestinationRefused as e:
            raise AssertionError(
                f"an ordinary path was refused ({e.reason}): {e.detail[:200]}")

        # AND THE NEAR-TWIN THAT IS NOT A CASE PAIR: 'í' and 'å' differ in a bit
        # the fold does not touch, so a destination tracking one must not refuse
        # the other. The over-refusal this mechanism could cause, measured.
        twin = _scratch_repo_tracking_absent_entries(
            td, "near-twin", ("private/bílls.csv",))
        _make_case_folding(twin)
        _make_directory_case_folding(twin / "private")
        try:
            PE._require_uncommittable(str(twin), "private/bålls.csv")
        except PE.DestinationRefused as e:
            raise AssertionError(
                "the generated fold treated two names that are not a case pair as one "
                f"file, and refused a correct destination ({e.reason}): "
                f"{e.detail[:200]}")
    return ("a tracked-but-absent index entry differing only in NON-ASCII case "
            "is refused as tracked_path where ':(icase)' finds nothing and the "
            "on-disk walk has nothing to resolve; the ASCII alias still refuses, "
            "and neither an ordinary path nor a non-ASCII near-twin does")


# The five blocks a filename realistically uses, which is the population the
# miss below is counted over. Latin-1 Supplement, Latin Extended-A, Latin
# Extended-B, Greek and Cyrillic -- named here rather than inline so the number
# in the failure message is attached to the set it was measured on.
FILENAME_CASE_BLOCKS = ((0x00C0, 0x00FF), (0x0100, 0x017F), (0x0180, 0x024F),
                        (0x0370, 0x03FF), (0x0400, 0x04FF))


@case
def case_the_case_fold_table_is_generated_from_pythons_own_fold():
    """ISSUE #233: the fold both implementations use is GENERATED, the two
    copies of it are the same text, and it covers the domain it says it does.

    THE DEFECT THIS PINS. The table this replaces was three byte ranges -- A-Z,
    \\200-\\237 and \\300-\\337, each with 0x20 set -- and was documented as a
    deliberate SUPERSET that could only over-match, so its residue was called
    fail-closed. Both halves were false. It folded a pair only where the UTF-8
    differs in the 0x20 bit of the FINAL byte, so a case pair that crosses a lead
    byte did not fold at all: of the cased pairs in FILENAME_CASE_BLOCKS it
    folded 61 and MISSED 319, all of Latin Extended-A and -B among them. An
    unfolded pair is an alias the guard does not see, so that residue admitted
    writes -- fail-OPEN. This case re-counts the miss against the OLD table and
    asserts the new one does not have it.

    WHAT IS ASSERTED, in one place because these are one property:

      1. the committed table COVERS what str.casefold() generates on the
         running interpreter -- a superset, not an equality, and why is below
      2. stage-private-data.sh's _CASE_FOLD_SED literal is byte-identical to
         private_egress.CASE_FOLD_SED, and both files record the same pinned
         Unicode version. This is the anti-drift binding: the two
         implementations cannot fold differently while one text is both
      3. the two implementations agree over the WHOLE COMMITTED table, every
         pair of it, the shell's side run from the shell's own literal
      4. the structural properties the agreement rests on -- no escaping, no
         target that is also a source, no source that prefixes another -- which
         is what makes sed's rule-at-a-time pass and this module's single regex
         pass the same function
      5. the old table's 319-pair miss is gone, the casefold-only pairs issue
         #234 was filed for fold (3b), and the pairs APFS keeps apart stay apart
      6. every count the domain paragraphs state, in BOTH files, is the count
         this interpreter measures

    WHY 1 IS A SUPERSET AND NOT AN EQUALITY (issue #234). str.casefold() grows
    with the interpreter's Unicode version: 1490 pairs on 3.9 (Unicode 13),
    1530 on 3.12 (15), 1557 on 3.14 (16), all measured on this machine. Asserting the
    committed table EQUALS what the running interpreter generates asserts it
    against whichever python happens to run the suite -- the version of this
    case that did passed on the local 3.9 and failed on the 3.12 that CI pins,
    in the same commit. So the table is generated once under the newest
    interpreter available, the version it came from is recorded in both files,
    and what is asserted here is that it COVERS the running interpreter's fold.
    That is the fail-closed direction: a pair the table has and this python does
    not know is a later Unicode's case pair, whose cost is an over-refusal,
    while a pair this python knows and the table lacks is an alias nobody sees
    -- issue #230's own failure -- and that fails here, naming the pairs.

    A SUPERSET IS NOT A LICENCE FOR JUNK, so the extra pairs are checked too: a
    committed pair the running interpreter does not fold must have a source this
    interpreter does not ASSIGN (category Cn). A hand-added `s/x/y/g` between
    two ordinary letters fails on every interpreter, not just on one new enough
    to know better.

    THE NEGATIVE CONTROLS ARE IN THE SAME RUN, because a fold that joined
    everything would pass 1-3 and be useless: two unrelated accents must stay
    apart, and so must the pair the OLD table over-matched.
    """
    regen = ("Regenerate on the newest interpreter available: "
             "python3 analysis/private_egress.py --regenerate-case-fold")

    # 1. THE COMMITTED TABLE COVERS THIS INTERPRETER'S FOLD.
    running = PE.case_fold_pairs()
    committed = dict(PE.CASE_FOLD_PAIRS)
    unseen = [(a, b) for a, b in running if committed.get(a.encode()) != b.encode()]
    assert not unseen, (
        f"this interpreter's str.casefold() (Unicode {unicodedata.unidata_version}) "
        f"folds {len(unseen)} pair(s) the committed table (Unicode "
        f"{PE.CASE_FOLD_UNICODE}, {len(PE.CASE_FOLD_PAIRS)} pairs) does not: "
        f"{unseen[:5]}. Every one is an alias no probe here can see, which is "
        f"issue #230 open over those names. " + regen)
    # ... and every pair it has BEYOND that is a later Unicode's, not junk.
    junk = [(a, b) for a, b in PE.CASE_FOLD_PAIRS
            if a.decode().casefold() != b.decode()
            and unicodedata.category(a.decode()) != "Cn"]
    assert not junk, (
        f"{len(junk)} committed pair(s) are neither this interpreter's own "
        f"str.casefold() nor a code point it leaves unassigned, so they were "
        f"not generated by any python's fold: {junk[:5]}")
    # ... and where the interpreter IS the pinned one, the table is exactly what
    # the generator writes, byte for byte. Nothing else re-runs the generator.
    if unicodedata.unidata_version == PE.CASE_FOLD_UNICODE:
        assert PE.case_fold_sed_script() == PE.CASE_FOLD_SED.rstrip("\n"), (
            f"this interpreter carries the pinned Unicode "
            f"{PE.CASE_FOLD_UNICODE}, and the committed table is not what the "
            f"generator produces from it. " + regen)

    # 2. ONE TEXT, TWO FILES -- and one pinned version in both.
    text = SCRIPT.read_text()
    shell = _CASEFOLD_SED.search(text)
    assert shell, (
        "stage-private-data.sh no longer carries a _CASE_FOLD_SED literal, so "
        "its fold is written down somewhere this suite cannot compare")
    assert shell.group(1) == PE.CASE_FOLD_SED.rstrip("\n"), (
        "stage-private-data.sh's fold table has drifted from private_egress.py's. "
        + regen)
    stamped = re.search(r"^# generated from python's str\.casefold\(\) under "
                        r"Unicode (\S+)$", text, re.M)
    assert stamped, (
        "stage-private-data.sh's generated block no longer records the Unicode "
        "version its table came from, so a reader of the shell script cannot "
        "tell which domain it carries. " + regen)
    assert stamped.group(1) == PE.CASE_FOLD_UNICODE, (
        f"the two copies name different pinned versions: the shell says "
        f"{stamped.group(1)}, private_egress.py says {PE.CASE_FOLD_UNICODE}. "
        "One of them was regenerated alone. " + regen)
    assert re.fullmatch(r"\d+\.\d+\.\d+", PE.CASE_FOLD_UNICODE), (
        f"CASE_FOLD_UNICODE is {PE.CASE_FOLD_UNICODE!r}, which is not a Unicode "
        "version -- it is written by the generator and should never be typed")

    # 4. THE STRUCTURAL PROPERTIES, re-checked through the generator's own gate,
    # on the COMMITTED table as well as on this interpreter's domain. The
    # committed one is what both implementations actually run.
    PE._check_case_fold_pairs(running)
    pairs = [(a.decode(), b.decode()) for a, b in PE.CASE_FOLD_PAIRS]
    PE._check_case_fold_pairs(pairs)
    assert len(pairs) >= len(running), (
        f"the committed table parses to {len(pairs)} pairs and this "
        f"interpreter's domain has {len(running)}")

    # 3. THE WHOLE COMMITTED TABLE, both implementations. The shell's side is
    # run in ONE sed pass over every source rather than one fork per pair: the
    # per-call wrapper is exercised separately just below, and this half is
    # about the table. Sources are fed one per line because that is the only
    # separator a name cannot contain that sed also splits on.
    sources = [a for a, _ in pairs]
    batched = subprocess.run(
        ["/bin/bash", "-c", f"_CASE_FOLD_SED='\n{shell.group(1)}\n'\n"
                            'LC_ALL=C sed -e "$_CASE_FOLD_SED"'],
        input="\n".join(sources), capture_output=True, text=True)
    assert batched.returncode == 0, (
        f"the shell fold exited {batched.returncode}: {batched.stderr[-400:]!r}")
    got = batched.stdout.split("\n")
    want = [b for _, b in pairs]
    disagree = [(s, g, w) for s, g, w in zip(sources, got, want) if g != w]
    assert len(got) == len(want) and not disagree, (
        f"the shell fold and the committed table disagree on {len(disagree)} of "
        f"{len(sources)} pairs (first: {disagree[:3]})")
    py_bad = [s for s, w in zip(sources, want)
              if PE._case_fold(s) != w.encode()]
    assert not py_bad, (
        f"_case_fold() and the committed table disagree on {len(py_bad)} pairs: "
        f"{py_bad[:5]}")
    # ... and the applied fold really is str.casefold() over the part of the
    # table this interpreter can speak for, which is what the table claims to be.
    fold_bad = [a for a, b in running if PE._case_fold(a) != b.encode()]
    assert not fold_bad, (
        f"_case_fold() and str.casefold() disagree on {len(fold_bad)} of this "
        f"interpreter's own pairs: {fold_bad[:5]}")

    # 3b. THE CASEFOLD-ONLY CODE POINTS (issue #234), derived here BY RULE and
    # not read off any table: every code point whose str.casefold() is neither
    # itself nor its str.lower(). A table generated from str.lower() folds none
    # of them, the filesystem folds all of them (measured on APFS, every pair),
    # so this is the fail-open residue the issue names -- and its count is
    # whatever THIS interpreter's Unicode says, not a number remembered from
    # another one. Both implementations must map each to its full casefold:
    # the shell from its own literal, python through _case_fold().
    casefold_only = [(chr(cp), chr(cp).casefold()) for cp in range(sys.maxunicode + 1)
                     if chr(cp).casefold() not in (chr(cp), chr(cp).lower())]
    assert casefold_only, "no code point casefolds differently from str.lower()"
    cf_sources = [a for a, _ in casefold_only]
    cf_batched = subprocess.run(
        ["/bin/bash", "-c", f"_CASE_FOLD_SED='\n{shell.group(1)}\n'\n"
                            'LC_ALL=C sed -e "$_CASE_FOLD_SED"'],
        input="\n".join(cf_sources), capture_output=True, text=True)
    assert cf_batched.returncode == 0, (
        f"the shell fold exited {cf_batched.returncode}: {cf_batched.stderr[-400:]!r}")
    cf_got = cf_batched.stdout.split("\n")
    cf_shell_bad = [(a, g) for (a, b), g in zip(casefold_only, cf_got) if g != b]
    cf_py_bad = [a for a, b in casefold_only if PE._case_fold(a) != b.encode()]
    assert len(cf_got) == len(casefold_only) and not cf_shell_bad and not cf_py_bad, (
        f"of the {len(casefold_only)} code points this interpreter (Unicode "
        f"{unicodedata.unidata_version}) casefolds differently from str.lower(), "
        f"the shell leaves {len(cf_shell_bad)} unjoined and python leaves "
        f"{len(cf_py_bad)} unjoined (first: {cf_shell_bad[:3]} / {cf_py_bad[:3]}). "
        "Each is an alias the filesystem sees and the guard does not -- issue "
        "#234, fail-open. " + regen)

    # AND THE PER-CALL WRAPPER, on names rather than bare code points, so the
    # trailing '.' and the printf/pipe shape are compared too.
    fn = _CASEFOLD_FN.search(text)
    assert fn, "stage-private-data.sh no longer defines _case_fold"
    harness = (f"_CASE_FOLD_SED='\n{shell.group(1)}\n'\n"
               f"_case_fold() {{\n{fn.group(1)}\n}}\n_case_fold \"$1\"\n")
    names = ["private", "household.yaml", "РИСК.yaml", "риск.yaml",
             "HOUSEHÖLD.yaml", "BÍLLS.csv", "bålls.csv", "Ｈｏｕｓｅ", "Ⱥ", "K",
             "𐐀eseret", "ᏣᎳᏆ", "ꭰꭱ", "Ἀλφα", "ĀĂĄĆ", "İ", "ς", "‐", "‰",
             "straße", "µdata.yaml", "ſ", "ﬁle", "ΐ", "ŉ", "ᾈ",
             "a b\tc", "dots...", "1-raw-data"]
    for name in names:
        r = subprocess.run(["/bin/bash", "-c", harness, "bash", name],
                           capture_output=True)
        assert r.returncode == 0, (
            f"the shell _case_fold exited {r.returncode} on {name!r}: "
            f"{r.stderr[-300:]!r}")
        assert r.stdout == PE._case_fold(name) + b".", (
            f"the two _case_fold implementations disagree on {name!r}: "
            f"shell={r.stdout!r} python={PE._case_fold(name) + b'.'!r}")

    # 5a. THE OLD TABLE'S MISS, re-counted here so the number in the docstring
    # is measured rather than remembered. The old map, spelled out.
    old = bytes.maketrans(
        bytes(range(0x41, 0x5B)) + bytes(range(0x80, 0xA0)) + bytes(range(0xC0, 0xE0)),
        bytes(range(0x61, 0x7B)) + bytes(range(0xA0, 0xC0)) + bytes(range(0xE0, 0x100)))
    old_folded = old_missed = 0
    for low, high in FILENAME_CASE_BLOCKS:
        for cp in range(low, high + 1):
            up = chr(cp)
            lo = up.lower()
            if lo == up or len(lo) != 1:
                continue
            if up.encode().translate(old) == lo.encode().translate(old):
                old_folded += 1
            else:
                old_missed += 1
    assert (old_folded, old_missed) == (61, 319), (
        f"the retired byte map folds {old_folded} and misses {old_missed} of the "
        "cased pairs in FILENAME_CASE_BLOCKS, not 61 and 319 -- the defect this "
        "case pins is not the one being measured")
    still_missed = [chr(cp) for low, high in FILENAME_CASE_BLOCKS
                    for cp in range(low, high + 1)
                    if chr(cp).lower() != chr(cp) and len(chr(cp).lower()) == 1
                    and PE._case_fold(chr(cp)) != PE._case_fold(chr(cp).lower())]
    assert not still_missed, (
        f"{len(still_missed)} cased pairs in the blocks a filename uses are still "
        f"unfolded, so issue #230 is still open over them: {still_missed[:8]}")

    # 5b. THE PAIRS ISSUE #234 WAS FILED FOR NOW FOLD -- every one measured to
    # be one file on APFS -- and the pairs APFS keeps apart stay apart. A
    # domain statement that is wrong in either direction is the defect itself.
    for label, a, b in (("full casefold, final sigma", "ς", "σ"),
                        ("full casefold, long s", "ſ", "s"),
                        ("full casefold, micro sign", "µ", "μ"),
                        ("length-changing casefold, sharp s", "ß", "ss"),
                        ("length-changing casefold, U+0130", "İ", "i\u0307"),
                        ("Cherokee, folded toward the capital", "ꭰ", "Ꭰ")):
        assert PE._case_fold(a) == PE._case_fold(b), (
            f"{label} does not fold; the filesystem joins the pair and the guard "
            "does not see it (issue #234, fail-open)")
    for label, a, b in (("dotted capital I against plain i", "İ", "i"),
                        ("dotless i against plain i", "ı", "i")):
        assert PE._case_fold(a) != PE._case_fold(b), (
            f"{label} folds; APFS keeps the two apart (measured), so joining "
            "them is an over-refusal")

    # 6. EVERY COUNT THE DOMAIN PARAGRAPHS STATE, IN BOTH FILES, MEASURED HERE.
    # A stated number that is only ever restated goes stale: the residue
    # paragraph this replaces said 194 casefold-only code points where the
    # interpreters measured 297, and 297 itself counted 86 Cherokee capitals the
    # table already joined from the other side (issue #234). So the counts that
    # remain are asserted against this interpreter rather than trusted: the
    # table size the paragraphs state for THIS interpreter's Unicode, and the
    # number of length-changing pairs in the committed table.
    # Both haystacks are PROSE, wrapped at whatever column the comment block
    # uses, so each is flattened onto one line first: a sentence that reads
    # correctly must not become uncheckable by moving a word to the next line.
    def flatten(prose):
        return re.sub(r"\n[ \t]*#?[ \t]*", " ", prose)

    module = flatten((ANALYSIS / "private_egress.py").read_text())
    flat_script = flatten(text)
    major = unicodedata.unidata_version.split(".")[0]
    stated = [
        ("length-changing pairs of the COMMITTED table, private_egress.py",
         module, r"DOES NOT PRESERVE BYTE LENGTH, for (\d+) of its pairs",
         sum(1 for a, b in pairs if len(a.encode()) != len(b.encode()))),
        # The residue the str.lower() table left, as the comment states it:
        # derived here per interpreter (3b's casefold_only), never literal.
        ("casefold-only code points, private_egress.py",
         module, r"differs from its lowercase: (\d+) under Unicode",
         len(casefold_only)),
        ("casefold-only code points folding to ONE code point, private_egress.py",
         module, r"of which (\d+) fold to one code point",
         sum(1 for _, b in casefold_only if len(b) == 1)),
        ("casefold-only code points folding to a SEQUENCE, private_egress.py",
         module, r"one code point and (\d+) to two or three",
         sum(1 for _, b in casefold_only if len(b) > 1)),
        ("Cherokee capitals str.lower() joined from the other side, private_egress.py",
         module, r"the other (\d+) are the Cherokee capitals",
         sum(1 for cp in range(sys.maxunicode + 1)
             if chr(cp).lower() != chr(cp) and chr(cp).casefold() == chr(cp))),
        ("issue #234's own count, private_egress.py",
         module, r"Issue #234 counted (\d+)",
         sum(1 for cp in range(sys.maxunicode + 1)
             if chr(cp).casefold() != chr(cp).lower())),
    ]
    for label, haystack in (("private_egress.py", module),
                            ("stage-private-data.sh", flat_script)):
        sizes = dict((v, int(n)) for n, v in re.findall(
            r"(\d+) pairs under Unicode (\d+)", haystack))
        sizes.update((v, int(n)) for n, v in re.findall(
            r"(\d+) under (\d+)", haystack))
        assert sizes, (
            f"{label} no longer states the table size per Unicode version in the "
            "form this case reads ('N pairs under Unicode V'), so the sizes and "
            "the generator can drift again")
        if major in sizes:
            stated.append((f"table size under Unicode {major}, {label}",
                           f"{sizes[major]} pairs under Unicode {major}",
                           r"(\d+) pairs under", len(running)))
    for label, haystack, pattern, measured in stated:
        found = re.search(pattern, haystack)
        assert found, (
            f"the {label} count is no longer stated in the form this case reads "
            f"({pattern!r}), so the paragraph and the code can drift again")
        assert int(found.group(1)) == measured, (
            f"the {label} count says {found.group(1)} and the measurement here "
            f"(Unicode {unicodedata.unidata_version}, committed table Unicode "
            f"{PE.CASE_FOLD_UNICODE}) gives {measured}. The residue is "
            f"fail-open, so a stated number that is too small is the defect "
            f"itself rather than a typo")

    # 6b. AND THE SHELL STATES THE LENGTH-CHANGING COUNT TWICE, so BOTH are
    # measured and the NUMBER of statements is pinned too.
    #
    # This is the one figure that went stale when the table was widened from
    # 1392 to 1459 pairs: 24 became 26, private_egress.py was updated and
    # stage-private-data.sh was not. The first repair pinned only the sentence
    # it had noticed -- the LC_ALL=C note -- while the contract paragraph nine
    # lines above kept saying 24 and the suite passed. Pinning one spelling of a
    # figure stated twice is not pinning the figure. Every occurrence is matched
    # here, and the COUNT of occurrences is asserted, so a third statement
    # cannot be added without being measured either.
    changing_n = sum(1 for a, b in pairs if len(a.encode()) != len(b.encode()))
    shell_counts = re.findall(
        r"(?:table has (\d+) pairs that do not|the (\d+) length-changing pairs)",
        flat_script)
    found = [int(a or b) for a, b in shell_counts]
    assert len(found) == 2, (
        f"stage-private-data.sh states the length-changing count {len(found)} "
        f"times, not the 2 this case knows about. A statement that was added or "
        f"reworded is a statement nothing measures -- which is exactly how the "
        f"24 survived the widening. Re-read the paragraphs around "
        f"_gate_skips_entry and pin every one of them.")
    assert all(n == changing_n for n in found), (
        f"stage-private-data.sh states the length-changing count as {found} and "
        f"the measurement here (committed table Unicode {PE.CASE_FOLD_UNICODE}) "
        f"gives {changing_n}. That count is the argument for a skip which drops "
        f"index entries before the classifier is forked for them, so a stale "
        f"one is a stale argument for a silent skip -- fail-open.")

    # 7. AND THE SHELL'S CHEAP GATE SURVIVED THE WIDENING. It skips index
    # entries before _classify_alias is forked for them, and one of its two
    # skips assumed the fold preserved BYTE LENGTH -- true of the retired byte
    # map, false of every length-changing pair here, and since issue #234 that
    # includes every rule that folds to a sequence. An unsound skip is silent: the shell drops an
    # entry python matches, on a fixture whose paths are ASCII it never fires,
    # and every fixture in this suite has ASCII paths. So it is asked directly,
    # about every length-changing pair the table actually has.
    gate = re.search(r"^_gate_skips_entry\(\) \{[^\n]*\n(.*?)\n\}$",
                     text, re.M | re.S)
    assert gate, (
        "stage-private-data.sh no longer defines _gate_skips_entry, so the skip "
        "that must not drop a length-changing fold match cannot be exercised")
    changing = [(a, b) for a, b in pairs
                if len(a.encode()) != len(b.encode())]
    assert changing, (
        "the table has no length-changing pair, so this check is vacuous -- and "
        "the shell's LENGTH skip could then be unconditional again")
    # THE PREMISE THE SKIP RESTS ON, stated in the shell's comment and asserted
    # here: no ASCII code point is the SOURCE of a rule whose target is not one
    # ASCII byte. ASCII appears as a TARGET (long s -> 's', KELVIN SIGN -> 'k',
    # sharp s -> 'ss'), and those sources carry a byte >= 0x80, which is the
    # other branch of the gate.
    ascii_sources = [(a, b) for a, b in pairs
                     if a.isascii() and (len(b.encode()) != 1 or not b.isascii())]
    assert not ascii_sources, (
        f"{len(ascii_sources)} ASCII source(s) fold to something other than one "
        f"ASCII byte: {ascii_sources[:5]}. The shell's LENGTH skip is sound only "
        "because an all-ASCII component folds to an all-ASCII component of its "
        "own length, and this breaks that")
    rows = ([(f"{b}rivate/x", f"{a}rivate/x", False) for a, b in changing]
            + [("private/household.yaml", "private/household.yaml", False),
               ("private/household.yaml", "private/HOUSEHOLD.yaml", False),
               ("private/x", "analysis/rates.py", True),
               ("private/x", "data/y", True),
               ("private/x", "README.md", True)])
    probe = (f"_gate_skips_entry() {{\n{gate.group(1)}\n}}\n"
             'while IFS=$\'\\t\' read -r rel entry; do\n'
             '  if _gate_skips_entry "$rel" "$entry"; then echo skip; '
             'else echo keep; fi\n'
             'done\n')
    # UNDER BOTH LOCALES, and that is the point rather than thoroughness.
    # ${#var} counts CHARACTERS in a UTF-8 locale and BYTES in C, and
    # _require_uncommittable sets neither, so a length skip can be sound in the
    # environment a test runs in and unsound in the one the staging runs in.
    # This suite's own environment is whichever the operator has.
    for locale in ("C", "en_US.UTF-8"):
        env = dict(os.environ, LC_ALL=locale)
        r = subprocess.run(["/bin/bash", "-c", probe], env=env,
                           input="".join(f"{rel}\t{entry}\n"
                                         for rel, entry, _ in rows),
                           capture_output=True, text=True)
        assert r.returncode == 0, (
            f"the gate probe exited {r.returncode} under LC_ALL={locale}: "
            f"{r.stderr[-400:]!r}")
        verdicts = r.stdout.split()
        assert len(verdicts) == len(rows), (
            f"the gate probe answered {len(verdicts)} of {len(rows)} rows under "
            f"LC_ALL={locale}")
        wrong = [(rel, entry, v) for (rel, entry, want), v in zip(rows, verdicts)
                 if (v == "skip") != want]
        assert not wrong, (
            f"the shell's cheap gate is wrong on {len(wrong)} rows under "
            f"LC_ALL={locale}: {wrong[:3]}. A 'skip' where the table expects "
            "'keep' drops an entry _classify_alias would have called a match, so "
            "the shell accepts what python refuses")
    # AND THE ROWS IT MUST NOT SKIP REALLY ARE MATCHES, or "do not skip" is
    # advice about nothing.
    for rel, entry, want in rows:
        if want or "/" not in entry:
            continue
        depth = len([p for p in rel.split("/") if p])
        assert PE._classify_alias(rel, entry, (True,) * depth) == "match", (
            f"{entry!r} is not a match for {rel!r}, so requiring the gate to "
            "keep it proves nothing")

    # THE NEGATIVE CONTROLS.
    assert PE._case_fold("bílls.csv") != PE._case_fold("bålls.csv"), (
        "'í' and 'å' are not a case pair and the fold joined them: it would "
        "refuse destinations that are genuinely different files")
    assert PE._case_fold("‐") != PE._case_fold("‰"), (
        "the pair the RETIRED byte map over-matched folds again; APFS keeps "
        "U+2010 and U+2030 apart, so joining them is an over-refusal")
    return (f"the case fold is generated from str.casefold(), pinned at Unicode "
            f"{PE.CASE_FOLD_UNICODE} ({len(pairs)} pairs) and covering all "
            f"{len(running)} this interpreter knows (Unicode "
            f"{unicodedata.unidata_version}), including the {len(casefold_only)} "
            f"code points str.lower() does not join; both copies are the same "
            f"text, the two implementations agree over the whole committed "
            f"table, every stated count is measured, and the retired byte map's "
            f"319-pair miss in the five blocks a filename uses is closed")


def _case_fold_fixture(td, name, break_end_marker=False):
    """A throwaway checkout holding the two files regenerate_case_fold() writes,
    each with a DELIBERATELY NARROW table -- one ASCII rule, a subset of every
    interpreter's str.casefold() -- so a regeneration here can only widen and the
    anti-narrowing refusal is not what fires. `break_end_marker` mangles the
    SHELL block, which is the second file the generator reaches.
    """
    begin, end = PE.CASE_FOLD_MARKERS
    root = pathlib.Path(td) / name
    (root / "analysis").mkdir(parents=True)
    module = root / "analysis" / "private_egress.py"
    script = root / "stage-private-data.sh"
    module.write_text(
        "# a header the generator must not touch\n"
        f"{begin}\n"
        'CASE_FOLD_UNICODE = "0.0.0"\n'
        'CASE_FOLD_SED = """\\\n'
        "s/A/a/g\n"
        '"""\n'
        f"{end}\n"
        "# a tail the generator must not touch\n")
    script.write_text(
        "#!/bin/bash\n"
        f"{begin}\n"
        "# generated from python's str.casefold() under Unicode 0.0.0\n"
        "_CASE_FOLD_SED='\n"
        "s/A/a/g\n"
        "'\n"
        + ("# --- END OF THE GENERATED CASE FOLD ---\n" if break_end_marker
           else f"{end}\n")
        + "# a tail the generator must not touch\n")
    os.chmod(str(script), 0o755)
    return root, module, script


@case
def case_regenerating_the_case_fold_writes_both_files_or_neither():
    """ISSUE #234: the one command whose purpose is keeping the two copies
    identical must not be able to leave them different.

    THE DEFECT THIS PINS. regenerate_case_fold() read, validated and overwrote
    each file inside ONE loop, private_egress.py first. A stage-private-data.sh
    whose markers were missing or mangled -- an edit in flight, a conflict left
    in the file, a truncation -- was therefore diagnosed AFTER the python half
    had already been rewritten, and the run ended with the two folds different,
    from the command that exists to keep them the same. The old shape is run
    below on the same fixture as a positive control, so "the new one leaves the
    first file alone" is measured against a shape that demonstrably does not.

    The other half is HOW each file lands. write_text() truncates the real file
    and writes into it, so an interruption leaves a source file that is neither
    version; the write now goes to a temporary in the same directory and lands
    with os.replace(). That is asserted through the inode, which changes on a
    replace and does not on a truncating write, and through the shell script's
    execute bit, which os.replace() takes from the temporary unless the mode is
    carried over -- the exact way an atomic write breaks a script.

    AND THEY ARE PUBLISHED AS A SET. Two replaces are two syscalls, so closing
    the validation half still left an exception on the SECOND replace -- a full
    disk, a permission change, a concurrent write -- leaving this file on the
    new table and the shell on the old, which is the same divergence by a later
    route. It is fail-open in the shell's direction, because the stale side
    folds fewer pairs and therefore sees fewer aliases. A file that has landed
    is now copied aside and restored if a later replace fails, so the pair
    advances or reverts together. Injected below on the second replace, with the
    retired two-bare-replaces shape run on the same injection as the positive
    control.

    STILL NOT CLAIMED: atomicity against a hard kill. SIGKILL between two
    syscalls cannot be caught, and what it leaves is the .bak beside the file as
    the recovery copy -- plus a guard case that fails while the two files record
    different Unicode versions, so the state is loud rather than silent.
    """
    begin, end = PE.CASE_FOLD_MARKERS
    with tempfile.TemporaryDirectory() as td:
        # THE POSITIVE CONTROL: the retired shape, on the broken fixture.
        root, module, script = _case_fold_fixture(td, "old-shape",
                                                  break_end_marker=True)
        before = (module.read_bytes(), script.read_bytes())
        body = PE.case_fold_sed_script()
        try:
            for path, opening, closing in (
                    (module, 'CASE_FOLD_SED = """\\', '"""'),
                    (script, "_CASE_FOLD_SED='", "'")):
                text = path.read_text()
                head, mark, rest = text.partition(begin + "\n")
                assert mark, "the fixture has no begin marker"
                _, mark, tail = rest.partition(end + "\n")
                assert mark, f"{path.name}: no end marker"
                block = f"{begin}\n{opening}\n{body}\n{closing}\n{end}\n"
                if head + block + tail != text:
                    path.write_text(head + block + tail)
        except AssertionError:
            pass
        assert module.read_bytes() != before[0] and script.read_bytes() == before[1], (
            "the retired read-validate-write-per-file shape did not diverge the "
            "two files on this fixture, so the fixture does not reproduce the "
            "defect and what the real generator does with it proves nothing")

        # THE ASSERTION: the same fixture, the real entry point.
        root, module, script = _case_fold_fixture(td, "refused",
                                                  break_end_marker=True)
        before = (module.read_bytes(), script.read_bytes())
        leftovers_before = sorted(p.name for p in root.rglob("*"))
        try:
            PE.regenerate_case_fold(root=root)
        except AssertionError as e:
            assert "end marker" in str(e) and "stage-private-data.sh" in str(e), (
                f"the refusal does not name the file and the fault: {e}")
            assert "nothing was written" in str(e), (
                f"the refusal does not say that nothing was written: {e}")
        else:
            raise AssertionError(
                "a block with no end marker was accepted, so the validation "
                "this case is about is not running at all")
        assert module.read_bytes() == before[0], (
            "private_egress.py was rewritten before stage-private-data.sh was "
            "validated: the two implementations are left carrying different "
            "folds by the command that exists to keep them identical")
        assert script.read_bytes() == before[1], (
            "the file whose markers are broken was written anyway")
        assert sorted(p.name for p in root.rglob("*")) == leftovers_before, (
            "a temporary file was left behind by the refused run")

        # THE OTHER TWO WAYS PHASE 1 CAN REFUSE, asked the same way, because a
        # refusal that writes half the pair is the same defect whichever check
        # raises it.
        root, module, script = _case_fold_fixture(td, "no-begin")
        module.write_text(module.read_text().replace(begin + "\n", ""))
        before = (module.read_bytes(), script.read_bytes())
        try:
            PE.regenerate_case_fold(root=root)
        except AssertionError as e:
            assert "no generated-case-fold block" in str(e), (
                f"a file with no BEGIN marker refused for another reason: {e}")
        else:
            raise AssertionError("a file with no BEGIN marker was accepted")
        assert (module.read_bytes(), script.read_bytes()) == before, (
            "a file was rewritten although the other one has no marked block")

        # NARROWING: a block joining two letters no python's str.casefold()
        # joins stands in for a table generated under a NEWER Unicode than the
        # interpreter now running. It must refuse rather than delete the pair --
        # the fold would silently stop seeing that alias, which is fail-open.
        # What is compared is the EQUIVALENCE, not the spelling of the rule:
        # `s/ǵ/Ǵ/g` written the other way round is the same fold and must not
        # count as a loss, since the casefold table legitimately reverses the
        # Cherokee pairs str.lower() wrote the other way.
        root, module, script = _case_fold_fixture(td, "narrowing")
        script.write_text(script.read_text().replace("s/A/a/g",
                                                     "s/A/a/g\ns/ǵ/ƀ/g"))
        before = (module.read_bytes(), script.read_bytes())
        try:
            PE.regenerate_case_fold(root=root)
        except AssertionError as e:
            assert "would drop" in str(e) and "fail-open" in str(e), (
                f"the narrowing refusal does not say what it refuses: {e}")
            assert "stage-private-data.sh" in str(e), (
                f"the narrowing refusal does not name the file: {e}")
        else:
            raise AssertionError(
                "a regeneration that would delete a pair the file already "
                "carries was accepted, so an older interpreter can narrow the "
                "table and the guard stops seeing those aliases")
        assert (module.read_bytes(), script.read_bytes()) == before, (
            "the python half was rewritten while the shell half was refused "
            "for narrowing")

        # A RULE WRITTEN THE OTHER WAY ROUND IS NOT A LOSS (issue #234). The
        # Cherokee pairs fold toward the capital under str.casefold() and toward
        # the small letter under str.lower(), so a table carrying one of them in
        # the direction this generator does NOT write is the same fold in a
        # different spelling. Comparing rule TEXT (`held - fresh`) refused that
        # as narrowing; what is compared is whether the two names still fold
        # together. The pair is taken from the generator's own output and
        # reversed, so the fixture is the opposite direction on any interpreter.
        cherokee = next((a, b) for a, b in PE.case_fold_pairs()
                        if 0x13A0 <= ord(a) <= 0x13F5 or 0xAB70 <= ord(a) <= 0xABBF)
        root, module, script = _case_fold_fixture(td, "reversed")
        for path in (module, script):
            path.write_text(path.read_text().replace(
                "s/A/a/g", f"s/A/a/g\ns/{cherokee[1]}/{cherokee[0]}/g"))
        try:
            moved = PE.regenerate_case_fold(root=root)
        except AssertionError as e:
            raise AssertionError(
                f"a table carrying {cherokee[1]!r} -> {cherokee[0]!r}, the same "
                f"fold as the generator's {cherokee[0]!r} -> {cherokee[1]!r} "
                f"written the other way round, was refused as narrowing: {e}")
        assert sorted(moved) == ["private_egress.py", "stage-private-data.sh"], (
            f"the reversed rule was accepted but the files were not rewritten: "
            f"{moved}")
        for path in (module, script):
            assert f"s/{cherokee[0]}/{cherokee[1]}/g" in path.read_text(), (
                f"{path.name} does not carry the pair in the generator's own "
                "direction after regeneration")

        # AND A FAILURE IN THE WRITE ITSELF, which is the phase that cannot be
        # validated away: the first file's directory is unwritable, so the
        # temporary cannot even be created.
        root, module, script = _case_fold_fixture(td, "unwritable")
        before = (module.read_bytes(), script.read_bytes())
        leftovers_before = sorted(p.name for p in root.rglob("*"))
        os.chmod(str(module.parent), 0o555)
        try:
            PE.regenerate_case_fold(root=root)
        except OSError:
            pass
        except AssertionError as e:
            raise AssertionError(f"refused before reaching the write: {e}")
        else:
            raise AssertionError(
                "a write into an unwritable directory reported success")
        finally:
            os.chmod(str(module.parent), 0o755)
        assert (module.read_bytes(), script.read_bytes()) == before, (
            "a file was changed by a run whose first write could not happen")
        assert sorted(p.name for p in root.rglob("*")) == leftovers_before, (
            "a temporary file was left behind by the failed write")

        # AND THE ACCEPTING HALF, or "it wrote nothing" is a guard that could be
        # passed by a function that never writes anything.
        root, module, script = _case_fold_fixture(td, "accepted")
        inodes = (module.stat().st_ino, script.stat().st_ino)
        leftovers_before = sorted(p.name for p in root.rglob("*"))
        moved = PE.regenerate_case_fold(root=root)
        assert sorted(moved) == ["private_egress.py", "stage-private-data.sh"], (
            f"the generator reported rewriting {moved}, not both files")
        version = unicodedata.unidata_version
        for path in (module, script):
            text = path.read_text()
            written = re.search(
                re.escape(begin) + r"\n(.*?)\n" + re.escape(end), text, re.S)
            assert written, (
                f"{path.name} no longer holds a marked block after regeneration")
            assert PE.case_fold_sed_script() in written.group(1), (
                f"{path.name}'s block is not the generated table")
            assert version in written.group(1), (
                f"{path.name} does not record the Unicode version it was "
                f"generated from ({version}), so the pinned domain is not "
                f"written down where a reader of that file can see it")
            assert text.startswith(("# a header", "#!/bin/bash")) and \
                text.endswith("# a tail the generator must not touch\n"), (
                f"{path.name}: the generator rewrote text outside its markers")
        assert (module.stat().st_ino, script.stat().st_ino) != inodes, (
            "the files were written in place rather than replaced, so an "
            "interrupted regeneration can leave a source file half-written")
        assert stat.S_IMODE(script.stat().st_mode) == 0o755, (
            "stage-private-data.sh came back without its execute bit: "
            "os.replace() gives the destination the temporary's mode")
        assert sorted(p.name for p in root.rglob("*")) == leftovers_before, (
            "a temporary file was left behind by the successful run")

        # AND A NO-OP RUN IS A NO-OP: running it twice must not report a change.
        assert PE.regenerate_case_fold(root=root) == [], (
            "a second regeneration rewrote files whose text had not moved")

        # AND A FAILURE ON THE SECOND REPLACE REVERTS THE FIRST. Validation is
        # not the only way the pair can split: publication is two syscalls.
        #
        # THE POSITIVE CONTROL FIRST -- the retired publication shape, two bare
        # replaces with nothing kept aside, under the same injection. If this
        # does not diverge the files, the injection is not reaching the write
        # and what the real generator does with it proves nothing.
        version = unicodedata.unidata_version
        root, module, script = _case_fold_fixture(td, "old-publish")
        before = (module.read_bytes(), script.read_bytes())
        body = PE.case_fold_sed_script()
        planned = []
        for path, opening, closing in (
                (module, f'CASE_FOLD_UNICODE = "{version}"\n'
                         'CASE_FOLD_SED = """\\', '"""'),
                (script, "# generated from python's str.casefold() under Unicode "
                         f"{version}\n_CASE_FOLD_SED='", "'")):
            text = path.read_text()
            head, _, rest = text.partition(begin + "\n")
            _, _, tail = rest.partition(end + "\n")
            planned.append(
                (path, head + f"{begin}\n{opening}\n{body}\n{closing}\n{end}\n" + tail))

        real_replace = os.replace
        calls = []

        def fail_on_second(src, dst):
            """os.replace that dies on its SECOND call: the shell script's."""
            calls.append(dst)
            if len(calls) == 2:
                raise OSError(28, "injected: no space left on device")
            return real_replace(src, dst)

        os.replace = fail_on_second
        try:
            for path, new in planned:
                tmp = path.with_name(path.name + ".tmp")
                tmp.write_text(new)
                os.chmod(str(tmp), os.stat(str(path)).st_mode & 0o7777)
                os.replace(str(tmp), str(path))
        except OSError:
            pass
        finally:
            os.replace = real_replace
        assert module.read_bytes() != before[0] and script.read_bytes() == before[1], (
            "the retired two-bare-replaces shape did not leave the two files on "
            "different tables under an injected failure on the second replace, "
            "so the injection is not reaching publication and the assertion "
            "below would pass for the wrong reason")

        # THE ASSERTION: the real entry point, same injection.
        root, module, script = _case_fold_fixture(td, "second-replace-fails")
        before = (module.read_bytes(), script.read_bytes())
        mode_before = stat.S_IMODE(script.stat().st_mode)
        leftovers_before = sorted(p.name for p in root.rglob("*"))
        calls = []
        os.replace = fail_on_second
        try:
            PE.regenerate_case_fold(root=root)
        except OSError as e:
            assert "injected" in str(e), (
                f"the run failed for a reason other than the injection: {e}")
        else:
            raise AssertionError(
                "a failing os.replace was reported as a successful "
                "regeneration, so the injection never fired")
        finally:
            os.replace = real_replace
        assert module.read_bytes() == before[0], (
            "private_egress.py kept its new table after the shell script's "
            "replace failed: the two implementations are left folding "
            "different sets of pairs, and the shell's is the narrower, "
            "fail-open one")
        assert script.read_bytes() == before[1], (
            "stage-private-data.sh moved despite its replace failing")
        assert len(calls) == 4, (
            f"publication made {len(calls)} replace calls, not the two writes "
            "plus two reverts this case is about -- the shape changed and the "
            "injection may no longer be hitting the second FILE. Both files are "
            "reverted, not just the one that landed: the backup is registered "
            "BEFORE its replace is attempted, so the file whose replace failed "
            "is restored too. That restore writes identical bytes -- a wasted "
            "syscall rather than a wrong one, and the price of not having a "
            "window where a landed file has no rollback record")
        assert stat.S_IMODE(script.stat().st_mode) == mode_before, (
            "the reverted files came back with a different mode")
        assert sorted(p.name for p in root.rglob("*")) == leftovers_before, (
            "the rolled-back run left a .tmp or .bak behind in a directory the "
            "guard walks")

        # AND WHEN THE ROLLBACK ITSELF CANNOT RUN. A revert is os.replace too,
        # so a read-only remount or a permission change can stop it. Failing
        # quietly there would leave a SPLIT table under a message about the
        # original error; failing on the first one would abandon the rest of
        # the set. The injection below fails the shell's replace (call 2) and
        # then the python file's REVERT (call 4), which is the ordering that
        # actually leaves the two implementations on different tables.
        root, module, script = _case_fold_fixture(td, "rollback-fails")
        before = (module.read_bytes(), script.read_bytes())
        calls = []

        def fail_on_second_and_fourth(src, dst):
            calls.append(dst)
            if len(calls) in (2, 4):
                raise OSError(30, "injected: read-only file system")
            return real_replace(src, dst)

        os.replace = fail_on_second_and_fourth
        try:
            PE.regenerate_case_fold(root=root)
        except AssertionError as e:
            assert "rollback could not put" in str(e), (
                f"a failed rollback did not report itself as one: {e}")
            assert "private_egress.py" in str(e), (
                f"the failed rollback does not name the file it could not "
                f"restore: {e}")
            assert "fail-open" in str(e), (
                f"the failed rollback does not say which direction the split "
                f"errs in, which is the only thing that tells the operator how "
                f"urgent it is: {e}")
            assert "injected" in str(e), (
                f"the rollback failure MASKED the original error instead of "
                f"carrying it: {e}")
        except OSError as e:
            raise AssertionError(
                f"the rollback failure was reported as a plain OSError, so the "
                f"operator is told about the symptom and not the split: {e}")
        else:
            raise AssertionError(
                "a regeneration whose rollback could not run reported success")
        finally:
            os.replace = real_replace
        assert len(calls) == 4, (
            f"the rollback made {len(calls)} calls, so the second revert was "
            "abandoned after the first one failed -- every restore must be "
            "attempted independently")
        # The recovery copy must SURVIVE. It is the only remaining record of
        # what the file held before the run.
        baks = sorted(p.name for p in root.rglob("*.bak*"))
        assert baks, (
            "the run whose rollback failed deleted its .bak files, so the "
            "state it left behind is not recoverable from the tree")
        assert script.read_bytes() == before[1], (
            "stage-private-data.sh moved despite its replace failing")

        # AND A LEFTOVER RECOVERY COPY BLOCKS THE NEXT RUN rather than being
        # silently overwritten -- that copy is evidence, and the second run
        # would otherwise destroy it while reporting success.
        os.replace = real_replace
        try:
            PE.regenerate_case_fold(root=root)
        except AssertionError as e:
            assert "recovery copy" in str(e) and "Nothing was written" in str(e), (
                f"a leftover .bak did not stop the next run for that reason: {e}")
        else:
            raise AssertionError(
                "a regeneration ran straight over the recovery copy left by an "
                "interrupted one, which is how the interrupted state stops "
                "being recoverable")
    return ("a malformed second block leaves the first file byte-identical (the "
            "retired shape rewrote it), so do a missing begin marker, a block "
            "this interpreter would narrow (while a rule written the other way "
            "round is accepted as the same fold), and a write that cannot happen; a "
            "failure on the SECOND replace reverts the first file rather than "
            "leaving the two on different tables (the retired publication shape "
            "diverges on the same injection); both files land by replace rather "
            "than truncation with the shell script's mode carried over, and a "
            "repeated run writes nothing")


@case
def case_a_tracked_but_absent_cyrillic_case_alias_is_refused():
    """ISSUE #233's end-to-end pin: the exact pair the retired byte map missed.

    `private/РИСК.yaml` in the index with no working-tree file, and a candidate
    `private/риск.yaml`. Every write-free oracle answers ENOENT for both
    spellings, ':(icase)' folds ASCII only, and the retired byte map did not
    fold Cyrillic Р (d0 a0) to р (d1 80) because the pair crosses the lead byte
    -- so all three questions came back empty and the guard ACCEPTED. On this
    checkout's APFS volume the two names are ONE FILE, measured: writing one and
    stat'ing the other returns the same st_dev and st_ino.

    Kept separate from case_a_tracked_but_absent_non_ascii_case_alias_is_refused
    on purpose. That one's fixture uses 'Ö'/'ö', which the retired map DID fold,
    so it passed throughout the period this hole was open. A pair that crosses
    the lead byte is what tells the two tables apart.

    THE POSITIVE CONTROLS ARE IN THE SAME RUN: an ordinary path in the same
    repository must still be accepted, and a Cyrillic name that is NOT a case
    pair of the candidate must not be refused -- the over-refusal a wider fold
    risks, measured rather than argued.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _scratch_repo_tracking_absent_entries(
            td, "cyrillic-absent", ("private/РИСК.yaml",))
        how_root = _make_case_folding(repo)
        how_dir = _make_directory_case_folding(repo / "private")
        folds = PE._fold_vector(str(repo), "private/риск.yaml")
        assert folds == (True, True), (
            f"the fold measurement was not forced ({how_root}; {how_dir}): {folds}")

        # THE REPRODUCTION, taken before the guard is asked. Both other probes
        # must still come back empty, or this fixture is testing something else.
        overrides = PE._alias_overrides(PE._destination_overrides(str(repo)))
        pathspec = PE._git(
            ["ls-files", "--", PE._alias_pathspec("private/риск.yaml", True)],
            str(repo), None, overrides).stdout.strip()
        assert not pathspec, (
            "':(icase)' now folds Cyrillic on this git, so this fixture no "
            f"longer reproduces the hole: {pathspec!r}")
        walked = PE._ondisk_relpath(str(repo), "private/риск.yaml")
        assert walked == "private/риск.yaml", (
            f"the walk resolved an absent leaf to {walked!r}, which it cannot do "
            "for a name that is not on disk")

        try:
            PE._require_uncommittable(str(repo), "private/риск.yaml")
        except PE.DestinationRefused as e:
            assert e.reason == "tracked_path", (
                f"the write lands on a COMMITTED file and the guard said "
                f"{e.reason!r}: {e.detail[:200]}")
            assert "РИСК" in e.detail, (
                f"the refusal does not name the committed spelling: {e.detail}")
        else:
            raise AssertionError(
                "private/риск.yaml was ACCEPTED in a repository whose index "
                "holds private/РИСК.yaml with no working-tree file, on a "
                "destination measured to fold case -- this is issue #230 still "
                "open for every case pair that crosses a UTF-8 lead byte")

        # POSITIVE CONTROL 1: an ordinary path is still accepted.
        try:
            PE._require_uncommittable(str(repo), "private/verify")
        except PE.DestinationRefused as e:
            raise AssertionError(
                f"an ordinary path was refused ({e.reason}): {e.detail[:200]}")

        # POSITIVE CONTROL 2: THE OVER-REFUSAL THE WIDENING RISKS. 'РИСК' and
        # 'ПИСК' differ in a letter, not in case, and the widened fold must not
        # join them.
        try:
            PE._require_uncommittable(str(repo), "private/писк.yaml")
        except PE.DestinationRefused as e:
            raise AssertionError(
                "the widened fold treated two Cyrillic names that are not a case "
                f"pair as one file, and refused a correct destination "
                f"({e.reason}): {e.detail[:200]}")
    return ("a tracked-but-absent Cyrillic case alias -- the shape the retired "
            "byte map missed because the pair crosses a UTF-8 lead byte -- is "
            "refused as tracked_path, while an ordinary path and a Cyrillic "
            "near-twin are still accepted")


@case
def case_a_tracked_but_absent_full_casefold_alias_is_refused():
    """ISSUE #234's end-to-end pin: the pairs str.lower() does not join and the
    filesystem does.

    `private/µdata.yaml` (U+00B5 MICRO SIGN) in the index with no working-tree
    file, and a candidate `private/μdata.yaml` (U+03BC GREEK SMALL LETTER MU).
    Neither is the other's lowercase, so a table generated from str.lower()
    folds them apart and every probe comes back empty: the guard ACCEPTED, and
    the write landed on the committed name. The same for `private/straße.csv`
    against `private/strasse.csv`, where the fold CHANGES THE LENGTH of the
    name -- the class the issue expected the substitution model could not
    carry. Both pairs are one file on this checkout's APFS volume, measured
    here rather than remembered, whenever this run is on a volume that folds
    case at all.

    THE POSITIVE CONTROLS ARE IN THE SAME RUN: an ordinary path must still be
    accepted, and so must two near-twins that are not fold pairs of anything
    tracked -- 'ν' for 'µ', and 'strase' for 'straße'.
    """
    pairs = (("private/µdata.yaml", "private/μdata.yaml", "µdata"),
             ("private/straße.csv", "private/strasse.csv", "straße"))
    with tempfile.TemporaryDirectory() as td:
        repo = _scratch_repo_tracking_absent_entries(
            td, "casefold-absent", tuple(tracked for tracked, _, _ in pairs))
        how_root = _make_case_folding(repo)
        how_dir = _make_directory_case_folding(repo / "private")

        # THE FILESYSTEM'S OWN ANSWER, where this run can take it: on a volume
        # that folds ASCII case natively (not the forced fixture), the two
        # spellings of each pair must be one file, or the refusal below is an
        # over-refusal and not the defect.
        probe = repo / "private" / "Probe"
        probe.write_text("")
        native = os.path.samefile(str(probe), str(repo / "private" / "probe")) \
            if os.path.exists(str(repo / "private" / "probe")) else False
        probe.unlink()
        measured = []
        for tracked, candidate, _ in pairs:
            if not native:
                measured.append(f"{tracked}: not measurable, this volume does "
                                "not fold case")
                continue
            written = repo / candidate
            written.write_text("")
            try:
                same = os.path.exists(str(repo / tracked)) and \
                    os.path.samefile(str(written), str(repo / tracked))
            finally:
                written.unlink()
            assert same, (
                f"this volume folds ASCII case but keeps {tracked!r} and "
                f"{candidate!r} apart, so refusing the pair would be an "
                "over-refusal, not the defect issue #234 names")
            measured.append(f"{tracked} and {candidate} are one file")

        for tracked, candidate, spelling in pairs:
            folds = PE._fold_vector(str(repo), candidate)
            assert folds == (True, True), (
                f"the fold measurement was not forced ({how_root}; {how_dir}): {folds}")
            # THE REPRODUCTION, taken before the guard is asked: both other
            # probes must still come back empty.
            overrides = PE._alias_overrides(PE._destination_overrides(str(repo)))
            pathspec = PE._git(
                ["ls-files", "--", PE._alias_pathspec(candidate, True)],
                str(repo), None, overrides).stdout.strip()
            assert not pathspec, (
                f"':(icase)' now folds {candidate!r} on this git, so this fixture "
                f"no longer reproduces the hole: {pathspec!r}")
            walked = PE._ondisk_relpath(str(repo), candidate)
            assert walked == candidate, (
                f"the walk resolved an absent leaf to {walked!r}, which it cannot "
                "do for a name that is not on disk")
            try:
                PE._require_uncommittable(str(repo), candidate)
            except PE.DestinationRefused as e:
                assert e.reason == "tracked_path", (
                    f"the write lands on a COMMITTED file and the guard said "
                    f"{e.reason!r}: {e.detail[:200]}")
                assert spelling in e.detail, (
                    f"the refusal does not name the committed spelling: {e.detail}")
            else:
                raise AssertionError(
                    f"{candidate} was ACCEPTED in a repository whose index holds "
                    f"{tracked} with no working-tree file, on a destination "
                    "measured to fold case -- issue #234: the fold joins what "
                    "str.lower() joins and the filesystem joins what "
                    "str.casefold() joins")

        # POSITIVE CONTROL 1: an ordinary path is still accepted.
        try:
            PE._require_uncommittable(str(repo), "private/verify")
        except PE.DestinationRefused as e:
            raise AssertionError(
                f"an ordinary path was refused ({e.reason}): {e.detail[:200]}")
        # POSITIVE CONTROL 2: the over-refusal the widening risks. 'ν' is not a
        # fold of 'µ' and 'strase' is not a fold of 'straße'.
        for near in ("private/νdata.yaml", "private/strase.csv"):
            try:
                PE._require_uncommittable(str(repo), near)
            except PE.DestinationRefused as e:
                raise AssertionError(
                    f"the widened fold refused {near!r}, which is not a fold pair "
                    f"of anything tracked ({e.reason}): {e.detail[:200]}")
    return ("a tracked-but-absent MICRO SIGN / mu alias and a tracked-but-absent "
            "sharp-s / ss alias are refused as tracked_path, while an ordinary "
            "path and two near-twins are still accepted (" + "; ".join(measured) + ")")


@case
def case_a_case_aliased_tracked_path_is_refused_by_the_tracked_question():
    """ISSUE #204's headline, on the tracked question alone.

    The agreement table carries the end-to-end version through both public APIs
    and the real script; this one holds the literal question and the alias
    question side by side on ONE fixture, so what the second adds is visible
    rather than inferred -- and it carries the positive control the same run
    needs, an ordinary path in the same repository that is still accepted.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _alias_scratch_repo(td, "cased", "private/HOUSEHOLD.yaml")
        _make_case_folding(repo)
        # The LEAF's own directory has to fold too, not only the root: the fold
        # answer is per component now (issue #231), so an alias in private/ is a
        # match only where private/ folds. Free on a case-folding filesystem,
        # which is why forcing the root alone was enough here until CI ran it on
        # one where it is not. Planted away from HOUSEHOLD.yaml, whose alias is
        # the absent path under test.
        _make_directory_case_folding(repo / "private", avoid="HOUSEHOLD.yaml")

        # The literal question, asked exactly as it was before the fix: the
        # pathspec matches index entries by the bytes and this one does not.
        overrides = PE._destination_overrides(str(repo))
        literal = PE._git(["ls-files", "--", PE._pathspec("private/household.yaml")],
                          str(repo), None, overrides)
        assert literal.returncode == 0 and not literal.stdout.strip(), (
            "the literal pathspec found the aliased entry, so this fixture no "
            f"longer reproduces the defect: {literal.stdout!r}")

        try:
            PE._require_uncommittable(str(repo), "private/household.yaml")
        except PE.DestinationRefused as e:
            assert e.reason == "tracked_path", e.reason
            assert "HOUSEHOLD" in e.detail, (
                "the refusal does not name the committed spelling the write would "
                f"land on, so the operator cannot find it: {e.detail}")
        else:
            raise AssertionError(
                "private/household.yaml was accepted in a repository whose index "
                "holds private/HOUSEHOLD.yaml and whose filesystem resolves the "
                "two to one file -- the write lands on a committed file")

        # POSITIVE CONTROL, same repository, same run: a path with no aliased
        # entry must still be accepted, or the refusal above says nothing about
        # aliases and everything about the instrument.
        PE._require_uncommittable(str(repo), "private/verify")
    return ("a tracked path reachable only by case folding is refused as "
            "tracked_path, on a fixture where the literal pathspec finds "
            "nothing, and an ordinary path in the same repository is still "
            "accepted")


@case
def case_a_unicode_aliased_tracked_path_is_refused_where_git_precomposes():
    """The NFC/NFD half of issue #204.

    The fixture's index holds the PRECOMPOSED spelling and the guard is asked
    about the DECOMPOSED one. Where git was built to precompose -- which is the
    platform whose filesystem produces NFD names in the first place -- the two
    are one file and the guard must refuse; where it was not, they are two files
    and refusing would be wrong.

    So git's own capability is MEASURED first, in the same repository, and the
    verdict is required to match it. That is not a skip: both branches assert,
    and a git that precomposes while the guard accepts is a failure.
    """
    nfc = unicodedata.normalize("NFC", "private/houséhold.yaml")
    nfd = unicodedata.normalize("NFD", nfc)
    assert nfc != nfd, "this fixture's name has no decomposed form"
    with tempfile.TemporaryDirectory() as td:
        repo = _alias_scratch_repo(td, "unicoded", nfc)
        # What git itself does with the decomposed pathspec under the value the
        # alias probe forces. This is the instrument, and it is read before the
        # guard is asked so the branch below is not chosen by the guard's answer.
        probe = PE._git(["ls-files", "--", PE._pathspec(nfd)], str(repo), None,
                        PE._alias_overrides(PE._destination_overrides(str(repo))))
        precomposes = bool(probe.stdout.strip())

        verdict = None
        try:
            PE._require_uncommittable(str(repo), nfd)
        except PE.DestinationRefused as e:
            verdict = e.reason
        if precomposes:
            assert verdict == "tracked_path", (
                f"this git resolves the decomposed pathspec to the committed "
                f"entry ({probe.stdout.strip()!r}) and the guard said "
                f"{verdict!r} -- the write lands on a committed file")
        else:
            assert verdict is None, (
                f"this git does not precompose, so the two spellings are two "
                f"files here, and the guard refused anyway ({verdict!r}): a "
                "correct destination is being refused")
        # POSITIVE CONTROL either way: the literal question still finds the
        # entry under its own name, so the fixture really is committed.
        literal = PE._git(["ls-files", "--", PE._pathspec(nfc)], str(repo), None,
                          PE._destination_overrides(str(repo)))
        assert literal.stdout.strip(), (
            "the precomposed spelling is not in this fixture's index at all, so "
            "neither branch above proves anything")
    return ("the decomposed spelling of a committed path is refused as "
            f"tracked_path where this git precomposes (it does: {precomposes}) "
            "and accepted where it does not")


@case
def case_the_alias_probe_value_is_read_back_before_the_probe_is_believed():
    """isolation_unproven covers the ONE value this module forces against the
    destination's own statement of it.

    core.precomposeUnicode=true is put on the alias probe's command line only.
    Its readback therefore cannot ride on the proof of the adopted list -- that
    proof asks for the DESTINATION's value, and a git that dropped the alias -c
    would pass it while the alias question ran with the wrong matching. Modelled
    with a git that strips exactly that pair and passes everything else through.

    The destination states `false`, so the two values really differ; a
    destination already stating true could not tell the two proofs apart.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _alias_scratch_repo(td, "readback", "private/committed.yaml")
        pair = "=".join(PE.ALIAS_CONFIG_OVERRIDE[0])
        shim = _version_shim(td, "no-alias-c", hide_dash_c_pair=pair)

        # POSITIVE CONTROL FIRST: with the real git the proof passes, so the
        # refusal below is attributable to the dropped -c and not to the fixture.
        PE._require_isolation_proven(str(repo))
        with _environ(PATH=f"{shim}{os.pathsep}{os.environ['PATH']}"):
            try:
                PE._require_isolation_proven(str(repo))
            except PE.DestinationRefused as e:
                assert e.reason == "isolation_unproven", e.reason
                assert PE.ALIAS_CONFIG_OVERRIDE[0][0] in e.detail, (
                    f"the refusal does not name the key that did not apply: {e.detail}")
                assert "upgrade git" not in PE._alias_isolation_remedy(
                    PE.ALIAS_CONFIG_OVERRIDE[0][0]).split("--")[0].lower(), (
                    "the alias remedy leads with 'upgrade git' before saying what "
                    "the key is for")
                assert "destination" in PE._alias_isolation_remedy(
                    PE.ALIAS_CONFIG_OVERRIDE[0][0]), (
                    "the alias remedy does not say this value is forced AGAINST "
                    "the destination's own, so it reads like the adopted keys' "
                    "remedy, which sends the operator to the wrong file")
            else:
                raise AssertionError(
                    f"a git that drops '-c {pair}' proved the isolation anyway, so "
                    "the alias probe could run with the destination's matching and "
                    "nothing would notice")
    return (f"a git that silently drops '-c {pair}' is refused as "
            "isolation_unproven, and the same repository proves the isolation "
            "with the real git")


# ===========================================================================
# ISSUES #223 / #224 -- the on-disk spelling walk: every question asked about
# the path the write REACHES rather than the path the caller typed.
# ===========================================================================
_ONDISK_FN = re.compile(r"^_ondisk_spelling\(\) \{[^\n]*\n(.*?)\n\}$", re.M | re.S)

# A harness that runs the SHELL SCRIPT'S OWN _ondisk_spelling and nothing else:
# the function is lifted out of the file verbatim, given the two globals it
# reads and a _refuse that reports rather than writes. Lifting it -- rather than
# reimplementing what it "does" -- is the point: a test that paraphrased the
# walk would agree with a paraphrase of the python one and prove nothing about
# either file.
_ONDISK_HARNESS = """set -euo pipefail
DST=$1
DST_REAL=$1
_refuse() { printf 'REFUSED\\n' >&2; exit 3; }
_ondisk_spelling() {
%s
}
_ondisk_spelling "$2"
printf '%%s\\n' "$_ONDISK_REL"
"""


def _shell_ondisk(root, relpath):
    """('OK', resolved) or ('REFUSED', '') from the shell's own walk."""
    body = _ONDISK_FN.search(SCRIPT.read_text())
    assert body, ("stage-private-data.sh no longer defines _ondisk_spelling, so "
                  "its three questions are asked about the path that was typed "
                  "rather than the path a write reaches (issues #223, #224)")
    r = subprocess.run(["/bin/bash", "-c", _ONDISK_HARNESS % body.group(1),
                        "bash", str(root), relpath],
                       capture_output=True, text=True)
    if r.returncode == 3:
        return ("REFUSED", "")
    assert r.returncode == 0, (
        f"the shell walk exited {r.returncode} on {relpath!r}: {r.stderr[-400:]!r}")
    return ("OK", r.stdout.rstrip("\n"))


def _python_ondisk(root, relpath):
    try:
        return ("OK", PE._ondisk_relpath(str(root), relpath))
    except PE.DestinationRefused as e:
        assert e.reason == "spelling_unresolved", e.reason
        return ("REFUSED", "")


@case
def case_the_two_implementations_resolve_the_same_on_disk_spelling():
    """THE AGREEMENT TABLE FOR THIS CHANGE, and the one that carries the
    non-ASCII fixture.

    The destination table above compares the two implementations end to end, and
    it CANNOT carry #224's case: stage-private-data.sh declares three paths and
    all three are pure ASCII, so no non-ASCII alias of them exists to build. That
    is exactly how the shared bug survived an 18-row green table -- agreement on
    fixtures neither side can reach proves nothing. So the two walks are compared
    directly, on fixtures chosen for what the FILESYSTEM does rather than for
    what the script happens to name, with the shell's own function lifted out of
    the file rather than described.

    Every row is measured on both sides in the same run, and the expectation for
    the alias rows is taken from the filesystem itself: where it folds, the walk
    must return the OTHER spelling; where it does not, it must return the one it
    was given. Both branches assert -- a walk that renamed a component on a
    case-sensitive filesystem would be refusing correct destinations.

    THE INSTRUMENT HAS ITS OWN POSITIVE CONTROL: the unreadable-directory row
    must come back REFUSED from both sides on every filesystem, so a harness
    that silently ran nothing could not pass this case.
    """
    rows, bad = [], []
    with tempfile.TemporaryDirectory() as td:
        base = pathlib.Path(td)

        def fixture(name):
            d = base / name
            (d / "private").mkdir(parents=True)
            return d

        plain = fixture("plain")
        (plain / "private" / "1-raw-data").mkdir()
        ascii_alias = fixture("ascii-alias")
        (ascii_alias / "private" / "1-RAW-DATA").mkdir()
        wide_alias = fixture("nonascii-alias")
        (wide_alias / "private" / "VÉRIFY").mkdir()
        nfd = fixture("composition")
        (nfd / "private" / unicodedata.normalize("NFC", "houséhold.yaml")).write_text("x\n")
        nondir = fixture("non-directory")
        (nondir / "private" / "1-raw-data").write_text("not a directory\n")
        dangling = fixture("dangling")
        (dangling / "private" / "1-RAW-DATA").symlink_to("/no-such-target-anywhere")
        unreadable = fixture("unreadable")
        (unreadable / "private" / "1-raw-data").mkdir()
        (unreadable / "private").chmod(0o000)
        # Readable and NOT searchable, which is the mode the two implementations
        # would part company on: os.listdir SUCCEEDS at 0444 while the shell's
        # `[ -x ]` fails, so python needs its own os.access() to refuse where the
        # shell does. Measured, not assumed -- this row is the measurement.
        unsearchable = fixture("unsearchable")
        (unsearchable / "private" / "1-RAW-DATA").mkdir()
        (unsearchable / "private").chmod(0o444)

        folds = PE._same_file(str(ascii_alias / "private" / "1-RAW-DATA"),
                              str(ascii_alias / "private" / "1-raw-data"))
        wide_folds = PE._same_file(str(wide_alias / "private" / "VÉRIFY"),
                                   str(wide_alias / "private" / "vérify"))

        # (label, root, relpath, expected) -- expected is ('OK', spelling) or
        # ('REFUSED', ''), and the alias rows take theirs from the measurement.
        table = [
            ("both components present", plain, "private/1-raw-data",
             ("OK", "private/1-raw-data")),
            ("nothing there yet", plain, "private/verify",
             ("OK", "private/verify")),
            ("nothing there yet, two levels", plain, "private/verify/usage.csv",
             ("OK", "private/verify/usage.csv")),
            ("ASCII case alias on disk", ascii_alias, "private/1-raw-data",
             ("OK", "private/1-RAW-DATA" if folds else "private/1-raw-data")),
            ("ASCII case alias, path below it", ascii_alias,
             "private/1-raw-data/gas.csv",
             ("OK", ("private/1-RAW-DATA/gas.csv" if folds
                     else "private/1-raw-data/gas.csv"))),
            ("NON-ASCII case alias on disk", wide_alias, "private/vérify",
             ("OK", "private/VÉRIFY" if wide_folds else "private/vérify")),
            ("composed on disk, decomposed asked", nfd,
             "private/" + unicodedata.normalize("NFD", "houséhold.yaml"),
             ("OK", "private/" + unicodedata.normalize(
                 "NFC" if PE._same_file(
                     str(nfd / "private" / unicodedata.normalize("NFC", "houséhold.yaml")),
                     str(nfd / "private" / unicodedata.normalize("NFD", "houséhold.yaml")))
                 else "NFD", "houséhold.yaml"))),
            ("a regular file mid-path", nondir, "private/1-raw-data/gas.csv",
             ("OK", "private/1-raw-data/gas.csv")),
            ("case-aliased DANGLING symlink", dangling, "private/1-raw-data",
             ("REFUSED", "") if folds else ("OK", "private/1-raw-data")),
            ("UNREADABLE directory mid-path", unreadable, "private/1-raw-data",
             ("REFUSED", "")),
            ("readable but UNSEARCHABLE mid-path", unsearchable,
             "private/1-raw-data", ("REFUSED", "")),
        ]
        try:
            for label, root, rel, expected in table:
                sh, py = _shell_ondisk(root, rel), _python_ondisk(root, rel)
                agree = sh == py
                rows.append(f"  {label:<38} {rel:<34} shell={sh[0]}:{sh[1]:<28} "
                            f"python={py[0]}:{py[1]}")
                if not agree:
                    bad.append(f"{label}: shell={sh!r} python={py!r}")
                elif sh != expected:
                    bad.append(f"{label}: both said {sh!r}, this filesystem makes "
                               f"{expected!r} the right answer")
        finally:
            (unreadable / "private").chmod(0o755)
            (unsearchable / "private").chmod(0o755)

    # The instrument really ran: an unreadable component came back refused on
    # both sides (asserted in the loop, on every filesystem), and -- where this
    # one folds -- at least one row really was renamed.
    assert not bad, "; ".join(bad)
    renamed = [t for t in table if t[3][0] == "OK" and t[3][1] != t[2]]
    if folds:
        assert renamed, ("this filesystem folds case and not one fixture resolved "
                         "to a different spelling -- the table is vacuous here")
    print(f"  {'fixture':<38} {'asked':<34} the two walks")
    print("\n".join(rows))
    closed = [t for t in table if t[3][0] == "REFUSED"]
    return (f"the shell's own _ondisk_spelling and _ondisk_relpath() agree on all "
            f"{len(table)} fixtures (this filesystem folds ASCII case: {folds}, "
            f"non-ASCII case: {wide_folds}), including {len(renamed)} the "
            f"filesystem renames and {len(closed)} that fail closed")


@case
def case_a_non_ascii_case_aliased_tracked_path_is_refused():
    """ISSUE #224's headline: `:(icase)` is BYTE-oriented, so #204's fold caught
    the ASCII half of the tracked question and nothing else.

    Reproduced first, in this case's own fixture and printed by its message: the
    ASCII pathspec fold finds the aliased entry and the non-ASCII one does not,
    in ONE repository, so the contrast cannot be an artifact of two fixtures.
    The guard must refuse both, and must still accept an ordinary path in the
    same repository.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _alias_scratch_repo(td, "wide-cased", "private/HOUSEHÖLD.yaml")
        (repo / "private" / "HOUSEHOLD.yaml").write_text("the ASCII control\n")
        subprocess.run(["git", "-C", str(repo), "add", "-f", "--",
                        "private/HOUSEHOLD.yaml"], capture_output=True, check=True)
        _make_case_folding(repo)
        overrides = PE._destination_overrides(str(repo))
        alias = PE._alias_overrides(overrides)

        # THE REPRODUCTION, taken before anything is asked of the guard.
        found = {}
        for rel in ("private/household.yaml", "private/househöld.yaml"):
            r = PE._git(["ls-files", "--", PE._alias_pathspec(rel, True)],
                        str(repo), None, alias)
            found[rel] = r.stdout.strip()
        assert found["private/household.yaml"], (
            "the ASCII control is not found by ':(icase)' either, so this fixture "
            "does not show what the pathspec fold can and cannot reach")
        if not PE._same_file(str(repo / "private" / "HOUSEHÖLD.yaml"),
                             str(repo / "private" / "househöld.yaml")):
            # A case-sensitive filesystem: the two ARE two files, and refusing
            # would be wrong. Assert that instead of skipping.
            try:
                PE._require_uncommittable(str(repo), "private/househöld.yaml")
            except PE.DestinationRefused as e:      # pragma: no cover - platform
                raise AssertionError(
                    "this filesystem keeps the two spellings apart and the guard "
                    f"refused anyway ({e.reason}): a correct destination is being "
                    "refused")
            return ("this filesystem does not fold non-ASCII case, so the two "
                    "spellings are two files and the guard accepts -- correctly")

        assert not found["private/househöld.yaml"], (
            "':(icase)' found the non-ASCII alias, so issue #224's premise no "
            f"longer holds on this git: {found['private/househöld.yaml']!r}")

        try:
            PE._require_uncommittable(str(repo), "private/househöld.yaml")
        except PE.DestinationRefused as e:
            assert e.reason == "tracked_path", (
                f"the write lands on a COMMITTED file and the guard called it "
                f"{e.reason!r}. Drop the on-disk spelling from the tracked "
                "pathspecs and this is what comes back instead: the ignore "
                "question then answers about a tracked path, which is fail-closed "
                "but names the wrong remedy -- a .gitignore edit for a file that "
                f"is in the index. {e.detail[:200]}")
            assert "HOUSEH" in e.detail, (
                f"the refusal does not name the committed spelling: {e.detail}")
        else:
            raise AssertionError(
                "private/househöld.yaml was accepted in a repository whose index "
                "holds private/HOUSEHÖLD.yaml and whose filesystem resolves the "
                "two to one file -- the write lands on a committed file")

        # THE ASCII CASE FROM #204 STILL REFUSES, and an ordinary path in the
        # same repository is still accepted. Same run, or the refusal above says
        # more about the instrument than about the alias.
        try:
            PE._require_uncommittable(str(repo), "private/household.yaml")
        except PE.DestinationRefused as e:
            assert e.reason == "tracked_path", e.reason
        else:
            raise AssertionError("#204's ASCII case stopped being refused")
        PE._require_uncommittable(str(repo), "private/verify")
    return ("a tracked path reachable only by NON-ASCII case folding is refused "
            "as tracked_path in a repository where ':(icase)' finds the ASCII "
            "alias and misses this one, #204's ASCII case still refuses, and an "
            "ordinary path in the same repository is still accepted")


@case
def case_an_ignore_rule_that_names_only_the_other_spelling_is_refused():
    """ISSUE #223: the destination ignores the path AS SPELLED and does not
    ignore the path the write reaches.

    The fixture is the incident shape: `.gitignore` says `private/`, an
    UNTRACKED `Private/` sits on disk, and core.ignoreCase is what #193 forces
    when the repository states none -- false. `ls-files` correctly finds nothing
    (nothing is tracked), `check-ignore` on the typed spelling says "ignored",
    and the archive lands in a directory `git status` reports as `?? Private/`.

    Measured here before the guard is asked, so the branch below is chosen by
    the filesystem rather than by the answer under test, and both branches
    assert. The positive control is in the same repository and the same run.
    """
    with tempfile.TemporaryDirectory() as td:
        # Built here rather than with _alias_scratch_repo: that helper creates a
        # LOWERCASE private/ for the entry it commits, and on a folding
        # filesystem a later mkdir of `Private` is then a no-op -- the fixture
        # would hold the spelling the rule names and reproduce nothing. Only the
        # capitalised directory exists here, and nothing is tracked under it.
        repo = pathlib.Path(td) / "ignore-aliased"
        repo.mkdir()
        for args in (["init", "-q", "."],
                     ["config", "core.precomposeUnicode", "false"],
                     ["config", "core.ignoreCase", "false"]):
            subprocess.run(["git", "-C", str(repo)] + args,
                           capture_output=True, check=True)
        # `elsewhere/` is the positive control's rule: an ignored path with no
        # on-disk alias, in the same repository, asked in the same run.
        (repo / ".gitignore").write_text("private/\nelsewhere/\n")
        subprocess.run(["git", "-C", str(repo), "add", "--", ".gitignore"],
                       capture_output=True, check=True)
        (repo / "Private").mkdir()
        assert sorted(p.name for p in repo.iterdir() if p.name != ".git") == \
            [".gitignore", "Private"], "the fixture holds the spelling the rule names"
        overrides = PE._destination_overrides(str(repo))
        asked = PE._git(["check-ignore", "-q", "--", PE._pathspec("private/1-raw-data")],
                        str(repo), None, overrides).returncode
        reached = PE._git(["check-ignore", "-q", "--", PE._pathspec("Private/1-raw-data")],
                          str(repo), None, overrides).returncode
        folds = PE._same_file(str(repo / "Private"), str(repo / "private"))

        verdict = None
        try:
            PE._require_uncommittable(str(repo), "private/1-raw-data")
        except PE.DestinationRefused as e:
            verdict = e.reason
        if folds and asked == 0 and reached == 1:
            assert verdict == "aliased_not_ignored", (
                f"check-ignore says private/1-raw-data is ignored (rc {asked}) and "
                f"Private/1-raw-data is not (rc {reached}), the filesystem resolves "
                f"the two to one directory, and the guard said {verdict!r} -- the "
                "archive lands in a path one 'git add -A' from a commit")
        else:
            assert verdict is None, (
                f"this fixture holds no alias here (folds={folds}, asked rc "
                f"{asked}, reached rc {reached}) and the guard refused anyway "
                f"({verdict!r}): a correct destination is being refused")

        # POSITIVE CONTROL, same repository, same run: an ordinary ignored path
        # with no on-disk alias is still accepted.
        PE._require_uncommittable(str(repo), "elsewhere/cache")
    return (f"an ignore rule covering only the typed spelling is refused as "
            f"aliased_not_ignored where the filesystem folds (it does: {folds}); "
            "an ordinary path in the same repository is still accepted")


@case
def case_the_two_alias_probes_each_catch_what_the_other_misses():
    """WHY BOTH PROBES STAY -- the ':(icase)' pathspec AND the on-disk walk.

    The obvious simplification after #223/#224 is to drop the pathspec fold now
    that the walk asks about the real spelling. Measured here, and it is wrong in
    both directions:

      * an index entry whose working-tree file is ABSENT (tracked, deleted in the
        tree, not committed) has no on-disk spelling for the walk to resolve, so
        only ':(icase)' finds it;
      * a file present under a NON-ASCII cased name is invisible to ':(icase)',
        so only the walk finds it.

    Neither subsumes the other, and dropping either one re-opens a hole this
    branch just closed.

    NEITHER SUBSUMING THE OTHER IS NOT THE SAME AS COVERING EVERYTHING BETWEEN
    THEM, and this case still does not claim that it is. The two blind spots
    overlap where BOTH conditions hold at once -- a tracked entry with no
    working-tree file whose name differs from the path by NON-ASCII case -- and
    that combination is answered by a THIRD question rather than by either of
    these two: _index_case_aliases() enumerates the index and compares component
    by component (issue #230, asserted in
    case_a_tracked_but_absent_non_ascii_case_alias_is_refused). The fixtures
    below stay one-sided deliberately, because what they exist to prove is that
    neither of THESE probes may be dropped.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _alias_scratch_repo(td, "absent-entry", "private/HOUSEHOLD.yaml")
        _make_case_folding(repo)
        # Tracked, and gone from the working tree -- git keeps the index entry.
        os.unlink(repo / "private" / "HOUSEHOLD.yaml")
        assert not os.path.lexists(str(repo / "private" / "HOUSEHOLD.yaml"))
        walked = PE._ondisk_relpath(str(repo), "private/household.yaml")
        assert walked == "private/household.yaml", (
            f"the walk resolved an absent entry to {walked!r}; if it can do that, "
            "the claim below needs re-measuring")
        try:
            PE._require_uncommittable(str(repo), "private/household.yaml")
        except PE.DestinationRefused as e:
            assert e.reason == "tracked_path", e.reason
        else:
            raise AssertionError(
                "a tracked entry with no file in the working tree was accepted: "
                "the ':(icase)' probe is the only thing that sees it, and "
                "dropping it would re-open issue #204's case")

        # The other direction, on the fixture the pathspec fold cannot reach.
        wide = _alias_scratch_repo(td, "wide-only", "private/BÍLLS.csv")
        _make_case_folding(wide)
        byte_fold = PE._git(
            ["ls-files", "--", PE._alias_pathspec("private/bílls.csv", True)],
            str(wide), None, PE._alias_overrides(PE._destination_overrides(str(wide))))
        if PE._same_file(str(wide / "private" / "BÍLLS.csv"),
                         str(wide / "private" / "bílls.csv")):
            assert not byte_fold.stdout.strip(), (
                "':(icase)' now folds non-ASCII case on this git, so this half of "
                "the claim needs re-measuring")
            assert PE._ondisk_relpath(str(wide), "private/bílls.csv") == \
                "private/BÍLLS.csv", "the walk did not find what the pathspec fold missed"
    return ("the pathspec fold is the only probe that sees a tracked entry with "
            "no working-tree file, and the on-disk walk is the only one that "
            "sees a non-ASCII cased name: neither probe subsumes the other")


@case
def case_a_component_that_cannot_be_read_fails_closed_through_both_apis():
    """The failure mode the walk creates, through the PUBLIC doors.

    A directory on the way to the destination with neither read nor search
    permission means neither implementation can say which path a write lands on.
    That is refused under its own code -- not `not_ignored`, which claims the
    tree would commit the path, and not `scan_unreadable`, which is about
    clearing a subtree of links -- because its remedy is its own: fix the
    permissions, or name a destination this run can read.

    The positive control is the same tree with its permissions back.
    """
    with tempfile.TemporaryDirectory() as td:
        with _register_entries_confined_to(td), _worktree(td) as wt:
            blocked = wt / "private"
            try:
                blocked.chmod(0o000)
                single = _single_verdict(wt / "private" / "1-raw-data", "dir")
                whole = None
                try:
                    PE.check_write_set(wt, dirs=("private/1-raw-data",))
                except PE.DestinationRefused as e:
                    whole = e.reason
            finally:
                blocked.chmod(0o755)
            assert single == "spelling_unresolved", single
            assert whole == "spelling_unresolved", whole
            assert PE.REASONS["spelling_unresolved"] != PE.REASONS["not_ignored"]
            # POSITIVE CONTROL: permissions back, same tree, same run.
            assert _single_verdict(wt / "private" / "1-raw-data", "dir") is None, (
                "the same destination is refused with its permissions restored, so "
                "the refusal above is not attributable to the unreadable directory")
    return ("an unreadable directory on the way to the destination is refused as "
            "spelling_unresolved through both public APIs, and the same "
            "destination is accepted once it can be read")


@case
def case_both_implementations_fold_the_alias_question_the_same_way():
    """The mechanism, compared against the SHELL SCRIPT'S OWN TEXT.

    The agreement table proves the two reach the same verdict on the fixtures it
    carries. That is a claim about those fixtures; this is a claim about the
    mechanism, and it is the one that keeps holding for a fixture nobody wrote.
    Three things have to match: the value forced for the unicode fold, the
    pathspec magic used for the case fold, and the pair of names the case
    measurement is taken on.
    """
    text = SCRIPT.read_text()
    m = re.search(r"^_GIT_ALIAS_OVERRIDE=\((.*?)\)$", text, re.M)
    assert m, ("stage-private-data.sh no longer declares _GIT_ALIAS_OVERRIDE, so "
               "its tracked question is asked with the destination's own unicode "
               "matching and an NFD/NFC alias goes unseen")
    pairs = []
    for tok in m.group(1).split():
        if tok == "-c":
            continue
        name, sep, value = tok.partition("=")
        assert sep, f"not a NAME=VALUE pair in _GIT_ALIAS_OVERRIDE: {tok!r}"
        pairs.append((name, value))
    assert tuple(pairs) == PE.ALIAS_CONFIG_OVERRIDE, (
        f"the two implementations force different configuration on the alias "
        f"probe --\n  shell:  {pairs}\n  python: {list(PE.ALIAS_CONFIG_OVERRIDE)}")
    assert all(k in dict(PE.DESTINATION_CONFIG_KEYS) for k, _ in pairs), (
        "the alias probe forces a key the destination-derived list does not "
        "name, so it is switched on against nothing and proved against nothing")

    # The wrapper must really put it on the command line, and the proof must
    # really read it back under it -- both parsed, not assumed.
    body = _shell_wrapper_body(text)
    assert '${_GIT_ALIAS_CONFIG[@]' in body, (
        "the _git wrapper does not expand _GIT_ALIAS_CONFIG, so the alias probe "
        "runs with the destination's own matching")
    proof = re.search(r"^_require_isolation_proven\(\) \{\n(.*?)\n\}$", text,
                      re.M | re.S)
    assert proof and "_GIT_ALIAS_OVERRIDE" in proof.group(1), (
        "_require_isolation_proven does not read back _GIT_ALIAS_OVERRIDE, so "
        "the one value forced against the destination is verified by nothing")

    # The case fold: git's own ':(icase)', and only where the filesystem folds.
    assert PE._alias_pathspec("private/x", True) == ":(icase)" + PE._pathspec("private/x")
    assert PE._alias_pathspec("private/x", False) == PE._pathspec("private/x")
    ask = re.search(r'if _dest_folds_case "\$rel"; then\n(.*?)\n  fi\n', text, re.S)
    assert ask and ":(icase)$rel" in ask.group(1), (
        "stage-private-data.sh no longer gates ':(icase)' on _dest_folds_case -- "
        "or no longer hands it the path being asked about, which is the same "
        "defect one step earlier: the measurement would go back to the worktree "
        "root and a folding volume mounted below it would be missed")
    folds = re.search(r"^_dest_folds_case\(\) \{[^\n]*\n(.*?)\n\}$", text, re.M | re.S)
    assert folds, "stage-private-data.sh no longer measures the filesystem at all"
    for name in (PE.CASE_PROBE_NAME, PE.CASE_PROBE_ALIAS):
        assert f'/{name}"' in folds.group(1), (
            f"the shell's case measurement does not ask about {name}, so the two "
            "implementations measure different things")
    assert "-ef" in folds.group(1), (
        "the shell's case measurement no longer compares device and inode, so it "
        "is not measuring the filesystem")

    # AND IT FOLLOWS THE PATH, which is the half a root-only probe cannot carry:
    # a case-insensitive volume mounted below a case-sensitive root is measured
    # as case-sensitive, and a tracked-but-absent entry differing only in case is
    # then seen by neither alias probe. Behaviour is compared row by row in
    # case_both_implementations_measure_case_folding_per_directory; what is
    # checked here is that the shell WIRES that probe into the path walk, which a
    # comparison of the function alone cannot see.
    assert "_dir_folds_case" in folds.group(1), (
        "the shell measures case at the worktree root only, so a folding volume "
        "mounted below it goes unmeasured (the tracked-but-absent alias bypass)")
    assert re.search(r"unknown\)\s*_FOLDS_WHERE=\"yes", folds.group(1)), (
        "the shell no longer treats an unmeasurable directory as folding, so an "
        "empty or unlistable directory on the path answers in the ACCEPTING "
        "direction for a question that was never answered")
    assert '"$cur/$comp"' in folds.group(1) and "cur=$cur/$comp" in folds.group(1), (
        "the shell's case measurement does not descend the path, so only one "
        "directory is ever measured")
    perdir = _DIRFOLDS_FN.search(text)
    assert perdir and "-ef" in perdir.group(1), (
        "the shell's per-directory probe no longer compares device and inode")
    assert "LC_ALL=C" in perdir.group(1) and "LC_ALL=C" in _FLIP_FN.search(text).group(1), (
        "the shell's per-directory probe does not pin the collation and the case "
        "fold to C, so it can measure a different entry than python's sorted "
        "listing does, or fold bytes python leaves alone")

    # AND THE ON-DISK WALK (issues #223, #224). Its behaviour is compared row by
    # row in case_the_two_implementations_resolve_the_same_on_disk_spelling; what
    # is checked here is that the shell really USES it, for all three questions,
    # which a behavioural comparison of the function alone cannot see.
    body = re.search(r"^_require_uncommittable\(\) \{[^\n]*\n(.*?)\n\}$", text,
                     re.M | re.S)
    assert body, "stage-private-data.sh no longer defines _require_uncommittable"
    asks = body.group(1)
    assert "_ondisk_spelling \"$rel\"" in asks and "ondisk=$_ONDISK_REL" in asks, (
        "stage-private-data.sh no longer resolves the path to its on-disk "
        "spelling before asking about it, so an untracked directory under "
        "another case spelling takes the archive again (issue #223)")
    assert 'check-ignore -q -- "$ondisk"' in asks, (
        "the shell asks check-ignore about the path that was TYPED rather than "
        "the path a write reaches -- issue #223's defect exactly")
    assert '"$aliasspec" "$ondiskspec"' in asks, (
        "the shell's alias question no longer carries the on-disk spelling as a "
        "second pathspec, so a tracked entry whose name differs by non-ASCII "
        "case goes unseen (issue #224)")
    assert asks.index("_ondisk_spelling") < asks.index("ls-files"), (
        "the walk runs after the first question it is supposed to inform")

    # AND THE TWO MECHANISMS THAT MAKE THE ANSWER COMPONENT-LOCAL (issues #231,
    # #230). Their behaviour is compared row by row in
    # case_both_implementations_decide_case_per_component_the_same_way; what is
    # checked here is that _require_uncommittable really USES them, which a
    # comparison of the functions alone cannot see -- an unwired filter reads
    # exactly like the path-wide answer it replaces.
    assert '_dest_folds_vector "$rel"' in asks, (
        "stage-private-data.sh no longer measures case PER COMPONENT before the "
        "alias question, so git's path-wide ':(icase)' decides alone and a "
        "folding ancestor folds every component below it (issue #231)")
    assert "_classify_alias" in asks, (
        "stage-private-data.sh no longer filters the index entries git returned "
        "against the per-component answer, so the vector is measured and thrown "
        "away (issue #231)")
    assert "ls-files -z" in asks, (
        "the shell's alias question no longer asks for NUL-separated names, so a "
        "non-ASCII index entry comes back QUOTED and is split on the wrong bytes")
    idx = re.search(r'if \[ "\$vecfolds" = yes \]; then\n(.*?)\n  fi\n', asks, re.S)
    assert idx and "ls-files -z" in idx.group(1), (
        "stage-private-data.sh no longer enumerates the destination's index, so "
        "a tracked-but-absent entry differing only in NON-ASCII case is seen by "
        "nothing: ':(icase)' folds ASCII bytes and the on-disk walk has no file "
        "to resolve (issue #230)")
    assert "match" in idx.group(1), (
        "the index enumeration does not act on the classifier's 'match', so it "
        "lists the index and decides nothing from it")
    return ("both implementations force the same alias configuration "
            f"({dict(PE.ALIAS_CONFIG_OVERRIDE)}), fold case with git's own "
            f"':(icase)' only where {PE.CASE_PROBE_NAME}/{PE.CASE_PROBE_ALIAS} "
            "are one inode, and read the forced value back")


# What each pathspec variable really does to the two probes this module runs.
# MEASURED on git 2.50.1 and re-measured by the case below, so the clearing is
# not four names taken on the strength of a family resemblance. Read as:
#   (tracked files a glob-backed `ls-files` lists, `check-ignore`'s exit status)
# with the unset baseline first.
PATHSPEC_EFFECTS = {
    None:                    ("all", 0),
    "GIT_LITERAL_PATHSPECS": ("none", 128),
    "GIT_NOGLOB_PATHSPECS":  ("none", 128),
    "GIT_GLOB_PATHSPECS":    ("all", 128),
    "GIT_ICASE_PATHSPECS":   ("all", 128),
}


@case
def case_every_pathspec_variable_this_module_clears_really_moves_an_answer():
    """ISSUE #194's measurement, recorded as a table and re-taken here.

    Two of the four were measured in the issue; GIT_GLOB_PATHSPECS and
    GIT_ICASE_PATHSPECS were not, and "same family, therefore same hazard" is
    the reasoning this repo does not accept. Taken against raw git in a
    throwaway repository:

      * LITERAL and NOGLOB empty a glob-backed `ls-files` listing. That is the
        narrowing one: _expand()'s zero-match branch checks a leaf pattern as
        the pathspec it is, and its justification is that `ls-files` lists every
        tracked file the pattern matches. Under either, it lists none, and the
        check still returns success.
      * ALL FOUR make `check-ignore` exit 128 -- the magic they apply is magic
        that command rejects outright. That fails closed (ignore_unanswerable)
        but as a denial of service: no destination can be validated at all, in a
        guard whose own argument is that one refusing correct callers gets
        switched off.

    So none of the four is here on the family name, and if a future git changes
    one of these answers this case says so instead of leaving a stale comment.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = _probe_repo(td, "pathspec-repo")
        (repo / "keep" / "a.json").write_text("{}\n")
        (repo / "keep" / "b.json").write_text("{}\n")
        subprocess.run(["git", "-C", str(repo), "add", "-A"],
                       capture_output=True, check=True)
        for var, (listing, ignore_rc) in sorted(
                PATHSPEC_EFFECTS.items(), key=lambda kv: kv[0] or ""):
            forged = {} if var is None else {var: "1"}
            r = _raw_git(["ls-files", "--", "./keep/*.json"], repo, **forged)
            assert r.returncode == 0, r.stderr
            got = "all" if sorted(r.stdout.split()) == ["keep/a.json", "keep/b.json"] \
                else ("none" if not r.stdout.strip() else r.stdout.split())
            assert got == listing, (
                f"{var or '<unset>'}: a glob-backed ls-files now lists {got!r}, "
                f"not {listing!r} -- PATHSPEC_EFFECTS is stale")
            r = _raw_git(["check-ignore", "-q", "--", "./ignored-by-gitignore/x"],
                         repo, **forged)
            assert r.returncode == ignore_rc, (
                f"{var or '<unset>'}: check-ignore now exits {r.returncode}, not "
                f"{ignore_rc} -- PATHSPEC_EFFECTS is stale")
        # ICASE's second effect, which the table above cannot express: it makes
        # ls-files answer about a DIFFERENTLY-CASED path, so an untracked
        # destination is refused tracked_path with the refusal naming a file the
        # caller never asked about -- the "fix the wrong file" failure this
        # module's tracked-before-ignored ordering exists to avoid. Asked of the
        # INDEX, so it does not depend on the filesystem's case sensitivity.
        plain = _raw_git(["ls-files", "--", "./keep/B.JSON"], repo)
        icase = _raw_git(["ls-files", "--", "./keep/B.JSON"], repo,
                         GIT_ICASE_PATHSPECS="1")
        assert not plain.stdout.strip(), (
            f"the premise moved: ./keep/B.JSON already matches {plain.stdout!r}")
        assert icase.stdout.split() == ["keep/b.json"], (
            f"GIT_ICASE_PATHSPECS no longer widens ls-files to a differently-cased "
            f"path ({icase.stdout!r}) -- the comment recording that effect in both "
            "implementations is stale")
    moved = [v for v, e in PATHSPEC_EFFECTS.items()
             if v and e != PATHSPEC_EFFECTS[None]]
    assert set(moved) == set(PE.PATHSPEC_MEANING_VARS), (
        f"{sorted(set(moved) ^ set(PE.PATHSPEC_MEANING_VARS))} is cleared without "
        "moving an answer, or moves one without being cleared")
    return (f"all {len(moved)} cleared pathspec variables measurably move a probe's "
            "answer: two empty a glob-backed listing, all four make check-ignore fatal")


@case
def case_an_inherited_noglob_pathspec_cannot_narrow_the_glob_backed_probe():
    """ISSUE #194, the narrowing half. A leaf pattern that matches nothing in
    the source is checked as the pattern itself, and `git ls-files` reading it
    as a glob is what makes that sufficient. With GIT_NOGLOB_PATHSPECS inherited
    from the caller's shell, it reads it as a literal and lists nothing -- so a
    TRACKED file sitting at a name the pattern covers stops being found.

    The fixture is that exact shape: a registered worktree that tracks
    private/1-raw-data/enphase_sam8760_2020.csv, and a source holding no
    matching export at all, so the declared pattern reaches git unexpanded. Both
    the probe and the public verdict are asserted, because they fail
    differently when the clearing is reverted -- the probe lists nothing, and
    the verdict becomes ignore_unanswerable, which is the RIGHT refusal for the
    WRONG reason and would let a reverted clearing look guarded.
    """
    pattern = "private/1-raw-data/enphase_sam8760_*.csv"
    with tempfile.TemporaryDirectory() as td:
        src = _synthetic_src(td)
        for stale in (src / "private" / "1-raw-data").glob("enphase_sam8760_*.csv"):
            stale.unlink()          # the pattern must reach git unexpanded
        with _register_entries_confined_to(td), _worktree(td, "noglob-dst") as wt:
            tracked = wt / "private" / "1-raw-data" / "enphase_sam8760_2020.csv"
            tracked.parent.mkdir(parents=True, exist_ok=True)
            tracked.write_text("stale export\n")
            subprocess.run(["git", "-C", str(wt), "add", "-f",
                            "private/1-raw-data/enphase_sam8760_2020.csv"],
                           capture_output=True, check=True)
            with _environ(GIT_NOGLOB_PATHSPECS="1"):
                r = PE._git(["ls-files", "--", PE._pathspec(pattern)], wt)
                assert r.returncode == 0, r.stderr
                assert "enphase_sam8760_2020.csv" in r.stdout, (
                    "the glob-backed probe listed nothing with GIT_NOGLOB_PATHSPECS "
                    f"in the caller's environment: {r.stdout!r}. A tracked file at a "
                    "name the declared pattern covers is invisible to the check")
                try:
                    PE.check_write_set(wt, dirs=("private/1-raw-data",),
                                       leaves=(pattern,), glob_source=src)
                except PE.DestinationRefused as e:
                    assert e.reason == "tracked_path", (
                        f"refused {e.reason}, not tracked_path -- with NOGLOB "
                        "inherited the check is answering a different question")
                else:
                    raise AssertionError(
                        "check_write_set accepted a destination whose git tracks a "
                        "file the declared pattern covers")
    return ("an inherited GIT_NOGLOB_PATHSPECS cannot empty the glob-backed "
            "ls-files probe: the tracked match is still found and still refused")


@case
def case_an_inherited_pathspec_variable_does_not_refuse_every_destination():
    """ISSUE #194, the denial-of-service half, in both implementations.

    All four pathspec variables make `git check-ignore` exit 128, so before the
    clearing every call became ignore_unanswerable and every staging run
    REFUSED -- a guard that cannot validate any destination is one that gets
    switched off, which is the failure mode this module's own design argues
    against. A correct caller whose shell happens to hold one of these must get
    the ordinary verdict.
    """
    dest = ROOT / "private" / "egress-pathspec-probe"
    assert _single_verdict(dest, "dir") is None, (
        "the premise is gone: an ordinary path under this checkout's private/ is "
        "no longer accepted even with a clean environment")
    for var in PE.PATHSPEC_MEANING_VARS:
        with _environ(**{var: "1"}):
            got = _single_verdict(dest, "dir")
            assert got is None, (
                f"with {var} inherited, check_destination() refused {got!r} -- the "
                "variable is reaching the probes again")

    with tempfile.TemporaryDirectory() as td:
        src = _synthetic_src(td)
        with _register_entries_confined_to(td), _worktree(td, "pathspec-dst") as wt:
            for var in PE.PATHSPEC_MEANING_VARS:
                res = _run_shell(src, wt, cwd=td,
                                 env=dict(os.environ, **{var: "1"}))
                assert res.returncode == 0, (
                    f"stage-private-data.sh refused a legitimate worktree with "
                    f"{var} inherited: {res.stderr[-600:]}")
                assert var in res.stderr, (
                    f"{var} was set and the run never said it ignored it")
                assert (wt / "private" / "household.yaml").is_file(), (
                    "the run exited 0 without staging")
    return (f"all {len(PE.PATHSPEC_MEANING_VARS)} pathspec variables leave a "
            "legitimate destination acceptable, in both implementations")


@case
def case_the_fixed_snapshot_census_detects_file_and_loop_drift():
    """A fixed-file addition must reach the census; divergent loops must fail.

    These mutations stay in memory. No source archive or shell script changes.
    """
    text = SCRIPT.read_text()
    for name in ("manifest.json", "meter.csv", "mirror.csv", "eagle.csv",
                 "generation.csv", "weather.csv"):
        assert f"private/1-raw-data/service-telemetry/{name}" in _shell_write_set(text)[2], (
            f"the census misses the fixed snapshot input {name}")
    changed = text.replace('weather.csv"\n_telemetry=',
                           'weather.csv future.csv"\n_telemetry=', 1)
    assert changed != text
    assert "private/1-raw-data/service-telemetry/future.csv" in _shell_write_set(changed)[2]
    try:
        _check_shell_write_set(changed)
    except AssertionError:
        pass
    else:
        raise AssertionError("a new fixed snapshot file escaped the declared census")
    for old, new in (
            ('for _file in $_SERVICE_TELEMETRY_FILES; do\n    _dst_leaves',
             'for _file in $_OTHER_FILES; do\n    _dst_leaves'),
            ('for file in $_SERVICE_TELEMETRY_FILES; do\n    cp -P',
             'for file in $_OTHER_FILES; do\n    cp -P'),
            ('"$_STAGE_RAW/$sub/$file"', '"$_STAGE_RAW/$sub/other.csv"'),
            ('for _leaf in "${_dst_leaves[@]}"; do',
             '_dst_leaves[${#_dst_leaves[@]}]="$DST_REAL/private/extra.csv"\n'
             'for _leaf in "${_dst_leaves[@]}"; do')):
        changed = text.replace(old, new, 1)
        assert changed != text
        try:
            _shell_write_set(changed)
        except AssertionError:
            pass
        else:
            raise AssertionError("the fixed-file guard and copy loops can drift silently")
    return "the fixed-file census catches added inputs, changed append sites, and guard/copy loop drift"


@case
def case_the_write_set_matches_the_shell_script():
    """Compare parsed paths with the declared census, including optional files.

    A changed managed path, scanned subtree, or fixed-file list fails here
    instead of silently leaving the agreement table testing a subset.
    """
    return _check_shell_write_set(SCRIPT.read_text())


def _check_shell_write_set(text):
    ignore, subtrees, leaves = _shell_write_set(text)
    assert tuple(ignore) == DECLARED_IGNORE_PATHS, (
        f"stage-private-data.sh now requires {ignore} to be uncommittable; "
        f"DECLARED_IGNORE_PATHS still says {list(DECLARED_IGNORE_PATHS)}")
    assert tuple(subtrees) == DECLARED_SUBTREES, (
        f"the scanned subtrees changed: {subtrees}")
    assert sorted(leaves) == sorted(DECLARED_LEAVES), (
        f"the files the copies write changed:\n  shell: {sorted(leaves)}\n"
        f"  declared: {sorted(DECLARED_LEAVES)}")
    return (f"{len(ignore)} managed paths, {len(subtrees)} scanned subtrees and "
            f"{len(leaves)} written leaves, all read out of stage-private-data.sh")


@case
def case_the_agreement_table_covers_the_optional_fixed_snapshot():
    """Keep source absence, source presence, and every fixed file in scope."""
    text = SCRIPT.read_text()
    subtree, fixed = _shell_fixed_snapshot(text)
    for present in (False, True):
        with tempfile.TemporaryDirectory() as td:
            src = _synthetic_src(td, telemetry=present)
            _, subtrees, leaves = _shell_write_set(text, source=src)
            assert (subtree in subtrees) == present
            assert set(leaves).intersection(fixed) == (set(fixed) if present else set())
    rows = [row for row in TABLE if row.telemetry]
    refused_leaves = {row.probe[0] for row in rows
                      if row.expect == "special_file" and row.probe}
    assert refused_leaves == set(fixed), (
        "every fixed file needs its own directory-in-a-file-slot agreement fixture")
    assert {row.expect for row in rows} >= {None, "special_file", "symlink_under", "hardlink_under"}
    assert any(not row.telemetry and row.expect is None for row in TABLE)
    return "optional source absence/presence and all six file slots stay in the mandatory agreement table"


@case
def case_the_agreement_table_exercises_every_refusal_the_shell_adds():
    """Anti-narrowing for the table: deleting a case fails here."""
    covered = {c.expect for c in TABLE if c.expect}
    missing = sorted(TABLE_FLOOR - covered)
    assert not missing, (
        f"no table case exercises {missing} any more -- restore the case, or drop "
        "the reason from TABLE_FLOOR in the same commit and say why")
    unknown = sorted(covered - set(PE.REASONS))
    assert not unknown, f"table expects reasons private_egress does not define: {unknown}"
    assert any(c.expect is None for c in TABLE), (
        "the table has no accepting case -- a predicate that refuses everything "
        "would pass every refusal case here")
    return f"{len(TABLE)} table cases cover all {len(TABLE_FLOOR)} floor refusals"


@case
def case_every_table_case_is_asked_of_both_public_apis():
    """The hole the first version of this table had: every case ran through
    check_write_set() and none through check_destination(), so both defects
    review found sat in the API the table never called.

    Structural, and it runs before the table itself: a row may only skip the
    single-path API with a written reason, and a row whose two python verdicts
    differ must say why. Neither can be omitted silently.
    """
    bad = []
    for c in TABLE:
        if c.probe is None:
            if len(c.single_na or "") < 40:
                bad.append(f"{c.name}: no single-path probe and no reason given")
            continue
        if c.single_na:
            bad.append(f"{c.name}: has a probe AND a reason for having none")
        rel, kind = c.probe
        if kind not in PE.KINDS:
            bad.append(f"{c.name}: probe kind {kind!r} is not one of {PE.KINDS}")
        if c.single is not None and c.single not in PE.REASONS:
            bad.append(f"{c.name}: expects {c.single!r}, which REASONS does not define")
        if c.single != c.expect and len(c.asymmetry or "") < 40:
            bad.append(f"{c.name}: shell says {c.expect!r} and check_destination "
                       f"says {c.single!r} with no asymmetry stated")
        if c.single == c.expect and c.asymmetry:
            bad.append(f"{c.name}: states an asymmetry but both APIs agree")
    assert not bad, bad
    covered = {c.single for c in TABLE if c.single}
    missing = sorted(SINGLE_FLOOR - covered)
    assert not missing, (
        f"no table case reaches {missing} through check_destination() any more -- "
        "restore the case, or drop the reason from SINGLE_FLOOR in the same commit")
    assert any(c.single is None and c.probe for c in TABLE), (
        "no row expects the single-path API to ACCEPT anything")
    differ = [c.name for c in TABLE if c.single != c.expect]
    return (f"all {len(TABLE)} rows are asked of both public APIs, "
            f"{len(differ)} with a stated asymmetry, covering all "
            f"{len(SINGLE_FLOOR)} single-path floor refusals")


@case
def case_the_shell_and_the_python_predicate_agree_on_every_destination():
    """The whole point: one table, THREE runners, and no case that passes for
    one API while failing for another.

    stage-private-data.sh, check_write_set() and check_destination() are each
    asked about the same fixture. The first two must return identical verdicts;
    the third answers about the row's own probe path, and must return the
    verdict the row declares -- including a different code where the row states
    the reason for that difference.

    Each case gets its own throwaway worktree, because the ACCEPTING cases
    really do run the copies -- against a synthetic source holding no real
    data. Reading exit status directly, never through a pipe.
    """
    if not SCRIPT.is_file():
        raise SkipCase("stage-private-data.sh is not in this checkout")
    rows, bad = [], []
    for tc in TABLE:
        with tempfile.TemporaryDirectory() as td:
            src = _synthetic_src(td, telemetry=tc.telemetry)
            ctx = _worktree(td) if tc.needs_worktree else contextlib.nullcontext(None)
            with ctx as wt:
                dest, env = tc.build(pathlib.Path(td), wt)
                try:
                    shell, py, single, kind = _run_one_table_case(
                        tc, td, src, dest, env, bad)
                finally:
                    if tc.teardown is not None:
                        tc.teardown(dest)
        shown = (f"{kind}:{single or 'ACCEPT'}" if tc.probe is not None
                 else f"n/a -- {tc.single_na[:40]}")
        # The marker reports what the TABLE declares, not what this run
        # produced: a difference the table did not declare must show up as a
        # failure below, never as a printed "by design".
        differs = tc.probe is not None and tc.single != tc.expect
        rows.append(f"  {tc.name:<48} {shell or 'ACCEPT':<21} {py or 'ACCEPT':<21} "
                    f"{shown}" + ("   <- differs, by design" if differs else ""))
        if shell != py:
            bad.append(f"{tc.name}: shell={shell!r} check_write_set={py!r}")
        elif shell != tc.expect:
            bad.append(f"{tc.name}: both said {shell!r}, the table expects {tc.expect!r}")
        if tc.probe is not None and single != tc.single:
            bad.append(f"{tc.name}: check_destination(kind={kind!r}) said {single!r}, "
                       f"the table expects {tc.single!r}")
    print(f"  {'fixture':<48} {'stage-private-data.sh':<21} "
          f"{'check_write_set()':<21} check_destination(kind=..)")
    print("\n".join(rows))
    assert not bad, "the implementations disagree: " + "; ".join(bad)
    return (f"the shell and check_write_set() agree on all {len(TABLE)} cases, and "
            f"check_destination() returns the declared verdict on every one")


def _run_one_table_case(tc, td, src, dest, env, bad):
    """One row, asked of all three runners: (shell, check_write_set,
    check_destination, probe kind).

    Split out of the loop above only so the row's teardown can sit in a
    `finally` around it without the whole body moving an indent level.
    """
    shell = _shell_verdict(_run_shell(src, dest, cwd=td, env=env))
    if shell is None and tc.telemetry:
        _, fixed = _shell_fixed_snapshot(SCRIPT.read_text())
        for rel in fixed:
            assert (pathlib.Path(dest) / rel).is_file(), f"the accepted run did not stage {rel}"
            assert (pathlib.Path(dest) / rel).read_bytes() == (pathlib.Path(src) / rel).read_bytes()
    saved = dict(os.environ)
    try:
        if env is not None:
            # The python side must sanitize the SAME environment, so it is
            # really set in this process rather than handed over as a parameter
            # it could ignore.
            os.environ.update({k: v for k, v in env.items()
                               if k not in saved or saved[k] != v})
        py = _python_verdict(dest, src)
        single = kind = None
        if tc.probe is not None:
            rel, kind = tc.probe
            probe = pathlib.Path(dest) / rel if rel else pathlib.Path(dest)
            single = _single_verdict(probe, kind)
    finally:
        os.environ.clear()
        os.environ.update(saved)
    # ... and the same forged environment handed over as a PARAMETER -- through
    # the private door that carries it, since no public one does -- must reach
    # the same verdict as really having it in the process. The two are the same
    # sanitizer or every env fixture in this table proves nothing about the
    # parameter, which is the form an in-process caller uses.
    if env is not None:
        by_param = _python_verdict(dest, src, env=env)
        if by_param != py:
            bad.append(f"{tc.name}: the forged environment gives {py!r} when set "
                       f"in the process and {by_param!r} when passed as env=")
    return shell, py, single, kind


# The shell's staleness refusal, quoted from stage-private-data.sh's own
# _refuse call. Deliberately NOT in SHELL_HEADLINES: that map exists to turn a
# shell refusal into a private_egress reason code, and this one has no code to
# turn into -- which is the answer issue #218 settles, not a gap in the map.
STALENESS_HEADLINE = "the destination holds staged files this source does not supply"


@case
def case_the_rule_does_not_ask_whether_a_destination_is_stale():
    """ISSUE #218, answered NO and pinned here so it cannot be re-filed.

    stage-private-data.sh refuses a destination holding staged files its source
    does not supply (its DESTINATION STALENESS GUARD, issue #185). This module
    does not, so there is one question on which the two implementations return
    different answers on purpose -- and the table above, which asserts they
    agree, is about the OTHER question: may private data be written here at all.

    The reasoning is in private_egress.py beside the rule it scopes, because a
    reader who finds the difference and not the reasoning files it again. The
    short version: the shell stages one archive into a fixed layout of names and
    its copies overlay, so a name its source does not supply is left behind and
    read by the pipeline's globs afterwards; this module's callers write derived
    artifacts to argument-derived destinations that legitimately hold earlier
    output, and refusing those would refuse the ordinary correct caller.

    BOTH HALVES ARE PINNED, since either alone rots. The fixture builds the
    destination the two answer differently about and asserts each answer. The
    docstring check asserts the recorded answer is still there, names the shell
    it is scoped against, and names THIS case -- so deleting one leaves the
    other failing rather than leaving a difference nobody has explained.
    """
    doc = PE.__doc__ or ""
    recorded = [p for p in doc.split("\n\n") if "#218" in p]
    assert len(recorded) == 1, (
        f"{len(recorded)} paragraphs of private_egress.py's docstring mention "
        "issue #218; the answer to 'should this predicate refuse a stale "
        "destination' is recorded there, once, beside the rule it scopes")
    answer = " ".join(recorded[0].split())
    me = case_the_rule_does_not_ask_whether_a_destination_is_stale.__name__
    for wanted, why in (
            ("stale", "the recorded answer does not say what question it declines"),
            ("stage-private-data.sh", "the recorded answer does not name the "
                                      "implementation that DOES ask it"),
            (me, "the recorded answer does not name the case that pins it, so a "
                 "reader who deletes this case is not told")):
        assert wanted in answer, f"{why}: {answer[:400]!r}"
    stale_codes = sorted(k for k in PE.REASONS if "stale" in k)
    assert not stale_codes, (
        f"REASONS now defines {stale_codes}, so staleness HAS been added to the "
        "module. Then this case is the wrong one: the answer in the docstring "
        "and the agreement table both have to change with it (issue #218's "
        "second acceptance criterion), rather than this fixture going on "
        "asserting the module accepts what the shell refuses")

    with tempfile.TemporaryDirectory() as td:
        src = _synthetic_src(td)
        with _register_entries_confined_to(td), _worktree(td, "stale-dst") as wt:
            # A destination the five rules accept in full -- a registered
            # worktree of this checkout, which gitignores private/ -- holding
            # two things this source does not supply: one entry in a compared
            # subtree, and one basename under a compared glob.
            bills = wt / "private" / "1-raw-data" / "electric-bills"
            bills.mkdir(parents=True)
            (bills / "2019-01-statement.pdf").write_text("an earlier stage\n")
            (wt / "private" / "1-raw-data"
                / "Electric_15_Minute_another_household.csv").write_text("")

            res = _run_shell(src, wt, cwd=td)
            assert res.returncode != 0, (
                "stage-private-data.sh staged over an earlier stage's files, so "
                "this fixture no longer builds a stale destination and the "
                "difference this case is about is not being measured")
            m = re.search(
                r"stage-private-data\.sh: REFUSED -- (.*?) \(nothing was written\)",
                res.stderr)
            assert m and m.group(1) == STALENESS_HEADLINE, (
                "the shell refused this destination for something other than "
                f"staleness: {res.stderr[-500:]!r}")
            assert STALENESS_HEADLINE not in SHELL_HEADLINES, (
                "the staleness headline has been given a private_egress reason "
                "code -- the agreement table would then compare the two "
                "implementations on a question one of them does not answer")
            assert not (wt / "private" / "household.yaml").exists(), (
                "the shell refused and staged the archive anyway")

            # ... and the same destination, over the same write set, through
            # both of this module's public doors: accepted, because none of the
            # five rules is about what is already there.
            assert _python_verdict(wt, src) is None, (
                "check_write_set() refused a destination whose only problem is "
                "an earlier stage's files -- if that refusal is wanted, it is "
                "issue #218's other answer and this case is not the way to add it")
            assert PE.refusal(bills, kind="dir") is None, (
                "check_destination() refused the subtree the leftover sits in")
    return ("the shell refuses a stale destination and this module accepts it, "
            "which is the recorded answer to issue #218 rather than a "
            "disagreement -- both halves asserted, the reasoning pinned in the "
            "module's own docstring")


# ===========================================================================
# CASES -- the predicate on this checkout
# ===========================================================================
@case
def case_this_checkout_and_its_private_tree_are_accepted():
    """The accepting half, on the paths the argument-derived writers really
    use: generate_report.py's cache and manifest defaults, each asked with the
    kind that writer actually writes."""
    for rel, kind in (("private/report_cache", "dir"),
                      ("private/report_generation_manifest.json", "file"),
                      ("private/llm_dry_run/20260816T000000-deadbeef.json", "file")):
        d = PE.check_destination(ROOT / rel, kind=kind)
        assert d.relpath == rel, d
    return "the repo root's own private/ destinations are accepted"


@case
def case_a_committable_destination_is_refused():
    """The rule that is not about worktrees at all: inside the right checkout,
    at a path that checkout would happily commit."""
    assert PE.refusal(ROOT / "data" / "leak.json", kind="file") == "not_ignored"
    assert PE.refusal(ROOT / "index.html", kind="file") == "tracked_path"
    assert PE.refusal(ROOT / "private" / "README.md", kind="file") == "tracked_path", (
        "the committed private/ placeholder is TRACKED -- check-ignore alone "
        "reports it 'not ignored', which would send the operator to edit a "
        ".gitignore that is already correct")
    return "a path this checkout could commit is refused, tracked before unignored"


@case
def case_a_path_outside_every_registered_worktree_is_refused():
    with tempfile.TemporaryDirectory() as td:
        assert PE.refusal(pathlib.Path(td) / "anywhere", kind="dir") == "not_a_worktree"
    assert PE.refusal("/", kind="dir") in ("not_a_worktree", "different_repository")
    return "a temp directory and / are both refused"


@case
def case_a_dotdot_component_is_refused_rather_than_resolved():
    """`<worktree>/private/../elsewhere` cannot be normalized without following
    symlinks, and a caller-supplied '..' is exactly the argument shape this
    predicate exists for."""
    assert PE.refusal(ROOT / "private" / ".." / "data", kind="dir") == "unnormalized_path"
    return "'..' is refused, never lexically normalized"


@case
def case_the_register_is_read_from_this_checkout_not_from_the_destination():
    """A forged .git gitfile answers every probe the destination is asked. The
    predicate must never ask it -- the register comes from this module's own
    common dir."""
    with tempfile.TemporaryDirectory() as td:
        d = pathlib.Path(td) / "forged"
        d.mkdir()
        common = PE.self_common_git_dir()
        if not common:
            raise SkipCase("this checkout has no git common dir")
        (d / ".git").write_text(f"gitdir: {common}\n")
        assert PE.common_git_dir(str(d)) == common, (
            "the fixture is not a faithful forgery -- it must answer "
            "--git-common-dir exactly like a real worktree")
        assert PE.refusal(d / "private" / "x", kind="file") == "not_registered"
    return "a directory that CLAIMS this checkout is refused; only the register admits one"


def _abandon_worktree(td, name, mode):
    """A REGISTERED worktree of this checkout whose directory is no longer one.

    The register entry is real -- `git worktree add` wrote it -- and then the
    directory is removed WITHOUT `git worktree remove`, which is how a worktree
    is abandoned in practice: `rm -rf`, a wiped scratch directory, a reused
    path. `mode` says what is at the path afterwards:

      "repo"  an unrelated repository, created there by another project, which
              gitignores private/ as many do. The dangerous one.
      "plain" a plain directory in no repository.
      "gone"  nothing.

    THE ONLY REMOVAL IS THE ABANDONMENT ITSELF: `rm -rf` of the worktree
    directory this function created one line earlier, inside the case's own
    TemporaryDirectory. It is the fixture, not a cleanup step -- CLAUDE.md sec.4
    is about a cleanup invented inside a fixture that turned out to be pointed at
    something real, so the path is fenced to the case's tempdir by the assertion
    above and nothing else here deletes anything.

    What is left behind is a REGISTER ENTRY, and it cannot be handed back the
    ordinary way: measured on git 2.50.1, `git worktree remove --force` refuses a
    hijacked one ("is not a .git file") and `git worktree prune` keeps it while
    the directory exists -- which is the whole reason the entry survives to be
    believed. So the case wraps itself in _register_entries_confined_to(), which
    removes the admin directory of each entry that appeared during the case AND
    names a worktree inside the case's own tempdir. Not `git worktree prune`:
    prune would also remove the developer's unrelated entries whose directories
    happen to be missing -- an unmounted volume, a network share -- and those are
    not this suite's to touch.
    """
    path = pathlib.Path(td) / name
    assert path.parent == pathlib.Path(td), "the worktree must live in the case's tempdir"
    added = subprocess.run(
        ["git", "-C", str(ROOT), "worktree", "add", "--detach", str(path), "HEAD"],
        capture_output=True, text=True)
    if added.returncode != 0:
        raise SkipCase(f"could not create a worktree of this checkout: {added.stderr[:200]}")
    # os.rmdir/unlink on what git just created, one level at a time, is what
    # `rm -rf` does; the abandonment being reproduced IS the removal, and it is
    # fenced to the path this function created inside the case's tempdir.
    subprocess.run(["rm", "-rf", str(path)], check=True)
    assert not path.exists()
    if mode == "gone":
        return path
    (path / "private").mkdir(parents=True)
    if mode == "repo":
        subprocess.run(["git", "init", "-q", str(path)], capture_output=True, check=True)
        (path / ".gitignore").write_text("private/\n")
        subprocess.run(["git", "-C", str(path), "add", ".gitignore"],
                       capture_output=True, check=True)
        subprocess.run(["git", "-C", str(path), "-c", "user.email=t@t",
                        "-c", "user.name=t", "commit", "-qm", "ignore"],
                       capture_output=True, check=True)
    return path


@case
def case_a_stale_register_entry_cannot_admit_an_unrelated_repository():
    """FINDING: `git worktree list` is a RECORD of a directory, not a question
    asked of it, and this module believed the record.

        git worktree add --detach <path> HEAD    # a real entry, from this checkout
        rm -rf <path>                            # abandoned, never `worktree remove`
        mkdir <path>; git -C <path> init         # another project takes the path
        printf 'private/\\n' > <path>/.gitignore  # ... and ignores private/, as many do

        check_destination(<path>, kind='root')                     -> ACCEPTED
        check_destination(<path>/private/household.yaml, 'file')   -> ACCEPTED
        check_write_set(<path>, dirs=('private',),
                        leaves=('private/household.yaml',))        -> ACCEPTED

    Every check below the register was then asked of the FOREIGN repository's
    own git, which answered "ignored" perfectly truthfully about a repository
    this checkout does not own. That is the 2026-08-13 incident with the one
    detail that made a human notice removed: pvoutput did NOT ignore private/,
    so `git status` there showed `?? private/`. A receiving repo that DOES
    ignore it takes the same archive silently. `~/limits-wt/` on this machine is
    shared across projects with colliding issue numbers, so abandoned worktrees
    at reusable paths are the live configuration, not a contrived one.

    THE THREE STALE SHAPES ARE NOT THE SAME FACT and are asserted apart,
    because their remedies differ and a guard that reports one for another sends
    the reader to the wrong command:

      gone   -- dropped by _resolve_register() before any match, so the
                destination is refused for what it is (no directory there);
                `git worktree prune` clears the entry.
      plain  -- the directory exists, so it still matches; refused not_a_worktree,
                and prune clears the entry because the .git it recorded is gone.
      repo   -- the directory exists AND answers a common dir, just not ours;
                refused different_repository. Neither prune nor
                `git worktree remove --force` will clear it.

    And the shell is asked the same question about the same fixture. It was
    never vulnerable -- stage-private-data.sh asks `_common_git_dir "$DST_REAL"`
    of the destination itself before it consults the register -- so before this
    fix the two implementations DISAGREED on the hijacked fixture (shell
    REFUSED, python ACCEPTED) and now agree.
    """
    if not SCRIPT.is_file():
        raise SkipCase("stage-private-data.sh is not in this checkout")
    # Per SHAPE and per question, never one expected code for all three: the
    # vanished directory is refused before the register is consulted at all, so
    # its two path-shaped questions answer about the nearest existing ancestor
    # -- which is the tempdir, in no repository. Writing that down is the point
    # of the case; collapsing it would hide which fact did the refusing.
    expect = {
        "repo":  {"root": "different_repository", "file": "different_repository",
                  "set": "different_repository"},
        "plain": {"root": "not_a_worktree", "file": "not_a_worktree",
                  "set": "not_a_worktree"},
        "gone":  {"root": "no_such_destination", "file": "not_a_worktree",
                  "set": "no_such_destination"},
    }
    bad = []
    with tempfile.TemporaryDirectory() as td:
        # Every entry these fixtures leave behind is handed back on the way out,
        # and NOTHING ELSE IS: see _register_entries_confined_to(). The `git
        # worktree prune` that used to stand here removed every entry in the
        # developer's register whose directory happened to be missing.
        with _register_entries_confined_to(td):
            src = _synthetic_src(td)
            for mode, want in sorted(expect.items()):
                path = _abandon_worktree(td, f"abandoned-{mode}", mode)
                register = subprocess.run(
                    ["git", "-C", str(ROOT), "worktree", "list", "--porcelain"],
                    capture_output=True, text=True, check=True).stdout
                listed = f"worktree {os.path.realpath(path)}" in register.splitlines()
                if mode != "gone" and not listed:
                    bad.append(f"{mode}: git no longer names the abandoned path, so "
                               "the fixture cannot prove a stale entry is refused")
                got = {
                    "root": _single_verdict(path, "root"),
                    "file": _single_verdict(path / "private" / "household.yaml", "file"),
                    "set": _python_verdict(path, src),
                }
                for label in sorted(got):
                    if got[label] != want[label]:
                        bad.append(f"{mode}/{label}: {got[label] or 'ACCEPTED'}, "
                                   f"expected {want[label]}")
                if mode == "repo":
                    shell = _shell_verdict(_run_shell(src, path, cwd=td))
                    if shell != want["set"]:
                        bad.append(f"{mode}: stage-private-data.sh said {shell!r} and "
                                   f"the python side {want['set']!r} -- the two "
                                   "implementations disagree on a stale entry")

            # The fourth shape is a RACE and has no fixture: the entry resolves
            # in _resolve_register() and its directory is gone by the time the
            # confirmation asks. It is asked of the helper directly because
            # nothing can produce it through a public door, and it is asked at
            # all because the ORDER of the two branches decides the message --
            # common_git_dir() answers None for a vanished directory exactly as
            # it does for a plain one, so a confirmation that tested "no common
            # dir" first would tell the reader somebody had put a directory
            # there. Gone is reported as gone.
            gone = pathlib.Path(td) / "never-existed"
            try:
                PE._confirm_register_entry(str(gone), PE.self_common_git_dir())
                bad.append("_confirm_register_entry accepted a vanished entry")
            except PE.DestinationRefused as e:
                if e.reason != "no_such_destination" or "PRUNABLE" not in e.detail:
                    bad.append(f"a vanished register entry is reported as "
                               f"{e.reason} ({e.detail[:60]!r}), not as prunable")
    assert not bad, bad
    return ("a register entry whose directory is now an unrelated repository, a "
            "plain directory, or gone is refused with its own reason through both "
            "public APIs; the shell agrees on the hijacked one")


@case
def case_the_suite_removes_only_the_register_entries_it_created():
    """FINDING: this suite ran `git worktree prune` against the developer's REAL
    checkout, and prune is not scoped.

    The case above leaves register entries that cannot be handed back the
    ordinary way, so its finally pruned. Prune removes EVERY entry whose
    directory is missing, not only the ones a fixture left: a developer with a
    worktree on an unmounted volume, a network share, or a directory being
    rebuilt loses that registration by running this suite -- or
    analysis/check_coverage.sh, which now runs it -- and has to `git worktree
    repair` or add it again.

    The fixture is a BYSTANDER: a registered worktree created here, its
    directory then removed, exactly the state prune exists to clear. It must
    survive a confined block that creates and abandons its own worktree, and the
    block's own entries must be gone. Both halves, because a cleanup that
    removes nothing is not a fix.

    Every removal here is fenced to something this case created: the worktree
    directory lives in this case's own TemporaryDirectory (asserted), and the
    one admin entry removed at the end is the one that appeared when this case
    ran `git worktree add`.
    """
    admin = _register_admin_dir()
    if admin is None:
        raise SkipCase("this checkout has no git common dir, so it has no register")
    with tempfile.TemporaryDirectory() as bystander_td:
        before = _register_entry_names(admin)
        path = pathlib.Path(bystander_td) / "bystander"
        assert path.parent == pathlib.Path(bystander_td), "the fixture must be fenced"
        added = subprocess.run(
            ["git", "-C", str(ROOT), "worktree", "add", "--detach", str(path), "HEAD"],
            capture_output=True, text=True)
        if added.returncode != 0:
            raise SkipCase(f"could not create a worktree of this checkout: "
                           f"{added.stderr[:200]}")
        appeared = _register_entry_names(admin) - before
        assert len(appeared) == 1, (
            f"`git worktree add` wrote {sorted(appeared)} register entries; this "
            "case can only clean up after itself if it knows which one is its own")
        bystander = appeared.pop()
        try:
            # The abandonment being reproduced IS this removal, of the directory
            # created three lines up inside this case's own tempdir.
            subprocess.run(["rm", "-rf", str(path)], check=True)
            assert not path.exists()
            with tempfile.TemporaryDirectory() as td:
                with _register_entries_confined_to(td):
                    own = pathlib.Path(td) / "own"
                    assert own.parent == pathlib.Path(td), "the fixture must be fenced"
                    subprocess.run(
                        ["git", "-C", str(ROOT), "worktree", "add", "--detach",
                         str(own), "HEAD"], capture_output=True, check=True)
                    made = _register_entry_names(admin) - before - {bystander}
                    assert made, "the block created no register entry to hand back"
                    subprocess.run(["rm", "-rf", str(own)], check=True)
                left = _register_entry_names(admin)
            still_there = sorted(made & left)
            assert not still_there, (
                f"the block did not hand back the entries it created: {still_there}")
            assert bystander in left, (
                "a register entry this suite did not create, whose directory is "
                "missing, was removed by running it. That is `git worktree prune`'s "
                "reach, not this suite's: the developer's worktree on an unmounted "
                "volume is the same state, and it now needs `git worktree repair`")
        finally:
            shutil.rmtree(admin / bystander, ignore_errors=True)
    return ("a confined block hands back its own register entries and leaves a "
            "missing-directory entry it did not create registered")


@case
def case_a_real_registered_worktree_is_still_accepted_through_a_symlinked_parent():
    """The accepting half of the case above, and the one the fix could plausibly
    have broken: the register entry is re-asked which repository it is in, and a
    legitimate worktree must still answer this checkout.

    Reached through a SYMLINKED PARENT as well, because symlinks above the root
    are resolved on purpose (on macOS /tmp and /var are links, so every fixture
    here already arrives through one) while links at or below the root are
    refused. A confirmation asked of the literal path instead of the resolved
    root would refuse the legitimate destination and leave the hijack refused
    for the wrong reason.
    """
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            via = pathlib.Path(td) / "reached-through-a-link"
            via.symlink_to(pathlib.Path(td), target_is_directory=True)
            assert os.path.realpath(via / wt.name) == os.path.realpath(wt)
            for path, kind in ((wt, "root"),
                               (wt / "private" / "cache", "dir"),
                               (wt / "private" / "cache" / "x.json", "file"),
                               (via / wt.name, "root"),
                               (via / wt.name / "private" / "cache", "dir"),
                               (via / wt.name / "private" / "cache" / "x.json", "file")):
                got = _single_verdict(path, kind)
                assert got is None, (
                    f"a legitimate registered worktree was refused ({got}) for "
                    f"{path} as {kind}")
    return ("a registered worktree of this checkout is still accepted, literally "
            "and through a symlinked parent, for every kind")


@case
def case_an_unreadable_register_refuses_rather_than_admits():
    """Fail closed. git always reports at least the main worktree, so an empty
    listing means the question went unanswered -- which must not read as 'no
    restrictions'.

    Asked through the private door: `worktrees=` REPLACES the register, so it is
    not on a public signature (PUBLIC_PARAMS). An empty list is the one value of
    it that cannot weaken anything, and it is still reached the same way -- a
    test that kept a public route open for its own convenience would be arguing
    against the thing it tests.
    """
    assert _private_verdict(ROOT / "private" / "x", kind="file",
                            worktrees=[]) == "register_unavailable"
    # A register naming only directories that do not exist is the same fact: the
    # entries resolve to nothing and are dropped, exactly as a stale entry from
    # git's own register is, so it fails closed rather than falling through to a
    # membership question it cannot answer.
    assert _private_verdict(ROOT / "private" / "x", kind="file",
                            worktrees=["/no/such/worktree"]) == "register_unavailable"
    return "an empty or wholly stale worktree register refuses every destination"


@case
def case_a_supplied_register_is_normalized_the_way_the_read_one_is():
    """The asymmetry that made `worktrees=` behave differently depending on how
    the caller SPELLED a path.

    _locate_worktree() matches by resolving each literal ancestor of the
    destination and comparing against the register. registered_worktrees()
    resolves what it reads from git; a SUPPLIED register used to be compared
    raw. So one directory, three spellings, three answers:

        worktrees=[realpath(repo)]   -> ACCEPTED
        worktrees=[repo]             -> different_repository   (macOS /var, ...)
        worktrees=[symlink_to(repo)] -> different_repository

    It only ever worked because check_write_set() happens to pass
    Destination.worktree, which is already resolved. That is a property of one
    call site, not of the parameter, and the next internal caller -- the only
    kind there can be now -- would have been told "different repository" about a
    directory that is the very worktree it just verified.

    Both registers now go through _resolve_register(), so this case asserts the
    three spellings AGREE rather than asserting any one verdict. Needs no
    private archive: the fixture is a throwaway repository.
    """
    with tempfile.TemporaryDirectory() as td:
        repo = pathlib.Path(td) / "repo"
        repo.mkdir()
        subprocess.run(["git", "init", "-q", str(repo)], check=True, capture_output=True)
        (repo / ".gitignore").write_text("scratch/\n")
        link = pathlib.Path(td) / "reached-through-a-link"
        link.symlink_to(repo, target_is_directory=True)
        target = repo / "scratch" / "x"

        spellings = {
            "realpath": os.path.realpath(repo),
            "literal": str(repo),
            "symlink": str(link),
        }
        got = {name: _private_verdict(target, kind="dir", worktrees=[p])
               for name, p in spellings.items()}
        assert len(set(got.values())) == 1, (
            f"the same registered directory gets different verdicts depending on "
            f"how it is spelled in the register: {got}")
        assert got["realpath"] is None, (
            f"the fixture stopped being an accepting one ({got['realpath']}) -- it "
            "has to accept, or agreeing verdicts prove nothing")

    # And the two registers share ONE normalizer, so they cannot drift back
    # apart: the function git's own listing is resolved by is the function a
    # supplied list is resolved by.
    tree = ast.parse((ANALYSIS / "private_egress.py").read_text())
    users = sorted({fn.name for fn in ast.walk(tree)
                    if isinstance(fn, ast.FunctionDef)
                    for n in ast.walk(fn)
                    if isinstance(n, ast.Call)
                    and getattr(n.func, "id", "") == "_resolve_register"})
    assert users == ["_check_destination", "registered_worktrees"], (
        f"_resolve_register() is called from {users}; the read register and the "
        "supplied one must both go through it, or one side of _locate_worktree's "
        "comparison is resolved and the other is not")
    return ("a supplied register is resolved exactly as the one read from git: "
            f"{len(spellings)} spellings of one worktree, one verdict")


@case
def case_a_symlinked_component_below_the_worktree_root_is_refused():
    """Symlinks ABOVE the root are resolved and fine (on macOS /tmp is one);
    below it they are a route back out of the tree that just passed every
    check."""
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            outside = pathlib.Path(td) / "outside"
            outside.mkdir()
            (wt / "private" / "cache").symlink_to(outside, target_is_directory=True)
            assert _single_verdict(wt / "private" / "cache", "dir") == "symlink_component"
            assert _single_verdict(wt / "private" / "cache" / "deep" / "file.json",
                                   "file") == "symlink_component", \
                "a link above the leaf must still be seen"
            # and the same worktree, without the link, is accepted
            assert _single_verdict(wt / "private" / "real_cache", "dir") is None
    return "a symlinked component at or below the worktree root is refused, at any depth"


@case
def case_a_special_file_and_a_hard_link_are_refused_at_a_leaf():
    """THROUGH THE PUBLIC SINGLE-PATH API, which is the whole of the fix here:
    these checks used to be reachable only via check_write_set(), so
    check_destination() -- the entry point the argument-derived writers call --
    accepted a FIFO and accepted a hard link to a file outside the worktree, and
    the caller's ordinary overwrite then rewrote the outside inode.

    Neither is a symlink, so the component walk cannot see either: a FIFO blocks
    the open (or hands the bytes to a reader), a second name on the inode makes
    a file elsewhere a copy of the data.
    """
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            priv = wt / "private"
            os.mkfifo(priv / "fifo.json")
            elsewhere = pathlib.Path(td) / "elsewhere.json"
            elsewhere.write_text("{}\n")
            os.link(elsewhere, priv / "hard.json")
            (priv / "plain.json").write_text("{}\n")
            for name, kind, expect in (("fifo.json", "file", "special_file"),
                                       ("hard.json", "file", "hard_link"),
                                       ("plain.json", "file", None)):
                got = _single_verdict(priv / name, kind)
                assert got == expect, f"{name}: expected {expect}, got {got}"
            assert stat.S_ISFIFO(os.lstat(priv / "fifo.json").st_mode)
            assert os.lstat(elsewhere).st_nlink == 2, (
                "the fixture must really be a second name for an inode outside "
                "the worktree, or the case proves nothing")
    return ("a FIFO and a hard-linked file are refused by check_destination() "
            "itself, where a plain file is not")


@case
def case_a_directory_and_a_file_are_refused_in_each_other_s_slot():
    """The other half of what the destination KIND buys: the same path is
    accepted or refused according to what the caller says it will write there.
    A directory where a file goes is not overwritten, it is written INSIDE --
    the run reports success and the file is not there; a file where a directory
    goes fails the caller's own mkdir, or worse, gets truncated."""
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            priv = wt / "private"
            (priv / "adir").mkdir()
            (priv / "afile.json").write_text("{}\n")
            for rel, kind, expect in (("adir", "dir", None),
                                      ("adir", "file", "special_file"),
                                      ("afile.json", "file", None),
                                      ("afile.json", "dir", "not_a_directory"),
                                      ("afile.json", "tree", "not_a_directory")):
                got = _single_verdict(priv / rel, kind)
                assert got == expect, f"{rel} as {kind}: expected {expect}, got {got}"
    return "a directory and a regular file are each refused in the other's slot"


@case
def case_a_non_directory_intermediate_component_is_refused():
    """FINDING: the component walk required every existing component not to be a
    LINK, and required nothing else of it. So a regular file one level up made
    the whole path below it acceptable:

        printf 'blocker\\n' > <worktree>/private/blocker
        check_destination(<worktree>/private/blocker/leaf.json, kind='file')
            -> ACCEPTED

    and the caller that believed it then could not create the path at all
    (FileExistsError; ENOTDIR one level deeper). No data escapes -- which is why
    this is the lower-severity half -- but the module answers one question, "may
    private-derived files be written here", and the answer was wrong. A FIFO or
    a device node in an intermediate component is the same shape and gets the
    same answer, because for a component above the last the only question is
    whether it is a directory.

    NO NEW REFUSAL CODE. `not_a_directory` is already defined as "a path that
    must be a directory exists and is not one", and _check_leaf() already
    answers it for a FIFO or a regular file in a DIRECTORY slot; an intermediate
    component is a directory slot whatever the leaf's kind is, so the same fact
    gets the same code and one remedy stays one vocabulary entry. It is also the
    code stage-private-data.sh's "a destination path exists and is not a
    directory" already maps to, so the agreement table needs no new mapping.
    What did change is API_REACH: the leaf-slot form is reachable only for
    kind='dir'/'tree', while the component form is reachable for kind='file'
    too, and that widening is asserted by the reach case rather than declared.
    """
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            priv = wt / "private"
            (priv / "blocker").write_text("not a directory\n")
            os.mkfifo(priv / "pipe")
            (priv / "realdir").mkdir()
            bad = []
            for rel, kind, expect in (
                    ("blocker/leaf.json", "file", "not_a_directory"),
                    ("blocker/sub/deep.json", "file", "not_a_directory"),
                    ("blocker/sub", "dir", "not_a_directory"),
                    ("blocker/sub", "tree", "not_a_directory"),
                    ("pipe/leaf.json", "file", "not_a_directory"),
                    # ... and the accepting half in the same position: a real
                    # directory there, and a path whose intermediate components
                    # do not exist yet, are both ordinary destinations.
                    ("realdir/leaf.json", "file", None),
                    ("not-created-yet/deep/leaf.json", "file", None)):
                got = _single_verdict(priv / rel, kind)
                if got != expect:
                    bad.append(f"private/{rel} as {kind}: {got or 'ACCEPTED'}, "
                               f"expected {expect or 'ACCEPTED'}")
            # The whole-set API asks the same question of the same path.
            for leaf, expect in (("private/blocker/leaf.json", "not_a_directory"),
                                 ("private/pipe/leaf.json", "not_a_directory"),
                                 ("private/realdir/leaf.json", None)):
                try:
                    PE.check_write_set(wt, leaves=(leaf,))
                    got = None
                except PE.DestinationRefused as e:
                    got = e.reason
                if got != expect:
                    bad.append(f"check_write_set(leaves=({leaf!r},)): "
                               f"{got or 'ACCEPTED'}, expected {expect or 'ACCEPTED'}")
            assert not bad, bad

            # The fixture is what it claims, and the ACCEPT really was wrong:
            # the caller this module answers for cannot create that path.
            assert stat.S_ISFIFO(os.lstat(priv / "pipe").st_mode)
            try:
                (priv / "blocker" / "leaf.json").parent.mkdir(parents=True)
                raise AssertionError(
                    "the blocker fixture is not a blocker -- the caller created "
                    "the directory, so accepting the path was not wrong")
            except OSError as e:
                assert isinstance(e, (FileExistsError, NotADirectoryError)), e
    OBSERVED.add(("file", "not_a_directory"))
    return ("a regular file or a FIFO in an intermediate component is refused "
            "not_a_directory for every leaf kind, through both public APIs")


@case
def case_the_worktree_root_itself_is_not_an_ordinary_destination():
    """FINDING 1, direct: check_destination(<a registered worktree root>) used
    to be ACCEPTED, because an empty relpath fell straight through the
    ignore-requirement guard. A writer handed the checkout root -- an
    argument-derived cache or manifest directory pointed one level too high --
    would have put private-derived files where every one of them is
    committable.

    kind='root' still accepts it, because that is a different question: stage an
    archive INTO this worktree, then declare the paths to check_write_set()."""
    assert PE.refusal(ROOT, kind="dir") == "worktree_root_itself"
    assert PE.refusal(ROOT, kind="tree") == "worktree_root_itself"
    assert PE.refusal(ROOT, kind="file") == "worktree_root_itself"
    assert PE.refusal(ROOT, kind="root") is None, (
        "the root question must still accept a registered worktree root, or "
        "check_write_set() refuses every legitimate staging destination")
    OBSERVED.update({("dir", "worktree_root_itself"), ("tree", "worktree_root_itself"),
                     ("file", "worktree_root_itself")})
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            # ... and on a worktree that is not the one this module lives in,
            # so the refusal is about being a root and not about being THIS root.
            assert PE.refusal(wt, kind="dir") == "worktree_root_itself"
            assert PE.refusal(wt / "private" / "cache", kind="dir") is None
    return "a worktree root is refused for every ordinary kind and accepted only as a root"


@case
def case_the_public_api_cannot_be_asked_without_a_destination_kind():
    """Why a required argument rather than a check_leaf=True flag: a flag has to
    have a default, and a default that is safe for one caller is the weaker
    check for the next one who does not know it is there. Omitting the kind is a
    TypeError before any work happens; naming a kind that does not exist is a
    ValueError, not a refusal -- a caller who cannot say what it is writing has
    a bug in itself, and must not be able to spell that bug as 'accepted'."""
    for call in (lambda: PE.check_destination(ROOT / "private" / "x"),
                 lambda: PE.refusal(ROOT / "private" / "x")):
        try:
            call()
        except TypeError as e:
            assert "kind" in str(e), e
        else:
            raise AssertionError("the kind is not required -- a caller can still get "
                                 "the weaker check by saying nothing")
    for bad in ("leaf", "", None, "DIR"):
        try:
            PE.check_destination(ROOT / "private" / "x", kind=bad)
        except ValueError as e:
            assert "kind" in str(e), e
        except PE.DestinationRefused as e:
            raise AssertionError(f"kind={bad!r} produced a refusal ({e.reason}) rather "
                                 "than a programming error")
        else:
            raise AssertionError(f"kind={bad!r} was accepted")
    return f"the kind is required, and only {list(PE.KINDS)} are accepted"


# The module's PUBLIC entry points and every parameter each one takes -- as an
# ALLOWLIST, with what each parameter DESCRIBES written next to it.
#
# The generalisation of the defect below. Three separate keywords have now been
# found on a public signature that did not describe the destination but weakened
# the answer about it (require_ignored=, worktrees=, env=), and each was found by
# somebody reading the signature. A set of names alone cannot tell the next one
# apart from a legitimate addition; a set of names with a stated ROLE can, because
# adding a fourth weakener here means writing down a description of it that is
# false, under review, next to three that are true.
#
# What this table CAN check mechanically is the exact parameter set -- a keyword
# added to a public door and not classified here fails at once -- plus, through
# PRIVATE_DOORS below, that every known weakener is on the private side and only
# there. What it cannot check is whether a NEW parameter weakens a check; no test
# can. It gets the reader to the one place where a human decides, which is what
# the earlier version of this table was for and what it did not quite say.
PUBLIC_PARAMS = {
    "check_destination": {
        "path": "WHICH path the caller will write to",
        "kind": "WHAT it will write there -- and its four values are all equally "
                "strong, so there is no weak one to fall into",
    },
    "refusal": {
        "path": "as check_destination",
        "kind": "as check_destination",
        "kw":   "forwarded verbatim to check_destination(), so it is bounded by "
                "that signature and can carry nothing this table does not list. "
                "Asserted below rather than assumed",
    },
    "check_write_set": {
        "root":        "WHICH worktree root the set is staged into",
        "dirs":        "WHICH paths, as directories written into non-recursively",
        "recursive":   "WHICH paths, as directories a recursive copy descends",
        "leaves":      "WHICH paths, as regular files -- a glob among them names "
                       "fewer paths, never a laxer check on one, and never no "
                       "check at all: a pattern that matches nothing is checked "
                       "as the literal it is",
        "glob_source": "WHICH tree a leaf pattern is expanded against. A wrong "
                       "one names FEWER leaves than the copy will write, and "
                       "that is all it can do -- it can no longer take a "
                       "declared pattern out of the check entirely, because a "
                       "source that cannot be listed is refused and a pattern "
                       "that matches nothing is still evaluated. It describes "
                       "the destination set; it cannot waive the question asked "
                       "of any part of it",
    },
}

# The parameters that WEAKEN a check, what each can manufacture, and the private
# door that carries it. Each was reachable from a public signature at some point
# in this module's history, and each is now spellable only from inside it.
WEAKENERS = {
    "require_ignored": "skips the ignore/tracked question entirely, so the "
                       "TRACKED index.html is accepted",
    "worktrees":       "replaces the register, so a gitignored path in an "
                       "UNRELATED repository is accepted -- the 2026-08-13 "
                       "shape, through a keyword",
    "env":             "replaces the environment the probes run in, PATH "
                       "included, so it decides WHICH `git` answers them: a "
                       "shim ahead of the real one says 'ignored' about "
                       "anything and data/leak.json is accepted",
}

# public entry point -> (the private door it delegates to, the weakeners that
# door carries). Both directions are asserted: the private door must carry
# exactly these beyond its public face, so moving one back out to the public
# signature fails HERE as well as in PUBLIC_PARAMS -- two locks, because a
# single one can be opened by the same edit that opens the door.
PRIVATE_DOORS = {
    "check_destination": ("_check_destination", {"require_ignored", "worktrees", "env"}),
    "check_write_set":   ("_check_write_set", {"env"}),
}


@case
def case_no_public_entry_point_can_weaken_a_check():
    """FINDINGS 2-4: three checks had a public off switch, found one at a time.

        check_destination(ROOT/"index.html", kind="file")
            -> REFUSED [tracked_path]
        check_destination(ROOT/"index.html", kind="file", require_ignored=False)
            -> ACCEPTED                            on the repo's own TRACKED file

        check_destination(<other repo>/private/x, kind="dir")
            -> REFUSED [different_repository]
        check_destination(<other repo>/private/x, kind="dir",
                          worktrees=[realpath(<other repo>)])
            -> ACCEPTED               a gitignored path in an UNRELATED checkout,
                                      which is the 2026-08-13 incident exactly

        check_destination(ROOT/"data/leak.json", kind="file")
            -> REFUSED [not_ignored]
        check_destination(ROOT/"data/leak.json", kind="file", env=<PATH whose
                          first `git` is a shim exiting 0 for check-ignore>)
            -> ACCEPTED                       and check_write_set(env=...) too

    Each passed every OTHER check -- symlink walk, register, leaf, kind -- so in
    all three the refusal that did not happen is the only thing missing.

    Each capability is legitimate for exactly one internal caller and still
    exists: check_write_set() asks the committability question itself and then
    hands the paths below the root through with the exemption, in one
    already-verified worktree, in one environment. All three moved to the
    PRIVATE _check_destination()/_check_write_set(), which the public doors are
    one-line delegations to. So they were made unreachable, not deleted --
    asserted both ways below, because a "fix" that deleted them would make
    check_write_set() re-ask the ignore question underneath an answered path and
    change the verdicts the agreement table compares.

    Why signatures and not a convention: this module's whole argument is that a
    check which can be waived will be waived. That is why `kind` is required
    rather than defaulted, and the `recursive` hole was require_ignored being
    passed without the phase meant to justify it. `env=` was the sharpest of the
    three -- a TEST-ONLY parameter sitting on the door an argument-derived
    writer calls.

    ON env= AND HOME, so a later reader does not re-open it and reach for the
    sanitizer list instead. The env= reproduction USED to be a forged HOME whose
    .gitconfig set core.excludesFile, and it is not any more, because that hole
    was closed for real (issue #193): sanitized_env() now switches the global,
    XDG and system configuration off for every probe, so the same fixture is
    refused not_ignored whether it is handed over as a parameter or set in the
    process. HOME is STILL deliberately absent from the sanitizer lists -- it
    supplies a legitimate INPUT to the real repository's answer rather than
    replacing WHICH repository answers, and clearing it would break the
    credential and ssh machinery of any git command a later edit adds. What
    replaced it was the narrower instrument, not the bigger hammer.

    So what keeps env= a weakener is one step further out: it replaces the WHOLE
    environment the probes run in, and PATH decides WHICH `git` binary answers.
    A shim named `git` ahead of the real one, exiting 0 for check-ignore and
    execing the real git for everything else, turns REFUSED [not_ignored] into
    ACCEPTED. No sanitizer closes that -- an env with no usable PATH cannot run
    git at all -- so the lever remains the REACH of the parameter, which is this
    case. That is a stronger reason for keeping it off a public door than the
    HOME one was, not a weaker one: it cannot be fixed, only kept unreachable.
    """
    tracked = ROOT / "index.html"
    assert tracked.is_file(), f"{tracked} is missing -- pick another tracked file"
    assert _single_verdict(tracked, "file") == "tracked_path", (
        "the reproduction's premise is gone: this tracked path is no longer "
        "refused even with the check ON")

    with tempfile.TemporaryDirectory() as td:
        # One reproduction per weakener, each a value that REALLY manufactures
        # an acceptance -- proved in step 1a against the private door, because a
        # "reproduction" whose value happened to be inert would prove only that
        # the keyword is now spelled somewhere else.
        other = pathlib.Path(td) / "unrelated-project"
        other.mkdir()
        subprocess.run(["git", "init", "-q", str(other)], check=True, capture_output=True)
        (other / ".gitignore").write_text("private/\n")
        # A forged HOME no longer manufactures anything (issue #193), and that
        # is asserted here rather than merely stated -- if the isolation is ever
        # reverted, this fails and points at the case that owns it.
        home = pathlib.Path(td) / "home"
        home.mkdir()
        (home / "excludes").write_text("leak.json\n")
        (home / ".gitconfig").write_text(
            f"[core]\n\texcludesFile = {home / 'excludes'}\n")
        assert _private_verdict(ROOT / "data" / "leak.json", kind="file",
                                env=dict(os.environ, HOME=str(home))) == "not_ignored", (
            "a forged HOME manufactured the 'ignored' verdict again -- the "
            "configuration isolation in private_egress.sanitized_env() is gone; "
            "see case_a_global_excludes_file_cannot_make_a_committable_"
            "destination_acceptable")
        forged = dict(os.environ,
                      PATH=str(_git_shim(pathlib.Path(td))) + os.pathsep
                           + os.environ.get("PATH", ""))

        fixtures = {
            "require_ignored": (tracked, "file", False,
                                "the repo's own TRACKED report file"),
            "worktrees":       (other / "private" / "x", "dir",
                                [os.path.realpath(other)],
                                "a gitignored path in an UNRELATED repository"),
            "env":             (ROOT / "data" / "leak.json", "file", forged,
                                "a committable path a shimmed `git` on PATH "
                                "reports as ignored"),
        }
        assert set(fixtures) == set(WEAKENERS), (
            f"no reproduction for {sorted(set(WEAKENERS) ^ set(fixtures))} -- a "
            "weakener classified but never typed at a public door is a claim, "
            "not a test")

        # 1a. Every value is potent, and the capability still exists where it is
        #     earned: refused with the strong answer, ACCEPTED with the weak one.
        #     This is also the "moved, not deleted" half -- a fix that deleted
        #     the exemption would make the whole-set checker re-ask the ignore
        #     question underneath an answered path and change the verdicts the
        #     agreement table compares.
        for keyword, (path, kind, value, what) in sorted(fixtures.items()):
            strong = _private_verdict(path, kind=kind)
            assert strong is not None, (
                f"the {keyword}= reproduction lost its premise: {what} is no longer "
                "refused with the check ON, so accepting it proves nothing")
            weak = _private_verdict(path, kind=kind, **{keyword: value})
            assert weak is None, (
                f"{keyword}={value!r} did not manufacture an acceptance ({weak}) on "
                f"{what}; without that this case tests a keyword that never worked")
        # ... including through the whole-set door env= used to sit on.
        PE._check_write_set(ROOT, dirs=(), recursive=(),
                            leaves=("data/leak.json",), glob_source=None, env=forged)

        # 1b. Behavioral: not spellable through ANY public door. TypeError, not a
        #     refusal and not a Destination -- it is a bug in the caller, not a
        #     verdict about the path.
        for keyword, (path, kind, value, what) in sorted(fixtures.items()):
            for describe, call in (
                    ("check_destination",
                     lambda p=path, k=kind, w=keyword, v=value:
                     PE.check_destination(p, kind=k, **{w: v})),
                    ("refusal",
                     lambda p=path, k=kind, w=keyword, v=value:
                     PE.refusal(p, kind=k, **{w: v})),
                    ("check_write_set",
                     lambda w=keyword, v=value:
                     PE.check_write_set(ROOT, leaves=("data/leak.json",), **{w: v}))):
                try:
                    got = call()
                except TypeError as e:
                    assert keyword in str(e), (
                        f"{describe}({keyword}=...) raised a TypeError that does "
                        f"not name the keyword: {e}")
                except PE.DestinationRefused as e:
                    raise AssertionError(
                        f"{describe}({keyword}=...) produced a refusal ({e.reason}) "
                        "rather than rejecting the keyword -- a caller that types "
                        "it must learn it does not exist, not that this one path "
                        "happened to fail")
                else:
                    raise AssertionError(
                        f"{describe}({keyword}=...) returned {got!r} on {what}: an "
                        "ordinary caller can still weaken this check -- "
                        f"{WEAKENERS[keyword]}")

    # 2. Structural: every public signature is exactly the allowlist, each entry
    #    says what it DESCRIBES, and none can smuggle a keyword through.
    for name, declared in PUBLIC_PARAMS.items():
        params = inspect.signature(getattr(PE, name)).parameters
        assert set(params) == set(declared), (
            f"{name}() takes {sorted(set(params) ^ set(declared))} that PUBLIC_PARAMS "
            "does not classify. Add it here with what it DESCRIBES about the "
            "destination -- and if it turns a check OFF instead, it belongs on the "
            "private door, where a caller outside the module cannot reach it")
        thin = sorted(k for k, why in declared.items() if len(why) < 20)
        assert not thin, (
            f"{name}() has parameter(s) {thin} listed with no stated role. This table "
            "is an allowlist of parameters that only DESCRIBE the destination; an "
            "entry with nothing written next to it classifies nothing")
        assert not set(declared) & set(WEAKENERS), (
            f"{name}() declares {sorted(set(declared) & set(WEAKENERS))}, which "
            "WEAKENERS says weakens a check. A public door may not carry it")
        var_kw = [p for p in params.values() if p.kind is inspect.Parameter.VAR_KEYWORD]
        if var_kw:
            # refusal(**kw) is bounded by check_destination's own signature, which
            # the loop above pins. Asserted, not assumed: a **kw forwarded to
            # something laxer would put the keyword straight back.
            assert name == "refusal", (
                f"{name}() takes **{var_kw[0].name}, so any keyword reaches whatever "
                "it forwards to")

    # 3. The capabilities still exist where they are earned, on the private side
    #    and only there. The second lock: a weakener moved back onto a public
    #    signature fails here as well as in PUBLIC_PARAMS.
    for public, (private, carried) in PRIVATE_DOORS.items():
        pub = set(inspect.signature(getattr(PE, public)).parameters)
        priv = set(inspect.signature(getattr(PE, private)).parameters)
        assert priv - pub == carried, (
            f"{private}() carries {sorted(priv - pub)} beyond {public}(); "
            f"PRIVATE_DOORS declares {sorted(carried)}. A weakener that moved out "
            "to the public signature shows up here")
        assert not carried - set(WEAKENERS), (
            f"{private}() is declared to carry {sorted(carried - set(WEAKENERS))}, "
            "which WEAKENERS does not describe")

    # 4. Each public door is a one-line delegation to its private one, passing
    #    the STRONG value of every weakener as a literal.
    tree = ast.parse((ANALYSIS / "private_egress.py").read_text())
    tops = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    strong_literals = {"require_ignored": True, "worktrees": None, "env": None}
    for public, (private, carried) in PRIVATE_DOORS.items():
        body = [n for n in tops[public].body
                if not (isinstance(n, ast.Expr) and isinstance(n.value, ast.Constant))]
        assert len(body) == 1 and isinstance(body[0], ast.Return), (
            f"{public}() is no longer a single delegation -- two bodies drift, and "
            "the public one is the one nobody exercises with the keyword")
        call = body[0].value
        assert isinstance(call, ast.Call) and getattr(call.func, "id", "") == private, (
            f"{public}() must delegate to {private}()")
        for keyword in sorted(carried):
            passed = [k.value for k in call.keywords if k.arg == keyword]
            assert len(passed) == 1 and isinstance(passed[0], ast.Constant) \
                and passed[0].value is strong_literals[keyword], (
                f"{public}() must pass {keyword}={strong_literals[keyword]!r} as a "
                "literal: anything computed can be computed to the weak value")

    # ... and nothing else in the module reaches a private door.
    for private, entitled in (("_check_destination",
                               ["_check_write_set", "check_destination"]),
                              ("_check_write_set", ["check_write_set"])):
        callers = sorted({name for name, fn in tops.items()
                          for n in ast.walk(fn)
                          if isinstance(n, ast.Call)
                          and getattr(n.func, "id", "") == private})
        assert callers == entitled, (
            f"{private}() is called from {callers}, expected {entitled}; only the "
            "public delegation and the whole-set checker -- which asks the "
            "committability question itself -- are entitled to these")
    return (f"none of the {len(WEAKENERS)} weakening keywords is spellable at any of "
            f"the {len(PUBLIC_PARAMS)} public entry points, and each still works "
            "from the private door that earns it")


@case
def case_check_write_set_owns_no_refusal_of_its_own():
    """The structural half of the asymmetry question: every refusal reachable
    through check_write_set() must be reachable through check_destination()
    too, or the agreement table can be complete for one API and still miss a
    hole in the other -- which is exactly what happened.

    Proved by reading the module: the whole-set checker raises nothing itself.
    It asks the single-path checker about the root and about every path below
    it, and _require_uncommittable() -- which that checker also asks -- about
    the declared set.

    Read off _check_write_set(), which is where the body lives now that `env=`
    has been taken off the public signature. Same body: check_write_set() is a
    one-line delegation to it, asserted by
    case_no_public_entry_point_can_weaken_a_check.
    """
    tree = ast.parse((ANALYSIS / "private_egress.py").read_text())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_check_write_set")
    raises = [n.lineno for n in ast.walk(fn)
              if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call)
              and getattr(n.exc.func, "id", "") == "DestinationRefused"]
    assert not raises, (
        f"_check_write_set() raises a refusal of its own at line(s) {raises} -- move "
        "the check into the single-path checker behind a kind, or that API silently "
        "has one fewer check than the whole-set one")
    called = {n.func.id for n in ast.walk(fn)
              if isinstance(n, ast.Call) and isinstance(n.func, ast.Name)}
    assert "_check_destination" in called, (
        "_check_write_set() no longer routes through the single-path checker, so "
        "the two can drift again")
    assert "_check_leaf" not in called and "_scan_tree" not in called, (
        "_check_write_set() reaches past the single-path checker to a private check "
        "-- that is the shape that left the single-path API weaker than this one")
    # The ROOT call takes no exemption. It is the one call here that must not:
    # a root's own committability is asked by nobody else, and this is the
    # question stage-private-data.sh is being compared against.
    root_calls = [n for n in ast.walk(fn)
                  if isinstance(n, ast.Call)
                  and getattr(n.func, "id", "") == "_check_destination"
                  and any(k.arg == "kind" and isinstance(k.value, ast.Constant)
                          and k.value.value == "root" for k in n.keywords)]
    assert len(root_calls) == 1, (
        f"expected exactly one kind='root' call, found {len(root_calls)}")
    for keyword, want in (("require_ignored", True), ("worktrees", None)):
        passed = [k.value for k in root_calls[0].keywords if k.arg == keyword]
        assert len(passed) == 1 and isinstance(passed[0], ast.Constant) \
            and passed[0].value is want, (
            f"the kind='root' call must pass {keyword}={want!r} as a literal -- the "
            "root is the one path here that has earned no exemption")

    # The expansion helpers sit on the whole-set side of that line and DO raise,
    # so the same rule is applied to them by name: what they may refuse is the
    # input they own -- a pattern, and the tree it is expanded against -- and
    # nothing about a destination path. A destination check appearing here would
    # be the old shape again, one API silently stronger than the other.
    expanders = {"_expand", "_expand_leaves", "_require_listable_source",
                 "_require_literal_directories"}
    tops = {n.name: n for n in tree.body if isinstance(n, ast.FunctionDef)}
    raised = set()
    for name in sorted(expanders):
        assert name in tops, f"{name}() is gone; the expansion seam has moved"
        for n in ast.walk(tops[name]):
            if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call) \
                    and getattr(n.exc.func, "id", "") == "DestinationRefused":
                first = n.exc.args[0] if n.exc.args else None
                assert isinstance(first, ast.Constant), (
                    f"{name}() raises a computed reason at line {n.lineno}")
                raised.add(first.value)
    assert raised == set(WRITE_SET_ONLY_REASONS), (
        f"the leaf-expansion helpers raise {sorted(raised)}; "
        f"WRITE_SET_ONLY_REASONS declares {sorted(WRITE_SET_ONLY_REASONS)}. They "
        "may refuse their own input -- an unlistable source, an unexpandable "
        "pattern -- and nothing about a destination path, which belongs behind a "
        "kind where both public APIs reach it")
    return ("_check_write_set() raises nothing the single-path checker cannot "
            f"raise, and its {len(expanders)} expansion helpers raise only the "
            f"{len(raised)} refusals about their own input")


# Every parameter of check_write_set() that NAMES PATHS IT WILL WRITE, and the
# two others it takes. Split out so a fourth path argument added later cannot
# quietly skip the committability phase: the case below fails until it is
# classified here and exercised in the loop.
WRITE_SET_PATH_ARGS = ("dirs", "recursive", "leaves")
WRITE_SET_OTHER_ARGS = ("root", "glob_source", "env")


@case
def case_every_declared_path_is_asked_the_committability_question():
    """FINDING 1: `recursive=` skipped the check the module exists to run.

    check_write_set() hands every path below the root to the checker with
    require_ignored=False, on the strength of an earlier phase having asked
    the ignore/tracked question for the declared set. That phase looped over
    `dirs` and over the leaves no declared path covered -- never over
    `recursive`. So:

        check_write_set(ROOT, recursive=("data",))  ->  ACCEPTED
        check_write_set(ROOT, dirs=("data",))       ->  REFUSED [tracked_path]

    on the same tracked, committable directory. A caller staging a subtree with
    `recursive` -- without redundantly naming its parent in `dirs` -- could
    recursively copy the archive into a path one `git add -A` from a commit,
    through this module's own public API, which is the exact outcome it exists
    to prevent.

    Asked here of EVERY path-bearing argument rather than of the one named in
    the finding, and of the two refusals a committable destination can produce
    (tracked, and untracked-but-not-ignored), because the defect is not
    "`recursive` was forgotten" but "a per-argument loop can forget an
    argument". Needs no private archive and no worktree: it asks about this
    checkout's own tracked paths.
    """
    # The UNION of the public door and the private one it delegates to: a path
    # argument added to either has to be classified, or a fourth `recursive`
    # could arrive on the side this case does not read.
    params = (set(inspect.signature(PE.check_write_set).parameters)
              | set(inspect.signature(PE._check_write_set).parameters))
    unclassified = sorted(params - set(WRITE_SET_PATH_ARGS) - set(WRITE_SET_OTHER_ARGS))
    assert not unclassified, (
        f"check_write_set() has argument(s) {unclassified} that this case does not "
        "classify. If they name paths it will write, add them to "
        "WRITE_SET_PATH_ARGS -- the loop below then proves they are asked the "
        "committability question, which is what `recursive` was not")

    def verdict(**kw):
        try:
            PE.check_write_set(ROOT, **kw)
            return None
        except PE.DestinationRefused as e:
            return e.reason

    # "data" is tracked; "data/no-such-file.json" is untracked and NOT ignored.
    # Both are committable, and each is refused for its own reason.
    bad = []
    for arg in WRITE_SET_PATH_ARGS:
        for value, expect in (("data", "tracked_path"),
                              ("data/no-such-file.json", "not_ignored")):
            got = verdict(**{arg: (value,)})
            if got != expect:
                bad.append(f"check_write_set(ROOT, {arg}=({value!r},)) -> "
                           f"{got or 'ACCEPTED'}, expected {expect}")
    # ... and the transitive form: a leaf is exempt from the phase when a
    # declared directory covers it, so an unchecked `recursive` entry exempted
    # its own contents too. Both were accepted before the fix.
    got = verdict(recursive=("data",), leaves=("data/no-such-file.json",))
    if got != "tracked_path":
        bad.append(f"check_write_set(ROOT, recursive=('data',), leaves=(...)) -> "
                   f"{got or 'ACCEPTED'}, expected tracked_path")
    assert not bad, bad

    # The accepting half, on paths nothing has created: a guard that refuses
    # correct input is the shape that gets guards disabled. Archive-independent
    # by construction -- these three do not exist in any checkout.
    d = PE.check_write_set(ROOT, dirs=("private/nonexistent-dir",),
                           recursive=("private/nonexistent-tree",),
                           leaves=("private/nonexistent-leaf.json",))
    assert d.worktree == str(pathlib.Path(ROOT).resolve()), d
    return (f"all {len(WRITE_SET_PATH_ARGS)} path arguments are asked the "
            "committability question, in both refusal shapes")


def _write_set_verdict(**kw):
    """check_write_set()'s verdict on THIS checkout, as a reason code or None.

    Asked of ROOT because every case below is about the leaf PATTERNS and the
    tree they are expanded against, not about the destination root: this
    checkout is a registered worktree of itself, so the root question is settled
    and what is left is the question under test. Needs no private archive and no
    throwaway worktree.
    """
    try:
        PE.check_write_set(ROOT, **kw)
        return None
    except PE.DestinationRefused as e:
        WRITE_SET_OBSERVED.add(e.reason)
        return e.reason


@case
def case_a_leaf_pattern_whose_source_cannot_be_listed_is_refused():
    """A `glob_source` that cannot be listed used to expand to nothing, and an
    empty expansion took its declared destinations out of the write set with it:

        check_write_set(ROOT, leaves=("data/*.json",),
                        glob_source="<a path that is not there>")
            -> ACCEPTED, on this checkout's own TRACKED data/ directory

    Neither the committability question nor the leaf check ran for that declared
    pattern, and the function returned a Destination. `glob_source` is a public
    parameter and points at a tree nothing else here looks at, so a stale path, a
    typo or an unmounted volume was an off switch for every pattern in the set --
    while the copy the caller then runs reads its REAL source and writes names
    this module never saw. Understating the input is what it does when it is
    merely WRONG; producing acceptance without having evaluated anything is a
    waiver, whatever the argument was for.

    Both shapes of unlistable are asked, because they arrive by different
    accidents: a source that is not there at all, and one whose pattern
    directory is there and unreadable.
    """
    with tempfile.TemporaryDirectory() as td:
        gone = pathlib.Path(td) / "not-mounted"
        got = _write_set_verdict(leaves=("data/*.json",), glob_source=gone)
        assert got == "glob_source_unlistable", (
            f"an absent glob_source gave {got or 'ACCEPTED'} on tracked data/")

        # ... and the source tree itself present, with the pattern's own
        # directory unreadable: the branch a bare existence check would miss.
        locked = pathlib.Path(td) / "locked"
        (locked / "data").mkdir(parents=True)
        os.chmod(locked / "data", 0o000)
        try:
            unreadable = True
            try:
                os.listdir(locked / "data")
                unreadable = False      # running as root, or an OS that ignores it
            except OSError:
                pass
            if unreadable:
                got = _write_set_verdict(leaves=("data/*.json",), glob_source=locked)
                assert got == "glob_source_unlistable", (
                    f"an unreadable pattern directory gave {got or 'ACCEPTED'}")
        finally:
            os.chmod(locked / "data", 0o700)

        # The accepting half, on the same fixture: a source that IS listable and
        # holds the file the pattern names expands to that file, and this
        # checkout ignores where it would land.
        real = pathlib.Path(td) / "real-source"
        (real / "private").mkdir(parents=True)
        (real / "private" / "cache-a.json").touch()
        assert _write_set_verdict(leaves=("private/cache-*.json",),
                                  glob_source=real) is None
    return ("an absent or unreadable glob_source is refused rather than expanded "
            "to nothing, and a listable one still expands")


@case
def case_a_leaf_pattern_that_matches_nothing_is_checked_as_a_literal():
    """The decision the finding asked for, and the reason for it.

    `cp <src>/enphase_sam8760_*.csv <dst>/` copies nothing when the household has
    no SAM export, so a pattern that matches nothing is not an error and refusing
    it would refuse a correct caller -- which is how guards get switched off. But
    the guard may not report success on a destination it never evaluated, so the
    pattern is checked AS THE LITERAL IT IS: the component walk runs down to the
    pattern's own directory, and git answers the committability question for the
    pattern itself (`git ls-files` reads it as a pathspec; `git check-ignore`
    answers for the whole excluded directory).

    Which is what these two reproductions turn on. Before the fix both ACCEPTED
    this checkout's own committable data/ directory, having checked nothing:

        leaves=("data/*.json",)        glob_source=<a tree with no data/>
        leaves=("data/*.json",)        glob_source=<a tree whose data/ is empty>

    They are separate rows because they take different branches -- one cannot
    find the directory, one finds it and finds nothing in it -- and either one
    alone would leave the other silently returning [].
    """
    with tempfile.TemporaryDirectory() as td:
        no_dir = pathlib.Path(td) / "wrong-source"
        no_dir.mkdir()
        empty = pathlib.Path(td) / "empty-data"
        (empty / "data").mkdir(parents=True)

        bad = []
        for what, source in (("a source with no such directory", no_dir),
                             ("a source whose directory is empty", empty)):
            # tracked, and untracked-but-not-ignored: both committable, each
            # refused for its own reason, and neither reachable at all while the
            # expansion returned [].
            for pattern, expect in (("data/*.json", "tracked_path"),
                                    ("data/no-such-*.json", "not_ignored")):
                got = _write_set_verdict(leaves=(pattern,), glob_source=source)
                if got != expect:
                    bad.append(f"leaves=({pattern!r},) against {what}: "
                               f"{got or 'ACCEPTED'}, expected {expect}")
        assert not bad, bad

        # The accepting half, and it is the reason this is not a refusal: a
        # pattern that matches nothing, at a path this checkout really does
        # ignore, must still be accepted -- with the source given and without.
        for source in (no_dir, None):
            got = _write_set_verdict(leaves=("private/nonexistent-*.json",),
                                     glob_source=source)
            assert got is None, (
                f"a zero-match pattern at an ignored path was refused ({got}); a "
                "household with no SAM export is a correct caller")
    return ("a pattern that matches nothing is checked as a literal -- the "
            "committable destination is refused, the ignored one accepted")


@case
def case_a_pattern_where_a_directory_is_named_is_refused():
    """The same shape in the arguments BESIDE the one the finding named, which
    is where it has been every round: a pattern that names a DIRECTORY.

        check_write_set(ROOT, recursive=("private/1-raw-data/*",))  -> ACCEPTED

    on this checkout, having scanned none of the directories the copy really
    descends. `dirs` and `recursive` are not expanded at all, so a pattern in one
    was read as a literal path -- and a path that does not exist is what every
    check treats as absent: the walk stops at the glob, the leaf check returns
    because there is nothing there, and _scan_tree() returns because it is not a
    directory. The tree scan, which is the only reason `recursive` exists as a
    separate argument, ran over nothing and the call returned a Destination.

    The leaf half of the same shape is `private/*/cache.json`: dirname is
    `private/*`, which no listdir can answer, so it fell into the empty
    expansion. Both are refused rather than answered by a literal, and that
    asymmetry with a zero-match LEAF is the point -- a leaf's literal carries the
    facts a leaf needs (its component chain, its committability, which hold for
    every name the pattern could yield), while a directory's check is a scan of
    what is inside it and no literal stands in for that.
    """
    bad = []
    for kw in ({"leaves": ("private/*/cache.json",)},
               {"leaves": ("private/*/*.json",)},
               {"recursive": ("private/1-raw-data/*",)},
               {"recursive": ("private/*-bills",)},
               {"dirs": ("private/*-cache",)}):
        got = _write_set_verdict(**kw)
        if got != "pattern_names_a_directory":
            bad.append(f"check_write_set(ROOT, **{kw}) -> {got or 'ACCEPTED'}")
    assert not bad, bad
    # A pattern in a leaf's LAST component is the supported form and still works,
    # and a literal directory is still accepted -- the refusal is about patterns,
    # not about these arguments.
    assert _write_set_verdict(leaves=("private/nonexistent-*.json",)) is None
    assert _write_set_verdict(dirs=("private/nonexistent-dir",),
                              recursive=("private/nonexistent-tree",)) is None
    return ("a pattern is refused wherever it names a directory -- in dirs, in "
            "recursive, and in a leaf's directory component")


@case
def case_a_bracket_pattern_is_expanded_like_the_shell_expands_it():
    """`[` is a glob metacharacter to `cp` and to fnmatch, and was not one here.

    A leaf like `private/cache-[0-9].json` was returned literally, so the set the
    guard checked was one name the copy will never write while the names it will
    write went unchecked. That is the understating half of the same defect, and
    it is fixed in the same place: the metacharacter set is fnmatch's own.

    The expansion is read as the (declaration, names) pairs it really is, which
    is what _require_every_declaration_planned() accounts against: a name that
    reached the plan attributed to no declaration would be a destination checked
    on nobody's behalf, and a declaration with no names is the invariant's own
    case above.
    """
    with tempfile.TemporaryDirectory() as td:
        src = pathlib.Path(td) / "src"
        (src / "private").mkdir(parents=True)
        (src / "private" / "cache-7.json").touch()
        expanded = PE._expand_leaves(("private/cache-[0-9].json",), ROOT, src)
        assert expanded == [("private/cache-[0-9].json", ["private/cache-7.json"])], (
            expanded)
    return ("a set expression expands to the names it really matches, attributed "
            "to the declaration that named them")


# Every spelling of git pathspec MAGIC that a destination-relative path can carry:
# the two long forms, the short forms for top and exclude, and the `::` separator
# that ends a zero-magic short form. Each is a real, creatable directory name
# inside a worktree, so each is a path a writer can be pointed at.
PATHSPEC_MAGIC = (":(top)private/foo", ":(exclude)data/x", ":(glob)private/x",
                  ":(literal)private/foo", ":!data/x", ":^data/x", "::private/foo")

# Real paths of THIS checkout, in every shape _require_uncommittable is asked
# about: tracked file, tracked directory, ignored directory, ignored leaf, a path
# nothing has created, and the two glob shapes. The `./` transform must give the
# identical git answer for all of them, or it has bought a refusal it cannot pay
# for. `data/*.json` is in here because it is the pattern-literal check: it must
# keep matching the tracked files it matches as a GLOB.
PATHSPEC_EQUIVALENT = ("data", "data/package_results.json", "analysis/rates.py",
                       "index.html", ".gitignore", "private", "private/1-raw-data",
                       "private/household.yaml", "private/nonexistent",
                       "no-such-top-level", "data/*.json", "data/no-such-*.json",
                       "private/*.json", "private/cache-[0-9].json")


@case
def case_a_destination_that_looks_like_pathspec_magic_is_answered_about_itself():
    """FINDING: git read a leading ':' in the destination as PATHSPEC MAGIC, so
    both committability questions were answered about a DIFFERENT path.

        check_destination(ROOT / ':(top)private/foo', kind='file')  ->  ACCEPTED

    `<root>/:(top)private/foo` is a perfectly creatable path, and the ignore rule
    is `private/`, not a directory called `:(top)private` -- so it is one
    `git add -A` from a commit. The guard accepted it because git was asked about
    `private/foo`. `::private/foo` did the same. `:(exclude)...` is the worse
    shape: it turns `git ls-files` into a FILTER, which answers about everything
    EXCEPT the declared path, so the tracked half passed having evaluated
    nothing -- the same class of hole as the two already closed here.

    These paths arrive through --cache-dir and dest_dir= arguments, where a
    leading colon is a typo or a hostile argument and never a real destination.

    THE FIX IS A TRANSFORM, NOT A REFUSAL, and which one was decided by measuring
    git rather than by preference. `git check-ignore` rejects pathspec magic
    outright (`:(literal)x` exits 128), and the global escapes do not help: under
    `--literal-pathspecs` or GIT_LITERAL_PATHSPECS=1 it exits 128 for even a plain
    path, and `--stdin` parses magic identically. `git ls-files` does accept
    `:(literal)`, but forcing it there would silently weaken the zero-match
    pattern check `_expand()` relies on -- `data/*.json` lists 34 tracked files as
    a glob and 0 as a literal. `./` + path is the one spelling that works for
    both: no magic is parsed (it starts with '.') and both commands still resolve
    it as the path it names, so literals stay literal and globs keep globbing.
    Both halves are asserted below rather than described.
    """
    def git_out(cmd, spec):
        r = PE._git(cmd + [spec], ROOT)
        return r.returncode, r.stdout

    # 1. The transform preserves every real verdict, for both commands. This is
    #    what a refusal-based fix could not have done, and it is checked first:
    #    a guard that starts refusing correct input is how guards get removed.
    bad, globbed = [], 0
    for rel in PATHSPEC_EQUIVALENT:
        spec = PE._pathspec(rel)
        assert not spec.startswith(":"), f"_pathspec({rel!r}) still carries magic"
        for cmd in (["ls-files", "--"], ["check-ignore", "-q", "--"]):
            if git_out(cmd, rel) != git_out(cmd, spec):
                bad.append(f"{cmd[0]} disagrees for {rel!r} vs {spec!r}")
        if "*" in rel or "[" in rel:
            globbed += len(git_out(["ls-files", "--"], spec)[1].split())
    assert not bad, bad
    assert globbed > 0, (
        "no leaf pattern matched a tracked file through the transform -- glob "
        "semantics have been lost, and the pattern-literal check with them")

    # 2. The hazard itself, measured: asked bare, git answers about another path.
    #    check-ignore says 'ignored' for a path nothing ignores, and ls-files
    #    with an exclude pathspec answers about everything except the one asked.
    assert git_out(["check-ignore", "-q", "--"], ":(top)private/foo")[0] == 0
    assert git_out(["check-ignore", "-q", "--"], PE._pathspec(":(top)private/foo"))[0] == 1
    assert len(git_out(["ls-files", "--"], ":(exclude)data/x")[1].split()) > 100
    assert git_out(["ls-files", "--"], PE._pathspec(":(exclude)data/x"))[1] == ""

    # 3. The verdicts, through both public doors. Every one of these was either
    #    ACCEPTED or refused for an accidental reason before the fix.
    for spell in PATHSPEC_MAGIC:
        got = _single_verdict(ROOT / spell, "file")
        if got != "not_ignored":
            bad.append(f"check_destination(ROOT / {spell!r}) -> {got or 'ACCEPTED'}")
        for arg in WRITE_SET_PATH_ARGS:
            got = _write_set_verdict(**{arg: (spell,)})
            if got != "not_ignored":
                bad.append(f"check_write_set({arg}=({spell!r},)) -> {got or 'ACCEPTED'}")
    assert not bad, bad

    # 4. The accepting half: a path whose ':' component is real and whose parent
    #    IS ignored stays accepted, because git is now answering about it. This
    #    checkout ignores `*/private/`, so `<root>/:/private/foo` really is
    #    uncommittable -- it was accepted before too, but for the wrong reason.
    assert _single_verdict(ROOT / ":" / "private" / "foo", "file") is None
    return (f"all {len(PATHSPEC_MAGIC)} pathspec-magic spellings are answered "
            f"about the path on disk, and the transform is verdict-identical on "
            f"{len(PATHSPEC_EQUIVALENT)} real paths for both git commands")


@case
def case_a_one_shot_declaration_is_checked_in_full():
    """FINDING: `dirs` and `recursive` were converted to tuples MORE THAN ONCE,
    so a generator was exhausted by the first pass and every later phase iterated
    nothing.

        check_write_set(ROOT, dirs=(x for x in ['data']))  ->  ACCEPTED
        check_write_set(ROOT, dirs=('data',))              ->  REFUSED [tracked_path]

    on the same tracked, committable directory. The call returned a Destination
    having scanned nothing -- the third appearance of one shape, and the first two
    are the cases directly above and below this one.

    Asked of EVERY path-bearing argument, off WRITE_SET_PATH_ARGS, because the
    defect has been in the argument the previous round did not test all three
    times. The consuming half is asserted STRUCTURALLY as well: the materializing
    call happens once per argument and nothing re-converts them, which is the
    property that makes the shape impossible rather than fixed at one site.
    """
    bad = []
    for arg in WRITE_SET_PATH_ARGS:
        for value, expect in (("data", "tracked_path"),
                              ("data/no-such-file.json", "not_ignored")):
            one_shot = _write_set_verdict(**{arg: (x for x in [value])})
            if one_shot != expect:
                bad.append(f"check_write_set({arg}=<generator [{value!r}]>) -> "
                           f"{one_shot or 'ACCEPTED'}, expected {expect} -- the "
                           "same verdict the tuple gets")
        if _write_set_verdict(**{arg: iter(["data"])}) != "tracked_path":
            bad.append(f"{arg}=iter([...]) is not checked like a tuple")
    # All three at once, and the accepting half: one-shot input at paths this
    # checkout really ignores must still be accepted.
    if _write_set_verdict(dirs=(x for x in ["data"]),
                          recursive=(x for x in ["data"]),
                          leaves=(x for x in ["data/x.json"])) != "tracked_path":
        bad.append("three generators together are not checked like three tuples")
    assert not bad, bad
    assert PE.check_write_set(ROOT,
                              dirs=(x for x in ["private/nonexistent-dir"]),
                              recursive=(x for x in ["private/nonexistent-tree"]),
                              leaves=(x for x in ["private/nonexistent-leaf.json"]))

    # A pathlib.Path entry used to crash in _is_pattern (`ch in rel` on a Path)
    # rather than reach any check; a BARE path where the sequence belongs is
    # iterated character by character, so it declares one path and evaluates
    # others -- a TypeError, like an unknown kind, not a verdict about a path.
    assert _write_set_verdict(dirs=(pathlib.Path("data"),)) == "tracked_path"
    for arg in WRITE_SET_PATH_ARGS:
        for value in ("data", pathlib.Path("data"), b"data"):
            try:
                PE.check_write_set(ROOT, **{arg: value})
                bad.append(f"{arg}={value!r} was accepted as a sequence of paths")
            except TypeError:
                pass
            except PE.DestinationRefused as e:
                bad.append(f"{arg}={value!r} produced a verdict ({e.reason}) about "
                           "paths the caller did not name")
    assert not bad, bad

    # Structural: each path argument is materialized exactly once, and nothing in
    # the function re-converts a sequence. A second tuple() is the whole defect.
    tree = ast.parse((ANALYSIS / "private_egress.py").read_text())
    fn = next(n for n in ast.walk(tree)
              if isinstance(n, ast.FunctionDef) and n.name == "_check_write_set")
    materialized = [n.args[0].value for n in ast.walk(fn)
                    if isinstance(n, ast.Call) and getattr(n.func, "id", "") == "_paths"
                    and n.args and isinstance(n.args[0], ast.Constant)]
    assert sorted(materialized) == sorted(WRITE_SET_PATH_ARGS), (
        f"_check_write_set() materializes {sorted(materialized)}; the path "
        f"arguments are {sorted(WRITE_SET_PATH_ARGS)} -- one that is not "
        "materialized once at entry can be consumed by the first phase")
    reconverted = [n.lineno for n in ast.walk(fn)
                   if isinstance(n, ast.Call)
                   and getattr(n.func, "id", "") in ("tuple", "list", "sorted", "set")]
    assert not reconverted, (
        f"_check_write_set() re-materializes a sequence at line(s) {reconverted}; "
        "the second conversion of a one-shot iterable is the defect itself")
    return (f"all {len(WRITE_SET_PATH_ARGS)} path arguments are materialized once "
            "and checked in full as one-shot iterables, and a bare path is a "
            "TypeError rather than a verdict")


@case
def case_a_declaration_that_plans_no_destination_is_never_accepted():
    """THE INVARIANT, asserted directly rather than as a fourth one-off case.

    Three review rounds found three instances of ONE shape: a public entry point
    returns SUCCESS having evaluated nothing, because an input was empty,
    unexpanded or consumed rather than absent. `recursive` skipped the
    committability phase; an unlistable glob_source expanded a declared leaf to
    nothing; a one-shot `dirs` was consumed by the first pass.

    Two things close it structurally, and both are checked here.
    _paths() materializes each sequence exactly once (the case above), which
    makes the consumed shape impossible. _require_every_declaration_planned()
    counts what came out the other end: every declaration must yield at least one
    concrete destination, so a declared path that vanished between the argument
    and the checks cannot be accepted -- whatever made it vanish.

    Proved by BREAKING the expansion at that seam, which is the next instance of
    the shape arriving: an expander that returns [], one that silently drops an
    entry, and -- the shape a COUNT cannot see -- one that empties a single
    declaration while its neighbour yields plenty. All three must fail the call
    rather than return a Destination. Deliberately NOT a DestinationRefused: no
    caller can provoke this state, so a refusal code for it would be a verdict
    about a destination that is really a statement about this module's own code.

    THE MIXED SHAPE IS WHY THE ACCOUNTING IS PER DECLARATION. Measured against
    the counting version, whose docstring claimed it caught this:

        _expand -> [] for 'b-*', two names otherwise
        check_write_set(ROOT, leaves=('private/a-*.json', 'private/b-*.json'))
            -> ACCEPTED. Two entries planned for two declarations, so the total
               held while 'private/b-*.json' was never evaluated.
    """
    real = PE._expand_leaves
    real_expand = PE._expand
    leaf = "private/nonexistent-leaf.json"
    assert PE.check_write_set(ROOT, leaves=(leaf, "private/other-leaf.json")), (
        "the control must be accepted, or this case proves nothing")

    def refuses_to_return(label, names=(), **kw):
        try:
            PE.check_write_set(ROOT, **kw)
        except AssertionError as e:
            assert "declared" in str(e), f"{label}: unhelpful invariant message"
            unnamed = [n for n in names if n not in str(e)]
            assert not unnamed, (
                f"{label}: the message does not name the declaration(s) that "
                f"planned nothing ({unnamed}), so it points at the wrong path: {e}")
            return
        except PE.DestinationRefused as e:
            raise AssertionError(f"{label}: refused as {e.reason}, but this is a "
                                 "fact about the module, not about the path")
        raise AssertionError(f"{label}: returned a Destination having planned no "
                             "destination for a declared path")

    try:
        PE._expand_leaves = lambda leaves, root, src: []
        refuses_to_return("an expander that returns nothing", names=(leaf,),
                          leaves=(leaf,))
        PE._expand_leaves = lambda leaves, root, src: list(real(leaves, root, src))[:-1]
        refuses_to_return("an expander that drops one entry",
                          names=("private/other-leaf.json",),
                          leaves=(leaf, "private/other-leaf.json"))
    finally:
        PE._expand_leaves = real
    try:
        # One declaration plans plenty, its neighbour plans nothing: the total
        # holds and the neighbour is never looked at.
        PE._expand = lambda rel, root, src: (
            [] if "b-" in rel else ["private/x1.json", "private/x2.json"])
        refuses_to_return("an expander that empties ONE declaration of several",
                          names=("private/b-*.json",),
                          leaves=("private/a-*.json", "private/b-*.json"),
                          glob_source=str(ROOT))
    finally:
        PE._expand = real_expand
    assert PE.check_write_set(ROOT, leaves=(leaf,)), "the seam was not restored"

    # The invariant must survive `python -O`, which strips the assert STATEMENT.
    # A check whose whole job is to notice that a check stopped running must not
    # be the one thing an optimization flag switches off.
    prog = (f"import sys; sys.path.insert(0, {str(ANALYSIS)!r});"
            "import private_egress as PE;"
            "PE._expand_leaves = lambda leaves, root, src: [];"
            f"PE.check_write_set({str(ROOT)!r}, leaves=({leaf!r},));"
            "print('ACCEPTED')")
    r = subprocess.run([sys.executable, "-O", "-B", "-c", prog],
                       capture_output=True, text=True, cwd=str(ROOT))
    assert r.returncode != 0 and "ACCEPTED" not in r.stdout, (
        "under python -O the invariant no longer fires:\n" + r.stdout + r.stderr)

    src = inspect.getsource(PE._require_every_declaration_planned)
    assert not [n for n in ast.walk(ast.parse(src.lstrip())) if isinstance(n, ast.Assert)], (
        "the invariant uses the `assert` statement, which -O removes")
    return ("a declared path that plans no destination fails the call instead of "
            "being accepted -- including when a neighbour planned plenty, and "
            "under -O")


@case
def case_a_declaration_that_is_not_worktree_relative_is_refused():
    """FINDING: a declaration git answers about a DIFFERENT path than the one
    named.

    Every declared path becomes a git pathspec through _pathspec(), which
    prefixes './'. So an ABSOLUTE entry became './/etc/passwd', which git
    resolves relative to the worktree -- the tracked/ignored verdict described
    <root>/etc/passwd. Measured before the fix:

        check_write_set(ROOT, leaves=("/etc/passwd",))
            -> REFUSED [not_ignored] -- path: /etc/passwd

    It did not ACCEPT, and the check that stopped it was measured as well: the
    os.path.join in one() leaves an absolute entry absolute, so it falls outside
    the register and _diagnose_outside refuses it `no_such_destination`. But
    that is a SECOND check covering for a wrong answer from the first, and the
    refusal the operator actually reads is the first one, naming a path nobody
    asked about -- the same lesson as asking check-ignore before ls-files. The
    refusal now comes from the entry itself, before git is asked anything.

    Asked of every path-bearing argument and of both spellings, because the
    defect has been in the argument the previous round did not test every time.
    """
    bad = []
    for arg in WRITE_SET_PATH_ARGS:
        for value in ("/etc/passwd", "/", "private/../../elsewhere.json",
                      "../outside.json", ".."):
            got = _write_set_verdict(**{arg: (value,)})
            if got != "unnormalized_path":
                bad.append(f"check_write_set(ROOT, {arg}=({value!r},)) -> "
                           f"{got or 'ACCEPTED'}, expected unnormalized_path")
    assert not bad, bad

    # The refusal must name the entry AS WRITTEN -- pointing at the path the
    # caller declared is the whole difference between this and the old verdict.
    try:
        PE.check_write_set(ROOT, leaves=("/etc/passwd",))
        raise AssertionError("an absolute declaration was accepted")
    except PE.DestinationRefused as e:
        assert e.path == "/etc/passwd", e
        assert os.path.join(str(ROOT), "etc") not in (e.detail or ""), e

    # The accepting half: an ordinary relative declaration, and one whose name
    # merely CONTAINS dots, are untouched.
    assert PE.check_write_set(ROOT, dirs=("private/nonexistent-dir",),
                              recursive=("private/nonexistent-tree",),
                              leaves=("private/..hidden.json",
                                      "private/a..b/c.json")), (
        "a relative declaration with dots in a NAME is not a '..' component")
    return ("an absolute or '..'-bearing declaration is refused in every path "
            "argument, naming the entry the caller wrote")


@case
def case_the_recursive_scan_refuses_a_probe_it_cannot_make():
    """FINDING: `e.stat()` inside the recursive scan raised straight out of both
    public APIs.

    os.scandir() only reads the directory; the per-entry questions go back to the
    kernel and can fail for reasons that are facts about the DESTINATION, not
    bugs here -- PermissionError in a directory that is readable but not
    searchable, FileNotFoundError for an entry unlinked between the listing and
    the stat. Only the listing was inside the handler, so a caller holding this
    module's documented `except DestinationRefused` got an unhandled
    PermissionError instead of a verdict it could act on.

    The real fixture is the permission one, because it needs no injection: a
    subdirectory chmod'ed 0o400 with a file in it. The vanishing entry is a race
    by definition, so it is injected -- and the same injection proves the other
    half of the requirement, that the handler was not widened until it swallows a
    programming error.

    Built inside a THROWAWAY worktree, like every other fixture here, never in
    this checkout's own private/ -- both so the case needs no archive and so it
    is not itself a write into the real archive.
    """
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            probe = wt / "private" / "scan-probe"
            (probe / "sub").mkdir(parents=True)
            (probe / "sub" / "f.txt").write_text("x")
            # The raw error is caught HERE rather than left to escape, so the
            # defect reads as a failing assertion naming what came out instead
            # of aborting the run -- "a raw OSError" IS the verdict under test.
            def verdict(call):
                try:
                    return call() and None
                except PE.DestinationRefused as e:
                    return e.reason
                except OSError as e:
                    return f"raw {type(e).__name__}"

            try:
                os.chmod(probe / "sub", 0o400)   # readable, NOT searchable
                if os.access(probe / "sub" / "f.txt", os.R_OK):
                    raise SkipCase("running as root, or a filesystem ignoring mode")
                for label, call in (
                        ("check_destination(kind='tree')",
                         lambda: PE.check_destination(probe, kind="tree")),
                        ("check_write_set(recursive=...)",
                         lambda: PE.check_write_set(wt, recursive=("private/scan-probe",)))):
                    got = verdict(call)
                    assert got == "scan_unreadable", (
                        f"{label} on a readable-but-unsearchable subdirectory gave "
                        f"{got or 'ACCEPTED'}; this module's contract is that a "
                        "destination problem is a DestinationRefused")
                OBSERVED.add(("tree", "scan_unreadable"))
            finally:
                os.chmod(probe / "sub", 0o700)

    # The injected half. os.scandir is restored in the finally, and the fake
    # answers only for the one directory under test.
    with tempfile.TemporaryDirectory() as td:
        target = pathlib.Path(td) / "tree"
        target.mkdir()

        class Entry:
            def __init__(self, exc, on="stat"):
                self.path, self.name, self._exc, self._on = str(target / "gone"), "gone", exc, on

            def _maybe(self, which):
                if which == self._on:
                    raise self._exc
                return False

            def is_symlink(self):
                return self._maybe("is_symlink")

            def stat(self, follow_symlinks=True):
                self._maybe("stat")
                return os.stat(__file__)

            def is_dir(self, follow_symlinks=True):
                return False

            def is_file(self, follow_symlinks=True):
                return True

        real_scandir = os.scandir

        def fake(path="."):
            if os.path.abspath(path) == str(target):
                return iter([entry])
            return real_scandir(path)

        for entry, expect in (
                (Entry(FileNotFoundError(2, "No such file or directory")), "scan_unreadable"),
                (Entry(PermissionError(13, "Permission denied"), on="is_symlink"), "scan_unreadable"),
                (Entry(TypeError("a bug in this module"), on="is_symlink"), TypeError)):
            os.scandir = fake
            try:
                got = PE._scan_tree(str(target)) or None
            except PE.DestinationRefused as e:
                got = e.reason
            except TypeError:
                got = TypeError
            finally:
                os.scandir = real_scandir
            assert got == expect, (
                f"a {type(entry._exc).__name__} at {entry._on}() gave {got!r}, "
                f"expected {expect!r} -- a programming error must not be reported "
                "as a fact about the destination, and a kernel refusal must not "
                "escape as a raw OSError")
    return ("every per-entry probe in the recursive scan reports scan_unreadable, "
            "and a TypeError from this module still propagates")


@case
def case_the_two_public_apis_differ_only_on_the_root_question():
    """The full comparison, printed: which refusal each destination kind can
    produce, with a written reason for every restriction, and the three
    root-shaped codes proved behaviorally rather than declared.

    Everything the two APIs disagree about is one question -- is this path a
    worktree ROOT -- and the disagreement is deliberate on both sides.
    """
    both = sorted(set(API_REACH) & set(WRITE_SET_ONLY_REASONS))
    assert not both, (
        f"{both} is classified as reachable by a kind AND as reachable by none; "
        "the two tables must partition REASONS, or a code can be described twice "
        "and checked never")
    classified = set(API_REACH) | set(WRITE_SET_ONLY_REASONS)
    assert classified == set(PE.REASONS), (
        "the reach map and the refusal vocabulary have drifted: only in the reach "
        f"tables {sorted(classified - set(PE.REASONS))}, only in REASONS "
        f"{sorted(set(PE.REASONS) - classified)}")
    bad = []
    for code, why in sorted(WRITE_SET_ONLY_REASONS.items()):
        if len(why) < 40:
            bad.append(f"{code}: declared reachable by no kind with no reason given")
        if code not in WRITE_SET_OBSERVED:
            bad.append(f"{code}: declared reachable by no kind and produced by no "
                       "case either -- a refusal nothing exercises")
    for code, (kinds, why) in sorted(API_REACH.items()):
        if not kinds:
            bad.append(f"{code}: reachable through no kind at all")
        if kinds != ALL_KINDS and len(why) < 20:
            bad.append(f"{code}: restricted to {sorted(kinds)} with no reason given")
        unknown = kinds - ALL_KINDS
        if unknown:
            bad.append(f"{code}: names kinds that do not exist: {sorted(unknown)}")
    assert not bad, bad

    # Behavioral, on the three codes the two questions do not share.
    with tempfile.TemporaryDirectory() as td:
        with _worktree(td) as wt:
            missing = wt / "private" / "not-created-yet"
            assert PE.refusal(missing, kind="root") == "no_such_destination"
            assert PE.refusal(missing, kind="dir") is None, (
                "an ordinary destination that does not exist yet must be accepted -- "
                "writers create their own directories")
            assert PE.refusal(wt / "analysis", kind="root") == "not_worktree_root"
            assert PE.refusal(wt / "analysis", kind="dir") == "tracked_path"
            assert PE.refusal(wt, kind="dir") == "worktree_root_itself"
            assert PE.refusal(wt, kind="root") is None
    OBSERVED.update({("root", "no_such_destination"), ("root", "not_worktree_root"),
                     ("dir", "tracked_path"), ("dir", "worktree_root_itself")})

    undeclared = sorted((k, r) for k, r in OBSERVED if r not in API_REACH
                        or k not in API_REACH[r][0])
    assert not undeclared, (
        f"this run produced (kind, reason) pairs the reach map does not allow: "
        f"{undeclared}")
    print("  kind reachability of every refusal (measured where the suite reaches "
          "it, declared otherwise):")
    for code, (kinds, why) in sorted(API_REACH.items()):
        seen = sorted(k for k in PE.KINDS if (k, code) in OBSERVED)
        mark = "all kinds" if kinds == ALL_KINDS else ",".join(
            k for k in PE.KINDS if k in kinds)
        print(f"    {code:<22} {mark:<20} observed={seen or '-'}"
              + (f"  ({why[:60]})" if why else ""))
    for code in sorted(WRITE_SET_ONLY_REASONS):
        print(f"    {code:<22} {'no kind':<20} observed=check_write_set()")
    restricted = {c for c, (k, _) in API_REACH.items() if k != ALL_KINDS}
    return (f"{len(API_REACH)} refusals mapped to the kinds that reach them; "
            f"{len(restricted)} are kind-restricted, each with a stated reason, "
            f"{len(WRITE_SET_ONLY_REASONS)} belong to the whole-set API's own input "
            f"and were produced there, and {len(OBSERVED)} (kind, reason) pairs "
            "were observed and all allowed")


# ===========================================================================
# THE SWEEP: every fact this module obtains from one source and then trusts for
# the rest of the call, and whether the thing it describes can differ from the
# thing that will actually be written.
#
# Every review round on this branch has found the same class in the argument the
# previous round did not test -- a guard reaching a verdict from a fact it
# obtained once and never rechecked, or from an input it never evaluated: an
# unlistable glob_source expanding to [], a pattern read as a literal directory,
# a consumed one-shot iterable, git answering about a different path than the one
# named, and a register entry believed without re-asking the directory. Four of
# the five were found one instance at a time. This table is the enumeration, so
# the next one is found by reading rather than by being shipped.
#
# WHAT IS AND IS NOT CLAIMED. This is not an atomicity claim: every fact below is
# TOCTOU-shaped by construction, because a predicate that returns and a caller
# that then writes are two moments, and the module says so at the top. The
# question each row answers is the narrower one that has actually produced
# defects here -- can this fact describe a DIFFERENT OBJECT than the one that
# will be written, in ORDINARY use, with nobody racing anything? That is what the
# stale register entry was: a fact about a directory that existed last week,
# believed about the directory there today.
#
# `stale` is that answer, `answer` is what was done about it, and `where` names
# the function that obtains the fact. The git rows are ANCHORED: the case below
# derives, from the module's AST, every function that asks git anything, and a
# new git question that is not classified here fails it. The filesystem rows
# cannot be anchored the same way -- os.path is called all over the module and a
# name-based scan would classify nothing -- so they are declared, with the
# function checked to exist so a rename cannot silently empty a row.
# ===========================================================================
ANSWERS = ("recheck", "reorder", "nothing -- it is the authority",
           "nothing -- TOCTOU only", "stated residue")

TRUSTED_FACTS = {
    "which directories the OPERATOR has declared safe to work in": dict(
        oracle="git", where=("_ambient_protected_config",),
        about="the safe.directory entries in the operator's system and global "
              "configuration -- the only scopes git honours the key from, and the "
              "scopes this module's own isolation empties. Read once per git "
              "command that git refused outright, and handed back to that one "
              "command",
        stale="no, and it cannot be: it is read only after git has already "
              "refused to answer, so there is no earlier answer for it to be "
              "stale against. A value that changed since the run began simply "
              "produces the refusal or the acceptance the operator's CURRENT "
              "configuration asks for, which is the same answer git would give a "
              "person typing the command by hand",
        answer="nothing -- it is the authority",
        proof="case_an_operators_safe_directory_is_not_taken_away_by_the_isolation"),

    "which repository this MODULE is in": dict(
        oracle="git", where=("self_common_git_dir", "common_git_dir",
                             "_locate_common_git_dir", "_self_git_or_refuse"),
        about="the checkout the running copy of this file lives in, resolved from "
              "__file__ once per call",
        stale="no. It is not a destination and nothing compares it against a "
              "second object: it IS the object every other question is compared "
              "against. A copy of this module on another path deliberately "
              "authorizes that path's checkout and not this one",
        answer="nothing -- it is the authority",
        proof="case_the_register_is_read_from_this_checkout_not_from_the_destination"),

    "which directories are registered worktrees": dict(
        oracle="git", where=("registered_worktrees",),
        about="git's RECORD of the directories `git worktree add` created. Not a "
              "question asked of any of those directories",
        stale="YES, and this is the finding. git revalidates an entry only when "
              "the directory is gone; a directory deleted without `git worktree "
              "remove` and re-created by another project keeps its entry, so the "
              "register described a worktree of this checkout and the destination "
              "was an unrelated repository",
        answer="recheck",
        proof="case_a_stale_register_entry_cannot_admit_an_unrelated_repository"),

    "the matched entry is STILL a worktree of this checkout": dict(
        oracle="git", where=("_confirm_register_entry",),
        about="the directory the destination resolved into, asked for its own "
              "common dir at the moment of the check",
        stale="no -- it is the recheck. Asked of the matched entry only: a "
              "hijacked entry elsewhere in the register is not a fact about the "
              "destination in hand, and refusing for it would be a refusal the "
              "caller cannot act on",
        answer="recheck",
        proof="case_a_real_registered_worktree_is_still_accepted_through_a_"
              "symlinked_parent"),

    "why a path is in no registered worktree": dict(
        oracle="git", where=("_diagnose_outside",),
        about="the nearest EXISTING ancestor of the destination -- a diagnosis "
              "only, reached after the verdict is already refuse",
        stale="no, but it was once about the wrong object: it asked git about a "
              "path that does not exist and got an answer about git's cwd. It now "
              "asks about the ancestor it names",
        answer="reorder",
        proof="case_a_path_outside_every_registered_worktree_is_refused"),

    "how the destination's own ignore rules MATCH": dict(
        oracle="git", where=("_destination_config",),
        about="core.ignoreCase and core.precomposeUnicode as the destination's own "
              "repository configuration states them -- read from the --worktree "
              "and --local scopes, which name one file each inside that "
              "repository, and forced back onto the two probes so an ambient value "
              "cannot widen the matching",
        stale="no, and it is deliberately not cached: it is re-read for every path "
              "beside the isolation proof, and the value read is the value proved "
              "and then used, so nothing can be read once and applied to a probe "
              "the repository would answer differently now. The absent case is a "
              "DEFAULT, not a stale fact -- git's own, false, which matches fewer "
              "paths and so can only refuse where a wrong guess would accept",
        answer="recheck",
        proof="case_ambient_matching_configuration_cannot_widen_the_destinations_"
              "own_rules"),

    "is this git isolated from the operator's own configuration": dict(
        oracle="git", where=("_require_isolation_proven",),
        about="the effective value of EVERY key the isolation forces -- the "
              "excludesFile it switches off and the matching keys it takes from "
              "the destination -- read back from the running binary rather than "
              "assumed from the options and variables handed to it",
        stale="no -- it exists BECAUSE the version-shaped version of this fact went "
              "stale: an isolation written in the 2021 GIT_CONFIG_* variables is "
              "inert on an older git and says nothing. So it is re-asked for every "
              "path rather than once, since a configuration file is an ordinary "
              "file that can be rewritten between the first probe and the last",
        answer="recheck",
        proof="case_a_git_that_cannot_apply_the_isolation_is_refused_rather_than_"
              "believed"),

    "is this path committable in that worktree": dict(
        oracle="git", where=("_require_uncommittable",),
        about="the destination path itself, asked of the worktree that contains "
              "it, through a pathspec that cannot be read as magic",
        stale="the PATH is right; the REPOSITORY answering was not. A hijacked "
              "entry made this question be asked of the foreign repository, which "
              "answered 'ignored' truthfully about a repository this checkout does "
              "not own -- which is how the hijack produced an ACCEPT rather than a "
              "refusal. Fixed upstream of here, by confirming the entry first",
        answer="reorder",
        proof="case_a_committable_destination_is_refused"),

    "does this destination's INDEX already hold this path under a name its "
    "filesystem folds to the one about to be written": dict(
        oracle="git", where=("_index_case_aliases",),
        about="the destination's whole index, listed with `ls-files -z` and "
              "compared against the candidate component by component. It is the "
              "question for a name that does not exist on disk yet: `:(icase)` "
              "folds ASCII bytes only, and the on-disk walk needs one of the two "
              "names to be there, so a tracked-but-absent NON-ASCII case alias "
              "was seen by neither (issue #230)",
        stale="no about the index, and MODELLED about the fold. The index is read "
              "once per path, beside the two pathspec questions, and describes "
              "the same repository they do. The comparison is the one place this "
              "module does not ask the filesystem what two names mean -- for two "
              "names that are both absent there is nothing to ask -- so it uses a "
              "GENERATED table, python's own str.casefold() emitted as the sed "
              "script both implementations run (CASE_FOLD_SED). It joins exactly "
              "the pairs str.casefold() joins, every one of them measured to be "
              "one file on APFS (issue #234), and the axis it leaves out -- "
              "NFC/NFD -- is an alias it does not see, so THAT RESIDUE ERRS OPEN "
              "and is written down at CASE_FOLD_SED rather than implied. It is "
              "gated on the "
              "per-component fold vector, so a case-sensitive directory folds "
              "nothing at all",
        answer="stated residue",
        proof="case_a_tracked_but_absent_non_ascii_case_alias_is_refused"),

    "does a register entry's directory exist, and where does it resolve": dict(
        oracle="filesystem", where=("_resolve_register", "_physical"),
        about="each entry git listed, resolved at listing time -- the only "
              "question this module asks of a register entry's directory apart "
              "from the recheck above",
        stale="one half only: an entry whose directory is GONE is dropped here, "
              "which is the prunable shape. An entry whose directory exists and "
              "belongs elsewhere resolves perfectly well and is settled by the "
              "recheck above -- the two are different remedies and are refused "
              "with different codes",
        answer="recheck",
        proof="case_a_stale_register_entry_cannot_admit_an_unrelated_repository"),

    "which registered worktree contains the destination": dict(
        oracle="filesystem", where=("_locate_worktree",),
        about="the resolved ancestors of the destination, compared with the "
              "resolved register; the LITERAL prefix is kept so the walk below "
              "still sees links under the root",
        stale="no. Both sides are resolved by one normalizer, so membership no "
              "longer depends on how a path was spelled",
        answer="nothing -- TOCTOU only",
        proof="case_a_supplied_register_is_normalized_the_way_the_read_one_is"),

    "what is at each component of the path": dict(
        oracle="filesystem", where=("_check_destination",),
        about="every component from the worktree root down, lstat'ed as written",
        stale="no, but it was INCOMPLETE: an existing non-final component was "
              "required not to be a link and nothing else, so a regular file or a "
              "FIFO there left the path below it accepted and uncreatable",
        answer="recheck",
        proof="case_a_non_directory_intermediate_component_is_refused"),

    "what is at the leaf": dict(
        oracle="filesystem", where=("_check_leaf",),
        about="the destination itself: link, kind, and link count, from one lstat "
              "plus follow-free predicates on a path already proved not to be a "
              "link",
        stale="no. Every probe is of the leaf, and which probes run is decided by "
              "the caller's declared kind rather than by a default",
        answer="nothing -- TOCTOU only",
        proof="case_a_special_file_and_a_hard_link_are_refused_at_a_leaf"),

    "what is inside a tree a recursive copy will descend": dict(
        oracle="filesystem", where=("_scan_tree",),
        about="the entries under the destination at scan time",
        stale="no -- it describes the tree that will be written, and an entry it "
              "cannot probe is a refusal rather than an assumption",
        answer="nothing -- TOCTOU only",
        proof="case_the_recursive_scan_refuses_a_probe_it_cannot_make"),

    "which leaves a pattern names": dict(
        oracle="filesystem",
        where=("_expand", "_expand_leaves", "_require_listable_source"),
        about="the SOURCE tree, which is not the destination and which no other "
              "check here looks at",
        stale="YES, and it is the one row that stays open: a glob_source that is "
              "not the copy's real source names fewer or other leaves than the "
              "copy will write. It can no longer take a declared pattern out of "
              "the check (an unlistable source is refused, a zero-match pattern is "
              "checked as its literal), so what is left is the residue written "
              "down in _expand(): what sits AT a name the expansion did not yield",
        answer="stated residue",
        proof="case_a_leaf_pattern_whose_source_cannot_be_listed_is_refused"),
}


@case
def case_every_fact_this_module_trusts_is_classified():
    """The standing sweep, made mechanical where it can be.

    Five review rounds have found five instances of one class. Four were found
    one at a time, in the argument the previous round did not test. So the class
    is enumerated here rather than patched again: every fact the module obtains
    from one source and then trusts, whether the thing it describes can differ
    from the thing that will be written, and what was done about it.

    THE ANCHOR is the git half. Every function in the module that asks git
    anything -- directly through _git() or through common_git_dir() -- is derived
    from the AST and must appear in a row above. A new git question is a new
    trusted fact by definition, and it cannot be added without classifying it.

    The two rows whose answer is "recheck" are also checked structurally, because
    a table that says a recheck exists is worth nothing if the recheck was
    deleted: _confirm_register_entry() must be reached from _check_destination()
    and from nowhere else (a second caller means the register is believed on one
    path and re-asked on another), and the component walk must still be able to
    refuse a non-directory. Behavioral proof is a named case per row, checked to
    exist and to be registered -- the same rule the MOVERS census applies to the
    guards it names.

    WHAT NO TEST HERE CAN DO is decide whether a NEW fact is stale. That is a
    human reading a row and writing down what the fact describes; the value of
    the table is that adding a row means writing that sentence under review, and
    a false one is visible next to ten true ones.
    """
    module = ast.parse((ANALYSIS / "private_egress.py").read_text())
    tops = {n.name: n for n in ast.walk(module) if isinstance(n, ast.FunctionDef)}
    names = {c.__name__ for c in CASES}

    bad = []
    for fact, row in sorted(TRUSTED_FACTS.items()):
        for field in ("about", "stale"):
            if len(row.get(field, "")) < 40:
                bad.append(f"{fact}: '{field}' says nothing")
        if row["answer"] not in ANSWERS:
            bad.append(f"{fact}: answer {row['answer']!r} is not one of {ANSWERS}")
        if row["oracle"] not in ("git", "filesystem"):
            bad.append(f"{fact}: unknown oracle {row['oracle']!r}")
        for fn in row["where"]:
            if fn not in tops:
                bad.append(f"{fact}: names {fn}(), which the module does not define")
        if row["proof"] not in names:
            bad.append(f"{fact}: names proof {row['proof']}, which is not a case "
                       "registered in this suite")
    assert not bad, bad

    # THE ANCHOR. Every function that asks git anything is classified above --
    # through the wrapper, through the locator that wraps it, or with an
    # argument vector of its own, which is how the one read that has to run
    # OUTSIDE the isolation reaches git.
    asks_git = ("_git", "common_git_dir", "_locate_common_git_dir")
    funnel = {n for fn in ast.walk(module)
              if isinstance(fn, ast.FunctionDef) and fn.name == "_git"
              for n in ast.walk(fn)}          # the wrapper is not a fact, it is the door
    askers = {name for name, fn in tops.items() if fn not in funnel
              for n in ast.walk(fn)
              if (isinstance(n, ast.Call) and getattr(n.func, "id", "") in asks_git)
              or (isinstance(n, ast.List) and n.elts and n not in funnel
                  and isinstance(n.elts[0], ast.Constant) and n.elts[0].value == "git")}
    classified = {fn for row in TRUSTED_FACTS.values() if row["oracle"] == "git"
                  for fn in row["where"]}
    assert askers == classified, (
        f"these functions ask git a question that no TRUSTED_FACTS row classifies: "
        f"{sorted(askers - classified)}; and these are classified as asking git and "
        f"do not: {sorted(classified - askers)}. A fact obtained from git is a fact "
        "trusted for the rest of the call -- say what it describes and whether that "
        "can differ from what will be written")

    # The two rechecks, structurally. A table asserting a recheck exists proves
    # nothing if the recheck has been deleted.
    callers = sorted({name for name, fn in tops.items()
                      for n in ast.walk(fn)
                      if isinstance(n, ast.Call)
                      and getattr(n.func, "id", "") == "_confirm_register_entry"})
    assert callers == ["_check_destination"], (
        f"_confirm_register_entry() is called from {callers}; it must be reached "
        "from the one place every destination goes through, or the register is "
        "re-asked on one path and believed on another")
    walk_refusals = {n.exc.args[0].value for n in ast.walk(tops["_check_destination"])
                     if isinstance(n, ast.Raise) and isinstance(n.exc, ast.Call)
                     and getattr(n.exc.func, "id", "") == "DestinationRefused"
                     and n.exc.args and isinstance(n.exc.args[0], ast.Constant)}
    assert "not_a_directory" in walk_refusals, (
        "_check_destination() can no longer refuse a non-directory component, so "
        "an existing regular file or FIFO above the leaf is walked past again")

    rechecked = sorted(f for f, r in TRUSTED_FACTS.items() if r["answer"] == "recheck")
    print(f"  {len(TRUSTED_FACTS)} trusted facts classified "
          f"({len(askers)} git askers anchored); rechecked: {len(rechecked)}")
    return (f"all {len(TRUSTED_FACTS)} facts this module obtains once are "
            f"classified, every one of the {len(askers)} functions that asks git "
            f"is among them, and both rechecks are wired")


@case
def case_the_vocabulary_describes_every_fact_its_code_is_raised_for():
    """FINDING: REASONS['special_file'] read "a path exists and is neither a
    regular file nor a directory", and _check_leaf() raises that code for
    EXACTLY a directory where a regular file goes.

    REASONS is the module's published contract -- SHELL_HEADLINES maps the
    shell's refusals onto it and the agreement table compares codes, not prose --
    so a description that EXCLUDES one of the two facts its code is raised for
    sends a reader hunting for a FIFO that is not there. API_REACH, which is
    commentary in this file, had the wider meaning right; the authoritative dict
    did not.

    Tied to the fixtures that produce each fact rather than asserted on its own,
    because the claim is 'the description covers what the code is raised for':
    the table's FIFO row and its directory-where-a-file-belongs row both expect
    special_file, and both must stay.
    """
    producing = sorted(c.name for c in TABLE if c.single == "special_file")
    assert len(producing) >= 2, (
        f"only {producing} reaches special_file through check_destination; the "
        "claim below is that ONE code covers two different facts, so both "
        "fixtures have to exist")
    for label, text in (("REASONS", PE.REASONS["special_file"]),
                        ("API_REACH", API_REACH["special_file"][1])):
        assert "directory" in text, (
            f"{label}'s special_file description does not mention a directory, "
            "which is one of the two things it is raised for")
        assert "nor a directory" not in text, (
            f"{label} describes special_file as excluding a directory: {text!r}. "
            "_check_leaf() raises it for exactly a directory in a file slot -- "
            "the description must be as wide as the code, and no wider")
    return (f"special_file's description admits both facts it is raised for, "
            f"produced by {len(producing)} table fixtures")


@case
def case_a_refusal_names_a_reason_the_module_defines():
    """Every raise carries a code from REASONS, so the agreement table can
    compare verdicts instead of prose. Checked by AST over the module, not by
    hoping every branch is exercised."""
    tree = ast.parse((ANALYSIS / "private_egress.py").read_text())
    # The REASONS dict's own keys do not count as uses of themselves.
    vocabulary = next(n for n in ast.walk(tree)
                      if isinstance(n, ast.Assign)
                      and any(getattr(t, "id", "") == "REASONS" for t in n.targets))
    in_dict = {id(n) for n in ast.walk(vocabulary)}

    raise_sites = 0
    for node in ast.walk(tree):
        if isinstance(node, ast.Raise) and isinstance(node.exc, ast.Call) \
                and getattr(node.exc.func, "id", "") == "DestinationRefused":
            raise_sites += 1
            first = node.exc.args[0] if node.exc.args else None
            if isinstance(first, ast.Constant):
                assert first.value in PE.REASONS, (
                    f"line {node.lineno}: raises {first.value!r}, which REASONS does "
                    "not define")
            else:
                # The one legitimate indirection: _diagnose_outside() returns the
                # reason it picked. Its literals are covered by the scan below.
                assert isinstance(first, ast.Name), (
                    f"line {node.lineno}: the reason must be a literal or a name "
                    "bound to one, never a computed string -- the agreement table "
                    "compares codes, not prose")

    used = {n.value for n in ast.walk(tree)
            if isinstance(n, ast.Constant) and isinstance(n.value, str)
            and n.value in PE.REASONS and id(n) not in in_dict}
    unused = sorted(set(PE.REASONS) - used)
    assert not unused, (
        f"REASONS defines codes the module never produces: {unused} -- a vocabulary "
        "entry that cannot happen is a claim about behaviour that does not exist")
    return (f"{raise_sites} raise sites, and all {len(PE.REASONS)} reasons are "
            "actually produced somewhere in the module")


# ===========================================================================
# THE CASES THAT MAY NOT SKIP
#
# A SkipCase used to cost nothing: main() returned 1 for failures only, so a
# skipped case exited 0 and a run that proved nothing was indistinguishable from
# a run that proved everything. That matters here more than in most suites,
# because the preconditions are not the private archive -- which nothing here
# needs -- but GIT ITSELF. _worktree() raises SkipCase on any `git worktree add`
# failure and source_files() on any `git ls-files` failure, so a runner where git
# refuses the checkout ("detected dubious ownership", a checkout-action change, a
# container whose worktree register is unusable) turns the census AND the whole
# agreement table into skips, and the step still goes green. That is the
# false-green-over-an-unexercised-guarantee shape this whole module is written
# against, sitting in its own CI wiring.
#
# NAMED CASES rather than a floor on the count, and the reason is the same one
# MOVERS_FLOOR gives: a count is satisfied by the wrong cases. MEASURED, with
# both seams made to raise SkipCase: 33 of 48 cases still PASS -- the static
# ones, which read this module's AST and its own signatures and never ask git
# anything -- so any floor those 33 can reach on their own is green in exactly
# the run where the guarantee went unexercised. The three below are the
# guarantees the CI step's name claims: discovery really ran over this tree, the
# two implementations really were compared on every fixture, and the
# stale-register recheck really was exercised.
#
# NOT every skippable case. Skipping stays legitimate where the precondition is
# a property of the machine and not of the guarantee: running as root makes the
# unreadable-directory probe meaningless (case_the_recursive_scan_refuses_a_
# probe_it_cannot_make), and it is not here. Adding a case here is a claim that
# there is no environment where its skip is honest.
# ===========================================================================
REQUIRED_CASES = frozenset({
    "case_every_discovered_mover_is_registered",
    "case_the_shell_and_the_python_predicate_agree_on_every_destination",
    "case_a_stale_register_entry_cannot_admit_an_unrelated_repository",
})


@case
def case_every_required_case_is_a_case_this_suite_runs():
    """A floor naming a case that no longer exists is not a floor. Renaming one
    of the three must fail here rather than silently empty the requirement."""
    names = {c.__name__ for c in CASES}
    gone = sorted(REQUIRED_CASES - names)
    assert not gone, (
        f"REQUIRED_CASES names {gone}, which this suite does not define. Rename "
        "the entry in the same commit, or the run can no longer tell whether the "
        "guarantee was exercised")
    return (f"all {len(REQUIRED_CASES)} cases that may not skip are registered in "
            "this suite")


def main():
    # issue #206 AC2: a full run of this suite must leave this checkout's own
    # .git/worktrees exactly as it found it. Snapshotted here, around every
    # case, rather than inside any one fixture, so a regression in a fixture
    # not yet written still fails the run instead of leaving silent litter in
    # the developer's real repository.
    admin = _register_admin_dir()
    before_register = _register_entry_names(admin)
    ran = skipped = failures = 0
    skips = []
    for c in CASES:
        try:
            msg = c()
            print(f"PASS  {msg}")
            ran += 1
        except SkipCase as e:
            print(f"SKIP  {c.__name__} ({e})")
            skips.append((c.__name__, str(e)))
            skipped += 1
        except suite_runner.CASE_FAILURES as e:  # noqa: BLE001
            suite_runner.report_case_failure(c, e)
            failures += 1
    leftover = sorted(_register_entry_names(admin) - before_register)
    if leftover:
        failures += 1
        print(f"FAIL  worktree_admin_left_as_found: {len(leftover)} admin "
              f"entr{'y' if len(leftover) == 1 else 'ies'} in {admin} that "
              f"were not there before this run and are still there after "
              f"it: {leftover} (issue #206)")
    if skips:
        print(f"\n{'=' * 72}\nSKIPPED, and what each leaves unproven:")
        for name, why in skips:
            print(f"  · {name}\n      {why}")
        print("=" * 72)
    unexercised = sorted(n for n, _ in skips if n in REQUIRED_CASES)
    if unexercised:
        failures += len(unexercised)
        print(f"\nFAIL  the guarantees this suite exists for were not exercised: "
              f"{unexercised} SKIPPED rather than ran. Their preconditions are git "
              "itself -- a usable worktree register and file list -- not the "
              "private archive, so this is a broken run and not a reduced one. "
              "See REQUIRED_CASES.")
    tail = f", {skipped} skipped" if skipped else ""
    print(f"\n{ran}/{len(CASES)} passed{tail}")
    return 1 if failures else 0


if __name__ == "__main__":
    sys.exit(main())
