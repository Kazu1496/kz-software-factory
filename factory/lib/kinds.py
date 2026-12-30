"""タスク種別（feature / bugfix / refactor）と道（standard / light）のプロファイル。job と gate が同じものを読む。

設計: notes/harness/design-docs/factory/task-kinds.md
"""

import json
import os
from pathlib import Path

CONFIG = json.loads(Path(os.environ.get("FACTORY_CONFIG") or Path(__file__).resolve().parents[1] / "config.json").read_text())

KINDS = ("feature", "bugfix", "refactor")
LANES = ("standard", "light")  # 道（plan の「## 道」）。light の条件と戻り方は task-kinds.md「軽い道」
# 種別のプロファイルの既定（= feature。今までの振る舞い）。config.json の kinds.<種別>、パックの kinds.<種別> の順に上書きする
KIND_DEFAULTS = {
    "required_sections": [],     # 設計ゲートで plan に要る節
    "ac_required": True,         # 「## 受け入れ条件」の AC とタスクへの割り当てが要るか
    "red_first": True,           # False なら、パックのリポの red_first を切る（True はパックのまま）
    "trace_ac": True,            # 同上（trace_ac）
    "freeze_tests": False,       # 既存のテストの変更・削除を gate が FAIL にする（build.md の「## テストの変更」に理由があるものは通す）
    "baseline": None,            # 起点との比較。red: 再現テストが本番コードの前に落ちる / green: 起点でも同じテストが通る
    "test_scope": {"task": "related", "integration": "related"},  # checks に渡すテストの範囲（related / importers / affected / full）
    "drop_reviewers": [],        # ルーティングから外すレビュアー
    "add_reviewers": {},         # 影響面に関わらず足すレビュアーとモデル（{"comments": "sonnet"}。モデルを null にすると外す）
    "accept": "full",            # 受け入れテスト。full: 実装を見ない観点で全 AC / repro: 画面で再現する不具合だけ、再現手順と周り / none
    "regression_e2e": False,     # 「## 回帰の範囲」の E2E のシナリオを流す（パックに regression-e2e アダプタがあるとき）
    "screenshots": True,         # 画面を変えた PR に載せる前後のスクリーンショットを撮る（rules/pr-screenshots.md）
    "approver": "always",        # always / high（リスク high のときだけ）/ never
    "max_rounds": None,          # 周回の上限（None は config.json の max_rounds）
    "review_page": True,         # human-review で PR のレビュー画面を組み立てる
    "fix_confidence": None,      # この確度以上の指摘があるときだけ、コードのレビューの CHANGES で作り直す（None は CHANGES なら必ず）
}


def kind_profile(kind, prod=None, lane=None):
    """既定（feature）に、config.json の kinds.<種別>、パックの product.json の kinds.<種別>、config.json の lanes.<道> を重ねたもの。"""
    out = json.loads(json.dumps(KIND_DEFAULTS))
    for layer in (CONFIG.get("kinds", {}).get(kind, {}), (prod.data.get("kinds", {}) if prod else {}).get(kind, {}),
                  CONFIG.get("lanes", {}).get(lane or "standard", {})):
        for k, v in layer.items():
            if k.startswith("_"):
                continue
            out[k] = {**out[k], **v} if isinstance(out.get(k), dict) and isinstance(v, dict) else v
    return out


def of_job(job, prod=None):
    return kind_profile(job.get("kind") or "feature", prod, job.get("lane"))
