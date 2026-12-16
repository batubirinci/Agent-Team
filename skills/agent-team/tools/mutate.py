#!/usr/bin/env python3
"""Run mutation checks in a CLEAN DISPOSABLE worktree, with a trusted local test reporter.

Usage:
  python3 mutate.py --worktree <abs path> --list <mutants.json> --log <log file>
                    --cmd "<test command, {wt} = worker>" [--jobs N] [--timeout seconds]
                    [--fail-re REGEX] [--rm <relative path>]... [--raw-dir DIR] [id ...]
  python3 mutate.py --self-check   (offline synthetic repository)

Plan: nonempty JSON list of {"id": str, "edits": [{"file": rel path, "find": str,
"replace": str, "count": positive int}], "want": exact test id, "want_error": assertion code}.
The same command runs first on the clean candidate in EACH worker and then after each edit.
The reporter must emit exactly one line: MUTATION_V1 followed by a space and one JSON object:
  {"passed":["test1"],"failed":[{"test":"test2","kind":"assertion","error":"BAD_SUM"}]}
Use a trusted adapter outside the mutable sources; never use untrusted project output as proof.
See README for the contract, migration from plain text diagnostics and host isolation requirements.

A KILLED needs a passing baseline, the same complete test inventory, exit 1, and just the
intended assertion failure. Other outcomes block: KILLED-OTHER, SURVIVED, UNPARSED, ERROR,
TIMEOUT, PATTERN COUNT WRONG or UNVERIFIED (no structured evidence or no expected error).
Final stdout line: JSON. Require BOTH exit 0 and status PASS for the current run and HEAD;
exit 2 = invalid input, 1 = incomplete or non-passing, 128 + signal = interrupted.
No summary also means BLOCKED. This is a measurement, never authorization to publish.
"""
import argparse
import concurrent.futures
import datetime
import hashlib
import json
import os
import re
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
import threading
import time

CRASH = re.compile(r"\b(?:(?!Assertion(?:Error|Exception)\b)(?-i:\w+(?:Error|Exception))|"
                   r"Traceback|Segmentation fault|(?-i:SIG[A-Z]+)|panic|crash(?:ed)?|"
                   r"uncaught|fatal|unhandled (?:exception|rejection)|timed out)\b", re.IGNORECASE)
TIMEOUT_S = 600
CLASSES = ("KILLED", "KILLED-OTHER", "SURVIVED", "UNPARSED", "PATTERN COUNT WRONG",
           "ERROR", "TIMEOUT", "UNVERIFIED")
ID_RE = re.compile(r"[A-Za-z0-9._-]+")
REPORT_PREFIX = "MUTATION_V1 "


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate JSON member")
    return obj


def label(value):
    return isinstance(value, str) and value and value == value.strip() and value.isprintable()


def parse_report(lines):
    """None = text-only diagnostic; malformed/duplicate evidence is an error, not text."""
    records = [line[len(REPORT_PREFIX):] for line in lines if line.startswith(REPORT_PREFIX)]
    if not records:
        return None
    if len(records) != 1:
        raise ValueError("expected one result record")
    report = json.loads(records[0], object_pairs_hook=unique_object)
    if (not isinstance(report, dict) or set(report) != {"passed", "failed"}
            or not all(isinstance(items, list) for items in report.values())):
        raise ValueError("invalid test record")
    ids = list(report["passed"])
    for failure in report["failed"]:
        if (not isinstance(failure, dict) or set(failure) != {"test", "kind", "error"}
                or failure["kind"] != "assertion" or not label(failure["error"])):
            raise ValueError("invalid failure or non-assertion error")
        ids.append(failure["test"])
    if not ids or not all(map(label, ids)) or len(ids) != len(set(ids)):
        raise ValueError("missing or duplicate test identity")
    return set(ids), report["failed"]


def classify(run, fail_re, mutant=None, baseline=None):
    """Classify one completed run. A baseline also returns its observed test inventory."""
    rc, txt, timed_out, _ = run
    if timed_out:
        return "TIMEOUT", None
    lines = txt.splitlines()
    diagnostics = [line for line in lines if not line.startswith(REPORT_PREFIX)]
    fails = [line for line in diagnostics if fail_re.search(line)]
    if rc not in (0, 1) or any(CRASH.search(line) for line in diagnostics):
        return "UNPARSED", None
    try:
        report = parse_report(lines)
    except (ValueError, RecursionError):
        return "UNPARSED", None
    if mutant is None:
        if rc or fails or (report and report[1]):
            return "ERROR", None
        return ("PASS", report[0]) if report else ("UNVERIFIED", None)
    if report is None or baseline is None or not mutant.get("want_error"):
        return "UNVERIFIED", None
    inventory, failures = report
    if inventory != baseline or rc != int(bool(failures)):
        return "UNPARSED", None
    if not failures:
        return ("UNPARSED" if fails else "SURVIVED"), None
    expected = {"test": mutant["want"], "kind": "assertion", "error": mutant["want_error"]}
    if failures != [expected]:
        return "KILLED-OTHER", None
    # Structured evidence is mandatory. Additional legacy diagnostics must not contradict it.
    if fails and fails != ["(fail) " + mutant["want"]]:
        return "UNPARSED", None
    return "KILLED", None


