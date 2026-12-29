"""敵対的レビューで再現した不具合の再発を防ぐ。"""

import json
import subprocess
import time

import test_contract
import test_flow
from helpers import TIMEOUT


class PrContentTests(test_flow.PrCase):
    def test_local_review_against_another_base_is_not_a_review_of_the_pr(self):
        self.contract["protected"] = ["guard.txt"]
        self.git("checkout", "-qb", "feature", "main")
        (self.repo / "guard.txt").write_text("変更", encoding="utf-8")
        self.git("add", "guard.txt")
        self.git("commit", "-qm", "guard")
        self.git("checkout", "-qb", "stacked")
        self.commit("stacked change")
        self.pr = self.publish()
        self.begin()
        self.cli("review-start", "work", "--repo", self.repo, "--base", "feature")
        self.verdict(self.pr["headRefOid"])
        self.to_pr(error="差分")

    def test_protected_path_is_checked_without_reviews(self):
        self.contract.update(protected=["sample.txt"], required_reviews=[])
        self.begin()
        self.cli("lane", "work", "--repo", self.repo)
        self.to_pr(error="sample.txt")

    def test_unpushed_fix_does_not_close_the_feedback(self):
        self.begin()
        self.cli("lane", "work", "--repo", self.repo, "--pr", self.pr["url"])
        self.pages["issues/1/comments"] = [[dict(id=1, body="直してほしい")]]
        item, = self.track()["未処置"]
        self.commit("local fix")
        self.cli("dispose", item, "fixed", "--repo", self.repo, "--commit", "HEAD")
        self.review()
        self.to_pr(error="PRに入っていません")
        self.git("push", "-q", "origin", "HEAD:refs/pull/1/head")
        self.pr["headRefOid"] = self.git("rev-parse", "HEAD")
        self.review()
        self.to_pr()
        self.assertEqual(self.blockers(), "")

    def test_rewritten_fix_can_be_recorded_again(self):
        self.begin()
        self.cli("lane", "work", "--repo", self.repo)
        item = self.feedback("直してほしい")
        self.commit("fix")
        self.cli("dispose", item, "fixed", "--repo", self.repo, "--commit", "HEAD")
        self.git("commit", "-q", "--amend", "-m", "rewritten")
        self.cli("dispose", item, "fixed", "--repo", self.repo, "--commit", "HEAD")
        self.assertEqual(self.events("dispose")[-1]["commit"], self.git("rev-parse", "HEAD"))


class PrStateTests(test_flow.PrCase):
    def test_failure_is_not_hidden_by_a_check_with_the_same_name(self):
        self.ready()
        self.pr["statusCheckRollup"] = [{"name": "build", "conclusion": c} for c in ("FAILURE", "SUCCESS")]
        self.assertIn("CI", self.blockers())
        self.cli("merge", "work", error="CI")
        self.assertEqual(self.merge_calls(), [])

    def test_new_commit_on_the_base_marks_the_stacked_work(self):
        self.add_task("child", deps=["work"])
        self.ready()
        self.cli("step", "child", "doing")
        self.track()
        self.assertEqual(self.status()["recheck"], {})
        self.commit("pushed later")
        self.git("push", "-q", "origin", "HEAD:refs/pull/1/head")
        self.pr["headRefOid"] = self.git("rev-parse", "HEAD")
        self.track()
        self.assertEqual(self.status()["recheck"], {"child": "work"})

    def test_another_merged_pr_does_not_complete_the_work(self):
        self.ready()
        self.pr["state"] = "MERGED"
        self.track()
        self.assert_status("done")
        self.cli("step", "work", "doing")
        self.pr = self.publish()
        self.review()
        self.to_pr()
        self.cli("step", "work", "done", "--evidence", "完了", error="マージ")
        self.assert_status("pr")

    def test_failed_ci_on_a_merged_pr_can_be_handed_over(self):
        self.add_task("later")
        self.ready()
        self.pr.update(state="MERGED", statusCheckRollup=[{"name": "build", "conclusion": "FAILURE"}])
        item, = self.track()["未処置"]
        self.assert_status("doing")
        self.cli("dispose", item, "followup", "--note", "次で直す", "--step", "later")
        self.track()
        self.assert_status("done")


