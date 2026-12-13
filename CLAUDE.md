# 共通の作業規約

README.md、対象リポの規約、利用する skill と product pack を読む。
設計・実装・検証・承認を独立させ、状態の変更は factory/bin/job に任せる。
ゲート拒否の原因を修正し、job.json の直接編集やテスト弱体化で回避しない。
会社固有の情報をこの共有テンプレートへ書き戻さない。products/ は架空の例であり、設定値を実在環境と推定しない。
対象リポの接続設定は利用者のローカル環境で管理する。秘密をコードやログに残さない。

既定のモデルはオーケストレーター GPT-6 Sol、それ以外 GPT-6 Astra。
Claude からの `/factory run` は `python3 -m factory.orchestrate <job>` に引き継ぐ。
Claude 固有の frontmatter モデルは任意の Claude 実行用メタデータであり、指定モデルの代替として使わない。
Codex では AGENTS.md と factory/runtimes/codex.md の adapter を適用する。
