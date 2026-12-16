"""Offline acceptance cases for the owner/CLI contract, not a test of the Claude host."""
import hashlib
import json
import os
import shlex
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
HOOK = ROOT / "hooks/guard-push.sh"
MUTATE = ROOT / "skills/agent-team/tools/mutate.py"


class GuardTests(unittest.TestCase):
    def call(self, data):
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        return subprocess.run([str(HOOK)], input=raw, capture_output=True,
                              env={"PATH": "/usr/bin:/bin"}, timeout=5, cwd=ROOT)

    def event(self, cmd):
        return {"hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_input": {"command": cmd}}

    def test_host_policy(self):
        config = json.loads((ROOT / "hooks/hooks.json").read_text())
        group, = config["hooks"]["PreToolUse"]
        hook, = group["hooks"]
        self.assertEqual(group["matcher"], "Bash")
        self.assertEqual(hook["type"], "command")
        self.assertEqual(hook["onFailure"], "block")
        self.assertGreater(hook["timeout"], 0)
        self.assertIn("guard-push.sh", hook["command"])
        self.assertIn(" -I ", HOOK.read_text())

    def test_rejected_payloads(self):
        for event in [b"{", b'{"tool_name":"Bash","tool_name":"Bash"}',
                      None, {}, [], self.event(None), self.event(123), self.event(" "),
                      self.event(""), self.event("a\x00b"), {"tool_input": {}},
                      {**self.event("pwd"), "tool_name": "Other"}]:
            with self.subTest(event=event):
                result = self.call(event)
                self.assertEqual(result.returncode, 2)
                self.assertFalse(result.stdout)
                self.assertTrue(result.stderr)

    def test_known_inspections_leave_host_in_control(self):
        for cmd in ("pwd", "git status --short"):
            result = self.call(self.event(cmd))
            self.assertEqual(result.returncode, 0)
            self.assertFalse(result.stdout)  # No 'allow' decision.

    def test_other_commands_ask_without_executing_any_input(self):
        # These strings are inert hook input. No command from stdin should ever run.
        for cmd in ("git push", "gh pr create", "unclassified", "unfinished '"):
            with self.subTest(cmd=cmd):
                result = self.call(self.event(cmd))
                self.assertEqual(result.returncode, 0)
                hook = json.loads(result.stdout)["hookSpecificOutput"]
                self.assertEqual(hook["hookEventName"], "PreToolUse")
                self.assertEqual(hook["permissionDecision"], "ask")

    def test_role_capabilities(self):
        roles = list((ROOT / "agents").glob("team-*.md"))
        self.assertEqual(len(roles), 6)
        for role in roles:
            header = role.read_text().split("---")[1]
            lines = [s for s in header.splitlines() if s.startswith("tools: ")]
            self.assertEqual(len(lines), 1, role.name)
            if "analyst" in role.name:
                self.assertEqual(lines[0], "tools: Read, Glob, Grep")


# Controlled reporter for testing the gate, never a real project or test command.
REPORTER = r'''
from pathlib import Path
import json
import sys
import time

mode = Path("state.txt").read_text()
print("worker", Path.cwd(), flush=True)
target = "balance"
error = "WRONG_SUM"
if mode == "timeout":
    time.sleep(10)
if mode == "legacy":
    print("(fail) balance")
    sys.exit(1)
if mode == "dirty":
    Path("extra.tmp").write_text("unexpected output")
if mode == "removed":
    print("MUTATION_V1 ")
if mode == "broken":
    print("runner failed")
    sys.exit(3)
if mode == "crash":
    print("TypeError: fixture")
if mode == "fixture_crash":
    print("ValueError: invalid fixture")
if mode == "different":
    target = "balance_detail"
if mode == "wrong_reason":
    error = "OTHER_ASSERTION"
failures = [] if mode in ("clean", "survivor") else [
    {"test": target, "kind": "assertion", "error": error}]
if mode == "extra":
    failures.append({"test": "other", "kind": "assertion", "error": "OTHER"})
passed = [name for name in ("balance", "balance_detail", "other")
          if name not in {fail["test"] for fail in failures}]
if mode == "missing":
    passed.remove("other")
if mode == "duplicate":
    passed.append("balance")
if mode == "invalid":
    failures[0]["kind"] = "fixture"
print("MUTATION_V1 " + json.dumps({"passed": passed, "failed": failures}))
sys.exit(0 if mode == "bad_exit" else int(bool(failures)))
'''


class MutationTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory(prefix="agent-team-gate-")
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.env = {"PATH": os.environ["PATH"], "HOME": str(self.root),
                    "GIT_CONFIG_NOSYSTEM": "1", "GIT_CONFIG_GLOBAL": os.devnull,
                    "GIT_TERMINAL_PROMPT": "0", "GIT_ALLOW_PROTOCOL": "file"}
        self.repo = self.root / "isolated worktree"
        self.repo.mkdir()
        (self.repo / "state.txt").write_text("clean")
        (self.repo / "report.py").write_text(REPORTER)
        self.git("init", "-q")
        self.git("add", ".")
        self.git("commit", "-qm", "synthetic baseline")
        self.base = self.git("rev-parse", "HEAD")
        self.raw = self.root / "results"

    def git(self, *args):
        return subprocess.run(["git", "-C", str(self.repo), "-c", "user.name=test",
                               "-c", "user.email=test@example.invalid", *args],
                              capture_output=True, check=True, text=True, env=self.env).stdout.strip()

    def mutant(self, mode):
        return {"id": mode, "want": "balance", "want_error": "WRONG_SUM",
                "edits": [{"file": "state.txt", "find": "clean", "replace": mode, "count": 1}]}

    def invoke(self, items, jobs=1, extra=(), expected_status=""):
        path = self.root / "plan.json"
        path.write_text(json.dumps(items))
        result = subprocess.run([sys.executable, "-I", str(MUTATE), "--worktree", str(self.repo),
                                 "--list", str(path), "--log", str(self.root / "run.log"),
                                 "--cmd", shlex.join([sys.executable, "-I", "report.py"]),
                                 "--jobs", str(jobs), "--raw-dir", str(self.raw), *extra],
                                text=True, capture_output=True, cwd=self.root, timeout=25, env=self.env)
        self.assertEqual(self.git("status", "--short"), expected_status)
        self.assertEqual(self.git("rev-parse", "HEAD"), self.base)
        self.assertEqual((self.repo / "state.txt").read_text(), "clean")
        self.assertFalse(list(self.root.glob("*-mjob*")))
        self.assertTrue(result.stdout.strip(), result.stderr)
        summary = json.loads(result.stdout.splitlines()[-1])
        self.assertEqual(summary["status"], "PASS" if result.returncode == 0 else "BLOCKED")
        return result.returncode, summary

    def test_missing_or_blank_target_refused_before_writes(self):
        for value in (None, "", " ", 7):
            item = self.mutant("caught")
            if value is None:
                del item["want"]
            else:
                item["want"] = value
            with self.subTest(value=value):
                rc, _ = self.invoke([item])
                self.assertEqual(rc, 2)
                self.assertFalse(self.raw.exists())

    def test_empty_plan_refused(self):
        self.assertEqual(self.invoke([])[0], 2)

    def test_parallel_baseline_cwd_and_exact_evidence(self):
        rc, res = self.invoke([self.mutant("caught"), self.mutant("second")], jobs=2)
        self.assertEqual(rc, 0)
        self.assertEqual(res["head"], self.base)
        self.assertEqual(res["planned"], ["caught", "second"])
        self.assertEqual(len(res["baselines"]), 2)
        self.assertEqual(set(res["results"]), {"caught", "second"})
        for row in [*res["baselines"], *res["results"].values()]:
            self.assertEqual(hashlib.sha256(Path(row["raw"]).read_bytes()).hexdigest(), row["sha256"])
        for key, item in res["results"].items():
            self.assertEqual(item["class"], "KILLED")
            self.assertEqual(item["want"], "balance")
            self.assertIn("-mjob", item["worktree"])
            self.assertIn("worker " + item["worktree"], (self.raw / (key + ".txt")).read_text())

    def test_unusable_signals_never_pass(self):
        modes = ("different", "wrong_reason", "crash", "bad_exit", "invalid", "extra",
                 "missing", "survivor", "broken", "legacy", "duplicate", "fixture_crash", "removed")
        rc, res = self.invoke([self.mutant(m) for m in modes])
        self.assertEqual(rc, 1)
        self.assertEqual(set(res["results"]), set(modes))
        for mode in modes:
            self.assertNotEqual(res["results"][mode]["class"], "KILLED", mode)
        self.assertEqual(res["results"]["survivor"]["class"], "SURVIVED")

    def test_unmeasured_error_code_is_diagnostic_only(self):
        item = self.mutant("caught")
        del item["want_error"]
        rc, res = self.invoke([item])
        self.assertEqual(rc, 1)
        self.assertEqual(res["results"]["caught"]["class"], "UNVERIFIED")

    def test_missing_baseline_target_never_runs(self):
        item = self.mutant("caught")
        item["want"] = "absent"
        rc, res = self.invoke([item])
        self.assertEqual(rc, 1)
        self.assertFalse((self.raw / "caught.txt").exists())
        self.assertEqual(res["baselines"][0]["status"], "ERROR")

    def test_dirty_worker_blocks_and_preserves_unknown_files(self):
        rc, res = self.invoke([self.mutant("dirty"), self.mutant("second")],
                              expected_status="?? extra.tmp")
        self.assertEqual(rc, 1)
        self.assertEqual(res["results"]["dirty"]["class"], "ERROR")
        self.assertFalse((self.raw / "second.txt").exists())

    def test_wrong_pattern_blocks(self):
        item = self.mutant("wrong_pattern")
        item["edits"][0]["count"] = 2
        rc, res = self.invoke([item])
        self.assertEqual(rc, 1)
        self.assertEqual(res["results"]["wrong_pattern"]["class"], "PATTERN COUNT WRONG")

    def test_failed_baseline_runs_no_mutants(self):
        (self.repo / "report.py").write_text('raise SystemExit(1)\n')
        self.git("commit", "-qam", "unusable synthetic baseline")
        self.base = self.git("rev-parse", "HEAD")
        rc, res = self.invoke([self.mutant("caught")])
        self.assertEqual(rc, 1)
        self.assertFalse((self.raw / "caught.txt").exists())
        self.assertEqual(res["results"]["caught"]["class"], "ERROR")

    def test_timeout_preserves_partial_raw(self):
        rc, res = self.invoke([self.mutant("timeout")], extra=("--timeout", "1"))
        self.assertEqual(rc, 1)
        self.assertEqual(res["results"]["timeout"]["class"], "TIMEOUT")
        self.assertIn("worker ", (self.raw / "timeout.txt").read_text())


class WorkflowTextTests(unittest.TestCase):
    """Check shipped instructions, not host enforcement or live GitHub settings."""

    def test_lead_requires_explicit_resume_isolation_and_fresh_landing(self):
        skill = (ROOT / "skills/agent-team/SKILL.md").read_text()
        self.assertIn("Persist `paused: true`", skill)
        self.assertIn("directly typed owner `Devam et`", skill)
        self.assertIn("missing isolated worktree means BLOCKED", skill)
        self.assertIn("atomic expected-old-SHA", skill)
        self.assertIn("current explicit opt-in", skill)
        self.assertIn("GitHub-side access controls", skill)
        self.assertIn("read-only in the pane", skill)
        self.assertNotIn("Then continue what had stopped, without asking", skill)
        self.assertNotIn("Local landing (no question)", skill)

    def test_status_contract_does_not_use_short_ids_or_card_permissions(self):
        status = (ROOT / "skills/agent-team/references/status.md").read_text()
        self.assertIn("<full session id>", status)
        self.assertIn("only drafts text", status)
        self.assertIn("read-only notices", status)
        self.assertNotIn("else its first", status)


if __name__ == "__main__":
    unittest.main()
