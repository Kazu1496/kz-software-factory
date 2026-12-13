#!/bin/sh
# sample-secondary-backend のタスクのチェック。sample-product-backend と同じ（flake8・basedpyright・絞ったテスト）。
exec sh "$(dirname "$0")/../../sample-product/checks/backend.sh" "$@"
