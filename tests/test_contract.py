"""契約の承認、計画の変更と判断、停止範囲を CLI と台帳の両方から確かめる。"""

import json
import os
import pty
import select
import subprocess
import sys
import time
from contextlib import contextmanager

from helpers import MissionCase, SCRIPT, TIMEOUT


class FlowCase(MissionCase):
    def hook(self, command="git push origin HEAD"):
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.repo),
                     tool_input={"command": command})
        out = self.cli("hook", stdin=json.dumps(event))
        if not out.strip():
            return "allow"
        return json.loads(out)["hookSpecificOutput"]["permissionDecision"]

    def reject(self, *args, error=""):
        before = self.ledger.read_bytes()
        self.cli(*args, error=error)
        self.assertEqual(self.ledger.read_bytes(), before, args)

    @contextmanager
    def refused_at_terminal(self, reply, *args, prompt="", error=""):
        """表示を待ってから割り込み操作を行い、端末から答えても拒否されることを確認する。"""
        master, slave = pty.openpty()
        try:
            # Python の input() は端末ではプロンプトを stderr に書くことがある。
            with subprocess.Popen(self.argv(*args), cwd=self.repo, env=self.env,
                                  stdin=slave, stdout=slave, stderr=slave) as child:
                try:
                    shown = b""
                    end = time.monotonic() + TIMEOUT
                    while prompt.encode() not in shown:
                        left = end - time.monotonic()
                        if left <= 0 or not select.select([master], [], [], left)[0]:
                            self.fail(f"{prompt} が表示されません: {shown.decode(errors='replace')}")
                        shown += os.read(master, 8192)
                    yield
                    os.write(master, (reply + "\n").encode())
                    child.wait(timeout=TIMEOUT)
                    while select.select([master], [], [], 0)[0]:
                        shown += os.read(master, 8192)
                    message = shown.decode(errors="replace")
                    self.assertEqual(child.returncode, 1, f"{args} {message}")
                    self.assertNotIn("Traceback", message)
                    self.assertIn(error, message)
                finally:
                    if child.poll() is None:
                        child.kill()
        finally:
            os.close(slave)
            os.close(master)

    def stop(self, step, *args, error=None):
        self.cli("stop", "--step", step, "--fact", "判断待ち", "--impact", "保留",
                 "--option", "続行", "--recommend", "続行", *args, error=error)
        if error is None:
            return self.events("stop")[-1].get("id")


class ContractCase(FlowCase):
    pr = "https://github.com/fixture/sample-repo/pull/7"

    def setUp(self):
        super().setUp()
        self.contract = {k: v for k, v in self.plan.items() if k not in ("steps", "version")}
        self.contract.update(done_when=["検証が完了"], rules=[{"id": "keep", "text": "既存の形式を保つ"}],
                             extra_budget={"lines": 3}, required_reviews=[], protected=[],
                             gates=[], status_check=False)
        self.plan = dict(id=self.mid, version=1, steps=self.plan["steps"], questions=[])
        self.design = self.directory / "design.html"

    def add_step(self, key, **fields):
        step = dict(id=key, who="AI", row=len(self.plan["steps"]) + 1, deps=["plan"],
                    title=key, why="結果を確かめるため", detail="検証する", evidence="検証結果")
        step.update(fields)
        self.plan["steps"].append(step)
        return step

    def save_contract(self):
        (self.directory / "contract.json").write_text(json.dumps(self.contract), encoding="utf-8")

    def start(self):
        self.save_contract()
        self.save_plan()
        self.approve()

    def fake_pr(self):
        self.init_repo()
        self.commit("revision")
        # URL の照合と、PRの差分の取得の両方を通す。通信はローカルの bare repo だけ。
        origin = self.root / "github.com" / "fixture" / "sample-repo.git"
        origin.parent.mkdir(parents=True)
        origin.symlink_to(self.root / "origin.git", target_is_directory=True)
        self.git("remote", "set-url", "origin", origin)
        self.git("push", "-q", "origin", "HEAD:refs/pull/7/head")
        self.env["PR_HEAD"] = self.git("rev-parse", "HEAD")
        self.install_fake("gh", """
import json, os, sys
assert sys.argv[1:3] == ["pr", "view"]
print(json.dumps(dict(state="OPEN", isDraft=False, headRefOid=os.environ["PR_HEAD"],
                      baseRefName="main", statusCheckRollup=[dict(name="test", conclusion="SUCCESS")])))
""")
        self.task["output"] = "pr"

    def mark_pr(self, error=None):
        args = ("step", "work", "pr", "--pr", self.pr, "--evidence", "検証済み")
        if error:
            self.reject(*args, error=error)
        else:
            self.cli(*args)

    def provisional(self, step="work", outside=False):
        self.cli("decide", "--step", step, "--kind", "provisional", "--fact", "形式が未定",
                 "--option", "維持", "--option", "変更", "--chosen", "維持", "--why", "互換性",
                 "--undo", "設定を戻す", *(["--outside"] if outside else []))
        return self.events("decision")[-1]["id"]

    def resume(self, stop):
        self.terminal("再開", "resume", "--decision", "続行", "--stop", stop)