class OverturnTests(test_flow.PrCase):
    def test_demand_survives_the_next_track_and_an_edit(self):
        self.ready()
        comment = dict(id=1, body="名前を直してほしい")
        self.pages["issues/1/comments"] = [[comment]]
        item, = self.track()["未処置"]
        self.cli("dispose", item, "outside", "--note", "範囲外")
        self.cli("overturn", item, "この作業で直す")
        for body in ("名前を直してほしい", "名前と型を直してほしい"):
            comment["body"] = body
            self.track()
            shown = self.status()["feedback"][item]
            self.assertIn(body, shown)
            self.assertIn("この作業で直す", shown)
        self.cli("dispose", item, "wontfix", "--note", "直さない", error="差し戻した")

    def test_page_overturn_after_confirmation_is_not_lost(self):
        self.begin()
        item = self.decide()
        self.terminal("y", "confirm")
        path = self.root / "answers.json"
        path.write_text(json.dumps(dict(id="overturn-1", data=dict(kind="overturn", item=item, text="原文を残す"))), encoding="utf-8")
        self.assertEqual(json.loads(self.cli("intake", "--file", path))["取り込み"], 1)
        self.assertIn("原文を残す", "".join(self.status()["feedback"].values()))

    def test_open_decision_does_not_block_a_report_but_blocks_the_merge(self):
        self.plan["steps"].insert(1, dict(self.task, id="study", run="local", row=1))
        self.task["deps"] = ["study"]
        self.save_contract()
        self.save_plan()
        self.approve()
        self.cli("step", "study", "doing")
        item = self.decide("study")
        self.cli("step", "study", "done", "--evidence", "調査結果")
        self.cli("step", "work", "doing")
        self.review()
        self.to_pr()
        self.assertIn(item, self.blockers())


class DependencyTests(test_flow.PrCase):
    def test_overturn_upstream_blocks_the_merge(self):
        self.plan["steps"].insert(1, dict(self.task, id="study", run="local", row=1))
        self.task["deps"] = ["study"]
        self.save_contract()
        self.save_plan()
        self.approve()
        self.cli("step", "study", "doing")
        item = self.decide("study")
        self.cli("step", "study", "done", "--evidence", "調査結果")
        self.cli("step", "work", "doing")
        self.review()
        self.to_pr()
        self.cli("overturn", item, "原文を残す")
        self.assertIn("f1", self.blockers())
        self.cli("merge", "work", error="f1")

    def test_new_unfinished_dependency_blocks_completion(self):
        self.ready()
        item = self.feedback("説明がほしい")
        self.plan["steps"].insert(1, dict(self.task, id="first", run="local", row=1))
        self.task["deps"] = ["first"]
        self.save_plan()
        self.cli("replan", "--reason", "先に調査する")
        self.cli("dispose", item, "answered", "--note", "説明済み")
        self.pr["state"] = "MERGED"
        self.track()
        self.assert_status("doing")

    def test_unseen_ci_failure_blocks_manual_completion(self):
        self.ready()
        self.pr.update(state="MERGED", statusCheckRollup=[{"name": "build", "state": "PENDING"}])
        self.track()
        self.pr["statusCheckRollup"] = [{"name": "build", "conclusion": "FAILURE"}]
        self.cli("step", "work", "done", "--evidence", "完了", error="track")

    def test_fix_is_found_without_a_lane_or_review(self):
        self.contract["required_reviews"] = []
        self.begin()
        item = self.feedback("直してほしい")
        self.commit("fix")
        self.git("push", "-q", "origin", "HEAD:refs/pull/1/head")
        self.pr["headRefOid"] = self.git("rev-parse", "HEAD")
        self.cli("dispose", item, "fixed", "--repo", self.repo, "--commit", "HEAD")
        self.to_pr()
        self.assertEqual(self.blockers(), "")


class ParallelTests(test_contract.ContractCase):
    def together(self, *commands):
        """台帳のロックを持ったまま全部を起動し、同時に書かせる。"""
        import fcntl
        with (self.directory / ".ledger.lock").open("a") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            children = [subprocess.Popen(self.argv(*c), cwd=self.repo, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.PIPE) for c in commands]
            time.sleep(1)
        for child in children:
            self.assertEqual(child.wait(TIMEOUT), 0, child.communicate())

    def test_every_feedback_gets_its_own_id(self):
        self.start()
        self.together(*[("feedback", "work", f"意見 {i}") for i in range(5)])
        self.assertEqual(len(self.status()["feedback"]), 5)

    def test_both_stops_are_kept(self):
        self.add_step("other")
        self.start()
        self.together(*[("stop", "--step", s, "--fact", "不明", "--impact", "保留", "--option", "続行", "--recommend", "続行") for s in ("work", "other")])
        self.assertEqual({k: v["status"] for k, v in self.status()["steps"].items() if k != "plan"}, {"work": "stop", "other": "stop"})