def read_text(path):
    with open(path, encoding="utf-8", newline="") as f:
        return f.read()


def write_text(path, text):
    """Write `text`; never through a symlink at `path` (O_NOFOLLOW: the open fails instead)."""
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o644)
    with open(fd, "w", encoding="utf-8", newline="") as f:
        f.write(text)


def inside(wt, rel):
    """Resolved path of `rel` in the worktree; ValueError if it is absolute or leaves it."""
    if os.path.isabs(rel):
        raise ValueError(f"path must be relative to the worktree: {rel}")
    root = os.path.realpath(wt)
    full = os.path.realpath(os.path.join(root, rel))
    if not full.startswith(root + os.sep):
        raise ValueError(f"path escapes the worktree: {rel}")
    return full


def rm_target(wt, rel):
    """Path of the --rm entry itself: its parent is resolved and must be in the worktree, the
    entry is not (a symlink is removed as a link, never what it points to)."""
    if os.path.isabs(rel):
        raise ValueError(f"path must be relative to the worktree: {rel}")
    root = os.path.realpath(wt)
    parent = os.path.realpath(os.path.dirname(os.path.join(root, rel)))
    name = os.path.basename(rel)
    if name in ("", ".", "..") or not (parent == root or parent.startswith(root + os.sep)):
        raise ValueError(f"path escapes the worktree: {rel}")
    return os.path.join(parent, name)


def git_out(wt, *args):
    return subprocess.run(["git", "-C", wt, *args], check=True, capture_output=True, text=True).stdout


def check_tree(wt, head):
    if (os.path.realpath(git_out(wt, "rev-parse", "--show-toplevel").strip()) != os.path.realpath(wt)
            or git_out(wt, "rev-parse", "HEAD").strip() != head
            or git_out(wt, "status", "--short", "--untracked-files=all").strip()):
        raise ValueError("wrong, moved or dirty worktree")