class WhyTests(ContractCase):
    def test_every_step_needs_a_reason_before_approval(self):
        for bad in (None, "", " 　", ["理由"]):
            self.task["why"] = bad
            self.save_contract()
            self.save_plan()
            self.cli("check", error="作業 work に why")
            self.cli("approve", error="作業 work に why")
            self.assertFalse(self.ledger.exists())
        del self.task["why"]
        self.save_plan()
        self.cli("check", error="作業 work に why")
        self.task["why"] = "使えるようにするため"
        self.save_plan()
        self.cli("check")

    def test_mission_recorded_without_reasons_can_go_on(self):
        # why を必須にする前の版で承認したミッション。記録済みの計画から why を除いて再現する
        self.start()
        for s in self.plan["steps"]:
            s.pop("why", None)
        self.save_plan()
        old = self.events("plan")[-1]["hash"]
        code = "import sys; sys.path.insert(0, sys.argv[1]); import flow; print(flow.snapshot(sys.argv[2]))"
        new = subprocess.run([sys.executable, "-B", "-c", code, str(SCRIPT.parent), self.mid], env=self.env,
                             capture_output=True, text=True, check=True).stdout.strip()
        self.ledger.write_text(self.ledger.read_text(encoding="utf-8").replace(old, new), encoding="utf-8")
        self.assertTrue(self.status()["plan_recorded"])
        self.cli("check")
        self.cli("step", "work", "done", "--evidence", "検証済み")
        self.add_step("later")
        self.save_plan()
        self.cli("replan", "--reason", "作業を追加")
        # 新しく足す作業には求める
        self.add_step("bare", why="")
        self.save_plan()
        self.reject("replan", "--reason", "作業を追加", error="作業 bare に why")

    def test_changed_reason_is_shown_in_the_plan_history(self):
        self.start()
        self.task["why"] = "別の理由"
        self.save_plan()
        self.cli("replan", "--reason", "目的を見直した")
        self.assertIn(["何のために", "使えるようにするため", "別の理由"], self.events("plan")[-1]["changes"][0]["diff"])


class PlanRecordTests(ContractCase):
    def test_plan_and_design_each_require_a_record_before_work_can_continue(self):
        self.init_repo()
        self.task["reviews"] = [dict(by="codex", focus=["互換性"])]
        self.add_step("remote", run="cloud")
        self.add_step("local")
        self.design.write_text("初版", encoding="utf-8")
        self.start()
        self.cli("page", "--url", "https://claude.ai/artifacts/sample")
        self.cli("step", "work", "doing")
        target = self.root / "report.txt"
        target.write_text("検証結果", encoding="utf-8")
        review = ("review-start", "work", "--file", target)
        sha = json.loads(self.cli(*review))["target"]
        self.env["CODEX_REPLY"] = json.dumps(dict(target=sha, results=[dict(focus=1, verdict="ok")]))
        commands = [("step", "local", "doing"), ("dispatch", "remote", "--repo", self.repo),
                    review, ("review-codex", "work", "r1")]

        for version, reason in [(2, "検証範囲を明示"), (3, "設計図を更新")]:
            if version == 2:
                self.task["detail"] = "境界値も検証"
                self.save_plan()
            else:
                self.design.write_text("改訂版", encoding="utf-8")
            state = self.status()
            self.assertTrue(state["approved"])
            self.assertFalse(state["plan_recorded"])
            for args in commands:
                with self.subTest(reason=reason, command=args[0]):
                    self.reject(*args, error="replan")
            self.assertFalse((self.bin / "calls.jsonl").exists())
            self.assertFalse((self.directory / "review/work/r1.json").exists())
            self.cli("replan", "--reason", reason)
            entry = self.events("plan")[-1]
            plan = json.loads((self.directory / "plan.json").read_text(encoding="utf-8"))
            self.assertEqual((entry["version"], plan["version"]), (version, version))
            self.assertEqual(entry["reason"], reason)
            self.assertEqual(entry["redesign"], version == 3)
            if version == 2:
                change, = entry["changes"]
                self.assertEqual((change["step"], change["kind"]), ("work", "変更"))
                self.assertIn(["やること", "変更", "境界値も検証"], change["diff"])
            else:
                self.assertEqual(entry["changes"], [])
                self.assertNotEqual(entry["design"], self.events("plan")[-2]["design"])
            state = self.status()
            self.assertTrue(state["approved"])
            self.assertTrue(state["plan_recorded"])
        for args in commands:
            self.cli(*args)
        self.assertTrue(self.events("review")[-1]["ok"])
        self.assertEqual(self.status()["cloud"], ["remote"])

    def test_only_unstarted_work_can_be_replaced(self):
        self.start()
        self.plan["steps"].remove(self.task)
        self.add_step("replacement")
        self.save_plan()
        self.cli("replan", "--reason", "別の検証に差し替え")
        changes = self.events("plan")[-1]["changes"]
        self.assertCountEqual([(c["step"], c["kind"]) for c in changes],
                              [("work", "削除"), ("replacement", "追加")])
        self.assertEqual(self.status()["next"], ["replacement"])

    def test_empty_reason_is_not_a_record(self):
        self.start()
        self.task["detail"] = "追試する"
        self.save_plan()
        self.reject("replan", "--reason", "   ")


