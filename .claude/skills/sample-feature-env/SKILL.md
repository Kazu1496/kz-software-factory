---
name: sample-feature-env
description: sample-product（と同じ仕組みの sample-secondary）の案件の feature 環境を立てて、QA に渡すまでを回す。案件に紐づく PR（backend・Console・web-app）を特定し、決まりに沿って feature 環境のラベルを付け、環境が立ち上がるまで見張り、テストチケットの担当者（QA）にテストチケットのコメントで URL を伝える。factory の job では、パックの before-done でテストチケットのあとに設計セッションが呼び、環境が立つところまで回す。「feature 環境を構築して」「feature 環境を立てて QA に渡して」「sample-feature-env」と言われたとき、または /sample-feature-env で呼ばれたときに使用。
---

# sample-feature-env — feature 環境を立てて QA に渡す

```
1 PR を特定する        案件 → backend・Console・web-app の PR（読むだけ）
2 ラベルを決めて付ける  scripts/feature-env/plan.py の出力を見せ、OK のあと付ける
3 見張る               ワークフローの完了と、URL が応答するまで
4 QA に渡す            テストチケットに、担当者へのメンション付きでコメント
```

引数（$ARGUMENTS）は案件のキーか URL、または factory の job 名（`<チケット>/<slug>`）。無ければ人に聞く。仕組みの詳細とハマりどころは `notes/sample-product/architecture/feature-env-dedicated-db.md`。

## factory の job から呼ばれたとき（before-done）

パック（`products/sample-product/product.json`・`products/sample-secondary/product.json` の `steps`）の before-done で、テストチケット（`sample-test-ticket`）のあとに回す。`job watch` が `REVIEW-OK（before-done: feature 環境）` で知らせたら、設計セッションが人に聞かずに回し始める。**環境が立つところまで**で止め、4（QA に渡す）はしない。

- **始めたら**: `factory/bin/job step <job> before-done start --skill sample-feature-env`（テストチケットを済ませる前は拒否される）
- **キー**: job の `job.json`（`<design_docs>/<チケット>/works/<slug>/job/job.json`）の各タスクの `tickets` の「案件」（無ければ job のチケット）。sample-secondary の job はスクリプトに `--product sample-secondary` を付ける
- **2 のラベル**: 🔴 設計と PR レビューを通った job なので、スクリプトの注意に「人に聞く」が無ければ **人の OK を待たずに付ける**。「人に聞く」があれば、その点だけを人に聞き（PushNotification が使えれば送る）、`running` のまま待つ。手動起動のコマンドが出ていれば、backend のデプロイのあとに流す
- **3 の見張り**: URL が応答するまで。web-app の Basic 認証の向こうは確かめられないので、要約に「web-app のページは未確認」と書く
- **終わったら**: 立った URL を要約にして記録する。記録が無いと `job advance <job> done` が拒否する

```bash
factory/bin/job step <job> before-done done --skill sample-feature-env <<'END'
<案件>: API・Console・web-app が応答（web-app のページは未確認）。手動起動: Console（422）
END
```

- **飛ばすとき**（人が「この案件は feature 環境が要らない」と決めた等）: `factory/bin/job step <job> before-done skip --skill sample-feature-env` に理由を stdin で渡す。自分の判断で飛ばさない
- QA への連携（4）は、人に頼まれたら `/sample-feature-env <案件>` の 4 だけを回す

## sample-secondary の違い

仕組みは SAMPLE と同じ（リポを履歴ごとフォークしたもの）。違いはスクリプトの `--product sample-secondary` が持つ。

- リポは `sample-secondary-backend`・`sample-secondary-web-console`・`sample-secondary-web-secondary`。ブランチは `feature/DEMO-XXX`、PR は develop に向ける
- URL は `https://<p>-{api,mgt,cus}.dev-feat.sample-secondary.example.com`（`<p>` はチケットの小文字）
- `in stg` のラベルと専用 DB の仕組みが無い。develop 以外に向いた PR と、マイグレーションのある PR には、スクリプトが「人に聞く」を出す

## 1. PR を特定する

| 確かめること | 見るところ |
|---|---|
| 案件・テストチケット・サブタスク | `getJiraIssue`（`issuelinks`。種類「テスト」の covered by がテストチケット、その `assignee` が QA。サブタスクのキーは 2 でスクリプトに一緒に渡す） |
| PR とその状態 | 2 のスクリプトが、3 つのリポ（backend・web-console・web-app）からキーで探し、ブランチ名・ベース・コンフリクトを確かめる |

## 2. ラベルを決めて付ける

🔴 **ラベルは自分で選ばず、`scripts/feature-env/plan.py [--product sample-secondary] <案件キー> [サブタスクのキー ...]` の出力で決める**。手で選んで、autoStart・FE の PR に付けること・in stg・Console を、人に繰り返し直された。決まりを変えるときは、このスクリプトとテスト（`factory/tests/test_feature_env_plan.py`）を変える。

