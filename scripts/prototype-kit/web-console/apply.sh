#!/bin/sh
# Console（web-console）のプロトタイプ用 worktree に、BE なしで起動するモックの土台を当てる。
# チームのリポには入れない前提（proto/ ブランチで使い捨て）。
#
# 使い方: scripts/prototype-kit/web-console/apply.sh <web-console の worktree>
# 起動:   cd <worktree>/ConsoleApp && npx ng serve -c mock
#
# 終了コード: 0 = 当てた（すでに当たっていた場合も 0）/ 2 = 引数・環境エラー
set -eu

if [ $# -ne 1 ]; then
  echo "usage: $0 <web-console worktree>" >&2
  exit 2
fi
here=$(cd "$(dirname "$0")" && pwd)
app="$1/ConsoleApp"
if [ ! -f "$app/angular.json" ] || [ ! -f "$app/src/main.ts" ]; then
  echo "web-console の worktree ではありません（ConsoleApp/angular.json が無い）: $1" >&2
  exit 2
fi
branch=$(git -C "$1" branch --show-current)
case "$branch" in
  proto/*) ;;
  *) echo "proto/ ブランチ以外には当てない（モックの土台をチームのブランチに混ぜないため）: $branch" >&2; exit 2 ;;
esac

# 1. モックのファイル一式
cp -R "$here/files/src/mock" "$app/src/"

# 2. main.ts: mockProviders を HTTP_INTERCEPTORS の先頭に入れる（モックが最初に応答を返すように）
node - "$app/src/main.ts" <<'EOF'
const fs = require('fs');
const file = process.argv[2];
let s = fs.readFileSync(file, 'utf8');
if (s.includes('mockProviders')) process.exit(0);
const importAnchor = "import { AppComponent } from './app/app.component';";
const providerAnchor = '    { provide: HTTP_INTERCEPTORS, useClass: AppHttpInterceptor, multi: true },';
if (!s.includes(importAnchor) || !s.includes(providerAnchor)) {
  console.error('main.ts の書き換え位置が見つからない（main.ts が変わった可能性）');
  process.exit(2);
}
s = s.replace(importAnchor, `${importAnchor}\nimport { mockProviders } from './mock/mock-providers';`);
s = s.replace(providerAnchor, `    ...mockProviders,\n${providerAnchor}`);
fs.writeFileSync(file, s);
EOF

# 3. angular.json: build と serve に mock 構成を足す
node - "$app/angular.json" <<'EOF'
const fs = require('fs');
const file = process.argv[2];
const json = JSON.parse(fs.readFileSync(file, 'utf8'));
const projectName = process.env.FACTORY_ANGULAR_PROJECT || json.defaultProject || Object.keys(json.projects || {})[0];
const project = json.projects[projectName];
if (!project) {
  console.error('Angularプロジェクトが無い。FACTORY_ANGULAR_PROJECTを確認してください');
  process.exit(2);
}
project.architect.build.configurations.mock = {
  fileReplacements: [{ replace: 'src/mock/mock-providers.ts', with: 'src/mock/mock-providers.mock.ts' }],
};
project.architect.serve.configurations.mock = { buildTarget: `${projectName}:build:mock` };
fs.writeFileSync(file, JSON.stringify(json, null, 2) + '\n');
EOF

echo "OK: モックの土台を当てた: $app"
echo "起動: cd $app && npx ng serve -c mock  →  http://localhost:4200/manage/ を開く"
