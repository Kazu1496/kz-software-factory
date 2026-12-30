#!/bin/sh
# sample-secondary-backend のタスクのチェック。sample-product-backend と同じ（lint・型・絞ったテスト）。
exec sh "$(dirname "$0")/../../sample-product/checks/backend.sh" "$@"