class ReplanRestrictionsTests(ContractCase):
    def reject_change(self):
        self.save_plan()
        self.cli("check")
        self.assertTrue(self.status()["approved"])
        self.reject("replan", "--reason", "手順を整理")
        self.assertFalse(self.status()["plan_recorded"])

    def test_done_step_cannot_be_changed(self):
        self.start()
        self.cli("step", "work", "done", "--evidence", "検証済み")
        self.task["evidence"] = "別の完了条件"
        self.reject_change()

    def test_step_under_pr_review_cannot_be_changed(self):
        self.fake_pr()
        self.start()
        self.cli("step", "work", "doing")
        self.mark_pr()
        self.assertEqual(self.status()["in_review"], ["work"])
        self.task["deps"] = []
        self.reject_change()

    def test_started_step_cannot_be_deleted(self):
        self.start()
        self.cli("step", "work", "doing")
        self.plan["steps"].remove(self.task)
        self.reject_change()

    def test_open_decision_prevents_deleting_todo_step(self):
        self.start()
        self.provisional()
        self.plan["steps"].remove(self.task)
        self.reject_change()

    def test_open_feedback_prevents_deleting_todo_step(self):
        self.start()
        self.cli("feedback", "work", "再検証が必要")
        self.plan["steps"].remove(self.task)
        self.reject_change()


class ContractApprovalTests(ContractCase):
    def test_only_a_human_can_approve_the_first_gate(self):
        self.save_plan()
        self.save_contract()
        self.cli("check")
        self.cli("approve", stdin="1\n", error="ターミナル")
        self.assertFalse(self.status()["approved"])
        self.approve()
        state = self.status()
        self.assertTrue(state["approved"])
        self.assertTrue(state["plan_recorded"])
        self.assertEqual(state["steps"]["plan"]["status"], "done")
        self.assertEqual(state["next"], ["work"])

    def test_contract_fields_in_plan_are_rejected_even_when_identical(self):
        self.save_contract()
        self.save_plan()
        self.cli("check")
        for key, value in self.contract.items():
            if key == "id":
                continue
            with self.subTest(field=key):
                self.plan[key] = value
                self.save_plan()
                del self.plan[key]
                self.cli("check", error=key)


