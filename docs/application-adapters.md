# アプリケーション固有の接続設定

Factoryの状態機械・ゲート・ダッシュボードは共通です。元の会社の製品スキーマ、
実データ、認証テーブル、画面の業務データは配布しません。利用先のproduct packで
接続設定を用意してください。外部アプリに接続した検証とFactory自身の回帰テストは別です。

- ログインリンク発行と認証方式切替: `scripts/e2e/README.md` のprovider契約を実装。
  FactoryのローカルDB制限、E2Eアカウント制限、トークン非表示は維持します。
- Django設定: `FACTORY_DJANGO_BASE_SETTINGS` で基底設定モジュールを指定。
  既定の `sample_app.settings` は架空の配置例です。
- 銀行/支店モック: `FACTORY_BANKS_TSV` と `FACTORY_BRANCHES_TSV` に架空のテスト用TSVを指定。
  列定義は `scripts/dev/py/bank_master_server.py` にあります。指定しないと空のモックで起動。
  利用先のDBからのエクスポートは、利用先が所有するスキーマで実装してください。
- Angularプロトタイプ: `FACTORY_ANGULAR_PROJECT` で対象プロジェクトを選択。
  未指定時はdefaultProjectまたは最初のプロジェクトを利用します。
- Axiosプロトタイプ: `FACTORY_AXIOS_FILE`（既定 `src/lib/http.ts`）と
  `FACTORY_AXIOS_CLIENT`（既定 `httpClient`）で挿入先を指定。
- 同梱のモックAPIと操作マニュアルは架空のTODO例です。利用先のパス・レスポンス型・
  セレクターに合わせて置き換えます。実製品の互換APIではありません。

元の会社への接続先や認証情報をテンプレートへ戻す必要はありません。
