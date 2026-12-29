# agent-orchestrator

ロードマップ級の仕事をAIに任せ、人が要所で判断するためのClaude Codeプラグイン **mission** を開発するリポジトリです。

- 人が承認するのは**契約**（目的、範囲、判断の規則）と**マージ**。作業の分け方と設計は、AIが理由を残して変えます。
- 取り消せる判断は、AIが進めて判断カードに残し、人がマージの前にまとめて確かめます。
- PRのコメントやCIの失敗は、同じ作業の会話に戻し、マージまで追います。

進め方はSKILLに任せ、守ることは `scripts/` の台帳が機械的に確かめます。

```
/plugin marketplace add mastar3104/agent-orchestrator
/plugin install mission@agent-orchestrator
```

「ミッションとして任せたい」で計画が始まり、「ミッションを進めて」で実行と再開ができます。詳しい使い方と限界は [plugins/mission/README.md](plugins/mission/README.md) を見てください。

## 構成

| 場所 | 中身 |
|---|---|
| `plugins/mission/skills/` | 計画と実行の進め方。柔軟に変えてよい |
| `plugins/mission/scripts/mission.py` | 台帳、承認、レビュー、クラウド起動、hook |
| `plugins/mission/scripts/flow.py` | 契約、計画の変更、判断、指摘、PRの追跡、会話の再開 |
| `plugins/mission/hooks/` | 未承認や停止中のpush、PR作成、AIによる承認とマージを拒否する |
| `plugins/mission/assets/` | アーティファクトの画面 |
| `tests/` | 受け入れテスト。実際のClaude、Codex、GitHubは使わない |

## 開発

テストはPython 3.9以上とgitだけで動きます。`scripts/` を変えるときは、必ずテストを付けてください。

```
python3 tests/run.py
claude --plugin-dir plugins/mission
```

## 以前のオーケストレーター

`claude -p` を起動するWeb UIとサーバーは廃止しました。最後の状態はタグ `legacy-ui-server` にあります。
