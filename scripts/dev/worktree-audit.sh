#!/usr/bin/env bash
# リポの worktree を、消してよいかどうかで分類して一覧する（読むだけ。何も消さない）。
# 最後に、safe だけを並べた `git wt -d <ブランチ>...` の一行を出す。消すのは人がその一行を貼って行う。
#
# 使い方:
#   scripts/dev/worktree-audit.sh [--no-fetch] [<リポのパス>]
#     <リポのパス>  既定はこのワークスペース。repos/backend などほかのリポも見られる
#     --no-fetch    最初の `git fetch --prune origin` を飛ばす（既定は取り直してから判定する）
#
# 分類（助言であって、消してよいという許可ではない）:
#   safe     未コミットの変更なし・PR が MERGED・HEAD が base に入っている（か PR の最後のコミットと同じ）
#   open-pr  PR が OPEN
#   wip      未コミットの変更がある、または base に入っていないコミットがあり PR が無い
#   closed   PR がマージされずに閉じている（中身を確かめてから決める）
#   empty    base から何も進んでおらず、変更も PR も無い（作ったばかり。使っているセッションがあるかもしれない）
#   main     メインのチェックアウト（対象外）
#   unknown  上のどれでもない（detached HEAD など）
#
# 列: CLASS 分類 / AHEAD base より先のコミット数 / CHANGES 未コミットの変更（追跡中+未追跡） / PR / LAST 最終コミットの日付 / PATH / NOTE 注記
set -euo pipefail

FETCH=1
REPO=""
for a in "$@"; do
  case "$a" in
    --no-fetch) FETCH=0 ;;
    -h|--help) sed -n '2,19p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
    -*) echo "worktree-audit: 知らないオプション: $a" >&2; exit 2 ;;
    *) REPO=$a ;;
  esac
done
[ -n "$REPO" ] || REPO=$(cd "$(dirname "$0")/../.." && pwd)
REPO=$(cd "$REPO" && pwd -P)
MAIN=$(git -C "$REPO" worktree list --porcelain | sed -n '1s/^worktree //p')

if [ "$FETCH" = 1 ]; then
  git -C "$MAIN" fetch --prune --quiet origin || echo "worktree-audit: fetch に失敗。手元の origin/* で判定する" >&2
fi

BASE=$(git -C "$MAIN" symbolic-ref --quiet --short refs/remotes/origin/HEAD 2>/dev/null || echo origin/master)

# PR は 1 回でまとめて取る（worktree ごとに gh を呼ばない）。同じブランチに複数あれば番号の大きいものを使う
PRS=$(cd "$MAIN" && gh pr list --state all --limit 1000 \
  --json number,state,headRefName,headRefOid \
  --jq 'sort_by(.number) | .[] | [.headRefName, (.number|tostring), .state, .headRefOid] | @tsv' 2>/dev/null) || {
  echo "worktree-audit: gh pr list に失敗。PR は unknown 扱いになる" >&2
  PRS=""
}

pr_of() {  # <ブランチ> → "番号<TAB>状態<TAB>headOid"（無ければ空）
  printf '%s\n' "$PRS" | awk -F'\t' -v b="$1" '$1 == b { line = $2 "\t" $3 "\t" $4 } END { if (line) print line }'
}

rows=""
safe=()
session_wt=0