class ContractFingerprintTests(ContractCase):
    def test_contract_edit_requires_reapproval_even_for_push(self):
        self.init_repo()
        self.start()
        self.assertEqual(self.hook(), "allow")
        self.contract["extra_budget"]["lines"] += 1
        self.save_contract()
        self.assertFalse(self.status()["approved"])
        self.assertEqual(self.hook(), "deny")
        self.reject("step", "work", "doing", error="承認")
        self.reject("replan", "--reason", "上限を変更", error="承認")
        self.approve()
        self.assertEqual(self.hook(), "allow")
        self.cli("step", "work", "doing")

    def test_gate_contents_and_both_edges_are_covered_by_approval(self):
        self.init_repo()
        self.contract["gates"] = ["inspect"]
        gate = self.add_step("inspect", who="gate", deps=["work"])
        after = self.add_step("after", deps=["inspect"])
        self.start()
        for step, key, value in [(gate, "detail", "別の条件"), (gate, "deps", ["plan"]),
                                 (after, "deps", ["work"])]:
            with self.subTest(step=step["id"], field=key):
                old = step[key]
                step[key] = value
                self.save_plan()
                step[key] = old
                self.cli("check")
                self.assertFalse(self.status()["approved"])
                self.assertEqual(self.hook(), "deny")
                self.reject("replan", "--reason", "手順の変更", error="承認")
        after["detail"] = "後続の検証を増やす"
        self.save_plan()
        self.assertTrue(self.status()["approved"])
        self.cli("replan", "--reason", "確認後の検証を追加")

    def test_deleting_contract_gate_is_invalid(self):
        self.contract["gates"] = ["inspect"]
        gate = self.add_step("inspect", who="gate", deps=["work"])
        self.start()
        self.plan["steps"].remove(gate)
        self.save_plan()
        self.assertFalse(self.status()["approved"])
        self.cli("check", error="inspect")

    def test_approve_refuses_changes_after_display(self):
        self.save_plan()
        self.save_contract()
        for field in ("contract", "plan", "design"):
            with self.subTest(field=field):
                with self.refused_at_terminal("1", "approve", prompt="版番号 1 を入力", error="変わ"):
                    if field == "contract":
                        self.contract["goal"] = "別の目的"
                        self.save_contract()
                    elif field == "plan":
                        self.task["detail"] = "別の手順"
                        self.save_plan()
                    else:
                        self.design.write_text("新しい設計", encoding="utf-8")
                self.assertFalse((self.directory / "approval.json").exists())
                self.assertFalse(self.ledger.exists() and self.ledger.read_bytes())


class RequiredReviewTests(ContractCase):
    def test_removing_local_reviews_does_not_remove_the_contract_review(self):
        self.fake_pr()
        required = dict(by="codex", focus=["互換性"])
        self.contract["required_reviews"] = [required]
        self.task["reviews"] = [dict(by="claude", focus=["形式"])]
        self.add_step("remote", run="cloud")
        self.add_step("session", run="session", reviews=[])
        self.start()
        plan = json.loads(self.cli("sync"))["plan"]
        reviews = {s["id"]: s.get("reviews") for s in plan["steps"]}
        self.assertEqual(reviews["work"], [required, *self.task["reviews"]])
        for key in ("session", "remote"):
            self.assertEqual(reviews[key], [required])
        self.task["reviews"] = []
        self.save_plan()
        self.cli("replan", "--reason", "追加の観点を別作業に移動")
        self.cli("step", "work", "doing")
        self.mark_pr(error="レビュー")
        data = json.loads(self.cli("review-start", "work", "--repo", self.repo))
        review, = data["reviews"]
        self.assertEqual(review["by"], "codex")
        self.mark_pr(error="r1")
        self.env["CODEX_REPLY"] = json.dumps(dict(target=data["target"], results=[dict(focus=1, verdict="ok")]))
        self.cli("review-codex", "work", review["id"])
        self.mark_pr()
        self.assertEqual(self.status()["in_review"], ["work"])

    def test_relabeling_a_pr_as_a_report_cannot_bypass_required_review(self):
        self.fake_pr()
        self.contract["required_reviews"] = [dict(by="codex", focus=["互換性"])]
        self.start()
        self.task["output"] = "report"
        self.save_plan()
        self.cli("replan", "--reason", "調査報告に切り替え")
        self.cli("step", "work", "doing")
        self.reject("step", "work", "done", "--pr", self.pr, "--evidence", "検証済み")


class DecisionTests(ContractCase):
    def setUp(self):
        super().setUp()
        self.start()

    def test_note_requires_id_not_rule_text(self):
        args = ("decide", "--step", "work", "--kind", "note", "--fact", "既存データあり",
                "--chosen", "維持", "--why", "互換性")
        for rule in [(), ("--rule", "unknown"), ("--rule", self.contract["rules"][0]["text"])]:
            with self.subTest(rule=rule):
                self.reject(*args, *rule, error="--rule")
        self.cli(*args, "--rule", "keep")
        note, = self.events("decision")
        self.assertEqual((note["kind"], note["rule"]), ("note", "keep"))
        self.assertEqual(self.status()["confirm"], [])

    def test_provisional_requires_options_valid_choice_and_undo(self):
        args = ("decide", "--step", "work", "--kind", "provisional", "--fact", "形式が未定",
                "--chosen", "維持", "--why", "互換性")
        first, second = ("--option", "維持"), ("--option", "変更")
        undo = ("--undo", "設定を戻す")
        for options in [(), first, (*second, "--option", "削除")]:
            with self.subTest(options=options):
                self.reject(*args, *options, *undo, error="--option")
        self.reject(*args, *first, *second, error="--undo")
        self.cli(*args, *first, *second, *undo)
        card, = self.events("decision")
        self.assertEqual(card["options"], ["維持", "変更"])
        self.assertEqual((card["chosen"], card["undo"]), ("維持", "設定を戻す"))
        self.assertEqual(self.status()["confirm"], [card["id"]])

    def test_repeating_one_option_does_not_give_two_choices(self):
        self.reject("decide", "--step", "work", "--kind", "provisional", "--fact", "形式が未定",
                    "--chosen", "維持", "--why", "互換性", "--option", "維持", "--option", "維持",
                    "--undo", "設定を戻す")

    def test_whitespace_is_not_an_undo_instruction(self):
        self.reject("decide", "--step", "work", "--kind", "provisional", "--fact", "形式が未定",
                    "--chosen", "維持", "--why", "互換性", "--option", "維持", "--option", "変更",
                    "--undo", "   ")


