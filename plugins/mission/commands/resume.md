---
description: 止まった作業を、判断を伝えて再開する（人だけ）
argument-hint: "<id> [停止の番号] <判断の内容>"
disable-model-invocation: true
---

責任者が、ミッションの再開を入力した（引数: $ARGUMENTS）。記録はhookが済ませている。自分では記録しない。

`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/mission.py" status <id>` で記録されたことを確かめる。記録されていなければ、そのことだけを伝えて止まる。記録されていれば短く伝え、`mission-run` の手順で続きを進める。
