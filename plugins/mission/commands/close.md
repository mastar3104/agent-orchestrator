---
description: ミッションを終了する（人だけ）
argument-hint: "<id> 終了"
disable-model-invocation: true
---

責任者が、ミッションの終了を入力した（引数: $ARGUMENTS）。記録はhookが済ませている。自分では記録しない。

`python3 "${CLAUDE_PLUGIN_ROOT}/scripts/mission.py" status <id>` で記録されたことを確かめる。記録されていなければ、そのことだけを伝えて止まる。記録されていれば短く伝え、終わりにする。
