"""契約のあるミッションを CLI から動かす。外部サービスの応答だけを差し替える。"""

import json
import os
import signal
import subprocess
import time
from contextlib import contextmanager
from unittest.mock import patch

from helpers import MissionCase, TIMEOUT


FAKE_GH = r'''
import json
import os
import sys
from pathlib import Path

root = Path(__file__).parent
args = sys.argv[1:]
with (root / "gh.jsonl").open("a") as log:
    log.write(json.dumps(args) + "\n")
fixture = json.loads(os.environ["GH_FIXTURE"])
if args[:2] in (["pr", "view"], ["pr", "merge"]):
    url = args[2]
    pr = fixture["pulls"][url]
    merged = root / ("merged-" + url.rsplit("/", 1)[1])
    if args[1] == "merge":
        if args[args.index("--match-head-commit") + 1] != pr["headRefOid"]:
            sys.exit("head changed")
        merged.touch()
    else:
        if merged.exists():
            pr["state"] = "MERGED"
        fields = args[args.index("--json") + 1].split(",")
        print(json.dumps({k: pr[k] for k in fields}))
elif args[:2] == ["api", "--paginate"]:
    prefix = "repos/fixture/sample/"
    assert args[2].startswith(prefix)
    path = args[2][len(prefix):]
    if path == os.environ.get("GH_FAIL"):
        sys.exit("interrupted fetch")
    for page in fixture["pages"].get(path, [[]]):
        print(json.dumps(page), end="")
elif args[:3] == ["api", "--method", "POST"]:
    print("{}")
else:
    sys.exit("unexpected gh arguments: " + repr(args))
'''


FAKE_WORKER = r'''
import json
import os
import sys
import time
from pathlib import Path

root = Path(__file__).parent
parent = os.getppid()
call = dict(args=sys.argv[1:], stdin=sys.stdin.read(), pid=os.getpid())
with (root / "worker.jsonl").open("a") as log:
    log.write(json.dumps(call) + "\n")

mode = os.environ.get("WORK_MODE")
if mode == "missing" and "--resume" in call["args"]:
    sys.exit("No conversation found with session ID")
if mode == "crash":
    sys.exit("worker interrupted")
if mode == "hold":
    (root / "ready").touch()
    deadline = time.monotonic() + 8
    # 親だけを kill しても、release までは会話が続いている。
    while not (root / "release").exists():
        if time.monotonic() >= deadline:
            sys.exit("release timeout")
        time.sleep(0.01)
    if parent != os.getppid():
        (root / "released").touch()
        os._exit(0)
print(json.dumps({"result": "作業報告"}))
'''


class FlowCase(MissionCase):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.git("checkout", "-qb", "topic")
        self.commit("initial change")
        self.task["run"] = "session"
        self.contract = dict(
            id=self.mid, title="入力の検証", goal="空欄の誤登録を防ぐ", deadline="未定",
            repos=[str(self.repo)], merge="ai", non_goals=["表示の変更"],
            done_when=["空欄が保存されない"], stop_rules={"stop": ["仕様が決まらない"]},
            rules=[{"id": "format", "text": "保存形式は維持する"}], extra_budget={"lines": 10},
            required_reviews=[{"by": "codex", "focus": ["境界値"]}],
            protected=[], gates=[], status_check=False,
        )
        self.plan = dict(id=self.mid, version=1, steps=self.plan["steps"], questions=[])

    def add_task(self, step, dep="plan", **options):
        task = dict(self.task, id=step, title=step, deps=[dep], row=len(self.plan["steps"]) + 1)
        self.plan["steps"].append({**task, **options})

    def save_contract(self):
        (self.directory / "contract.json").write_text(json.dumps(self.contract), encoding="utf-8")

    def begin(self):
        self.save_contract()
        self.save_plan()
        self.approve()
        self.cli("step", "work", "doing")

    def decide(self, step="work"):
        self.cli("decide", "--step", step, "--kind", "provisional", "--fact", "空白の扱いが未定",
                 "--option", "前後を除く", "--option", "原文を残す", "--chosen", "前後を除く",
                 "--why", "空欄を判定するため", "--undo", "変換を一行戻す")
        return self.events("decision")[-1]["id"]

    def feedback(self, text):
        self.cli("feedback", "work", text)
        return self.events("feedback")[-1]["id"]

    def verdict(self, sha, step="work", verdicts=("ok",)):
        results = [dict(focus=i, verdict=v, note="末尾の空白を確認")
                   for i, v in enumerate(verdicts, 1)]
        self.env["CODEX_REPLY"] = json.dumps(dict(target=sha[:12], results=results, other=[]))
        self.cli("review-codex", step, "r1")

    def calls(self, name):
        path = self.bin / (name + ".jsonl")
        return [json.loads(line) for line in path.read_bytes().splitlines()] if path.exists() else []

    def assert_status(self, expected, step="work"):
        self.assertEqual(self.status()["steps"][step]["status"], expected)


