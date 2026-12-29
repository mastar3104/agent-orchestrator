---
description: たまった判断と「直さない」をまとめて了承する（人だけ）
argument-hint: "<id> <番号>"
disable-model-invocation: true
---

責任者が、ミッションの了承を入力した（引数: $ARGUMENTS）。記録はhookが済ませている。自分では記録しない。

`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/mission.py" status <id>` で記録されたことを確かめる。記録されていなければ、そのことだけを伝えて止まる。記録されていれば短く伝え、`mission-run` の手順で続きを進める。
