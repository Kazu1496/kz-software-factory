#!/bin/sh
# web-support（CRM の FE）のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# CI（.github/workflows/ci.yml）と同じ 4 つ（lint・type-check・test:ci・build）を、.node-version の Node で流す。
# 単体テストの絞り込みはまだ無い（vitest を全部流す）。
#
# 使い方: web-support.sh <起点> <未使用> [<テスト>...（使わない）]
# 環境変数（bin/gate が渡す）:
#   FACTORY_SKIP_LINT=1   lint・type-check を飛ばしてテストとビルドだけ
#   FACTORY_KNOWN_FAILURES 既知の失敗として通すテスト（改行区切り。describe とテストの名前を . でつないだもの。
#                          例 useNotificationForm.初期化.dateRangeErrorの初期値がnullであること）。
#                          job known-failure が受けるのは \w と . だけの名前なので、空白や記号を含むテストは既知にできない
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu

# .node-version の Node に切り替える（手元の Node が違うと npm が esbuild 等の install script を止める）。
# nvm が無い・その版に切り替えられないときは、今の Node のまま流し、版の違いを出しておく。
want=$(cat .node-version 2>/dev/null || true)
if [ -n "$want" ] && [ -s "$HOME/.nvm/nvm.sh" ]; then
  # shellcheck disable=SC1091
  . "$HOME/.nvm/nvm.sh" >/dev/null
  nvm install "$want" >/dev/null 2>&1 || true
  nvm use "$want" >/dev/null || echo "警告: Node $want に切り替えられない（今の Node のまま流す）" >&2
fi
echo "node $(node -v)（.node-version: ${want:-なし}）"

sh "$(dirname "$0")/node-modules.sh" .

status=0
if [ "${FACTORY_SKIP_LINT:-}" != 1 ]; then
  echo "\$ npm run lint"
  npm run lint || status=1
  echo "\$ npm run type-check"
  npm run type-check || status=1
fi
# テストを流す。落ちたテストがすべて FACTORY_KNOWN_FAILURES に入っていれば通す
# （ファイルの読み込みの失敗・テストの外の Unhandled Error など、テストに結び付かない失敗は既知にできない）
echo "\$ npm run test:ci"
results=$(mktemp)
# パイプの終了コードは tee のものになるので、テストの終了コードはファイルで受け取る
{ npm run test:ci -- --reporter=default --reporter=json --outputFile="$results" 2>&1 \
    && echo 0 >"$results.rc" || echo $? >"$results.rc"; } | tee "$results.log"
if [ "$(cat "$results.rc")" = 0 ]; then
  :
elif [ -z "${FACTORY_KNOWN_FAILURES:-}" ]; then
  status=1
elif grep -q -E "Unhandled (Error|Rejection)" "$results.log"; then
  echo "既知でない失敗: テストの外の Unhandled Error"
  status=1
else
  unknown=$(node -e '
    const r = JSON.parse(require("fs").readFileSync(process.argv[1], "utf8"))
    const known = new Set(process.env.FACTORY_KNOWN_FAILURES.split("\n").filter(Boolean))
    const out = []
    for (const f of r.testResults) {
      const failed = f.assertionResults.filter(a => a.status === "failed")
      if (f.status === "failed" && failed.length === 0) out.push(`${f.name}（テストに結び付かない失敗）`)
      for (const a of failed) {
        const name = [...a.ancestorTitles, a.title].join(".")
        if (!known.has(name)) out.push(name)
      }
    }
    console.log(out.join("\n"))
  ' "$results") || unknown="（結果の JSON を読めない）"
  if [ -n "$unknown" ]; then
    echo "既知でない失敗: $(printf '%s\n' "$unknown" | tr '\n' ' ')"
    status=1
  else
    echo "既知の失敗のみ（FACTORY_KNOWN_FAILURES）"
  fi
fi
rm -f "$results" "$results.rc" "$results.log"
echo "\$ npm run build"
npm run build || status=1
exit $status