class PrCase(FlowCase):
    def setUp(self):
        super().setUp()
        # URL の照合と fetch の両方を通す。origin は file しか許可しないローカルの bare repo。
        origin = self.root / "github.com" / "fixture" / "sample.git"
        origin.parent.mkdir(parents=True)
        origin.symlink_to(self.root / "origin.git", target_is_directory=True)
        self.git("remote", "set-url", "origin", origin)
        self.install_fake("gh", FAKE_GH)
        self.pulls = {}
        self.pages = {}
        self.pr = self.publish()

    def publish(self, step="work", base="main"):
        n = len(self.pulls) + 1
        self.git("push", "-q", "origin", f"HEAD:refs/pull/{n}/head")
        pr = dict(url=f"https://github.com/fixture/sample/pull/{n}", state="OPEN", body="",
                  headRefOid=self.git("rev-parse", "HEAD"), headRefName=self.git("branch", "--show-current"),
                  baseRefName=base, isDraft=False, mergedAt=None, mergeStateStatus="CLEAN",
                  statusCheckRollup=[{"name": "build", "conclusion": "SUCCESS"}])
        self.pulls[step] = pr
        return pr

    def cli(self, *args, **kwargs):
        pulls = {p["url"]: p for p in self.pulls.values()}
        self.env["GH_FIXTURE"] = json.dumps(dict(pulls=pulls, pages=self.pages))
        return super().cli(*args, **kwargs)

    def review(self, step="work", verdict="ok"):
        pr = self.pulls[step]
        target = json.loads(self.cli("review-start", step, "--pr", pr["url"]))
        self.assertEqual(target["target"], pr["headRefOid"][:12])
        self.verdict(pr["headRefOid"], step, (verdict,))

    def to_pr(self, step="work", error=None):
        self.cli("step", step, "pr", "--evidence", "差分を確認", "--pr", self.pulls[step]["url"],
                 error=error)
        self.assert_status("doing" if error else "pr", step)

    def ready(self):
        self.begin()
        self.review()
        self.to_pr()

    def track(self, step="work"):
        item, = json.loads(self.cli("track", "--step", step))
        self.assertEqual((item["step"], item["pr"]), (step, self.pulls[step]["url"]))
        return item

    def blockers(self, step="work"):
        return "\n".join(self.track(step)["マージできない理由"])

    def merge_calls(self):
        return [a for a in self.calls("gh") if a[:2] == ["pr", "merge"]]


class PrTransitionTests(PrCase):
    def test_session_requires_passing_review_ci_and_handled_feedback(self):
        self.begin()
        self.to_pr(error="レビュー")
        self.review(verdict="issue")
        self.to_pr(error="レビュー")
        self.verdict(self.pr["headRefOid"])
        for checks in ([], [{"name": "build", "conclusion": "FAILURE"}],
                       [{"context": "build", "state": "PENDING"}]):
            with self.subTest(checks=checks):
                self.pr["statusCheckRollup"] = checks
                self.to_pr(error="CI")
        self.pr["statusCheckRollup"] = [{"context": "build", "state": "SUCCESS"}]
        self.pr["isDraft"] = True
        self.to_pr(error="下書き")
        self.pr["isDraft"] = False
        item = self.feedback("境界値の説明が必要")
        self.to_pr(error=item)
        self.cli("dispose", item, "answered", "--note", "空欄は拒否する")
        self.to_pr()
        self.cli("step", "work", "done", "--evidence", "完了", error="マージ")
        self.assert_status("pr")


class CloudPrTests(PrCase):
    def test_cloud_run_waits_for_merge(self):
        self.task["run"] = "cloud"
        self.save_contract()
        self.save_plan()
        self.approve()
        self.cli("page", "--url", "https://claude.ai/artifacts/sample")
        self.git("push", "-q", "origin", "topic")
        self.cli("dispatch", "work", "--repo", self.repo)
        self.pr["body"] = "mission-run: " + self.status()["steps"]["work"]["cloud"]["run"]
        self.to_pr(error="レビュー")
        self.review()
        self.to_pr()
        self.cli("step", "work", "done", "--evidence", "完了", error="マージ")
        self.pr["state"] = "MERGED"
        self.track()
        self.assert_status("done")


