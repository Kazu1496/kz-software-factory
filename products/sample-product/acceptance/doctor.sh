#!/bin/sh
# 受け入れテストの画面の健康診断（読むだけ）。この起動を動かしてよいかを 1 回で答える。
#
# 使い方: products/sample-product/acceptance/doctor.sh <ブランチ> [<リポ>...]（リポの既定は backend web-console web-app）
#   wt.sh のスロット・各ポートの持ち主（そのブランチの worktree のプロセスか）・HTTP の応答・各 worktree のコミットを見る。
# 終了コード: 0 = 動かしてよい / 1 = 動かさない（理由を stdout の NG 行に出す）/ 2 = 引数エラー
set -u

[ $# -ge 1 ] || { sed -n '4,6p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }
branch=$1
shift
[ $# -gt 0 ] || set -- backend web-console web-app
ws=$(cd "$(dirname "$0")/../../.." && pwd)
slots=${FACTORY_WT_SLOTS:-$ws/.dev/slots.tsv}  # env.sh と同じ。別の worktree から見るときは本体の .dev/slots.tsv を渡す
state=$(dirname "$slots")
ng=0

n=$(awk -F '\t' -v b="$branch" '$2 == b { print $1 }' "$slots" 2>/dev/null | head -1)
if [ -z "$n" ]; then
  echo "NG スロットが無い: ${branch}（scripts/dev/wt.sh up $branch で起動する）"
  exit 1
fi
echo "OK スロット $n: $branch"

# <リポ> <ポート> <確かめる URL のパス> <期待する HTTP コード>
check() {
  repo=$1 port=$2 path=$3 want=$4
  src="$state/run/$n-$repo.src"
  wt=$(cat "$src" 2>/dev/null || true)
  if [ -z "$wt" ]; then
    echo "NG $repo: 起動していない（$src が無い）"
    ng=1
    return
  fi
  pid=$(lsof -nP -iTCP:"$port" -sTCP:LISTEN -t 2>/dev/null | head -1)
  if [ -z "$pid" ]; then
    echo "NG $repo: :$port で待ち受けていない（$state/logs/$n-$repo.log を見る）"
    ng=1
    return
  fi
  cwd=$(lsof -a -p "$pid" -d cwd -Fn 2>/dev/null | sed -n 's/^n//p')
  case $cwd in
    "$wt"*) ;;
    *) echo "NG $repo: :$port の持ち主が別の場所のプロセス（${cwd}）"; ng=1; return ;;
  esac
  code=$(curl -s -o /dev/null -m 30 -w '%{http_code}' "http://localhost:$port$path")
  if [ "$code" != "$want" ]; then
    echo "NG $repo: http://localhost:$port$path が ${code}（期待 ${want}）"
    ng=1
    return
  fi
  echo "OK $repo: http://localhost:${port}（$(git -C "$wt" rev-parse --abbrev-ref HEAD) $(git -C "$wt" rev-parse --short HEAD)）"
}

for repo in "$@"; do
  case $repo in
    backend) check backend $((18000 + n)) /admin/login/ 200 ;;
    web-console) check web-console $((14200 + n)) / 200 ;;
    web-app) check web-app $((14400 + n)) / 200 ;;
    *) echo "NG 知らないリポ: $repo"; ng=1 ;;
  esac
done

[ $ng -eq 0 ] && echo "OK 動かしてよい" || echo "NG 動かさない"
exit $ng
