import json
import signal
import subprocess
import time
from contextlib import contextmanager
from unittest.mock import patch

from helpers import MissionCase, TIMEOUT


class CloudCase(MissionCase):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.task["run"] = "cloud"
        self.save_plan()
        self.approve()
        self.cli("page", "--url", "https://claude.ai/artifacts/sample")
        self.dispatch = ("dispatch", "work", "--repo", self.repo)

    def calls(self):
        path = self.bin / "calls.jsonl"
        return [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []

    def work(self):
        return self.status()["steps"]["work"]

    @contextmanager
    def in_flight(self, *args, expected=0):
        """偽 CLI が呼ばれてから応答するまで、親の mission.py を操作できるようにする。"""
        with subprocess.Popen(self.argv(*args), cwd=self.repo, env=dict(self.env, CLAUDE_MODE="hold"),
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as parent:
            try:
                deadline = time.monotonic() + TIMEOUT
                while not (self.bin / "ready").exists():
                    if parent.poll() is not None:
                        self.fail(parent.stderr.read().decode())
                    if time.monotonic() >= deadline:
                        self.fail("偽 claude が起動しませんでした")
                    time.sleep(0.01)
                yield parent
            finally:
                (self.bin / "release").touch()
                try:
                    _, err = parent.communicate(timeout=TIMEOUT)
                except subprocess.TimeoutExpired:
                    parent.kill()
                    raise
            self.assertEqual(parent.returncode, expected, err)

    def kill_in_flight(self, *args):
        with self.in_flight(*args, expected=-signal.SIGKILL) as parent:
            parent.kill()


class DispatchTests(CloudCase):
    def unknown_launch(self):
        with patch.dict(self.env, CLAUDE_MODE="unknown"):
            self.cli(*self.dispatch, error="起動を確認できません")
        return self.work()["pending"]

    def test_dispatching_is_on_disk_when_claude_starts(self):
        self.cli(*self.dispatch)
        call, = self.calls()
        self.assertIn("--cloud", call["args"])
        pending = call["last"]
        self.assertEqual(pending["type"], "dispatching")
        self.assertEqual(pending["step"], "work")
        self.assertIn(pending["run"], call["args"][-1])
        self.assertEqual(self.work()["cloud"]["run"], pending["run"])

    def test_concurrent_dispatch_launches_only_once(self):
        with self.in_flight(*self.dispatch):
            self.cli(*self.dispatch, error="別のプロセス")
        self.assertEqual(len(self.calls()), 1)
        self.assertEqual(self.work()["cloud"]["session"], "session_cloud01")

    def test_unknown_launch_blocks_dispatch_until_session_is_registered(self):
        pending = self.unknown_launch()
        self.cli(*self.dispatch, error="--session")
        self.cli(*self.dispatch, "--session", "https://claude.ai/code/session_found01")
        work = self.work()
        self.assertNotIn("pending", work)
        self.assertEqual(work["cloud"]["run"], pending["run"])
        self.assertEqual(work["cloud"]["session"], "session_found01")
        self.assertEqual(len(self.calls()), 1)

    def test_retry_starts_a_new_run_after_unknown_launch(self):
        pending = self.unknown_launch()
        self.cli(*self.dispatch, "--retry")
        work = self.work()
        self.assertNotIn("pending", work)
        self.assertNotEqual(work["cloud"]["run"], pending["run"])
        self.assertEqual(work["cloud"]["session"], "session_cloud01")
        self.assertEqual(len(self.calls()), 2)

    def test_killing_parent_after_launch_does_not_allow_duplicate(self):
        self.kill_in_flight(*self.dispatch)
        self.cli(*self.dispatch, error="--retry")
        call, = self.calls()
        self.assertEqual(self.work()["pending"]["run"], call["last"]["run"])

    def test_missing_claude_cancels_and_allows_plain_dispatch(self):
        claude = self.bin / "claude"
        disabled = claude.rename(self.bin / "disabled")
        self.cli(*self.dispatch, error="claude が見つかりません")
        start, cancel = self.events()[-2:]
        self.assertEqual([start["type"], cancel["type"]], ["dispatching", "dispatch-cancel"])
        self.assertEqual(cancel["run"], start["run"])
        self.assertNotIn("pending", self.work())
        disabled.rename(claude)
        self.cli(*self.dispatch)
        self.assertEqual(self.work()["cloud"]["session"], "session_cloud01")
        self.assertEqual(len(self.calls()), 1)

    def test_cannot_reset_pending_work_to_todo(self):
        pending = self.unknown_launch()
        self.cli("step", "work", "todo", error="--session")
        self.assertEqual(self.work()["pending"], pending)


class TellTests(CloudCase):
    def setUp(self):
        super().setUp()
        self.cli(*self.dispatch)
        self.tell = ("tell", "work", "進捗を報告してください")

    def sends(self):
        return [call for call in self.calls() if "-p" in call["args"]]

    def results(self):
        return [e["result"] for e in self.events("tell")]

    def test_unknown_is_on_disk_before_send(self):
        self.cli(*self.tell)
        sent, = self.sends()
        self.assertIn(self.tell[-1], sent["args"])
        self.assertIn("session_cloud01", sent["args"])
        self.assertEqual(sent["last"], self.events("tell")[0])
        self.assertEqual(self.results(), ["unknown", "ok"])

    def test_interrupted_send_needs_again_for_identical_message(self):
        self.kill_in_flight(*self.tell)
        self.assertEqual(self.results(), ["unknown"])
        self.cli(*self.tell, error="--again")
        self.assertEqual(len(self.sends()), 1)
        self.cli(*self.tell, "--again")
        first, second = self.sends()
        self.assertEqual(first["args"], second["args"])
        self.assertEqual(self.results(), ["unknown", "unknown", "ok"])

    def test_no_delivery_receipt_is_not_a_confirmed_failure(self):
        with patch.dict(self.env, CLAUDE_MODE="unknown"):
            self.cli(*self.tell, error="送れません")
        self.assertEqual(self.results(), ["unknown"])
        self.cli(*self.tell, error="--again")
        self.assertEqual(len(self.sends()), 1)

    def test_confirmed_failure_can_be_retried_without_again(self):
        with patch.dict(self.env, CLAUDE_MODE="failed"):
            self.cli(*self.tell, error="送れません")
        self.assertEqual(self.results(), ["unknown", "failed"])
        self.cli(*self.tell)
        self.assertEqual(len(self.sends()), 2)
        self.assertEqual(self.results(), ["unknown", "failed", "unknown", "ok"])
