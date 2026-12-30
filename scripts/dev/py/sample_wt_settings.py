"""worktree ごとに BE を並行起動するときの Django 設定（sample-product-backend のリポには置かない）。

`scripts/dev/wt.sh` が DJANGO_SETTINGS_MODULE=sample_wt_settings で runserver に渡す。
リポの設定をそのまま読み、ローカルの CORS / CSRF の許可に worktree 用の FE ポート（14200〜 / 14400〜）を足すだけ。
sample-secondary-backend も FACTORY_DJANGO_BASE_SETTINGS で設定する (sample-secondary の FE は 14300〜 / 14500〜)。
DB・Redis の切り替えは環境変数（DB_NAME / REDIS_LOCATION / CELERY_BROKER_URL）で行う。DB は接続の使い回し（CONN_MAX_AGE）だけ 0 にする（末尾）。
"""
import importlib as _importlib
import os as _os
_base = _importlib.import_module(_os.environ.get('FACTORY_DJANGO_BASE_SETTINGS', 'sample_app.settings'))
globals().update({key: getattr(_base, key) for key in dir(_base) if key.isupper()})

_WT_ORIGINS = [
    f"http://localhost:{port}"
    for base in (14200, 14300, 14400, 14500)
    for port in range(base + 1, base + 100)
]

CORS_ALLOWED_ORIGINS = list(getattr(_base, "CORS_ALLOWED_ORIGINS", [])) + _WT_ORIGINS
CSRF_TRUSTED_ORIGINS = list(getattr(_base, "CSRF_TRUSTED_ORIGINS", [])) + _WT_ORIGINS

# worktreeごとの開発サーバーでは永続DB接続を無効にする。
for _db in DATABASES.values():  # noqa: F405
    _db["CONN_MAX_AGE"] = 0

# 架空のサンプル設定。利用先のクライアントに合わせて設定名を対応付ける。
import os as _os

if _os.environ.get("SAMPLE_WT_BANK_MASTER_URL"):
    BANK_MASTER_API_CLIENT_TYPE = "real"
    BANK_MASTER_API_BASE_URL = _os.environ["SAMPLE_WT_BANK_MASTER_URL"]