class BudgetCase(ContractCase):
    def link(self, decision, ref="HEAD", error=None):
        args = ("decide-commit", decision, "--repo", self.repo, "--commit", ref)
        if error:
            self.reject(*args, error=error)
        else:
            self.cli(*args)


class BudgetTests(BudgetCase):
    def test_cap_is_shared_across_replans_and_split_work(self):
        self.init_repo()
        self.start()
        first = self.provisional(outside=True)
        self.commit("first")  # 1行削除、1行追加
        self.link(first)
        self.assertEqual(self.status()["outside_lines"], "2/3")
        self.terminal("y", "confirm")
        self.task["detail"] = "検証を分割"
        self.add_step("split")
        self.save_plan()
        self.cli("replan", "--reason", "検証を並行して進める")
        self.assertEqual(self.status()["outside_lines"], "2/3")
        second = self.provisional("split", outside=True)
        self.git("checkout", "-qb", "too-many-lines")
        self.commit("second")
        self.link(second, error="上限")
        self.assertEqual(self.status()["outside_lines"], "2/3")
        self.git("checkout", "-q", "main")
        self.commit("first\n追加")
        self.link(second)
        self.assertEqual(self.status()["outside_lines"], "3/3")
        self.assertEqual([(e["id"], e["lines"]) for e in self.events("decision-commit")],
                         [(first, 2), (second, 1)])
        self.reject("decide", "--step", "work", "--kind", "note", "--rule", "keep",
                    "--fact", "追加修正", "--chosen", "維持", "--why", "互換性", "--outside", error="上限")
        inside = self.provisional()
        self.commit("inside")
        self.link(inside)
        self.assertEqual(self.status()["outside_lines"], "3/3")

    def test_one_commit_cannot_be_charged_to_two_decisions_by_different_refs(self):
        self.init_repo()
        self.start()
        first = self.provisional(outside=True)
        second = self.provisional(outside=True)
        self.commit("base\n追加")
        sha = self.git("rev-parse", "HEAD")
        self.link(first)
        self.link(second, sha, error="すでに")
        link, = self.events("decision-commit")
        self.assertEqual((link["sha"], link["id"]), (sha, first))
        self.assertEqual(self.status()["outside_lines"], "1/3")

    def test_larger_budget_cannot_be_spent_before_reapproval(self):
        self.init_repo()
        self.contract["extra_budget"]["lines"] = 1
        self.start()
        decision = self.provisional(outside=True)
        self.commit("changed")  # 2行分。承認済みの上限を超える。
        self.link(decision, error="上限")
        self.contract["extra_budget"]["lines"] = 2
        self.save_contract()
        self.assertFalse(self.status()["approved"])
        self.reject("decide-commit", decision, "--repo", self.repo, "--commit", "HEAD")
        self.approve()
        self.link(decision)
        self.assertEqual(self.status()["outside_lines"], "2/2")


class UnlinkedChangeTests(BudgetCase):
    def test_outside_note_requires_a_commit_before_done(self):
        self.init_repo()
        self.start()
        self.cli("step", "work", "doing")
        self.cli("decide", "--step", "work", "--kind", "note", "--rule", "keep",
                 "--fact", "追加修正", "--chosen", "維持", "--why", "互換性", "--outside")
        decision, = self.events("decision")
        done = ("step", "work", "done", "--evidence", "検証済み")
        self.reject(*done, error="コミット")
        self.commit("change")
        self.link(decision["id"])
        self.cli(*done)
        self.assertEqual(self.status()["steps"]["work"]["status"], "done")

    def test_confirmation_does_not_replace_a_commit_before_pr(self):
        self.fake_pr()
        self.start()
        self.cli("step", "work", "doing")
        decision = self.provisional(outside=True)
        self.terminal("y", "confirm")
        self.mark_pr(error="コミット")
        self.assertEqual(self.status()["steps"]["work"]["status"], "doing")
        self.link(decision)
        self.mark_pr()
        self.assertEqual(self.status()["in_review"], ["work"])