class PrDependencyTests(PrCase):
    def test_explicit_pr_output_and_dependency_readiness(self):
        self.task.update(run="local", output="pr")
        self.add_task("stack", "work")
        self.add_task("after", "work", needs_merged=True)
        self.begin()
        self.cli("step", "stack", "doing", error="work")
        self.to_pr(error="レビュー")
        self.review()
        self.to_pr()
        self.cli("step", "work", "done", "--evidence", "完了", error="マージ")
        self.assertEqual(self.status()["next"], ["stack"])
        self.cli("step", "stack", "doing")
        self.cli("step", "after", "doing", error="work")
        self.pr["state"] = "MERGED"
        self.track()
        self.assert_status("done")
        self.assertEqual(self.status()["next"], ["after"])
        self.cli("step", "after", "doing")

    def test_tracks_pr_registered_after_local_review(self):
        self.begin()
        self.cli("lane", "work", "--repo", self.repo)
        self.cli("review-start", "work", "--repo", self.repo)
        self.verdict(self.pr["headRefOid"])
        self.to_pr()
        self.pr["state"] = "MERGED"
        self.assertEqual([p["pr"] for p in json.loads(self.cli("track"))], [self.pr["url"]])
        self.assert_status("done")


class TrackFeedbackTests(PrCase):
    def test_paginated_sources_deduplicate_and_edit_reopens_answer(self):
        self.ready()
        comment = dict(id=1, body="例を追加", user={"login": "reviewer"})
        self.pages = {
            "pulls/1/comments": [[dict(id=1, path="sample.txt", line=1, body="行の指摘")],
                                 [], [dict(id=2, path="sample.txt", original_line=2, body="次ページ")]],
            "issues/1/comments": [[comment]],
            "pulls/1/reviews": [[dict(id=1, state="CHANGES_REQUESTED", body="全体の指摘"),
                                 dict(id=2, state="PENDING", body="未提出")]],
        }
        self.pr["statusCheckRollup"] = [{"name": "build", "conclusion": "FAILURE"}]
        result = self.track()
        self.assert_status("doing")
        notes = self.events("feedback")
        self.assertEqual(len(notes), 5)
        self.assertEqual(len({f["id"] for f in notes}), 5)
        self.assertCountEqual(result["新しい指摘"], [f["id"] for f in notes])
        self.assertCountEqual(result["未処置"], result["新しい指摘"])
        self.assertCountEqual([f["src"] for f in notes], ["github"] * 4 + ["ci"])
        for text in ("行の指摘", "次ページ", "例を追加", "全体の指摘", "build"):
            self.assertTrue(any(text in f["body"] for f in notes), text)
        self.assertEqual(self.track()["新しい指摘"], [])
        self.assertEqual(self.events("feedback"), notes)

        item, = [f["id"] for f in notes if f["body"] == comment["body"]]
        self.cli("dispose", item, "answered", "--note", "説明済み")
        self.assertNotIn(item, self.track()["未処置"])
        comment.update(body="追加の例も必要", updated_at="2026-01-02T00:00:00Z")
        result = self.track()
        self.assertEqual(result["新しい指摘"], [item])
        self.assertIn(item, result["未処置"])
        self.assertIn(comment["body"], self.status()["feedback"][item])
        self.assertEqual(self.track()["新しい指摘"], [])

    def test_edit_beyond_display_limit_invalidates_disposition(self):
        self.ready()
        comment = dict(id=5, body="x" * 4000 + "変更不要")
        self.pages["issues/1/comments"] = [[comment]]
        item, = self.track()["未処置"]
        self.cli("dispose", item, "answered", "--note", "確認済み")
        self.to_pr()
        comment.update(body="x" * 4000 + "修正が必要", updated_at="2026-01-02T00:00:00Z")
        self.assertEqual(self.track()["未処置"], [item])
        self.assert_status("doing")


class TrackFailureTests(PrCase):
    def test_failure_on_last_endpoint_writes_nothing(self):
        self.ready()
        self.pages["issues/1/comments"] = [[dict(id=3, body="取り込み途中")]]
        self.pr.update(state="MERGED", statusCheckRollup=[{"context": "lint", "state": "ERROR"}])
        before = self.ledger.read_bytes()
        with patch.dict(self.env, GH_FAIL="pulls/1/reviews"):
            self.cli("track", error="interrupted fetch")
        self.assertEqual(self.ledger.read_bytes(), before)
        self.assertEqual(len(self.track()["新しい指摘"]), 2)
        self.assert_status("doing")

    def test_failure_on_second_pr_does_not_commit_first_pr(self):
        self.add_task("other")
        self.begin()
        self.cli("lane", "work", "--repo", self.repo, "--pr", self.pr["url"])
        self.git("checkout", "-qb", "other", "main")
        self.commit("other change")
        other = self.publish("other")
        self.cli("step", "other", "doing")
        self.cli("lane", "other", "--repo", self.repo, "--pr", other["url"])
        self.pages["issues/1/comments"] = [[dict(id=1, body="最初のPRの指摘")]]
        before = self.ledger.read_bytes()
        with patch.dict(self.env, GH_FAIL="pulls/2/reviews"):
            self.cli("track", error="interrupted fetch")
        self.assertEqual(self.ledger.read_bytes(), before)