- スクリプトは読むだけで、ラベルは付けない。出す表（リポ・PR・ラベル・付いているか）と注意・URL・手動起動のコマンドをそのまま人に見せ、OK をもらってから（factory の job は上の「factory の job から呼ばれたとき」） `gh pr edit <番号> -R example/<repo> --add-label "<ラベル>"` で付ける
- 出力のうち次のものは、スクリプトでは決められない。人に聞く
  - 注意に「人に聞く」とあるもの（master 向けの専用 DB の複製元、ベースを辿れない PR、環境を作れる PR が複数あるとき）
  - 落ちにくい `-ha` 版にするか（頼まれたときだけ。`[feature] backend-ha` / `[feature] backend-ha in stg`）
- 専用 DB の注意が出たら、接続先を切り替える一時コミットと migrate は notes の手順に従う。一時コミットは PR のブランチへの push なので、人に確かめてから
- 表に「外す（先に）」があれば先に外し、環境の削除の run が終わってから FE の PR に付ける
- 付ける順: backend のラベル → 少し置いて FE のラベル。複数の案件の `[feature] console` を同時に付けると、後発に取り消されて 1 つしか立たない
- `[feature] backend-non-auto-deleted` は付けない（頼まれたときだけ）。環境のラベルは毎晩 21 時・24 時に自動で外れる

## 3. 見張る

`run_in_background` で、ワークフローが終わるまで待つ（ポーリングを何度も手で回さない）。

```bash
until [ -z "$(gh run list -R example/<repo> --branch <ブランチ> --limit 10 --json status --jq '.[]|select(.status!="completed")|.status')" ]; do sleep 30; done
gh run list -R example/<repo> --branch <ブランチ> --limit 10 --json workflowName,conclusion,event,createdAt --jq '.[]|select(.conclusion!="skipped")'
```

| 見るワークフロー | リポ |
|---|---|
| Deployment feature environments・Deployment frontend feature environments・Create DB from dev | backend |
| Deploy feature environment（`deploy_feature_environments.yml`） | web-console |
| Deploy feature environment（`deploy-feature.yaml`） | web-app |

FE の run は `--branch` で絞らない（backend の PR から起動した run は、FE に同じ名前のブランチが無いとベースのブランチを ref にする）。`--workflow <ファイル名>` で絞り、ラベルを付けた時刻より後の run を見る

ワークフローが成功でも、立ったとは限らない。URL が応答するかを確かめる（`<p>` = チケットの小文字。macOS が前の失敗を覚えていることがあるので `--resolve` で引く）。

```bash
h=<p>-api.feat.example.com; ip=$(dig +short $h | tail -1)
curl -s -o /dev/null -w '%{http_code}' --resolve $h:443:$ip https://$h/health/   # 200 で OK
```

| URL | 立った目安 |
|---|---|
| `https://<p>-api.feat.example.com/health/` | 200 |
| `https://<p>-mgt.feat.example.com/` | 200 |
| `https://<p>-cus.feat.example.com/` | 401（Basic 認証）か 200。ただしワークフローは Amplify にブランチを作るだけで、ビルドは別に走る。401 はビルドの前でも返りうるので、QA に渡す前に、人にブラウザで Basic 認証を通してページが出るかを確かめてもらう（内蔵ブラウザなら browser-basic-auth スキル） |

- 専用 DB は作成に 15〜40 分かかる。ホスト名が引けて Slack の #dev_sample_feature に「New DB has been created!」が来てから migrate
- 失敗したら Datadog のログ `env:feat feature_name:<p>` を見る。直らなければ人に伝える
- ラベルで動かないとき（コンフリクト等）の手動起動:
  - web-app: `gh workflow run deploy-feature.yaml -R example/sample-product-web-app --ref <ブランチ> -f backend-branch=<backend のブランチ> -f action=deploy -f actor=<PR の作者>`
  - Console: `gh workflow run deploy_feature_environments.yml -R example/sample-product-web-console --ref <ブランチ> -f backend-branch=<backend のブランチ> -f action=deploy -f actor=<PR の作者>`

## 4. QA に渡す

テストチケットにコメントする。宛先はテストチケットの担当者（`assignee`）。担当者が空なら人に聞く。

```
@{QA担当者}
feature環境が整いました。テストをお願いします。

Console: https://<p>-mgt.feat.example.com
CustomerPC: https://<p>-cus.feat.example.com
API: https://<p>-api.feat.example.com

補足：
{あれば記載}
```

- 立たなかった画面の行は書かない（ふつうは 3 つとも書く。FE だけの案件は API の行を消す）
- 補足には、QA が知っておくこと（専用 DB で動いている・コンフリクトのため手動で立てた・毎晩 21 時にラベルが外れるので翌朝は backend・FE のラベルだけ付け直す（DB のラベルは外さない）等）を短く。無ければ「補足：」ごと消す
- メンションは `addOrEditJiraIssueComment` を `contentFormat: html` で送り、`<span data-type="mention" data-user-id="<担当者の accountId>">@<名前></span>` と書く（担当者の accountId は `getJiraIssue` の `assignee`。2000-01-01 TASK-219 で通った）
- 文面の確認は要らない（ユーザーの指示。2000-01-01）。投稿したら、文面とコメントの場所を報告する

## やらないこと

- 人の OK なしにラベルを付ける（factory の job で「人に聞く」が無いときは除く）・ブランチを作る・PR のブランチに push する
- `[feature] backend-non-auto-deleted` を頼まれずに付ける
- Slack に投稿する（QA への連携はテストチケットのコメント）