class ConfirmTests(ContractCase):
    def test_confirm_requires_terminal_and_hook_denies_ai(self):
        self.start()
        decision = self.provisional()
        before = self.ledger.read_bytes()
        self.cli("confirm", stdin="y\n", error="ターミナル")
        self.assertEqual(self.hook(f"python3 mission.py confirm {self.mid}"), "deny")
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(self.status()["confirm"], [decision])
        self.terminal("y", "confirm")
        self.assertEqual(self.events("confirm")[-1]["ids"], [decision])
        self.assertEqual(self.status()["confirm"], [])
        self.assertEqual(self.events("feedback"), [])

    def test_confirm_must_check_tty_even_when_queue_is_empty(self):
        self.start()
        self.cli("confirm", stdin="y\n", error="ターミナル")

    def test_confirm_rejects_redirected_output_even_with_terminal_input(self):
        self.start()
        decision = self.provisional()
        master, slave = pty.openpty()
        try:
            os.write(master, b"y\n")
            result = subprocess.run(self.argv("confirm"), cwd=self.repo, env=self.env, stdin=slave,
                                    capture_output=True, encoding="utf-8", timeout=TIMEOUT)
        finally:
            os.close(slave)
            os.close(master)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertIn("ターミナル", result.stderr)
        self.assertEqual(self.status()["confirm"], [decision])

    def test_hook_denies_quoted_confirm_argument(self):
        self.start()
        self.provisional()
        self.assertEqual(self.hook(f'python3 "mission.py" "confirm" {self.mid}'), "deny")

    def test_overturn_reopens_pr_and_requires_feedback_resolution(self):
        self.fake_pr()
        self.start()
        self.cli("step", "work", "doing")
        decision = self.provisional()
        self.mark_pr()
        self.assertEqual(self.status()["in_review"], ["work"])
        self.terminal("n\n形式を変更する", "confirm")
        self.assertEqual(self.events("overturn")[-1]["id"], decision)
        feedback, = self.events("feedback")
        self.assertEqual(feedback["step"], "work")
        self.assertIn("形式を変更する", feedback["body"])
        state = self.status()
        self.assertEqual(state["confirm"], [])
        self.assertEqual(state["steps"]["work"]["status"], "doing")
        self.assertIn(feedback["id"], state["feedback"])
        self.mark_pr(error="指摘")


class ConfirmRaceTests(ContractCase):
    def test_concurrent_update_cancels_all_answers_including_overturn(self):
        self.start()
        first = self.provisional()
        second = self.provisional()
        with self.refused_at_terminal("y\nn\n再検証", "confirm", prompt="了承は y", error="更新"):
            self.cli("feedback", "work", "確認中に届いた指摘")
            before_reply = self.ledger.read_bytes()
        self.assertEqual(self.ledger.read_bytes(), before_reply)
        self.assertEqual(self.status()["confirm"], [first, second])

    def test_log_appended_during_confirmation_also_changes_the_ledger(self):
        self.start()
        decision = self.provisional()
        with self.refused_at_terminal("y", "confirm", prompt="了承は y"):
            self.cli("log", "判断の前提に訂正あり")
            before_reply = self.ledger.read_bytes()
        self.assertEqual(self.ledger.read_bytes(), before_reply)
        self.assertEqual(self.status()["confirm"], [decision])

    def test_page_ok_is_advisory_and_each_document_is_imported_once(self):
        self.start()
        decision = self.provisional()
        path = self.root / "answers.json"
        docs = [dict(id="reply", data=dict(kind="ok", item=decision)),
                dict(id="comment", data=dict(kind="feedback", step="work", text="検証を追加"))]
        path.write_text(json.dumps({"docs": docs}), encoding="utf-8")
        self.cli("intake", "--file", path)
        self.assertCountEqual([e["doc"] for e in self.events("intake")], ["reply", "comment"])
        self.assertEqual([e["id"] for e in self.events("page-ok")], [decision])
        self.assertEqual([e["body"] for e in self.events("feedback")], ["検証を追加"])
        before = self.ledger.read_bytes()
        self.cli("intake", "--file", path)
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(self.events("confirm"), [])
        self.assertEqual(self.status()["confirm"], [decision])
        self.terminal("y", "confirm")
        self.assertEqual(self.status()["confirm"], [])