class TrackMergeTests(PrCase):
    def test_merged_then_late_comment_is_not_lost(self):
        self.ready()
        self.pr["state"] = "MERGED"
        self.track()
        self.assert_status("done")
        self.pages["issues/1/comments"] = [[dict(id=3, body="完了後の指摘")]]
        item, = self.track()["新しい指摘"]
        self.assertIn("完了後の指摘", self.status()["feedback"][item])
        self.assertEqual(self.track()["未処置"], [item])
        self.assertEqual(len(self.events("merged")), 1)

    def test_merged_unreviewed_head_cannot_finish_even_manually(self):
        self.ready()
        self.commit("unreviewed")
        self.pr.update(state="MERGED", headRefOid=self.git("rev-parse", "HEAD"))
        self.track()
        self.assertNotEqual(self.status()["steps"]["work"]["status"], "done")
        self.cli("step", "work", "done", "--evidence", "マージ済み", error="レビュー")


class TrackIncompleteTests(PrCase):
    def test_merged_with_pending_confirmation_does_not_finish(self):
        self.ready()
        item = self.feedback("未解決の指摘")
        self.cli("dispose", item, "outside", "--note", "表示に関する指摘")
        self.to_pr()
        self.pr["state"] = "MERGED"
        self.assertIn(item, self.track()["未処置"])
        self.assert_status("pr")
        self.cli("step", "work", "done", "--evidence", "マージ済み", error=item)
        self.terminal("y", "confirm")
        self.track()
        self.assert_status("done")

    def test_merged_after_review_was_invalidated_does_not_finish(self):
        self.ready()
        self.cli("focus", "work", "r1", "改行文字の扱い")
        self.assertIn("レビュー", self.blockers())
        self.pr["state"] = "MERGED"
        self.track()
        self.assertNotEqual(self.status()["steps"]["work"]["status"], "done")


class TrackPendingTests(PrCase):
    def test_merged_with_ci_still_pending_is_not_done(self):
        self.ready()
        self.pr.update(state="MERGED", statusCheckRollup=[{"context": "build", "state": "PENDING"}])
        self.track()
        self.assertNotEqual(self.status()["steps"]["work"]["status"], "done")

    def test_merged_with_unconfirmed_decision_is_not_done(self):
        self.ready()
        item = self.decide()
        self.pr["state"] = "MERGED"
        self.track()
        state = self.status()
        self.assertIn(item, state["confirm"])
        self.assertNotEqual(state["steps"]["work"]["status"], "done")


class TrackCiTests(PrCase):
    def test_recovered_check_closes_only_its_own_feedback(self):
        self.ready()
        self.pages["issues/1/comments"] = [[dict(id=2, body="別の指摘")]]
        self.pr["statusCheckRollup"] = [{"name": "build", "conclusion": "FAILURE"},
                                        {"context": "lint", "state": "ERROR"}]
        self.assertEqual(len(self.track()["未処置"]), 3)
        build, = [f["id"] for f in self.events("feedback") if "build" in f["body"]]
        self.pr["statusCheckRollup"][0]["conclusion"] = "SUCCESS"
        left = self.track()["未処置"]
        self.assertEqual(len(left), 2)
        self.assertNotIn(build, left)
        self.assertEqual(self.track()["新しい指摘"], [])
        disposal, = self.events("dispose")
        self.assertEqual((disposal["id"], disposal["result"]), (build, "fixed"))


class TrackCiRerunTests(PrCase):
    def test_failed_again_on_same_commit_reopens_after_success(self):
        self.ready()
        check, = self.pr["statusCheckRollup"]
        check["conclusion"] = "FAILURE"
        self.assertEqual(len(self.track()["未処置"]), 1)
        check["conclusion"] = "SUCCESS"
        self.assertEqual(self.track()["未処置"], [])
        self.to_pr()
        check["conclusion"] = "FAILURE"
        self.assertEqual(len(self.track()["未処置"]), 1)
        self.assert_status("doing")

    def test_pending_rerun_is_not_a_fix(self):
        self.ready()
        check = {"context": "lint", "state": "ERROR"}
        self.pr["statusCheckRollup"] = [check]
        item, = self.track()["未処置"]
        check["state"] = "PENDING"
        self.assertIn(item, self.track()["未処置"])
        self.assertFalse(self.events("dispose"))