while IFS= read -r line; do
  case "$line" in
    "worktree "*) wt=${line#worktree }; branch=""; detached=0 ;;
    "branch "*) branch=${line#branch refs/heads/} ;;
    detached) detached=1 ;;
    "")
      [ -n "${wt:-}" ] || continue
      rel=${wt#"$MAIN"/}; [ "$wt" = "$MAIN" ] && rel="."
      note=""
      if [ ! -d "$wt" ]; then
        rows+="unknown	${branch:--}	-	-	-	-	$rel	ディレクトリが無い（git worktree prune で片付く）"$'\n'
        wt=""; continue
      fi
      ahead=$(git -C "$wt" rev-list --count "$BASE..HEAD" 2>/dev/null || echo "?")
      status=$(git -C "$wt" status --porcelain 2>/dev/null || true)
      untracked=$(printf '%s\n' "$status" | grep -c '^??' || true)
      tracked=$(printf '%s\n' "$status" | grep -v '^??' | grep -c . || true)
      last=$(git -C "$wt" log -1 --format=%cs 2>/dev/null || echo "-")
      head=$(git -C "$wt" rev-parse HEAD 2>/dev/null || echo "")
      merged=0; git -C "$wt" merge-base --is-ancestor HEAD "$BASE" 2>/dev/null && merged=1

      pr_num=""; pr_state=""; pr_oid=""
      if [ -n "$branch" ]; then
        pr=$(pr_of "$branch")
        [ -n "$pr" ] && IFS=$'\t' read -r pr_num pr_state pr_oid <<<"$pr"
      fi
      pr_col="-"; [ -n "$pr_num" ] && pr_col="#$pr_num $pr_state"

      if [ "$wt" = "$MAIN" ]; then
        cls=main
      elif [ "$detached" = 1 ] || [ -z "$branch" ]; then
        cls=unknown; note="detached HEAD"
      elif [ "$pr_state" = OPEN ]; then
        cls=open-pr
      elif [ $((tracked + untracked)) -gt 0 ]; then
        cls=wip
      elif [ "$pr_state" = MERGED ] && { [ "$merged" = 1 ] || [ "$head" = "$pr_oid" ]; }; then
        cls=safe
      elif [ "$pr_state" = MERGED ]; then
        cls=wip; note="PR のマージ後にコミットがある"
      elif [ "$pr_state" = CLOSED ]; then
        cls=closed
      elif [ "$ahead" = 0 ]; then
        cls=empty
      else
        cls=wip
      fi

      # git wt -d は、リモートの同名ブランチと中身がずれているブランチを消さない（worktree だけ消える）
      if [ "$cls" = safe ] && git -C "$MAIN" rev-parse --verify --quiet "refs/remotes/origin/$branch" >/dev/null; then
        if [ "$(git -C "$MAIN" rev-parse "refs/remotes/origin/$branch")" != "$head" ]; then
          note="origin/$branch とずれている（git wt -d でブランチは残る）"
        fi
      fi
      case "$rel" in
        .claude/worktrees/*) session_wt=1; note="${note:+$note / }アプリのセッション" ;;
      esac

      [ "$cls" = safe ] && safe+=("$branch")
      rows+="$cls	${branch:--}	$ahead	$tracked+$untracked	$pr_col	$last	$rel	${note:--}"$'\n'
      wt=""
      ;;
  esac
done < <(git -C "$REPO" worktree list --porcelain; echo)

echo "repo: ${MAIN}（base: ${BASE}）"
echo
{
  printf 'CLASS\tBRANCH\tAHEAD\tCHANGES\tPR\tLAST\tPATH\tNOTE\n'
  # safe を先頭に、あとは分類ごとにまとめる
  printf '%s' "$rows" | awk -F'\t' '
    BEGIN { o["safe"]=1; o["closed"]=2; o["empty"]=3; o["wip"]=4; o["open-pr"]=5; o["unknown"]=6; o["main"]=7 }
    NF { print (o[$1] ? o[$1] : 9) "\t" $0 }' | sort -t$'\t' -k1,1n -k3,3 | cut -f2-
} | column -t -s $'\t'

echo
echo "分類は助言。消す前に、safe の行も自分の目で確かめる。"
if [ "$session_wt" = 1 ]; then
  echo ".claude/worktrees/ はアプリのセッションの worktree。使っているセッションがあれば、消す前にアーカイブする。"
fi
echo
if [ ${#safe[@]} -gt 0 ]; then
  echo "safe の ${#safe[@]} 件を消す一行（このスクリプトは実行しない）:"
  printf 'git -C %q wt -d' "$MAIN"
  printf ' %q' "${safe[@]}"
  printf '\n'
else
  echo "safe な worktree は無い。"
fi