class StepStopTests(ContractCase):
    def test_stop_propagates_only_to_direct_and_indirect_dependents(self):
        self.add_step("direct", deps=["work"])
        self.add_step("indirect", deps=["direct"])
        self.add_step("other")
        self.start()
        self.cli("step", "work", "doing")
        stop = self.stop("work")
        state = self.status()
        self.assertFalse(state["stopped"])
        self.assertEqual(state["blocked"], dict(work=stop, direct=stop, indirect=stop))
        self.assertEqual(state["next"], ["other"])
        for key in ("work", "direct", "indirect"):
            with self.subTest(step=key):
                self.reject("step", key, "doing", error="停止中")
        self.cli("step", "other", "doing")
        self.cli("step", "other", "done", "--evidence", "検証済み")
        self.resume(stop)
        state = self.status()
        self.assertEqual(state["blocked"], {})
        self.assertEqual(state["steps"]["work"]["status"], "doing")
        self.assertEqual(state["steps"]["other"]["status"], "done")

    def test_two_stops_with_shared_dependent_are_resumed_individually(self):
        self.add_step("other")
        self.add_step("both", deps=["work", "other"])
        self.start()
        first = self.stop("work")
        second = self.stop("other")
        self.assertNotEqual(first, second)
        self.assertCountEqual(self.status()["blocked"], ["work", "other", "both"])
        before = self.ledger.read_bytes()
        with self.refused_at_terminal("再開", "resume", "--decision", "続行", error="--stop"):
            pass
        self.assertEqual(self.ledger.read_bytes(), before)
        self.resume(second)
        self.assertEqual(self.status()["blocked"], dict(work=first, both=first))
        self.cli("step", "other", "doing")
        self.reject("step", "work", "doing", error="停止中")
        self.resume(first)
        self.assertEqual(self.status()["blocked"], {})
        self.cli("step", "work", "doing")
        self.assertEqual([e["stop"] for e in self.events("resume")], [second, first])


class WholeStopTests(ContractCase):
    def test_only_three_reasons_can_stop_all_work(self):
        self.add_step("other")
        self.start()
        self.stop("work", "--whole", "delay", error="全体")
        self.assertEqual(self.events("stop"), [])
        for reason in ("contract", "credential", "human"):
            with self.subTest(reason=reason):
                stop = self.stop("work", "--whole", reason)
                state = self.status()
                self.assertTrue(state["stopped"])
                self.assertEqual(state["stop"]["whole"], reason)
                self.reject("step", "other", "doing", error="停止中")
                self.resume(stop)
                self.assertFalse(self.status()["stopped"])
        self.cli("step", "other", "doing")

    def test_resuming_one_step_must_not_lift_a_different_whole_stop(self):
        self.add_step("other")
        self.start()
        local = self.stop("work")
        whole = self.stop("other", "--whole", "human")
        self.resume(local)
        self.assertEqual(self.events("resume")[-1]["stop"], local)
        self.assertEqual(self.status()["stop"]["id"], whole)
        self.reject("step", "work", "doing", error="停止中")
        self.resume(whole)
        self.cli("step", "work", "doing")


class BranchStopTests(ContractCase):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.add_step("child", deps=["work"])
        self.add_step("other")
        self.start()
        self.git("branch", "unregistered")
        for step in ("work", "child", "other"):
            self.git("checkout", "-qb", step)
            self.cli("lane", step, "--repo", self.repo)
        self.stop_id = self.stop("work")

    def test_current_branch_is_checked_against_registered_lanes(self):
        for branch, expected in [("work", "deny"), ("child", "deny"), ("other", "allow"),
                                 ("unregistered", "deny")]:
            with self.subTest(branch=branch):
                self.git("checkout", "-q", branch)
                self.assertEqual(self.hook(), expected)
        self.resume(self.stop_id)
        self.git("checkout", "-q", "work")
        self.assertEqual(self.hook(), "allow")

    def test_push_of_stopped_branch_by_name_from_an_allowed_checkout(self):
        self.assertEqual(self.git("branch", "--show-current"), "other")
        self.assertEqual(self.hook("git push origin other"), "allow")
        self.assertEqual(self.hook("git push origin work"), "deny")

    def test_push_of_unregistered_branch_by_name_from_an_allowed_checkout(self):
        self.assertEqual(self.git("branch", "--show-current"), "other")
        self.assertEqual(self.hook("git push origin unregistered"), "deny")