class DisposeFixedTests(PrCase):
    def track_comment(self):
        self.begin()
        self.cli("lane", "work", "--repo", self.repo, "--pr", self.pr["url"])
        self.pages["issues/1/comments"] = [[dict(id=5, body="入力検証が足りない")]]
        item, = self.track()["未処置"]
        return item

    def test_fixed_requires_real_new_commit(self):
        item = self.track_comment()
        args = ("dispose", item, "fixed", "--repo", self.repo)
        self.cli(*args, error="--commit")
        for ref in ("missing-commit", "main", self.pr["headRefOid"]):
            with self.subTest(ref=ref):
                self.cli(*args, "--commit", ref, error="コミット")
                self.assertIn(item, self.status()["feedback"])
                self.assertEqual(self.events("dispose"), [])
        self.commit("handle empty input")
        sha = self.git("rev-parse", "HEAD")
        self.cli(*args, "--commit", sha)
        self.assertNotIn(item, self.track()["未処置"])
        self.assertEqual(self.events("dispose")[-1]["commit"], sha)

    def test_preexisting_commit_on_diverged_branch_is_not_a_fix(self):
        self.git("checkout", "-qb", "old", "main")
        self.commit("unrelated change")
        old = self.git("rev-parse", "HEAD")
        self.git("checkout", "-q", "topic")
        item = self.track_comment()
        self.cli("dispose", item, "fixed", "--repo", self.repo, "--commit", old, error="コミット")
        self.assertIn(item, self.status()["feedback"])

    def test_feedback_without_github_also_requires_a_later_commit(self):
        self.begin()
        self.cli("lane", "work", "--repo", self.repo)
        item = self.feedback("空白の検証を追加")
        self.cli("dispose", item, "fixed", "--repo", self.repo, "--commit", "main", error="コミット")
        self.assertIn(item, self.status()["feedback"])


class DisposeDecisionTests(FlowCase):
    def test_followup_requires_an_existing_step(self):
        self.add_task("later")
        self.begin()
        item = self.feedback("別途調べる")
        args = ("dispose", item, "followup", "--note", "追跡する")
        self.cli(*args, error="--step")
        self.cli(*args, "--step", "missing", error="--step")
        self.assertIn(item, self.status()["feedback"])
        self.cli(*args, "--step", "later")
        self.assertNotIn(item, self.status()["feedback"])
        self.assertEqual(self.events("dispose")[-1]["follow"], "later")

    def test_overturned_decision_cannot_be_dismissed(self):
        self.begin()
        decision = self.decide()
        self.terminal("n\n元の入力を保存する", "confirm")
        self.assertEqual(self.events("overturn")[-1]["id"], decision)
        item, = self.status()["feedback"]
        for result in ("wontfix", "outside"):
            with self.subTest(result=result):
                self.cli("dispose", item, result, "--note", "不要", error="覆した判断")
                self.assertEqual(self.events("dispose"), [])
                self.assertIn(item, self.status()["feedback"])


class DisposeConfirmTests(PrCase):
    def check_confirmation(self, result):
        self.ready()
        item = self.feedback("表示にも対応するか")
        self.cli("dispose", item, result, "--note", "表示の変更は対象外")
        self.to_pr()
        self.assertEqual(self.status()["confirm"], [item])
        self.assertIn(item, self.track()["未処置"])
        self.cli("merge", "work", error="確認待ち")
        self.assertEqual(self.merge_calls(), [])
        self.terminal("y", "confirm")
        self.assertEqual(self.status()["confirm"], [])
        self.assertEqual(self.blockers(), "")

    def test_wontfix_needs_confirmation(self):
        self.check_confirmation("wontfix")

    def test_outside_needs_confirmation(self):
        self.check_confirmation("outside")


class StackCase(PrCase):
    def stack_pr(self):
        self.add_task("stack", "work")
        self.add_task("leaf", "stack")
        self.ready()
        self.git("push", "-q", "origin", "topic")
        self.git("checkout", "-qb", "stack")
        self.commit("dependent change")
        self.publish("stack", base="topic")
        self.cli("step", "stack", "doing")
        self.review("stack")
        self.to_pr("stack")
        self.cli("step", "leaf", "doing")


class StackDecisionTests(StackCase):
    def test_own_and_base_decisions_block_merge_until_confirmed(self):
        self.stack_pr()
        base = self.decide()
        own = self.decide("stack")
        leaf = self.decide("leaf")
        why = self.blockers("stack")
        self.assertIn(base, why)
        self.assertIn(own, why)
        self.assertNotIn(leaf, why)
        self.terminal("\ny\n", "confirm")
        self.assertEqual(self.status()["confirm"], [base, leaf])
        self.cli("merge", "stack", error=base)
        self.assertEqual(self.merge_calls(), [])
        self.terminal("y\n", "confirm")
        self.assertEqual(self.blockers("stack"), "")


