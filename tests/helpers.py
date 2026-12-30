"""mission.py の受け入れテスト用の隔離環境。"""

import json
import os
import pty
import shutil
import subprocess
import sys
import tempfile
import threading
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "plugins" / "mission" / "scripts" / "mission.py"
TIMEOUT = 10

# 応答する前に、その時点でディスクから読めた最後のイベントを引数と一緒に残す。
FAKE_CLAUDE = r'''
import json
import os
import sys
import time
from pathlib import Path

directory = Path(__file__).parent
lines = Path(os.environ["LEDGER"]).read_bytes().splitlines()
call = {"args": sys.argv[1:], "last": json.loads(lines[-1]) if lines else None}
with (directory / "calls.jsonl").open("a") as f:
    f.write(json.dumps(call) + "\n")

mode = os.environ.get("CLAUDE_MODE", "success")
if mode == "hold":
    (directory / "ready").touch()
    deadline = time.monotonic() + 8
    while not (directory / "release").exists():
        if time.monotonic() >= deadline or os.getppid() == 1:
            sys.exit(1)
        time.sleep(0.01)

if mode == "unknown":
    sys.exit(0)  # 呼び出しは受け取ったが、セッション ID や送達結果を返せない。
if "-p" in sys.argv:
    print(json.dumps({"ok": mode != "failed"}))
    sys.exit(1 if mode == "failed" else 0)
print("Session ID: session_cloud01")
'''

FAKE_CODEX = '''
import os
import sys
from pathlib import Path

assert sys.argv[1] == "exec"
sys.stdin.read()
Path(sys.argv[sys.argv.index("-o") + 1]).write_text(os.environ["CODEX_REPLY"])
'''


class MissionCase(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.repo = self.root / "repo"
        self.repo.mkdir()
        self.home = self.root / "missions"
        self.mid = "sample"
        self.directory = self.home / self.mid
        self.directory.mkdir(parents=True)
        self.ledger = self.directory / "events.jsonl"
        self.bin = self.root / "bin"
        self.bin.mkdir()
        # PATH に実環境を残さない。偽 claude を外すテストでも本物は見つからない。
        self.env = {
            "HOME": str(self.root),
            "MISSION_HOME": str(self.home),
            "PATH": str(self.bin),
            "LEDGER": str(self.ledger),
            "PYTHONUTF8": "1",
            "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_ALLOW_PROTOCOL": "file",
            "GIT_TERMINAL_PROMPT": "0",
            "GIT_AUTHOR_NAME": "fixture",
            "GIT_AUTHOR_EMAIL": "fixture@example.invalid",
            "GIT_COMMITTER_NAME": "fixture",
            "GIT_COMMITTER_EMAIL": "fixture@example.invalid",
        }
        (self.bin / "git").symlink_to(shutil.which("git"))
        self.install_fake("claude", FAKE_CLAUDE)
        self.install_fake("codex", FAKE_CODEX)
        self.install_fake("gh", 'raise SystemExit("unexpected gh invocation")')

        gate = dict(id="plan", who="gate", title="計画", why="ずれをなくすため", detail="確認", evidence="承認", row=1)
        self.task = dict(id="work", who="AI", title="作業", why="使えるようにするため", detail="変更", evidence="検証",
                         row=2, deps=["plan"])
        self.plan = dict(id=self.mid, version=1, title="テスト", goal="検証", deadline="未定",
                         repos=[str(self.repo)], steps=[gate, self.task], merge="human",
                         non_goals=[], stop_rules={"stop": ["要確認"]})
        self.save_plan()

    def save_plan(self):
        (self.directory / "plan.json").write_text(json.dumps(self.plan), encoding="utf-8")

    def install_fake(self, name, code):
        path = self.bin / name
        path.write_text(f"#!{sys.executable}\n{code}\n", encoding="utf-8")
        path.chmod(0o700)

    def git(self, *args):
        result = subprocess.run(["git", *args], cwd=self.repo, env=self.env, timeout=TIMEOUT,
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def init_repo(self):
        origin = self.root / "origin.git"
        self.git("init", "-q", "-b", "main")
        self.git("init", "-q", "--bare", "-b", "main", origin)
        self.git("remote", "add", "origin", origin)
        self.commit("base")
        self.git("push", "-q", "-u", "origin", "main")

    def commit(self, text):
        (self.repo / "sample.txt").write_text(text + "\n", encoding="utf-8")
        self.git("add", "sample.txt")
        self.git("commit", "-qm", text)

    def argv(self, command, *args):
        ids = [] if command == "hook" else [self.mid]
        return [sys.executable, "-B", str(SCRIPT), command, *ids, *args]

    def cli(self, *args, error=None, stdin=None):
        result = subprocess.run(self.argv(*args), cwd=self.repo, env=self.env, timeout=TIMEOUT,
                                input=stdin, capture_output=True, encoding="utf-8")
        self.assertEqual(result.returncode, 0 if error is None else 1,
                         f"{args}: {result.stdout} {result.stderr}")
        if error is not None:
            self.assertIn(error, result.stderr)
            self.assertNotIn("Traceback", result.stderr)
        return result.stdout

    def terminal(self, reply, *args, error=None):
        """人の端末での操作。出力は読み続ける（読まないと、長い表示で詰まる）。画面の文字を返す。"""
        master, slave = pty.openpty()
        shown = []

        def drain():
            while True:
                try:
                    data = os.read(master, 65536)
                except OSError:
                    return
                if not data:
                    return
                shown.append(data)

        reader = threading.Thread(target=drain, daemon=True)
        try:
            os.write(master, (reply + "\n").encode())
            reader.start()
            result = subprocess.run(self.argv(*args), cwd=self.repo, env=self.env, timeout=TIMEOUT,
                                    stdin=slave, stdout=slave, stderr=subprocess.PIPE, encoding="utf-8")
        finally:
            os.close(slave)
            reader.join(1)
            os.close(master)
        self.assertEqual(result.returncode, 0 if error is None else 1, result.stderr)
        if error is not None:
            self.assertIn(error, result.stderr)
        return b"".join(shown).decode("utf-8", "replace")

    def approve(self):
        self.terminal(str(self.plan["version"]), "approve")

    def status(self):
        return json.loads(self.cli("status"))

    def events(self, kind=None):
        events = [json.loads(line) for line in self.ledger.read_bytes().splitlines()]
        return [e for e in events if kind is None or e["type"] == kind]
