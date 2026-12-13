"""パックの受け入れの機能マップ（products/<名前>/acceptance/features/）の書式のテスト。

書式の正は products/acceptance-map.md。チェッカーは factory/lib/feature_map.py。
"""

import tempfile
import unittest
from pathlib import Path

from factory.lib import feature_map as F
from factory.tests.test_factory import WORKSPACE

GOOD = """# 項目を探す

MEMBER が項目番号で項目を探し、詳細を開ける。

## 中身

- `search-hit` 番号で 1 件出る

## 行き方（利用者の目線）

- メニューの「項目一覧」

## 動かし方

前提:

- ログイン済み

- **探す。** 番号を入れる。1 件出る

## 注意

- 完全一致
"""


class RealPacksTest(unittest.TestCase):
    def test_real_feature_maps_follow_the_format(self):
        dirs = sorted((WORKSPACE / "products").glob("*/acceptance/features"))
        self.assertTrue(dirs, "sample-product の機能マップがあるはず")
        for d in dirs:
            self.assertEqual(F.check_dir(d), [], d)


class CheckerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.d = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, text):
        (self.d / name).write_text(text)

    def test_good_map_passes(self):
        self.write("README.md", "- [項目を探す](./search.md) 番号で探す\n")
        self.write("search.md", GOOD)
        self.assertEqual(F.check_dir(self.d), [])

    def test_index_catches_missing_extra_duplicate_and_dead(self):
        self.write("README.md", "- [a](./search.md)\n- [a](./search.md)\n- [b](./gone.md)\n")
        self.write("search.md", GOOD)
        self.write("orphan.md", GOOD)
        errors = "\n".join(F.check_dir(self.d))
        self.assertIn("重複: search.md", errors)
        self.assertIn("切れたリンク: gone.md", errors)
        self.assertIn("索引に無い機能のファイル: orphan.md", errors)

    def test_feature_needs_sections_in_order_and_preconditions(self):
        self.write("README.md", "- [a](./search.md)\n")
        self.write("search.md", GOOD.replace("## 注意", "## 備考").replace("前提:", "条件:"))
        errors = "\n".join(F.check_dir(self.d))
        self.assertIn("H2 が", errors)
        self.assertIn("「前提:」", errors)

    def test_feature_needs_a_paragraph_under_the_title(self):
        self.write("README.md", "- [a](./search.md)\n")
        self.write("search.md", GOOD.replace("MEMBER が項目番号で項目を探し、詳細を開ける。\n", ""))
        self.assertIn("段落が無い", "\n".join(F.check_dir(self.d)))
