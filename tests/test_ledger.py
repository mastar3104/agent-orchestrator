import io
import json
import os
import runpy
import subprocess
import sys
from contextlib import ExitStack, redirect_stderr
from unittest.mock import patch

from helpers import MissionCase, SCRIPT, TIMEOUT


class LedgerTests(MissionCase):
    def test_partial_tail_is_ignored_then_quarantined_on_append(self):
        self.cli("log", "履歴1")
        self.cli("log", "履歴2")
        history = self.ledger.read_bytes()
        fragment = b'{"type":"log","text":"\xe3\x81'
        self.ledger.write_bytes(history + fragment)
        corrupt = self.directory / "events.corrupt"

        view = json.loads(self.cli("sync"))
        self.assertEqual([text for _, text in view["log"]], ["履歴1", "履歴2"])
        self.assertEqual(self.ledger.read_bytes(), history + fragment)
        self.assertFalse(corrupt.exists())

        self.cli("log", "追記")
        self.assertEqual(corrupt.read_bytes().rstrip(b"\n"), fragment)
        self.assertTrue(self.ledger.read_bytes().startswith(history))
        self.assertEqual([e["text"] for e in self.events()], ["履歴1", "履歴2", "追記"])

    def test_complete_last_record_without_newline_is_preserved(self):
        self.cli("log", "改行なし")
        history = self.ledger.read_bytes()
        self.assertTrue(history.endswith(b"\n"))
        self.ledger.write_bytes(history[:-1])
        self.assertEqual(json.loads(self.cli("sync"))["log"][0][1], "改行なし")

        self.cli("log", "次")
        self.assertTrue(self.ledger.read_bytes().startswith(history))
        self.assertEqual([e["text"] for e in self.events()], ["改行なし", "次"])
        self.assertFalse((self.directory / "events.corrupt").exists())

    def corrupt_middle(self):
        self.cli("log", "前")
        self.cli("log", "後")
        first, last = self.ledger.read_bytes().splitlines(keepends=True)
        self.ledger.write_bytes(first + b'{"broken":\n' + last)

    def test_status_reports_corrupt_line_number(self):
        self.corrupt_middle()
        self.cli("status", error="2行目")

    def test_log_refuses_to_append_past_corrupt_line(self):
        self.corrupt_middle()
        before = self.ledger.read_bytes()
        self.cli("log", "追記", error="2行目")
        self.assertEqual(self.ledger.read_bytes(), before)

    def test_twenty_concurrent_log_writers(self):
        texts = [f"記録-{i}" for i in range(20)]
        # 全プロセスを起動し終えてから、共通のパイプの EOF で一斉に log を開始する。
        launch = ("import runpy, sys; sys.argv.pop(0); sys.stdin.read(); "
                  "runpy.run_path(sys.argv[0], run_name='__main__')")
        with ExitStack() as stack:
            read, write = os.pipe()
            with os.fdopen(read, "rb") as gate, os.fdopen(write, "wb"):
                writers = [
                    stack.enter_context(subprocess.Popen(
                        [sys.executable, "-B", "-c", launch, SCRIPT, "log", self.mid, text],
                        cwd=self.repo, env=self.env, stdin=gate, stderr=subprocess.PIPE,
                    ))
                    for text in texts
                ]
            for writer in writers:
                _, err = writer.communicate(timeout=TIMEOUT)
                self.assertEqual(writer.returncode, 0, err)
        self.assertTrue(self.ledger.read_bytes().endswith(b"\n"))
        self.assertCountEqual([(e["type"], e["text"]) for e in self.events()],
                              [("log", text) for text in texts])

    def test_emit_rejects_a_stale_revision(self):
        self.approve()
        # _rev は CLI に公開されていない。HOME の決定より先に環境を隔離する。
        with patch.dict(os.environ, self.env, clear=True):
            mission = runpy.run_path(str(SCRIPT))
            seen = mission["rev"](self.mid)
            self.cli("step", "work", "doing")
            before = self.ledger.read_bytes()
            with redirect_stderr(io.StringIO()) as errors, self.assertRaises(SystemExit) as raised:
                mission["emit"](self.mid, _rev=seen, type="step", step="work", status="todo")
            self.assertEqual(raised.exception.code, 1)
            self.assertIn("更新", errors.getvalue())
            self.assertEqual(self.ledger.read_bytes(), before)
