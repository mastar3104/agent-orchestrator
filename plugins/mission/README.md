# mission

ロードマップ級のミッションを、合意した計画に沿ってAIが進めるためのClaude Codeプラグイン。

| 部品 | 役割 |
|---|---|
| `mission-plan` | 調査、論点出し、作業の分解、合意用アーティファクトの作成 |
| `mission-run` | 実行、証拠の記録、進捗の反映、停止と質問 |
| `mission-reviewer` | 完了を記録する前の独立した確認（読み取り専用） |
| `hooks` | 未承認・停止中のpush、PR作成と、AIによるマージを拒否 |
| `scripts/mission.py` | 状態の記録、承認、HTMLの生成、クラウドの起動と報告の照合 |

## 入れ方

```
/plugin marketplace add mastar3104/agent-orchestrator
/plugin install mission@agent-orchestrator
```

## 役割分担

- HTML：計画と設計の可視化
- アーティファクトのデータベース：クラウドからの報告、責任者の回答、確認済みの進捗の写し
- `~/.claude/missions/<id>/`：計画、承認、進捗の正本

クラウドの「完了」は自己申告。PRとCIをGitHubで確認して初めて、記録が完了になる。

必要なもの：Python 3.9以上、git、claude.aiにログインしたClaude Code。クラウドを使う場合は、gh と、対象リポジトリへのClaudeのGitHub接続。記録は `~/.claude/missions/<id>/` に残る。

## 人が行う操作

AIのコマンド実行からは受け付けない。別のターミナルで実行する。パスは `check` が表示する。

```
python3 <path>/mission.py approve <id>              # 計画を承認
python3 <path>/mission.py approve <id> --gate g1    # 途中の確認を承認
python3 <path>/mission.py resume <id> --decision "判断の内容"
python3 <path>/mission.py close <id>                # 終了。hookの対象から外れる
```

## レビュー

計画の作業ごとに `reviews` でレビュアー（Claude、Codex、人）と観点を決める。結果は対象のコミットと観点に結びつき、どちらかが変わると無効になる。Codexは手元の `codex exec` を読み取り専用で使うため、Codex CLIのインストールとログインが必要。

```
python3 <path>/mission.py review-human <id> <作業> <レビュー>   # 人のレビューを記録
```

## 記録の守り方

- 書き込みは1プロセスずつ。書きかけの末尾は次の書き込みで `events.corrupt` に退避する。途中の行が壊れていれば止まる。
- クラウドの起動と指示は、送る前に予定を書く。結果が分からないまま落ちたときは、黙ってやり直さない。
- レビュー結果は、レビュアー、観点、対象のコミット、比較元、マージ先に結びつく。どれかが変わると無効になる。

## 限界

クラウドは自動モードで起動する。組織の設定で自動モードが無効の場合は、許可待ちで止まる。自動起動はmacOSとLinuxで使える（Windowsは手動で起動して登録する）。

Claudeによるレビューの結果は、ローカルのClaudeが受け取って記録する。独立性が重要な作業では、Codexか人のレビューも付ける。

このhookと承認の記録はクラウドのセッションには届かない。起動時の確認と、完了時のGitHubの確認で補う。停止の依頼は、すぐに届くとは限らない。

hookはコマンドの文字列とリポジトリの場所で判定するため、うっかりや先走りを防ぐもので、悪意ある回避を防ぐ境界ではない。最後の防御は、ブランチ保護、CODEOWNERS、クラウドのIAMに置く。
