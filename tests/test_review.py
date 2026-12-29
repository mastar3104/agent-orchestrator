import hashlib
import json

from helpers import MissionCase


class ReviewTests(MissionCase):
    def setUp(self):
        super().setUp()
        self.init_repo()
        self.commit("change")
        self.reviewer = {"by": "claude", "focus": ["正常系", "異常系"]}
        self.task["reviews"] = [self.reviewer]

    def begin(self):
        self.save_plan()
        self.approve()
        self.cli("step", "work", "doing")
        self.start_review()

    def start_review(self, base="origin/main"):
        data = json.loads(self.cli("review-start", "work", "--repo", self.repo, "--base", base))
        self.sha = self.git("rev-parse", "HEAD")
        self.assertEqual(data["target"], self.sha[:12])

    def result(self, target=None, indices=(1, 2), verdict="ok"):
        return {
            "target": target or self.sha[:12],
            "results": [{"focus": i, "verdict": verdict, "note": "確認結果"} for i in indices],
            "other": [],
            "summary": "検証",
        }

    def record(self, *, error=None, **options):
        path = self.root / "reply.json"
        path.write_text(json.dumps(self.result(**options)), encoding="utf-8")
        self.cli("review-record", "work", "r1", "--file", path, error=error)

    def done(self, error=None):
        self.cli("step", "work", "done", "--evidence", "検証済み", error=error)
        self.assertEqual(self.status()["steps"]["work"]["status"], "doing" if error else "done")

    def assert_review(self, status):
        review = json.loads(self.cli("sync"))["state"]["work"]["reviews"][0]
        self.assertEqual(review["status"], status)
        if status == "todo":
            self.assertEqual(review["results"], [])

    def pass_review(self):
        self.begin()
        self.record()
        self.assert_review("ok")

    def test_added_focus_invalidates_result(self):
        self.pass_review()
        self.cli("focus", "work", "r1", "境界値")
        self.assert_review("todo")
        self.done(error="r1")

    def test_changing_reviewer_invalidates_result_after_reapproval(self):
        self.pass_review()
        self.reviewer["by"] = "codex"
        self.save_plan()
        self.approve()
        self.assert_review("todo")
        self.done(error="r1")

    def test_changing_human_assignee_invalidates_result(self):
        self.reviewer.update(by="human", who="担当A")
        self.begin()
        self.terminal("y\ny", "review-human", "work", "r1")
        self.assert_review("ok")
        self.reviewer["who"] = "担当B"
        self.save_plan()
        self.approve()
        self.assert_review("todo")

    def test_new_target_commit_invalidates_result(self):
        self.pass_review()
        previous = self.sha
        self.commit("revision")
        self.start_review()
        self.assertNotEqual(self.sha, previous)
        self.assert_review("todo")
        self.done(error="r1")

    def test_changing_only_base_invalidates_result(self):
        self.commit("second change")
        self.pass_review()
        self.start_review()
        self.assert_review("ok")
        self.start_review(base="HEAD^")
        first, second = self.events("target")[-2:]
        self.assertEqual(first["sha"], second["sha"])
        self.assertNotEqual(first["base"], second["base"])
        self.assert_review("todo")
        self.done(error="r1")

    def test_result_for_different_target_is_rejected(self):
        self.begin()
        self.record(target=self.git("rev-parse", "origin/main")[:12], error="別の対象")
        self.assertEqual(self.events("review"), [])
        self.assert_review("todo")

    def test_all_focus_numbers_are_required_exactly_once(self):
        self.begin()
        for indices in [(1,), (1, 1)]:
            with self.subTest(indices=indices):
                self.record(indices=indices, error="観点")
                self.assertEqual(self.events("review"), [])
                self.assert_review("todo")

    def test_done_requires_all_reviews_to_pass(self):
        self.task["reviews"].append({"by": "codex", "focus": ["互換性"]})
        self.begin()
        self.record()
        self.done(error="r2")
        for verdict in ("issue", "ok"):
            self.env["CODEX_REPLY"] = json.dumps(self.result(indices=(1,), verdict=verdict))
            self.cli("review-codex", "work", "r2")
            self.done(error="r2" if verdict == "issue" else None)

    def test_done_rechecks_head_without_another_review_start(self):
        self.pass_review()
        self.commit("after review")
        self.done(error="対象が変わって")

    def test_reads_legacy_review_without_spec(self):
        self.begin()
        # 0.3 系の記録は対象の SHA と観点のハッシュだけで照合する。
        focus = json.dumps(self.reviewer["focus"], ensure_ascii=False).encode()
        legacy = dict(type="review", step="work", review="r1", by="claude", sha=self.sha,
                      fh=hashlib.sha256(focus).hexdigest()[:16], ok=True,
                      at="2025-01-01T00:00:00+00:00", results=self.result()["results"],
                      other=[], summary="確認済み")
        with self.ledger.open("a", encoding="utf-8") as ledger:
            ledger.write(json.dumps(legacy) + "\n")
        self.assert_review("ok")
        self.cli("focus", "work", "r1", "境界値")
        self.assert_review("todo")
