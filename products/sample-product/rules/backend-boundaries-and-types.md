---
applies_to: {role: [be], stage: [build, review]}
---
# backend: 検証は境界で一度、中は型を信じる

新しく書くコードに当てる。入力の形は serializer、業務ルールはエンティティのファクトリで確かめる、はリポの `docs/architecture/onion/`（ここに写さない）。例のパスは sample-product-backend のもので、sample-secondary に無ければ同じ書き方の既存コードを探す。その上で:

- 外から来るデータ（外部連携の応答・CSV・Webhook・設定・環境変数）は、受け取った所でドメインの型（dataclass・値オブジェクト・Enum）に変えてから渡す。`dict` や生の文字列のまま usecase・domain の奥へ流さない
- 境界を越えた後は、型が言っていることを確かめ直さない。Optional でない値の None チェック、serializer で済んだ検証を usecase・domain で繰り返さない
- 同じ型（`int`・`str`・`Decimal`）で意味の違う値（税込と税抜・日数と月数・別のモデルの id）を取り違えやすい所では、値オブジェクトにする。置き場所と書き方は既存の `domain/value_objects/`（例: `apps/customers/domain/value_objects/cancel_prohibit_period.py`）にならい、新しい流儀（`NewType` の多用など）は持ち込まない
- Enum の全部の値で場合分けするときは、`match` と `case _: assert_never(x)` で書き、値を足したら型チェックで漏れが分かるようにする（例: `apps/coupon/infrastructure/shared/member_coupon_converter.py`）
- 業務の判断は、Django・DRF に依存しない関数・メソッド（domain）に置き、view・usecase は呼ぶだけにする

理由: 検証が中に散らばると、どこで何が保証されたかが読めず、同じ確認の重複と漏れが同時に起きる。
