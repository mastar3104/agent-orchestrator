# 開発ガイド

`plugins/mission` にClaude Codeプラグインが1つあります。概要は README.md を見てください。

## 決まり

- **守らせたいことは、SKILLの文章ではなく `scripts/` で確かめ、テストを付ける。** SKILLは進め方だけを書く。
- 人だけの操作（approve、resume、close、confirm、review-human）を、AIのコマンド実行から通るようにしない。hookとTTYの確認を緩めない。
- 台帳（`events.jsonl`）は追記だけ。書くのは `emit` だけで、状態は毎回イベントから導く。イベントの意味は変えず、新しい種類を足す。
- 外部への送信は、送る前に予定を書く。結果が分からないときは、黙ってやり直さない。
- `contract.json` のない古いミッションも、そのまま読めるようにする。
- `mission.py` はPython 3.9の標準ライブラリだけで動かす。
- 公開リポジトリなので、社内の名前、パス、実案件の内容を書かない。テストの例も一般的な名前にする。

## 確認

```
python3 tests/run.py
claude plugin validate plugins/mission
```

テストは一時フォルダを `MISSION_HOME` にする。`~/.claude/missions` には触れない。
