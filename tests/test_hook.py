import json

from helpers import MissionCase


class HookTests(MissionCase):
    def setUp(self):
        super().setUp()
        self.init_repo()

    def decision(self, tool, inputs, cwd=None):
        event = {"hook_event_name": "PreToolUse", "tool_name": tool,
                 "tool_input": inputs, "cwd": str(cwd or self.repo)}
        output = self.cli("hook", stdin=json.dumps(event))
        # 対象外と許可の場合、hook は何も出力せず通常の権限判定に戻せる。
        if not output.strip():
            return "allow"
        return json.loads(output)["hookSpecificOutput"]["permissionDecision"]

    def assert_publish(self, expected, cwd=None):
        for command in ("git push origin main", "gh pr create --fill"):
            with self.subTest(command=command):
                self.assertEqual(self.decision("Bash", {"command": command}, cwd), expected)

    def test_unapproved_denies_push_and_pr(self):
        self.assert_publish("deny")

    def test_approved_allows_push_and_pr(self):
        self.approve()
        self.assert_publish("allow")

    def test_stopped_denies_push_and_pr_even_after_approval(self):
        self.approve()
        self.cli("stop", "--step", "work", "--fact", "未確認", "--impact", "保留",
                 "--option", "確認", "--recommend", "確認")
        self.assert_publish("deny")

    def test_plan_change_invalidates_approval(self):
        self.approve()
        self.plan["goal"] = "変更後の目的"
        self.save_plan()
        self.assert_publish("deny")

    def test_ai_cannot_run_human_commands(self):
        self.approve()
        for args in ("approve sample", "resume sample --decision ok", "close sample",
                     "review-human sample work r1"):
            with self.subTest(args=args):
                command = f"python3 mission.py {args}"
                self.assertEqual(self.decision("Bash", {"command": command}), "deny")

    def test_human_merge_policy_denies_merge_after_approval(self):
        self.approve()
        self.assertEqual(self.decision("Bash", {"command": "gh pr merge 1"}), "deny")
        self.assertEqual(self.decision("mcp__git__merge_pull_request", {"pullNumber": 1}), "deny")

    def test_closed_mission_no_longer_blocks_publication(self):
        self.terminal("終了", "close")
        self.assertTrue(self.status()["closed"])
        self.assert_publish("allow")

    def test_unrelated_repository_is_out_of_scope(self):
        other = self.root / "other"
        self.git("init", "-q", other)
        self.assert_publish("allow", cwd=other)

    def test_write_to_mission_records_is_denied(self):
        self.approve()
        for name in ("events.jsonl", "approval.json", "page.json"):
            with self.subTest(name=name):
                inputs = {"file_path": str(self.directory / name), "content": "{}"}
                self.assertEqual(self.decision("Write", inputs), "deny")
        self.assertEqual(self.decision("Write", {"file_path": str(self.repo / "events.jsonl")}),
                         "allow")

    def test_invalid_plan_json_returns_deny(self):
        self.approve()
        (self.directory / "plan.json").write_text("{", encoding="utf-8")
        self.assertEqual(self.decision("Bash", {"command": "git push"}), "deny")

    def test_corrupt_ledger_returns_deny(self):
        self.approve()
        self.ledger.write_bytes(b'{"broken":\n' + self.ledger.read_bytes())
        self.assertEqual(self.decision("Bash", {"command": "git push"}), "deny")

    def test_exception_looking_up_repository_returns_deny(self):
        (self.bin / "git").unlink()
        self.assertEqual(self.decision("Bash", {"command": "gh pr create --fill"}), "deny")