class RecheckTests(StackCase):
    def test_base_feedback_marks_all_dependents_until_explicit_recheck(self):
        self.stack_pr()
        self.pages["issues/1/comments"] = [[dict(id=2, body="土台に要修正箇所")]]
        item, = self.track()["未処置"]
        self.assert_status("doing")
        self.assertEqual(set(self.status()["recheck"]), {"stack", "leaf"})
        self.assertIn("再検証", self.blockers("stack"))
        args = ("recheck", "stack", "--evidence", "差分とテストを確認")
        self.cli(*args, error="土台")
        self.assertIn("stack", self.status()["recheck"])
        self.cli("dispose", item, "answered", "--note", "影響なし")
        self.to_pr()
        self.cli("merge", "stack", error="再検証")
        self.assertEqual(self.merge_calls(), [])
        self.cli(*args)
        self.assertEqual(set(self.status()["recheck"]), {"leaf"})
        self.assertEqual(self.blockers("stack"), "")
        self.cli("recheck", "leaf", "--evidence", "依存先を再検証")
        self.assertEqual(self.status()["recheck"], {})


class MultipleBaseTests(PrCase):
    def test_one_recovered_base_must_not_hide_another_open_base(self):
        self.add_task("second")
        self.add_task("child", deps=["work", "second"])
        self.ready()
        self.git("checkout", "-qb", "second", "main")
        self.commit("second base")
        self.publish("second")
        self.cli("step", "second", "doing")
        self.review("second")
        self.to_pr("second")
        self.cli("step", "child", "doing")
        self.cli("step", "work", "doing")
        self.cli("step", "second", "doing")
        self.to_pr("second")
        self.cli("recheck", "child", "--evidence", "片方だけ確認", error="土台")
        self.assertIn("child", self.status()["recheck"])


class MergePolicyTests(PrCase):
    def test_human_contract_refuses_even_when_ready(self):
        self.contract["merge"] = "human"
        self.ready()
        self.assertEqual(self.blockers(), "")
        self.cli("merge", "work", error="責任者")
        self.assertEqual(self.merge_calls(), [])
        self.assert_status("pr")

    def test_ai_contract_denies_direct_merge_in_hook(self):
        self.begin()
        event = dict(hook_event_name="PreToolUse", tool_name="Bash", cwd=str(self.repo))
        event["tool_input"] = {"command": "gh pr create --fill"}
        self.assertFalse(self.cli("hook", stdin=json.dumps(event)).strip())
        event["tool_input"] = {"command": "gh pr merge 1 --merge"}
        result = json.loads(self.cli("hook", stdin=json.dumps(event)))["hookSpecificOutput"]
        self.assertEqual(result["permissionDecision"], "deny")
        self.assertIn("mission.py merge", result["permissionDecisionReason"])


class MergeExecutionTests(PrCase):
    def test_ai_merge_rechecks_draft_ci_and_pins_the_reviewed_sha(self):
        self.ready()
        self.pr["isDraft"] = True
        self.assertIn("下書き", self.blockers())
        self.cli("merge", "work", error="下書き")
        self.pr["isDraft"] = False
        self.pr["statusCheckRollup"] = [{"context": "build", "state": "PENDING"}]
        self.assertIn("CI", self.blockers())
        self.cli("merge", "work", error="CI")
        self.assertEqual(self.merge_calls(), [])
        self.pr["statusCheckRollup"][0]["state"] = "SUCCESS"
        self.cli("merge", "work")
        args, = self.merge_calls()
        self.assertIn(self.pr["url"], args)
        self.assertEqual(args[args.index("--match-head-commit") + 1], self.pr["headRefOid"])
        self.assert_status("done")

    def test_new_comment_discovered_by_merge_blocks_the_command(self):
        self.ready()
        self.pages["issues/1/comments"] = [[dict(id=1, body="直前の指摘")]]
        self.cli("merge", "work", error="未処置")
        self.assertEqual(self.merge_calls(), [])
        self.assert_status("doing")
        feedback, = self.status()["feedback"].values()
        self.assertIn("直前の指摘", feedback)


class MergeReviewTests(PrCase):
    def test_push_after_review_blocks_merge(self):
        self.ready()
        self.commit("later push")
        self.pr["headRefOid"] = self.git("rev-parse", "HEAD")
        self.assertIn("レビュー", self.blockers())
        self.cli("merge", "work", error="レビュー")
        self.assertEqual(self.merge_calls(), [])

    def test_changed_base_after_review_blocks_merge(self):
        self.ready()
        self.git("push", "-q", "origin", "main:refs/heads/release")
        self.pr["baseRefName"] = "release"
        why = self.blockers()
        self.cli("merge", "work", error="マージ")
        self.assertEqual(self.merge_calls(), [])
        self.assertTrue(why, "レビュー後にマージ先が変わった")


