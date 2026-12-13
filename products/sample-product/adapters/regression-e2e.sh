#!/bin/sh
# 回帰の E2E（bugfix）: env アダプタで起動したローカルの画面に対して、sample-product-playwright のシナリオを流す。
# factory/bin/gate <job> --regression が呼ぶ。
#
# 使い方: regression-e2e.sh <env.md> <出力先> <シナリオ>...
#   env.md:   受け入れテストの画面（`- <リポ>: <URL>` の行）。job env up が書く
#   出力先:   結果（results.json）を置くディレクトリ
#   シナリオ: sample-product-playwright のルートからの spec のパス（plan の「## 回帰の範囲」の E2E:）
# 前提（人が用意する。無ければ exit 2）:
#   - repos/playwright（sample-product-playwright）が clone 済みで npm ci 済み
#   - repos/playwright/.env.factory.template: ローカルの画面に向けた .env。画面の URL は {{backend}}・{{web-console}}・
#     {{web-app}} と書く（流すたびに env.md の URL で置き換え、.env.factory-<pid> にして TEST_ENV で読ませる）
#   - シナリオが使うテスト専用のアカウント・データが、ローカルの開発 DB にある
# 出力: 落ちたシナリオを stdout に `failed=<シナリオ>` で 1 行ずつ。落ちたものは 1 回だけ流し直す（--retries=1）
# 終了コード: 0 = 全部通った / 1 = 落ちたシナリオがある / 2 = 前提が無い・使い方の誤り
set -eu

if [ $# -lt 3 ]; then
  echo "使い方: regression-e2e.sh <env.md> <出力先> <シナリオ>..." >&2
  exit 2
fi
env_md=$1
out=$2
shift 2

ws=$(cd "$(dirname "$0")/../../.." && pwd)
e2e=${FACTORY_E2E_DIR:-$ws/repos/playwright}
template=$e2e/.env.factory.template

[ -d "$e2e" ] || { echo "sample-product-playwright が無い: ${e2e}（人に clone してもらう）" >&2; exit 2; }
[ -d "$e2e/node_modules" ] || { echo "$e2e で npm ci が済んでいない" >&2; exit 2; }
[ -f "$template" ] || { echo "$template が無い（ローカルの画面に向けた .env のひな形。人に用意してもらう）" >&2; exit 2; }
[ -f "$env_md" ] || { echo "env.md が無い: $env_md" >&2; exit 2; }
for s in "$@"; do
  [ -e "$e2e/$s" ] || { echo "シナリオが無い: $s" >&2; exit 2; }
done

mkdir -p "$out"
name=factory-$$
envfile=$e2e/.env.$name
trap 'rm -f "$envfile"' EXIT INT TERM

# env.md の `- <リポ>: <URL>` で、ひな形の {{<リポ>}} を置き換える
python3 - "$env_md" "$template" "$envfile" <<'PY'
import re, sys
env_md, template, out = sys.argv[1:]
urls = dict(re.findall(r"^- ([\w-]+): (https?://\S+)$", open(env_md).read(), re.M))
text = open(template).read()
for repo, url in urls.items():
    text = text.replace("{{" + repo + "}}", url)
left = sorted(set(re.findall(r"\{\{([\w-]+)\}\}", text)))
if left:
    sys.exit(f"env.md に URL が無いリポ: {', '.join(left)}（ひな形の {{{{...}}}} が残る）")
open(out, "w").write(text)
PY

status=0
(
  cd "$e2e"
  TEST_ENV=$name PLAYWRIGHT_JSON_OUTPUT_NAME=$out/results.json \
    npx playwright test "$@" --retries=1 --reporter=list,json
) || status=$?

if [ -f "$out/results.json" ]; then
  # 流し直しても落ちた spec のファイル
  python3 - "$out/results.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
failed = set()
def walk(suite):
    for spec in suite.get("specs", []):
        for test in spec.get("tests", []):
            if test.get("status") in ("unexpected",):
                failed.add(spec.get("file") or suite.get("file"))
    for child in suite.get("suites", []):
        walk(child)
for suite in data.get("suites", []):
    walk(suite)
for f in sorted(x for x in failed if x):
    print(f"failed={f}")
PY
fi

[ "$status" -eq 0 ] && exit 0
exit 1
