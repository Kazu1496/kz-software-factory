#!/bin/sh
# sample-secondary-web-console のタスクのチェック。sample-product-web-console と同じ（Management/ で lint・型・絞ったテスト）。
exec sh "$(dirname "$0")/../../sample-product/checks/web-console.sh" "$@"