class PlanChangeTests(test_contract.ContractCase):
    def test_finished_work_cannot_be_changed_while_stopped(self):
        self.start()
        self.cli("step", "work", "done", "--evidence", "調査結果")
        self.stop("work")
        self.task["output"] = "pr"
        self.save_plan()
        self.reject("replan", "--reason", "成果を変更", error="完了")

    def test_approved_gate_reopens_when_its_inputs_change(self):
        self.contract["gates"] = ["release"]
        gate = self.add_step("release", who="gate", deps=["work"])
        self.add_step("publish", deps=["release"])
        self.start()
        self.cli("step", "work", "done", "--evidence", "確認済み")
        self.terminal("1", "approve", "--gate", "release")
        extra = self.add_step("precheck")
        steps = self.plan["steps"]
        steps.insert(2, steps.pop(steps.index(extra)))
        gate["deps"] = ["work", "precheck"]
        self.plan["version"] = 2
        self.save_plan()
        self.assertFalse(self.status()["approved"])
        shown = self.terminal("2", "approve")
        self.assertIn("precheck", shown)
        self.assertEqual(self.status()["steps"]["release"]["status"], "todo")
        self.reject("step", "publish", "doing", error="release")


class GateRemovalTests(test_contract.ContractCase):
    def test_approved_gate_can_be_dropped_with_the_contract(self):
        self.contract["gates"] = ["check"]
        gate = self.add_step("check", who="gate", deps=["plan"])
        self.start()
        self.terminal("1", "approve", "--gate", "check")
        self.contract["gates"] = []
        self.plan["steps"].remove(gate)
        self.save_contract()
        self.save_plan()
        self.assertIn("削除：check", self.terminal("1", "approve"))
        self.assertTrue(self.status()["approved"])


class PushScopeTests(test_contract.ContractCase):
    def test_pushing_everything_is_denied_while_a_branch_is_stopped(self):
        self.init_repo()
        self.add_step("other")
        self.start()
        for name in ("work", "other"):
            self.git("checkout", "-qb", name, "main")
            self.cli("lane", name, "--repo", self.repo)
        self.stop("work")
        self.assertEqual(self.hook("git push"), "allow")
        for command in ("git push origin :", "git push --all", "git push origin 'refs/heads/*:refs/heads/*'"):
            with self.subTest(command=command):
                self.assertEqual(self.hook(command), "deny")
        self.git("config", "remote.origin.push", "refs/heads/other:refs/heads/other")
        self.assertEqual(self.hook("git push origin"), "allow")
        self.git("config", "remote.origin.push", "refs/heads/work:refs/heads/work")
        self.assertEqual(self.hook("git push origin"), "deny")
        self.git("config", "--unset", "remote.origin.push")
        self.git("config", "push.default", "matching")
        self.assertEqual(self.hook("git push"), "deny")


class WorkRegressionTests(test_flow.WorkInFlightCase):
    def test_stopping_the_work_ends_its_conversation(self):
        with subprocess.Popen(self.argv(*self.work), cwd=self.repo, env=dict(self.env, WORK_MODE="hold"), stdout=subprocess.PIPE, stderr=subprocess.PIPE) as parent:
            self.wait_for("ready", parent)
            self.cli("stop", "--step", "work", "--fact", "不明", "--impact", "保留", "--option", "続行", "--recommend", "続行")
            self.assertEqual(parent.wait(TIMEOUT), 1)
            self.assertEqual(self.events("session")[-1]["phase"], "failed")

    def test_long_message_reaches_a_slow_reader(self):
        slow = test_flow.FAKE_WORKER.replace("parent = os.getppid()", "parent = os.getppid()\ntime.sleep(1.5)")
        self.install_fake("claude", slow)
        text = "長い指示" * 10000  # パイプの容量より長く、Linuxの引数の上限より短い
        self.cli("work", "work", "--repo", self.repo, "--message", text)
        self.assertIn(text, self.calls("worker")[-1]["stdin"])

    def test_failed_start_does_not_swallow_the_plan_change(self):
        first = self.invoke()
        self.replan()
        claude = self.bin / "claude"
        claude.rename(self.bin / "away")
        self.cli("work", "work", "--repo", self.repo, error="claude が見つかりません")
        (self.bin / "away").rename(claude)
        self.assertIn(self.task["detail"], self.resume(self.session_id(first, "--session-id")))
