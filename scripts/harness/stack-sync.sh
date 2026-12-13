#!/usr/bin/env bash
# 積み上げたブランチ（下の段 → 上の段）に、下の段の変更を順に流し込む。段ごとに
#   マージ → 衝突なら止める → テスト → 失敗なら止める →（--push のときだけ）push
# を行い、1 段でも止まったら上の段には進まない。
# 衝突を見ずに次の段へ進んだ・上の段のテストが壊れたまま push された失敗（TASK-203 の積み上げ）を防ぐ。
#
# 使い方: scripts/harness/stack-sync.sh [--push] [--test '<コマンド>'] <下の段のブランチ> <上の段のブランチ>...
#   例: scripts/harness/stack-sync.sh --test 'DB_NAME=sample_task_key6524_{slug} uv run python manage.py test apps.customers --keepdb' \
#         release/TASK-203 release/TASK-203-flag release/TASK-203-next-recruit
#   - 各段は、その名前の worktree の中で実行する（git wt で切った worktree が要る。カレントディレクトリはそのリポの中に置く）
#   - --test のコマンドは各段の worktree で実行する。{branch} はその段のブランチ名、{slug} はブランチ名の最後の「-」より後
#     （マイグレーションが段ごとに違うので、テスト DB は段ごとに分ける）
#   - --push を付けないときは push しない（手元で確かめてから付け直す）
#   - force push はしない
#
# 終了コード: 0 = 全段を流し込めた / 1 = どこかの段で止めた（理由を表示）/ 2 = 引数・環境エラー
set -uo pipefail

push=0 test=""
while [ $# -gt 0 ]; do
  case "$1" in
    --push) push=1; shift ;;
    --test) test=$2; shift 2 ;;
    -*) echo "知らないオプション: $1" >&2; exit 2 ;;
    *) break ;;
  esac
done
[ $# -ge 2 ] || { sed -n '2,17p' "$0" | sed 's/^# \{0,1\}//'; exit 2; }

wt_of() {  # ブランチ → worktree のパス
  git worktree list --porcelain | awk -v b="refs/heads/$1" '/^worktree /{p=substr($0,10)} /^branch /{if (substr($0,8)==b) print p}'
}

prev=$1; shift
for b in "$@"; do
  wt=$(wt_of "$b")
  [ -n "$wt" ] || { echo "NG: worktree が無いブランチ: ${b}（git wt で切る）" >&2; exit 2; }
  if [ -n "$(git -C "$wt" status --porcelain --untracked-files=no)" ]; then
    echo "NG: $b にコミットしていない変更がある。片付けてから流す（${wt}）"; exit 1
  fi
  echo "== $prev → $b"
  if ! git -C "$wt" merge --no-edit "$prev"; then
    echo "NG: $b で衝突した。この段で解消してコミットしてから、この段から流し直す（git -C $wt status）"
    exit 1
  fi
  if [ -n "$test" ]; then
    slug=${b##*-}
    cmd=${test//\{branch\}/$b}; cmd=${cmd//\{slug\}/$slug}
    echo "-- テスト: $cmd"
    if ! (cd "$wt" && eval "$cmd"); then
      echo "NG: $b のテストが落ちた。直してから、この段から流し直す"
      exit 1
    fi
  fi
  if [ "$push" = 1 ]; then
    git -C "$wt" push origin "$b" || { echo "NG: $b の push に失敗した"; exit 1; }
  fi
  prev=$b
done
echo "OK: $# 段に流し込んだ$([ "$push" = 1 ] && echo '（push 済み）' || echo '（push はしていない。--push で付け直す）')"