def execute(wt, cmd, timeout, raw_path, stop, procs):
    """Keep byte-exact output, including on timeouts. Never interpret cmd as shell source."""
    if stop.is_set():
        raise InterruptedError("stopped")
    with tempfile.TemporaryFile() as of:
        proc = subprocess.Popen(cmd, cwd=wt, stdin=subprocess.DEVNULL, stdout=of,
                                stderr=subprocess.STDOUT, start_new_session=True)
        procs.add(proc)
        timed_out = False
        try:
            if stop.is_set():
                os.killpg(proc.pid, signal.SIGTERM)
            proc.wait(timeout=timeout)
        except subprocess.TimeoutExpired:
            timed_out = True
            try:
                os.killpg(proc.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            proc.wait()
        finally:
            procs.discard(proc)
        of.seek(0)
        data = of.read()
    header = f"exit {proc.returncode}\n".encode()
    with open(raw_path, "xb") as rf:
        rf.write(header)
        rf.write(data)
    digest = hashlib.sha256(header)
    digest.update(data)
    return proc.returncode, data.decode("utf-8", "strict"), timed_out, digest.hexdigest()


def test_mutant(wt, m, a, cmd, fail_re, stop, procs, originals, written, baseline, result):
    """Keep originals and record writes before performing them so partial edits are restored."""
    mid, want = m["id"], m["want"]
    for e in m["edits"]:
        p = inside(wt, e["file"])
        if p not in originals:
            git_out(wt, "--literal-pathspecs", "ls-files", "--error-unmatch", "--", os.path.relpath(p, wt))
            if not os.path.isfile(p):
                raise ValueError("expected a tracked regular file")
            originals[p] = (e["file"], read_text(p))
    cur = {p: text for p, (_, text) in originals.items()}
    for e in m["edits"]:
        p = inside(wt, e["file"])
        if (originals[p][1].count(e["find"]) != e["count"]
                or cur[p].count(e["find"]) != e["count"]):
            return f"{mid}: PATTERN COUNT WRONG", "PATTERN COUNT WRONG"
        cur[p] = cur[p].replace(e["find"], e["replace"])
    if all(originals[p][1] == text for p, text in cur.items()):
        raise ValueError("no effective mutation")
    for p, text in cur.items():
        written[p] = originals[p]
        write_text(p, text)
    raw_path = os.path.join(a.raw_dir, mid + ".txt")
    run = execute(wt, cmd, a.timeout, raw_path, stop, procs)
    result.update(raw=raw_path, exit=run[0], sha256=run[3])
    cls, _ = classify(run, fail_re, m, baseline)
    return f"{mid}: {cls}; exit {run[0]}; want {want}; raw {raw_path}", cls


def restore(wt, p, rel, text):
    """Put `text` back at `p` unless it is already there; a path that now resolves elsewhere or
    is a symlink is refused (ValueError), never written through."""
    if inside(wt, rel) != p or os.path.islink(p):
        raise ValueError(f"{rel} is now a symlink or resolves elsewhere")
    if not os.path.lexists(p) or read_text(p) != text:
        write_text(p, text)


def cleanup(wt, rm_paths):
    errors = []
    for rp in rm_paths:
        try:
            fp = rm_target(wt, rp)
            if os.path.lexists(fp):
                os.remove(fp)
        except (OSError, ValueError) as ex:
            errors.append(f"rm {rp} failed: {ex}")
    return errors


def run_one(wt, m, a, cmd, fail_re, stop, procs, baseline, result):
    """One mutant, cleaned up -> (result line, class, tree restored?)."""
    mid = m["id"]
    originals, written, errs = {}, {}, []
    try:
        line, cls = test_mutant(wt, m, a, cmd, fail_re, stop, procs, originals, written,
                                baseline, result)
    except Exception as ex:
        line, cls = f"{mid}: ERROR; {type(ex).__name__}: {ex}", "ERROR"
    finally:
        restored = True
        for p, (rel, text) in written.items():
            try:
                restore(wt, p, rel, text)
            except (OSError, ValueError) as ex:
                restored = False
                errs.append(f"restore of {rel} failed: {ex}")
        errs.extend(cleanup(wt, a.rm))
        try:
            check_tree(wt, a.head)
        except (ValueError, OSError, subprocess.SubprocessError) as ex:
            restored = False
            errs.append(str(ex))
    if errs:
        before = line[len(mid) + 2:]
        line, cls = f"{mid}: ERROR; {'; '.join(errs)}; before cleanup: {before}", "ERROR"
    # Even a clean Git tree does not clear uncertainty after a cleanup error.
    return line, cls, restored and not errs


def run_share(index, wt, mutants, a, cmd_tokens, fail_re, log, stop, procs, summary):
    """Each worker gets its own clean baseline, worktree, evidence and result slots."""
    cmd = [token.replace("{wt}", wt) for token in cmd_tokens]
    baseline_path = os.path.join(a.raw_dir, "baselines", f"{index}.txt")
    evidence = summary["baselines"][index]
    failure = None
    try:
        check_tree(wt, a.head)
        try:
            run = execute(wt, cmd, a.timeout, baseline_path, stop, procs)
        finally:
            errors = cleanup(wt, a.rm)
        evidence.update(raw=baseline_path, exit=run[0], sha256=run[3])
        if errors:
            raise ValueError("; ".join(errors))
        check_tree(wt, a.head)
        state, inventory = classify(run, fail_re)
        evidence["status"] = state
        if state not in {"PASS", "UNVERIFIED"}:
            failure = "baseline " + state
        elif inventory is not None and not all(m["want"] in inventory for m in mutants):
            failure = "target missing on baseline"
            evidence["status"] = "ERROR"
    except Exception as ex:
        evidence["status"] = "ERROR"
        failure = "baseline " + type(ex).__name__ + ": " + str(ex)
    log(f"## baseline {index}: {evidence['status']}; worktree {wt}")
    for m in mutants:
        mid = m["id"]
        result = summary["results"][mid]
        if stop.is_set():
            failure = "interrupted"
        if failure:
            line, cls = f"{mid}: ERROR; not run: {failure}", "ERROR"
        else:
            line, cls, restored = run_one(wt, m, a, cmd, fail_re, stop, procs, inventory, result)
            if not restored:
                failure = "tree not restored"
        result["class"] = cls
        log(line)


CHECK_PY = """\
import json, os, shutil, stat, sys
wt = sys.argv[1]
s = open(wt + '/src.txt').read()
open(wt + '/sub/junk.tmp', 'w').write('x')
out, rc = 'all pass\\n', 0
if 'swap=yes' in open(wt + '/swap.txt').read():  # the test swaps an edited file for a link out
    os.remove(wt + '/swap.txt')
    os.symlink('../outside.txt', wt + '/swap.txt')
if 'f=2' in open(wt + '/lnk/f.txt').read():  # ... or an edited file's directory for a link out
    shutil.rmtree(wt + '/lnk')
    os.symlink('../outside_dir', wt + '/lnk')
if 'big=yes' in s:
    out, rc = ('x' * 99 + '\\n') * 1100 + '(fail) test_big\\n', 1
elif 'mode=boom' in s:
    out, rc = 'harness crashed\\n', 3
elif 'mode=link' in s:
    os.symlink('src.txt', wt + '/rmlink')
    os.symlink('nowhere', wt + '/rmdang')
elif 'mode=dyn' in s:  # the test makes an --rm parent a link out of the tree
    os.symlink('../outside_dir', wt + '/dyn')
elif 'mode=crlf' in s:
    out, rc = '(fail) test_crlf\\r\\n', 1
elif 'color=blue' in s:
    out, rc = '(fail) test_other\\n', 1
elif 'value=1' not in s:
    out, rc = '(fail) test_value\\n', 1
if not stat.S_ISREG(os.fstat(1).st_mode) and len(out) > 65536:
    out, rc = out[:65536], 0  # like `claude plugin test`: a pipe is cut at 64 KiB, no fail line, exit 0
ids = ["test_value", "test_other", "test_crlf", "test_big", "x"]
failed = [{"test": line[7:], "kind": "assertion", "error": "MISMATCH"}
          for line in out.splitlines() if line.startswith("(fail) ")]
passed = [test for test in ids if test not in {f["test"] for f in failed}]
sys.stdout.write(out)
print("MUTATION_V1 " + json.dumps({"passed": passed, "failed": failed}))
sys.exit(rc)
"""


def self_check():
    """Build a tiny git repo, run this tool on it, assert every promised behaviour."""
    root = os.path.realpath(tempfile.mkdtemp(prefix="mutate-selfcheck-"))
    try:
        return _self_check(root)
    finally:
        shutil.rmtree(root, ignore_errors=True)


def _self_check(root):
    repo = os.path.join(root, "repo")
    os.mkdir(repo)
    outside = {os.path.join(root, "outside.txt"): "SECRET\n",
               os.path.join(root, "outside_dir", "victim.txt"): "VICTIM\n",
               os.path.join(root, "repo_evil", "x.txt"): "EVIL\n"}  # a sibling sharing the prefix
    for p, t in outside.items():
        os.makedirs(os.path.dirname(p), exist_ok=True)
        write_text(p, t)
    files = {"src.txt": "value=1\ncolor=red\n# note: harmless comment\nmode=ok\nbig=no\n",
             "crlf.txt": "a=1\r\nb=2",  # CRLF, no trailing newline: restore must be byte-exact
             "ro.txt": "r=1\n", "swap.txt": "swap=no\n", "sub/keep.txt": "k\n", "lnk/f.txt": "f=1\n",
             "check.py": CHECK_PY}
    for d in ("sub", "lnk"):
        os.mkdir(os.path.join(repo, d))
    for n, t in files.items():
        write_text(os.path.join(repo, n), t)
    os.symlink("../outside.txt", os.path.join(repo, "link.txt"))
    os.symlink("../outside_dir", os.path.join(repo, "symdir"))
    git = ["git", "-C", repo, "-c", "user.name=t", "-c", "user.email=t@t"]
    for args in (["init", "-q"], ["add", "."], ["commit", "-q", "-m", "init"]):
        subprocess.run([*git, *args], check=True, capture_output=True)

    def ed(find, replace, count=1, file="src.txt"):
        return [{"file": file, "find": find, "replace": replace, "count": count}]

    def mu(mid, edits, want="x"):
        return {"id": mid, "edits": edits, "want": want, "want_error": "MISMATCH"}
    mutants = [
        mu("killed", ed("value=1", "value=2"), "test_value"),
        mu("killedother", ed("color=red", "color=blue"), "test_value"),
        mu("survived", ed("harmless", "changed")),
        mu("crlf", ed("b=2", "b=3", file="crlf.txt")),
        mu("wrongcount", ed("value=1", "value=2", 2)),
        mu("unparsed", ed("mode=ok", "mode=boom")),
        mu("bigoutput", ed("big=no", "big=yes"), "test_big"),
    ]
    want = {"killed": "KILLED", "killedother": "KILLED-OTHER", "survived": "SURVIVED",
            "crlf": "SURVIVED", "wrongcount": "PATTERN COUNT WRONG", "unparsed": "UNPARSED",
            "bigoutput": "KILLED"}
    summary = ("killed 2, killed-other 1, survived 2, unparsed 1, wrong-pattern 1, "
               "error 0, timeout 0")
    cmd = shlex.join([sys.executable, "check.py", "{wt}"])
    n = [0]

    def run(lst, *extra, wt=repo, c=cmd):
        n[0] += 1
        lf, log = os.path.join(root, f"list{n[0]}.json"), os.path.join(root, f"log{n[0]}.txt")
        write_text(lf, json.dumps(lst))
        r = subprocess.run([sys.executable, os.path.abspath(__file__), "--worktree", wt, "--list", lf,
                            "--log", log, "--cmd", c, "--rm", "sub/junk.tmp", *extra],
                           capture_output=True, text=True, cwd=root)
        return r, (read_text(log) if os.path.exists(log) else None)

    def line(log, mid):  # the one result line of `mid`; None unless there is exactly one
        found = [l for l in (log or "").splitlines() if l.startswith(mid + ":")]
        return found[0] if len(found) == 1 else None

    def result(log, mid):
        m = re.match(rf"{re.escape(mid)}: ([A-Za-z -]+?)(;|$)", line(log, mid) or "")
        return m.group(1) if m else None

    def tree_ok():  # given tree: every tracked regular file byte-exact, nothing else changed
        same = all(os.path.exists(os.path.join(repo, k))
                   and open(os.path.join(repo, k), "rb").read() == v.encode() for k, v in files.items())
        return same and not git_out(repo, "status", "--short").strip()

    def outside_ok():  # every outside file as it was, no new file next to them
        return (all(os.path.exists(p) and read_text(p) == t for p, t in outside.items())
                and sorted(os.listdir(os.path.join(root, "outside_dir"))) == ["victim.txt"])

    checks = {}
    raw = os.path.join(root, "raw")
    r1, log1 = run(mutants, "--jobs", "1", "--raw-dir", raw)
    checks["jobs 1: mixed run blocks"] = r1.returncode == 1
    for i, c in want.items():
        checks[f"jobs 1: {i} is {c}, one line"] = result(log1, i) == c
    checks["jobs 1: summary line"] = summary in (log1 or "") and "jobs 1;" in (log1 or "")
    checks["jobs 1: originals byte-exact, tree clean"] = tree_ok()
    rawf = os.path.join(raw, "killed.txt")
    checks["--raw-dir: <id>.txt has exit code and output"] = (
        os.path.exists(rawf) and read_text(rawf).startswith("exit 1\n(fail) test_value\nMUTATION_V1 "))

    r2, log2 = run(mutants, "--jobs", "2")
    checks["jobs 2: mixed run blocks"] = r2.returncode == 1
    for i, c in want.items():
        checks[f"jobs 2: {i} is {c}, one line"] = result(log2, i) == c
    checks["jobs 2: summary line"] = summary in (log2 or "") and "jobs 2;" in (log2 or "")
    checks["jobs 2: one removal line per job"] = (log2 or "").count("## removed job worktree") == 2
    checks["jobs 2: no job worktree left"] = (
        not [p for p in os.listdir(root) if "-mjob" in p]
        and git_out(repo, "worktree", "list").count("\n") == 1)
    checks["jobs 2: originals byte-exact, tree clean"] = tree_ok()

    r3, log3 = run([mu("missing", ed("a", "b", file="nope.txt")), mutants[0]], "--jobs", "1")
    checks["ERROR: exit 1"] = r3.returncode == 1
    checks["ERROR: line, next mutant still runs, counted"] = (
        result(log3, "missing") == "ERROR" and result(log3, "killed") == "KILLED"
        and "error 1," in (log3 or ""))
    checks["ERROR: tree clean"] = tree_ok()

    r4, log4 = run([mutants[0]], "--jobs", "1", c=shlex.join([os.path.join(root, "no-such-cmd"), "{wt}"]))
    checks["--cmd cannot start: ERROR line, exit 1, edits restored byte-exact"] = (
        r4.returncode == 1 and result(log4, "killed") == "ERROR" and tree_ok())

    # Cleanup failures: one line per id, nothing restored that was not written, worker goes on.
    os.chmod(os.path.join(repo, "ro.txt"), 0o444)
    r5, log5 = run([mu("rohalf", ed("value=1", "value=2") + ed("r=1", "r=2", file="ro.txt")),
                    mu("ropcw", ed("r=1", "r=2", 2, file="ro.txt")),
                    mu("dyn", ed("mode=ok", "mode=dyn")), mutants[0]],
                   "--jobs", "1", "--rm", "dyn/victim.txt", "--rm", "dyn")
    os.chmod(os.path.join(repo, "ro.txt"), 0o644)
    checks["failed write: one ERROR line, the written file restored"] = (
        result(log5, "rohalf") == "ERROR" and "restore" not in (line(log5, "rohalf") or ""))
    checks["PATTERN COUNT WRONG on a read-only file: one line, nothing restored"] = (
        result(log5, "ropcw") == "PATTERN COUNT WRONG")
    checks["--rm under a parent the test linked out: one ERROR line with the earlier result"] = (
        result(log5, "dyn") == "ERROR"
        and "before cleanup: SURVIVED" in (line(log5, "dyn") or ""))
    summary5 = json.loads(r5.stdout.splitlines()[-1])
    checks["cleanup failures: next mutant not run, exit 1, counts match lines"] = (
        line(log5, "killed") == "killed: ERROR; not run: tree not restored" and r5.returncode == 1
        and summary5["status"] == "BLOCKED" and summary5["results"]["killed"]["class"] == "ERROR"
        and "raw" not in summary5["results"]["killed"]
        and "killed 0, killed-other 0, survived 0, unparsed 0, wrong-pattern 1, error 3," in (log5 or ""))
    checks["cleanup failures: tree clean, nothing outside touched"] = tree_ok() and outside_ok()

    r6, log6 = run([mu("swap", ed("swap=no", "swap=yes", file="swap.txt")), mutants[0]], "--jobs", "1")
    checks["restore refused through a test-swapped symlink: one ERROR line"] = (
        result(log6, "swap") == "ERROR" and "before cleanup: SURVIVED" in (line(log6, "swap") or ""))
    checks["after a failed restore the rest of the share is not run"] = (
        line(log6, "killed") == "killed: ERROR; not run: tree not restored" and r6.returncode == 1)
    checks["failed restore: nothing outside written"] = outside_ok()
    reset = ["git", "-C", repo, "checkout", "--"]
    if os.path.islink(os.path.join(repo, "swap.txt")):
        os.remove(os.path.join(repo, "swap.txt"))
    subprocess.run([*reset, "swap.txt"], capture_output=True)
    r6b, log6b = run([mu("swapdir", ed("f=1", "f=2", file="lnk/f.txt"))], "--jobs", "1")
    checks["restore refused under a test-swapped directory link: ERROR, nothing outside written"] = (
        result(log6b, "swapdir") == "ERROR" and r6b.returncode == 1 and outside_ok())
    if os.path.islink(os.path.join(repo, "lnk")):
        os.remove(os.path.join(repo, "lnk"))
    subprocess.run([*reset, "lnk"], capture_output=True)
    checks["failed restore: tree clean after manual reset"] = tree_ok()

    r7, log7 = run([mu("rmlink", ed("mode=ok", "mode=link"))],
                   "--jobs", "1", "--rm", "rmlink", "--rm", "rmdang")  # the test leaves two links
    checks["--rm removes in-tree and dangling symlinks as links, not their targets"] = (
        r7.returncode == 1 and result(log7, "rmlink") == "SURVIVED"
        and not os.path.lexists(os.path.join(repo, "rmlink"))
        and not os.path.lexists(os.path.join(repo, "rmdang")) and tree_ok())

    r8, log8 = run([mu("crlf-out", ed("mode=ok", "mode=crlf"), "test_crlf")],
                   "--jobs", "1", "--fail-re", "test_crlf$")  # CRLF output, $-anchored pattern
    checks["CRLF output with a $-anchored --fail-re is KILLED"] = r8.returncode == 0 and result(log8, "crlf-out") == "KILLED"

    k = mutants[0]
    bad = {"edit ../": ([mu("k", ed("a", "b", file="../outside.txt"))], [], repo),
           "edit through a tracked symlink out": ([mu("k", ed("SECRET", "X", file="link.txt"))], [], repo),
           "edit absolute in-tree path": ([mu("k", ed("value=1", "value=2", file=os.path.join(repo, "src.txt")))], [], repo),
           "edit in a sibling with the same prefix": ([mu("k", ed("EVIL", "X", file="../repo_evil/x.txt"))], [], repo),
           "--rm ../": ([k], ["--rm", "../outside.txt"], repo),
           "--rm under a tracked symlinked parent": ([k], ["--rm", "symdir/victim.txt"], repo),
           "--rm in a sibling with the same prefix": ([k], ["--rm", "../repo_evil/x.txt"], repo),
           "--rm absolute in-tree path": ([k], ["--rm", os.path.join(repo, "sub", "junk.tmp")], repo),
           "--rm ..": ([k], ["--rm", ".."], repo),
           "--rm .": ([k], ["--rm", "."], repo),
           "--rm empty": ([k], ["--rm", ""], repo),
           "id ..": ([{**k, "id": ".."}], [], repo),
           "id .": ([{**k, "id": "."}], [], repo),
           "id a/b": ([{**k, "id": "a/b"}], [], repo),
           "duplicate id": ([k, k], [], repo),
           "unknown id argument": ([k], ["nosuchid"], repo),
           "relative --worktree": ([k], [], "repo"),
           "--worktree a subdirectory": ([k], [], os.path.join(repo, "sub")),
           "--worktree inside .git": ([k], [], os.path.join(repo, ".git")),
           "--worktree not in git": ([k], [], root)}
    for name, (lst, extra, wt) in bad.items():
        r, lg = run(lst, "--jobs", "1", *extra, wt=wt)
        checks[f"{name}: refused (exit 2, nothing run)"] = (
            r.returncode == 2 and lg is None and outside_ok() and tree_ok())

    write_text(os.path.join(repo, "dirty.txt"), "x")
    r9, log9 = run(mutants, "--jobs", "1")
    os.remove(os.path.join(repo, "dirty.txt"))
    checks["dirty worktree: refused (exit 2, nothing run)"] = r9.returncode == 2 and log9 is None

    left = repo + "-mjob0"
    os.makedirs(left, exist_ok=True)  # may be there already when a job worktree was kept
    write_text(os.path.join(left, "f"), "x")
    r10, log10 = run(mutants, "--jobs", "2")
    shutil.rmtree(left)
    checks["leftover job worktree: refused (exit 2, nothing run)"] = (
        r10.returncode == 2 and log10 is None and tree_ok())

    for name, ok in checks.items():
        print(f"{'ok  ' if ok else 'FAIL'} {name}")
    if not all(checks.values()):
        for i in range(1, n[0] + 1):
            lg = os.path.join(root, f"log{i}.txt")
            print(f"--- log{i}\n{read_text(lg) if os.path.exists(lg) else '(none)'}")
        return 1
    print("self-check passed")
    return 0


def refuse(msg):
    print(f"refusing: {msg}", file=sys.stderr)
    print(json.dumps({"status": "BLOCKED", "error": "invalid input"}))
    raise SystemExit(2)


class Parser(argparse.ArgumentParser):
    def error(self, message):
        refuse(message)


def prepare(a):
    """Validate every plan entry before starting a test or writing an edit."""
    if not os.path.isabs(a.worktree):
        refuse("--worktree must be an absolute path")
    wt = os.path.realpath(a.worktree)
    if a.timeout < 1 or (a.jobs is not None and a.jobs < 1):
        refuse("--jobs and --timeout must be positive")
    fail_re = re.compile(a.fail_re)
    if fail_re.search(""):
        refuse("--fail-re must not match an empty string")
    cmd_tokens = shlex.split(a.cmd)
    if not cmd_tokens or not cmd_tokens[0]:
        refuse("empty command")
    a.head = git_out(wt, "rev-parse", "HEAD").strip()
    check_tree(wt, a.head)
    with open(a.listfile, encoding="utf-8") as f:
        mutants = json.load(f, object_pairs_hook=unique_object)
    if not isinstance(mutants, list) or not mutants:
        refuse("expected a nonempty list of mutants")
    seen = set()
    for m in mutants:
        if not ID_RE.fullmatch(m["id"]) or m["id"] in (".", "..") or m["id"] in seen:
            refuse("bad or duplicate mutant id")
        seen.add(m["id"])
        if not label(m.get("want")) or ("want_error" in m and not label(m["want_error"])):
            refuse("expected a nonempty exact target and, if supplied, an assertion code")
        if not isinstance(m["edits"], list) or not m["edits"]:
            refuse("a mutant needs edits")
        for e in m["edits"]:
            if (not isinstance(e["find"], str) or not e["find"] or not isinstance(e["replace"], str)
                    or e["find"] == e["replace"] or type(e["count"]) is not int or e["count"] < 1):
                refuse("bad edit")
            inside(wt, e["file"])
    for rp in a.rm:
        if os.path.lexists(rm_target(wt, rp)):
            refuse("--rm is for test output only; path already exists")
    if a.ids:
        if len(set(a.ids)) != len(a.ids) or set(a.ids) - seen:
            refuse("unknown or duplicate selected id")
        mutants = [m for m in mutants if m["id"] in a.ids]
    jobs = min(a.jobs or 4, len(mutants))
    paths = [wt] if jobs == 1 else [f"{wt}-mjob{k}" for k in range(jobs)]
    if jobs > 1 and any(os.path.lexists(p) for p in paths):
        refuse("leftover job worktree")
    if a.raw_dir is None:
        a.raw_dir = os.path.abspath(a.log) + ".raw"
    for path in (a.raw_dir, a.log):
        if any(os.path.commonpath((os.path.realpath(path), p)) == p for p in [wt, *paths]):
            refuse("put logs and raw evidence outside the worktrees")
    a.raw_dir = os.path.abspath(a.raw_dir)
    if os.path.lexists(a.raw_dir) and (os.path.islink(a.raw_dir) or os.listdir(a.raw_dir)):
        refuse("use a fresh raw evidence directory for each run")
    return wt, mutants, paths, cmd_tokens, fail_re


def evaluate(a, wt, mutants, paths, cmd_tokens, fail_re, summary):
    jobs = len(paths)
    stop = threading.Event()
    procs = set()

    def on_signal(sig, _f):
        stop.signal = sig
        stop.set()
        for p in list(procs):
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except OSError:
                pass

    stop.signal = None
    for sig in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, on_signal)

    os.makedirs(a.raw_dir, mode=0o700, exist_ok=True)
    os.mkdir(os.path.join(a.raw_dir, "baselines"), mode=0o700)
    lock = threading.Lock()
    t0 = time.monotonic()
    made = []
    fd = os.open(a.log, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    with open(fd, "a", encoding="utf-8") as out:
        def log(line):
            with lock:
                out.write(line + "\n")
                out.flush()
                print(line, flush=True)

        now = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
        log(f"\n## mutation run {now}; worktree {wt}; HEAD {a.head}; jobs {jobs}")
        log(f"## list {a.listfile}; cmd {shlex.join(cmd_tokens)}; rm {','.join(a.rm)}")
        try:
            if jobs > 1:
                for p in paths:
                    if stop.is_set():
                        raise InterruptedError
                    subprocess.run(["git", "-C", wt, "worktree", "add", "--detach", p, a.head],
                                   capture_output=True, check=True)
                    made.append(p)
            with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
                futures = [pool.submit(run_share, k, p, mutants[k::jobs], a, cmd_tokens,
                                       fail_re, log, stop, procs, summary) for k, p in enumerate(paths)]
                for job in futures:
                    job.result()  # worker exceptions must reach the final decision
        except Exception as ex:
            summary["errors"].append(type(ex).__name__)
            log(f"## run failed: {ex}")
        finally:
            for p in [*made, wt]:
                try:
                    check_tree(p, a.head)
                    log(f"## tree after run {p}: clean; HEAD {a.head}")
                    if p in made:
                        subprocess.run(["git", "-C", wt, "worktree", "remove", p],
                                       capture_output=True, check=True)
                        log(f"## removed job worktree {p}")
                except (OSError, ValueError, subprocess.SubprocessError) as ex:
                    summary["errors"].append("cleanup: " + p)
                    log(f"## KEPT or could not verify {p}: {ex}")
        classes = [r["class"] for r in summary["results"].values()]
        counts = {name: classes.count(name) for name in CLASSES}
        summary["counts"] = counts
        log(f"killed {counts['KILLED']}, killed-other {counts['KILLED-OTHER']}, "
            f"survived {counts['SURVIVED']}, unparsed {counts['UNPARSED']}, "
            f"wrong-pattern {counts['PATTERN COUNT WRONG']}, error {counts['ERROR']}, "
            f"timeout {counts['TIMEOUT']}, unverified {counts['UNVERIFIED']}; "
            f"jobs {jobs}; wall {time.monotonic() - t0:.0f}s")
    if stop.signal:
        return 128 + stop.signal
    if (summary["errors"] or set(summary["results"]) != set(summary["planned"])
            or counts["KILLED"] != len(summary["planned"])
            or any(b["status"] != "PASS" for b in summary["baselines"])):
        return 1
    for row in [*summary["baselines"], *summary["results"].values()]:
        with open(row["raw"], "rb") as raw:
            digest = hashlib.sha256()
            for chunk in iter(lambda: raw.read(64 * 1024), b""):
                digest.update(chunk)
            if digest.hexdigest() != row["sha256"]:
                summary["errors"].append("raw evidence changed")
                return 1
    return 128 + stop.signal if stop.signal else 0


def main():
    ap = Parser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--self-check", action="store_true", help="run an offline synthetic check")
    ap.add_argument("--worktree")
    ap.add_argument("--list", dest="listfile")
    ap.add_argument("--log")
    ap.add_argument("--cmd", help="test command; {wt} = the worktree it runs against")
    ap.add_argument("--fail-re", default=r"^\(fail\)", help="additional failed-test diagnostics")
    ap.add_argument("--rm", action="append", default=[], help="relative test output file to remove")
    ap.add_argument("--jobs", type=int, help="workers (default min(4, mutants to run))")
    ap.add_argument("--timeout", type=int, default=TIMEOUT_S, help="seconds per test command")
    ap.add_argument("--raw-dir", help="fresh evidence directory (default: <log>.raw)")
    ap.add_argument("ids", nargs="*")
    a = ap.parse_args()
    if a.self_check:
        return self_check()
    for name in ("worktree", "listfile", "log", "cmd"):
        if not getattr(a, name):
            ap.error(f"--{name.replace('listfile', 'list')} is required")
    try:
        wt, mutants, paths, cmd_tokens, fail_re = prepare(a)
    except (OSError, ValueError, KeyError, TypeError, re.error, RecursionError, subprocess.SubprocessError) as ex:
        refuse(str(ex))
    summary = {
        "status": "BLOCKED", "head": a.head, "planned": [m["id"] for m in mutants],
        "baselines": [{"worktree": p, "status": "ERROR"} for p in paths],
        "results": {m["id"]: {"worktree": paths[k % len(paths)], "want": m["want"],
                              "want_error": m.get("want_error"), "class": "ERROR"}
                    for k, m in enumerate(mutants)},
        "errors": [],
    }
    try:
        rc = evaluate(a, wt, mutants, paths, cmd_tokens, fail_re, summary)
    except Exception as ex:
        summary["errors"].append(type(ex).__name__)
        print(f"mutation run failed: {ex}", file=sys.stderr)
        rc = 1
    if rc == 0:
        summary["status"] = "PASS"
    print(json.dumps(summary, sort_keys=True), flush=True)
    return rc


if __name__ == "__main__":
    sys.exit(main())