class ProtectedPathTests(ContractCase):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.contract["protected"] = ["guard/*"]
        self.task["reviews"] = [dict(by="codex", focus=["互換性"])]

    def change_file(self, path):
        file = self.repo / path
        file.parent.mkdir(exist_ok=True)
        file.write_text("変更\n", encoding="utf-8")
        self.git("add", path)
        self.git("commit", "-qm", "change")

    def test_resume_only_allows_the_requested_step_and_path(self):
        self.add_step("other", reviews=self.task["reviews"])
        self.start()
        self.cli("step", "work", "doing")
        self.cli("step", "other", "doing")
        self.change_file("guard/one.txt")
        review = ("review-start", "work", "--repo", self.repo)
        self.reject(*review, error="guard/one.txt")
        stop = self.stop("work", "--path", "guard/one.txt")
        self.reject(*review, error="停止中")
        self.cli("resume", "--stop", stop, "--decision", "続行", stdin="再開\n", error="ターミナル")
        self.assertEqual(self.events("resume"), [])
        self.resume(stop)
        self.cli(*review)
        target, = self.events("target")
        self.assertEqual((target["step"], target["sha"]), ("work", self.git("rev-parse", "HEAD")))
        self.reject("review-start", "other", "--repo", self.repo, error="guard/one.txt")
        self.change_file("guard/two.txt")
        self.reject(*review, error="guard/two.txt")

    def test_rename_out_of_protected_path_is_still_a_change(self):
        self.contract["protected"] = ["sample.txt"]
        self.start()
        self.cli("step", "work", "doing")
        self.git("mv", "sample.txt", "public.txt")
        self.git("commit", "-qm", "move")
        self.reject("review-start", "work", "--repo", self.repo, error="sample.txt")

    def test_protected_path_with_non_ascii_filename(self):
        self.start()
        self.cli("step", "work", "doing")
        self.change_file("guard/設定.txt")
        self.reject("review-start", "work", "--repo", self.repo, error="設定.txt")


class LegacyTests(FlowCase):
    def setUp(self):
        super().setUp()
        self.plan["steps"].append(dict(self.task, id="other", title="別作業"))
        self.save_plan()
        self.cli("check")
        self.approve()

    def test_plan_or_design_change_requires_approval_again(self):
        self.assertTrue(self.status()["approved"])
        self.task["detail"] = "別の手順"
        self.save_plan()
        self.assertFalse(self.status()["approved"])
        self.reject("step", "work", "doing", error="承認")
        self.reject("replan", "--reason", "手順を変更", error="契約")
        self.approve()
        self.cli("step", "work", "doing")
        (self.directory / "design.html").write_text("設計変更", encoding="utf-8")
        self.assertFalse(self.status()["approved"])
        self.reject("step", "work", "done", "--evidence", "確認済み", error="承認")

    def test_stop_still_halts_unrelated_work(self):
        self.stop("work")
        self.assertTrue(self.status()["stopped"])
        self.reject("step", "other", "doing", error="停止中")
        self.terminal("再開", "resume", "--decision", "続行")
        self.cli("step", "other", "doing")
        self.assertFalse(self.status()["stopped"])

    def test_contract_operations_are_rejected(self):
        for args in [
            ("step", "work", "pr", "--evidence", "確認済み"),
            ("decide", "--step", "work", "--kind", "provisional", "--fact", "形式が未定",
             "--option", "維持", "--option", "変更", "--chosen", "維持", "--why", "互換性",
             "--undo", "設定を戻す"),
            ("track",), ("merge", "work"), ("recheck", "work", "--evidence", "再検証"),
            ("lane", "work", "--repo", self.repo), ("work", "work", "--repo", self.repo),
        ]:
            with self.subTest(command=args[0]):
                self.reject(*args, error="契約")
        self.stop("work", "--path", "sample.txt", error="契約")
        for args in [("decide-commit", "d1", "--repo", self.repo, "--commit", "HEAD"),
                     ("overturn", "d1", "変更"), ("dispose", "f1", "answered", "--note", "回答")]:
            with self.subTest(command=args[0]):
                self.reject(*args)

    def test_confirm_is_unavailable(self):
        with self.refused_at_terminal("y", "confirm"):
            pass

    def test_feedback_cannot_write_to_legacy_ledger(self):
        self.reject("feedback", "work", "検証を追加")

    def test_intake_cannot_write_to_legacy_ledger(self):
        path = self.root / "answers.json"
        doc = dict(id="message", data=dict(kind="feedback", step="work", text="検証を追加"))
        path.write_text(json.dumps(doc), encoding="utf-8")
        self.reject("intake", "--file", path)
