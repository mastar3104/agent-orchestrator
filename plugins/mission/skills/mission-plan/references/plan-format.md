# contract.json と plan.json の形式

進捗は `events.jsonl` に記録されるので、どちらにも書かない。同じ項目を両方に書かない（`check` が拒否する）。

## contract.json（責任者が承認する）

変えると承認は失効する。

```json
{
  "id": "video-format",
  "title": "短い名前",
  "goal": "誰の何が、どう変わるか。1〜2文。",
  "deadline": "2027/1/29",
  "repos": ["/Users/me/src/backend"],
  "merge": "human",
  "non_goals": ["やらないこと"],
  "done_when": ["ミッション全体の完了条件。確かめられる形で"],
  "stop_rules": {
    "go": ["AIが進めてよいこと"],
    "note": ["進めて記録すること"],
    "stop": ["止まって聞くこと"]
  },
  "rules": [
    {"id": "small-defect", "text": "作業の正しさか検証に影響する小さな既存不具合は、同じPRの独立したコミットで直す"},
    {"id": "regression", "text": "正常系で既存の動作に影響する不具合は、小さくても直さずに止めて相談し、mainに既にある問題として報告する"},
    {"id": "unrelated", "text": "作業と無関係な不具合は、直さず範囲外として記録する"}
  ],
  "extra_budget": {"lines": 200},
  "required_reviews": [{"by": "codex", "focus": ["既存の利用者の動作が変わらないか"]}],
  "protected": ["migrations/*", ".github/*"],
  "gates": ["g1"]
}
```

- `rules`：判断の規則。答えが1つに決まるものだけ、AIは記録して進める。上の3つを出発点にする。
- `extra_budget`：範囲外の修正（既存の不具合など）の上限。ミッション全体の累計で、作業を分けても増えない。
- `required_reviews`：PRを出すAIの作業すべてに付く。計画からは外せない。
- `protected`：リポジトリからのパス。`*` は `/` も含む。変えるには、責任者の判断が要る。
- `gates`：計画にある途中の確認。そのゲートと、前後の作業のつながりを変えると、再承認になる。
- `merge`：`human` ならAIのマージをhookが拒否する。`ai` なら `mission.py merge` が、レビュー、CI、未確認の判断を確かめてからマージする。
- `status_check`：`true` にすると、マージしてよいかをGitHubのステータス `mission/ready` に出す。ブランチ保護で必須にすれば、確認の済んでいないPRは人もマージできない。対象リポジトリに書き込むので、責任者が望むときだけ使う。
- `repos`：hookが守る対象。人が端末で行うpushには影響しない。

`stop_rules.stop` には必ず入れる：契約を変えたくなった／本番、権限、個人情報、外部への通知に触れる／正常系で既存の動作に影響する不具合を見つけた／同じ失敗が2回続いた。加えて、悪化させてはいけない指標を1つ以上書く。

## plan.json（AIが変えてよい）

承認の後に変えたら `replan --reason` で理由を残す。`version` はコマンドが上げる。

```json
{
  "id": "video-format",
  "version": 1,
  "questions": [
    {"id": "d1", "q": "質問", "note": "判断材料", "options": ["推奨案（推奨）", "別案"]}
  ],
  "steps": [
    {"id": "g0", "row": 0, "who": "gate", "title": "契約に合意", "detail": "何を判断するか", "evidence": "合意の記録", "deps": []},
    {"id": "1-1", "row": 1, "who": "AI", "title": "作業名", "detail": "何をするか", "evidence": "完了を示すもの", "deps": ["g0"], "run": "session"}
  ],
  "sources": [["名前", "https://..."]]
}
```

- `row`：図の段。同じ段の作業は並べて表示する。1段は3つまで。
- `who`：`AI` / `人` / `gate`（責任者の確認）。
- `run`：AIの作業だけ。`local`（省略時。今の会話で行う）、`session`（手元の、作業専用の会話）、`cloud`（クラウドの会話）。
- `output`：`pr` か `report`。`session` と `cloud` は省略すると `pr`。`local` でPRを出すなら `pr` と書く（書かないとPRでは完了にできない）。`pr` の作業は、マージを確認して初めて完了になる。`report` はコードを変えない調査。
- `deps`：先に書いた作業だけを指定できる。PR確認中の作業の上には、続きを積める。
- `needs_merged`：`true` なら、依存先がすべてマージされるまで始めない。公開後の確認など。
- `reviews`：その作業だけのレビュー。契約の必須レビューの後ろに付き、順に `r1`、`r2` と呼ぶ。
  ```json
  "reviews": [
    {"by": "claude", "focus": ["やらないことに当たる変更がないか"]},
    {"by": "human", "who": "業務担当", "focus": ["判定が変わる問題は妥当か"]}
  ]
  ```

## 契約のないミッション（0.4以前）

`contract.json` がなければ従来どおり動く。`plan.json` に契約の項目も書き、変えるたびに再承認、停止は全体に効く。新しいミッションでは使わない。
