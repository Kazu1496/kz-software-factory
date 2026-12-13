#!/bin/sh
# sample-secondary-web-console のタスクのチェック。sample-product-web-console と同じ（ConsoleApp/ で lint と型）。
exec sh "$(dirname "$0")/../../sample-product/checks/web-console.sh" "$@"
