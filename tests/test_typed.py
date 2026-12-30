"""責任者がチャットに打つ /mission:… を、hook の入力と起動元から確かめる。"""

import json
import shutil
import subprocess
import sys

from helpers import SCRIPT, TIMEOUT
from test_contract import ContractCase


class TypedCase(ContractCase):
    def setUp(self):
        super().setUp()
        # 起動元の名前を見るので、claude という名前の実行ファイルから hook を起動する。
        source = self.root / "claude.c"
        source.write_text("""
#include <unistd.h>
#include <sys/wait.h>
int main(int c, char **v) { int s; if (!fork()) { execv(v[1], v + 1); _exit(127); } wait(&s); return WEXITSTATUS(s); }
""")
        compiler = shutil.which("cc")
        if not compiler:
            self.skipTest("Cコンパイラがない")
        (self.root / "host").mkdir()
        self.claude = self.root / "host" / "claude"
        subprocess.run([compiler, "-w", "-o", self.claude, source], check=True, timeout=60)
        self.save_contract()
        self.save_plan()

    def type(self, command, args="", host=True, **event):
        event = dict(dict(hook_event_name="UserPromptExpansion", expansion_type="slash_command", command_source="plugin",
                          command_name=f"mission:{command}", command_args=args, cwd=str(self.repo)), **event)
        r = subprocess.run([*([str(self.claude)] if host else []), sys.executable, "-B", str(SCRIPT), "hook"], cwd=self.repo,
                           env=self.env, input=json.dumps(event), capture_output=True, encoding="utf-8", timeout=TIMEOUT)
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        if not r.stdout.strip():
            return None  # 記録できたので、そのままClaudeに渡る
        out = json.loads(r.stdout)
        self.assertEqual(out["decision"], "block")
        return out["reason"]

    def number(self, command, args):
        """表示された、次に入力するコマンドの番号。"""
        return self.type(command, args).split()[-1]


class TypedApproveTests(TypedCase):
    def test_shows_content_then_approves(self):
        shown = self.type("approve", self.mid)
        self.assertIn("検証が完了", shown)
        self.assertFalse(self.status()["approved"])
        self.assertIsNone(self.type("approve", f"{self.mid} {shown.split()[-1]}"))
        self.assertTrue(self.status()["approved"])
        self.assertIn(f"/mission:approve {self.mid} {shown.split()[-1]}", self.cli("check"))

    def test_number_is_void_after_change(self):
        number = self.number("approve", self.mid)
        self.contract["done_when"] = ["別の条件"]
        self.save_contract()
        self.assertIn("違います", self.type("approve", f"{self.mid} {number}"))
        number = self.number("approve", self.mid)
        self.plan["steps"][1]["detail"] = "別の作業"
        self.save_plan()
        self.assertIn("違います", self.type("approve", f"{self.mid} {number}"))
        self.assertFalse(self.status()["approved"])

    def test_not_from_claude_is_refused(self):
        number = self.number("approve", self.mid)
        self.assertIn("起動を確認できません", self.type("approve", f"{self.mid} {number}", host=False))
        self.assertFalse(self.status()["approved"])

    def test_other_commands_are_ignored(self):
        self.assertIsNone(self.type("approve", self.mid, command_name="other:approve"))
        self.assertIsNone(self.type("approve", self.mid, command_source="project"))
        self.assertIsNone(self.type("mission-run", self.mid))
        self.assertFalse(self.ledger.exists())

    def test_bad_id(self):
        for args in ("", "none", "../x"):
            self.assertIn("ミッション", self.type("approve", args))

    def test_ai_cannot_imitate_hook(self):
        self.assertEqual(self.hook(f"echo '{{}}' | python3 {SCRIPT} hook"), "deny")
        self.assertEqual(self.hook(f"python3 {SCRIPT} status sample"), "allow")


class TypedOtherTests(TypedCase):
    def setUp(self):
        super().setUp()
        self.assertIsNone(self.type("approve", f"{self.mid} {self.number('approve', self.mid)}"))

    def test_confirm(self):
        first = self.provisional()
        number = self.number("confirm", self.mid)
        second = self.provisional()  # 見せた後に増えた判断は、了承にならない
        shown = self.type("confirm", f"{self.mid} {number}")
        self.assertIn(second, shown)
        self.assertFalse(self.events("confirm"))
        self.assertIsNone(self.type("confirm", f"{self.mid} {shown.split()[-1]}"))
        self.assertEqual(self.events("confirm")[-1]["ids"], [first, second])

    def test_resume(self):
        stop = self.stop("work")
        self.assertIn("判断の内容", self.type("resume", f"{self.mid} {stop}"))
        self.assertIsNone(self.type("resume", f"{self.mid} {stop} 案Aで 進める"))
        event = self.events("resume")[-1]
        self.assertEqual((event["stop"], event["text"]), (stop, "案Aで 進める"))

    def test_close(self):
        self.assertIn("終了", self.type("close", self.mid))
        self.assertFalse(self.status()["closed"])
        self.assertIsNone(self.type("close", f"{self.mid} 終了"))
        self.assertTrue(self.status()["closed"])

    def test_gate(self):
        self.plan["steps"].append(dict(id="g1", who="gate", row=3, deps=["plan"], title="確認", why="公開の前に止めるため", detail="確認", evidence="承認"))
        self.save_plan()
        self.cli("replan", "--reason", "確認を足す")
        number = self.number("approve", f"{self.mid} g1")
        self.assertIsNone(self.type("approve", f"{self.mid} g1 {number}"))
        self.assertEqual(self.status()["steps"]["g1"]["status"], "done")