class MergeStatusTests(PrCase):
    def test_own_pending_status_does_not_block_green_checks(self):
        self.contract["status_check"] = True
        self.pr["statusCheckRollup"].append({"context": "mission/ready", "state": "PENDING"})
        self.ready()
        self.assertEqual(self.blockers(), "")
        post, = [a for a in self.calls("gh") if "POST" in a]
        self.assertIn("context=mission/ready", post)
        self.assertIn("state=success", post)
        self.assertIn("repos/fixture/sample/statuses/" + self.pr["headRefOid"], post)

    def test_own_status_cannot_substitute_for_ci(self):
        self.ready()
        self.pr["statusCheckRollup"] = [{"context": "mission/ready", "state": "SUCCESS"}]
        why = self.blockers()
        self.cli("merge", "work", error="CI")
        self.assertEqual(self.merge_calls(), [])
        self.assertIn("CI", why)

    def test_own_failure_must_not_become_new_ci_feedback(self):
        self.ready()
        self.pr["statusCheckRollup"].append({"context": "mission/ready", "state": "FAILURE"})
        self.assertEqual(self.blockers(), "")
        self.assert_status("pr")
        self.assertEqual(self.status()["feedback"], {})


class WorkCase(FlowCase):
    def setUp(self):
        super().setUp()
        self.install_fake("claude", FAKE_WORKER)
        self.add_task("other")
        self.begin()
        self.work = ("work", "work", "--repo", self.repo)

    def invoke(self, mode="normal", error=None):
        before = len(self.calls("worker"))
        with patch.dict(self.env, WORK_MODE=mode):
            self.cli(*self.work, error=error)
        calls = self.calls("worker")[before:]
        self.assertEqual(len(calls), 2 if mode == "missing" else 1)
        return calls[-1]

    def session_id(self, call, flag):
        args = call["args"]
        self.assertEqual([x for x in args if x in ("--session-id", "--resume")], [flag])
        sid = args[args.index(flag) + 1]
        self.assertTrue(sid)
        return sid

    def start(self):
        call = self.invoke()
        self.assertIn(self.contract["goal"], call["stdin"])
        self.assertIn(self.contract["rules"][0]["text"], call["stdin"])
        return self.session_id(call, "--session-id")

    def resume(self, sid):
        call = self.invoke()
        self.assertEqual(self.session_id(call, "--resume"), sid)
        return call["stdin"]

    def local_review(self, *verdicts):
        self.cli("review-start", "work", "--repo", self.repo)
        self.verdict(self.git("rev-parse", "HEAD"), verdicts=verdicts)

    def replan(self):
        self.task.update(detail="空白文字も検証する", evidence="タブだけの入力を拒否")
        self.save_plan()
        self.cli("replan", "--reason", "入力例が増えた")


class WorkResumeTests(WorkCase):
    def test_same_head_and_descendants_resume_and_list_only_intervening_commits(self):
        sid = self.start()
        self.resume(sid)
        self.commit("extend parser")
        self.commit("test new cases")
        text = self.resume(sid)
        self.assertIn("extend parser", text)
        self.assertIn("test new cases", text)
        self.assertNotIn("initial change", text)

    def test_resume_supplies_replan_reversal_and_outstanding_feedback(self):
        self.decide()
        sid = self.start()
        self.replan()
        self.terminal("n\n原文の保存が必要", "confirm")
        self.feedback("改行を含む入力も試す")
        self.cli("feedback", "other", "別作業の指摘")
        text = self.resume(sid)
        for part in ("入力例が増えた", self.task["detail"], self.task["evidence"], "前後を除く",
                     "覆された", "原文の保存が必要", "改行を含む入力も試す"):
            self.assertIn(part, text)
        self.assertNotIn("別作業の指摘", text)


class WorkIsolationTests(WorkCase):
    def test_other_task_cannot_use_the_branch(self):
        self.start()
        self.cli("step", "other", "doing")
        self.cli("work", "other", "--repo", self.repo, error="別の作業")
        self.assertEqual(len(self.calls("worker")), 1)
        self.git("checkout", "-qb", "separate")
        self.cli("work", "other", "--repo", self.repo)
        first, second = self.calls("worker")
        self.assertNotEqual(self.session_id(first, "--session-id"), self.session_id(second, "--session-id"))

    def test_interrupted_worker_reuses_the_original_id_without_automatic_retry(self):
        call = self.invoke(mode="crash", error="worker interrupted")
        sid = self.session_id(call, "--session-id")
        resumed = self.invoke(mode="crash", error="worker interrupted")
        self.assertEqual(self.session_id(resumed, "--resume"), sid)
        self.resume(sid)


class WorkRestartCase(WorkCase):
    def setUp(self):
        super().setUp()
        self.sid = self.start()
        self.decide()
        item = self.feedback("長さの上限を説明する")
        self.cli("dispose", item, "answered", "--note", "最大百文字で回答済み")

    def restart(self, mode="normal"):
        call = self.invoke(mode)
        sid = self.session_id(call, "--session-id")
        self.assertNotEqual(sid, self.sid)
        for part in (self.contract["goal"], self.contract["rules"][0]["text"], "空白の扱いが未定",
                     "前後を除く", "長さの上限を説明する", "最大百文字で回答済み"):
            self.assertIn(part, call["stdin"])
        return sid


