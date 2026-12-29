---
name: mission-plan
description: This skill should be used when the user hands over a roadmap-level goal and wants it planned before any work starts, e.g. "ミッションとして任せたい", "このロードマップ項目を進めて", "計画を作って合意してから進めたい", "ワークフローを図解して". It researches the goal, surfaces undecided points, breaks the work down, and publishes an HTML artifact for agreement. It does not implement anything.
---

# ミッションの計画

目的は、着手前に責任者と判断基準までそろえること。この段階ではコード、設定、データを変更しない。

`MISSION="python3 ${CLAUDE_PLUGIN_ROOT}/scripts/mission.py"` として使う。

## 1. 調べる

1. 依頼元（ロードマップ、PBI、議事録）を読み、目的、範囲、やらないこと、完了条件、期限を抜き出す。
2. 関連する予定と直近の議事録を探す。着手後に前提が変わる会議がないか確かめる。
3. 対象リポジトリの CLAUDE.md、rules、CODEOWNERS、既存スキル、関連コードを読む。
4. 次を必ず実物で確かめ、分からなければ「未確認」と書く。
   - 検証に使うデータがどの環境にあるか（開発 / 検証 / 本番）
   - 変更後のコードを、マージ前にその環境で動かせるか
   - 課題の事例が今も再現するか、対象システムが同じか
   - 依頼された機能が既に存在しないか
5. 書類の記載と実物が違えば、発見として記録する。

## 2. 論点を出す

責任者にしか決められないものだけを質問にする。推奨を先頭に置き、理由を添える。コードや資料で分かることは聞かない。典型は、優先順位の付け方、正解を決める人、範囲の境界、AIの担当の終わり、他者との合意の要否。

続けて、途中で起きそうな分岐を3〜5個挙げ、「自分ならこう判断する」と示してずれを確かめる。

## 3. 計画を書く

`~/.claude/missions/<id>/plan.json` に書く。形式は `references/plan-format.md`。

- 1つの作業は、証拠で完了を判定できる大きさにする。
- 最初の作業は計画への合意（gate）。設計が測定や調査の結果で変わるなら、その直後にも gate を置く。
- 人にしかできない作業（正解の確定、承認、現場での利用）は who を「人」にする。
- 変更案は、測る前なら「仮説」と書く。
- 作業ごとにレビュアーと観点を決め、`reviews` に書く。`codex` を使う案を出す前に、`codex login status` で使えるか確かめる。観点は、その作業で起きそうな失敗を「〜がないか」「〜を満たすか」の形で2〜5個にする。CLAUDE.md や既存のレビュールールにあることは書かない（毎回確認される）。内容の妥当性のように人しか判断できないものは `human` にし、担当者を書く。小さな作業に何重にもレビューを付けない。
- 実行場所を決める。実装、単体テスト、lint、レビュー対応のように、リポジトリだけで完結する作業は `"run": "cloud"`。クラウドのCLI、社内ネットワーク、検証や本番のデータ、手元の設定が要る作業と、数分で終わる作業は `local`（省略時）。クラウド同士で同じファイルを触る作業は、`deps` で順番を付ける。

設計は `~/.claude/missions/<id>/design.html` に、section 単位のHTML断片で書く。仕組みの図（インラインSVG）と、現状と変更案の比較表を入れる。図は変える箇所だけを `#ffd84a` で示す。スクリプトは入れない。

## 4. 見せて合意を取る

1. `$MISSION check <id>` で検証し、`$MISSION render <id>` でHTMLを作る。
2. 出力されたHTMLをアーティファクトとして非公開で作成する。データベースを `{"db": {"rules": [{"path": "", "read": "view", "write": "admin"}]}}` で宣言する。URLを `$MISSION page <id> --url <URL>` で登録する。
3. `mission-run` の「進捗を反映する」に従い、`state/current` を書く。
4. 質問と、調査で見つけた前提の違いだけをチャットで伝える。
5. 回答は、チャットか、データベースの `answers/plan-v<版>` で届く。後者は `fp` が今の計画（`$MISSION sync` の `fp`）と同じときだけ使う。観点の修正は `answers/reviews-v<版>` で届くので、同じく `fp` を確かめて `focus` に反映する。空にされた観点があれば、レビューを外す意図か確認する。回答を計画に反映し、`version` を上げて、同じURLを更新する。決まった質問は `questions` から消し、結果を log に残す。
6. 合意したら、ページからの回答だけでは承認とみなさず、`check` が表示する承認コマンドを責任者に伝えて待つ。自分では実行しない（hookが拒否する）。

承認が記録されたら `mission-run` に進む。
