# agent-orchestrator

ロードマップ級の仕事をAIに任せ、人が要所で判断するためのClaude Codeプラグイン **mission** を開発するリポジトリです。

進め方はSKILLに任せ、守ることは台帳（`mission.py`）が機械的に確かめます。

```
/plugin marketplace add mastar3104/agent-orchestrator
/plugin install mission@agent-orchestrator
```

使い方は [plugins/mission/README.md](plugins/mission/README.md) を見てください。

## 構成

| 場所 | 中身 |
|---|---|
| `plugins/mission/skills/` | 計画と実行の進め方。柔軟に変えてよい |
| `plugins/mission/scripts/` | 台帳と条件の確認。変えるときは必ずテストを付ける |
| `plugins/mission/hooks/` | 未承認や停止中のpush、PR作成、AIによる承認を拒否する |
| `plugins/mission/assets/` | アーティファクトの画面 |
| `tests/` | 受け入れテスト。実際のClaude、Codex、GitHubは使わない |

## 開発

Python 3.9以上とgitだけで動きます。

```
python3 tests/run.py
claude --plugin-dir plugins/mission
```

## 以前のオーケストレーター

`claude -p` を起動するWeb UIとサーバーは廃止しました。最後の状態はタグ `legacy-ui-server` にあります。