class WorkRestartTests(WorkRestartCase):
    def test_rewrite_on_same_branch(self):
        self.git("commit", "--amend", "-qm", "replace prior history")
        self.restart()

    def test_changed_contract_requires_reapproval_then_new_session(self):
        self.contract["goal"] = "空白と改行の誤登録を防ぐ"
        self.save_contract()
        self.cli(*self.work, error="未承認")
        self.assertEqual(len(self.calls("worker")), 1)
        self.approve()
        self.restart()

    def test_missing_conversation_retries_once_with_new_summary(self):
        new = self.restart("missing")
        self.assertEqual(self.session_id(self.calls("worker")[-2], "--resume"), self.sid)
        self.resume(new)


class WorkReviewTests(WorkRestartCase):
    def test_two_successive_issues_restart_once(self):
        self.local_review("issue")
        self.assertIn("末尾の空白を確認", self.resume(self.sid))
        self.commit("first revision")
        self.local_review("issue")
        new = self.restart()
        self.assertIn("末尾の空白を確認", self.calls("worker")[-1]["stdin"])
        self.resume(new)

    def test_pass_between_issues_breaks_the_streak(self):
        self.local_review("issue")
        self.commit("fix")
        self.local_review("ok")
        self.commit("another change")
        self.local_review("issue")
        self.resume(self.sid)


class WorkFocusTests(WorkCase):
    def test_issues_on_different_focuses_do_not_restart(self):
        self.cli("focus", "work", "r1", "互換性")
        sid = self.start()
        self.local_review("issue", "ok")
        self.commit("address first issue")
        self.local_review("ok", "issue")
        self.resume(sid)


class WorkInFlightCase(WorkCase):
    def wait_for(self, marker, parent=None):
        deadline = time.monotonic() + TIMEOUT
        while not (self.bin / marker).exists():
            if parent is not None and parent.poll() is not None:
                self.fail(parent.stderr.read().decode())
            if time.monotonic() >= deadline:
                self.fail(f"偽 claude の通知がありません: {marker}")
            time.sleep(0.01)

    @contextmanager
    def running(self):
        env = dict(self.env, WORK_MODE="hold")
        with subprocess.Popen(self.argv(*self.work), cwd=self.repo, env=env,
                              stdout=subprocess.PIPE, stderr=subprocess.PIPE) as parent:
            try:
                self.wait_for("ready", parent)
                call, = self.calls("worker")
                yield parent, call
            finally:
                (self.bin / "release").touch()
                try:
                    _, err = parent.communicate(timeout=TIMEOUT)
                except subprocess.TimeoutExpired:
                    parent.kill()
                    raise
                if parent.returncode == -signal.SIGKILL:
                    self.wait_for("released")
                else:
                    self.assertEqual(parent.returncode, 0, err)


class WorkLockTests(WorkInFlightCase):
    def test_second_worker_cannot_start(self):
        with self.running() as (_, call):
            self.cli(*self.work, error="まだ動いています")
            self.assertEqual(self.calls("worker"), [call])
        self.resume(self.session_id(call, "--session-id"))

    def test_child_keeps_lock_after_parent_sigkill_then_session_resumes(self):
        with self.running() as (parent, call):
            sid = self.session_id(call, "--session-id")
            parent.kill()
            self.assertEqual(parent.wait(timeout=TIMEOUT), -signal.SIGKILL)
            self.cli(*self.work, error="まだ動いています")
            os.kill(call["pid"], 0)  # 競合した時点で子がまだ生きていたことも確かめる。
            self.assertEqual(self.calls("worker"), [call])
        self.resume(sid)


class WorkConcurrentChangeTests(WorkInFlightCase):
    def test_replan_while_worker_is_busy_is_sent_on_resume(self):
        with self.running() as (_, call):
            self.replan()
            self.assertNotIn(self.task["detail"], call["stdin"])
        text = self.resume(self.session_id(call, "--session-id"))
        self.assertIn(self.task["detail"], text)
        self.assertIn("入力例が増えた", text)

    def test_contract_reapproved_during_work_requires_new_conversation(self):
        with self.running() as (_, call):
            self.contract["goal"] = "改行の誤登録を防ぐ"
            self.save_contract()
            self.approve()
            self.assertNotIn(self.contract["goal"], call["stdin"])
        new = self.invoke()
        self.assertNotEqual(self.session_id(new, "--session-id"), self.session_id(call, "--session-id"))
        self.assertIn(self.contract["goal"], new["stdin"])
