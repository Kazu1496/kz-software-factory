#!/bin/sh
# backend のタスクのチェック。bin/gate がタスクの worktree を作業ディレクトリにして実行する。
# lint と型は起点からの変更だけ、テストは種別の範囲（FACTORY_TEST_SCOPE）で流す。lint と型の道具は、ブランチの pyproject.toml の
# 依存で選ぶ（ruff があれば ruff・リポの lint/・ty、無ければ flake8・basedpyright）。
# ファイルを書き換えるオプション（--fix 等）は使わない。
#
# 使い方: backend.sh <起点> <テスト DB 名> [<テストモジュール>...]
#   テスト DB 名: DB_NAME に渡す名前（Django が test_ を前置する）。空ならテストを流さない
# 環境変数（bin/gate が渡す。無ければ related）:
#   FACTORY_TEST_SCOPE   related: 渡したモジュールだけ / importers: 渡したモジュールと、変えたテストのモジュールと、変えた本番コードの
#                        モジュールを import・mock.patch しているテストのモジュール（app 全体は PR の CI に任せる。参照するテストが
#                        FACTORY_IMPORTERS_MAX（既定 50）モジュールを超えたら、渡したモジュールと変えたテストだけ）/
#                        affected: 渡したモジュールと、変えた .py がある Django app（apps/<app>）のテスト全部 / full: リポ全体
#   FACTORY_SKIP_LINT=1  lint と型を飛ばしてテストだけ（起点との比較で、別のコミットに切り替えて流すとき）
#   FACTORY_CHANGED_FILES 変えたファイル（改行区切り）。無ければ git diff <起点>...HEAD
#   FACTORY_KNOWN_FAILURES 既知の失敗として通すテスト（改行区切り。FAIL/ERROR の行の括弧の中の、ドット区切りの完全な名前）。
#                        人が `job known-failure` で job に記録したもの。落ちたテストがすべてこれに入るときだけ通す
# 終了コード: 0 = 通過 / 1 = 失敗
set -eu

base=$1
db=$2
shift 2
scope=${FACTORY_TEST_SCOPE:-related}

if [ -n "${FACTORY_CHANGED_FILES:-}" ]; then
  changed=$(printf '%s\n' "$FACTORY_CHANGED_FILES" | grep '\.py$' || true)
else
  changed=$(git diff --name-only --diff-filter=d "$base"...HEAD -- '*.py')
fi

if [ "${FACTORY_SKIP_LINT:-}" != 1 ]; then
  if grep -q -E "^[[:space:]]*[\"']ruff[=<>~!\"']" pyproject.toml; then
    if [ -n "$changed" ]; then
      echo "\$ uv run ruff check <変更した .py>"
      # 明示して渡したファイルにも、pyproject の除外（migrations 等）を効かせる
      # shellcheck disable=SC2086
      uv run ruff check --no-fix --force-exclude $changed
    else
      echo "ruff: 変更した .py なし"
    fi
    # lint/ と ty は 2 つのコミットを比べて、増えた分だけで止める（削除だけの変更でも型は壊れるので、変更の有無は git で見る）
    from=$(git merge-base "$base" HEAD)
    if git diff --quiet "$from" HEAD -- '*.py'; then
      echo "lint・ty: .py の変更なし"
    else
      echo "\$ uv run python -m lint <起点> HEAD"
      uv run python -m lint "$from" HEAD
      # __init__.py が無く、CI の収集でたどれないテスト（gate は名前で流すので、テストは通ってしまう）
      echo "\$ uv run python -m lint.unreachable_tests"
      uv run python -m lint.unreachable_tests
      echo "\$ uv run python -m lint.ty_diff <起点> HEAD"
      uv run python -m lint.ty_diff "$from" HEAD
    fi
  else
    if [ -n "$changed" ]; then
      echo "\$ uv run flake8 <変更した .py>"
      # shellcheck disable=SC2086
      uv run flake8 $changed
    else
      echo "flake8: 変更した .py なし"
    fi

    # basedpyright は tests / migrations を対象外にしている（pyproject の設定）ので本番コードだけ渡す
    prod=$(echo "$changed" | grep -v -e '/tests/' -e '/migrations/' -e '/test_' || true)
    if [ -n "$prod" ]; then
      echo "\$ uv run basedpyright <変更した本番コード>"
      # shellcheck disable=SC2086
      uv run basedpyright $prod
    else
      echo "basedpyright: 変更した本番コードなし"
    fi
  fi
fi

if [ -z "$db" ]; then
  echo "テスト: テスト DB なし"
  exit 0
fi

case $scope in
  related)
    labels=$*
    ;;
  importers)
    # 変えたテストのモジュールと、変えた本番コードのモジュールを名前で参照しているテストのモジュール（import・from … import・
    # mock.patch の文字列）。間接に使っているテストは拾わないので、app 全体は PR の CI で確かめる
    found=$(printf '%s\n' "$changed" | python3 -c '
import os, pathlib, re, subprocess, sys

def is_test(p):
    # Django が拾うテストのモジュール（test*.py）。tests/ の下の共通部品（test_support・factory 等）は、使う側のテストを探す
    return p.rsplit("/", 1)[-1].startswith("test")

def label(p):
    return p[:-3].replace("/", ".")

changed = [p for p in sys.stdin.read().split() if p.endswith(".py")]
own = {label(p) for p in changed if is_test(p) and pathlib.Path(p).exists()}
out = set()
pats = []
for p in changed:
    if "/migrations/" in p:
        continue
    mod = label(p).removesuffix(".__init__")
    parent, _, name = mod.rpartition(".")
    pats.append(re.compile(r"(?<![\w.])" + re.escape(mod) + r"(?![\w])"))
    if parent:
        pats.append(re.compile(r"from\s+" + re.escape(parent) + r"\s+import\s+(\([^)]*|[^\n]*)\b" + re.escape(name) + r"\b"))
if pats:
    files = subprocess.run(["git", "ls-files", "*.py"], capture_output=True, text=True, check=True).stdout.split()
    for f in files:
        # CI と同じく apps/ の下のテストだけ（scripts/・tools/ の使い捨てのテストは CI でも流さず、import できないものがある）
        if not f.startswith("apps/") or not is_test(f) or "/migrations/" in f:
            continue
        text = pathlib.Path(f).read_text(errors="replace")
        if any(pt.search(text) for pt in pats):
            out.add(label(f))
# 多くのテストが import するモジュール（enum・injector 等）を変えると、app 全体より広くなる。上限を超えたら手元では流さず、PR の CI に任せる
limit = int(os.environ.get("FACTORY_IMPORTERS_MAX") or 50)
extra = out - own
if len(extra) > limit:
    print(f"importers: 参照するテストが {len(extra)} モジュールで、上限 {limit} を超えた。手元では渡したモジュールと変えたテストだけを流し、"
          "残りは PR の CI に任せる", file=sys.stderr)
    out = set()
print(" ".join(sorted(own | out)))
')
    labels=$*
    for m in $found; do
      case " $labels " in *" $m "*) ;; *) labels="$labels $m" ;; esac
    done
    ;;
  affected)
    # 変えた .py がある app（apps/<app>）のテスト全部。渡したモジュールのうち、その app の中のものは重ねない
    apps=$(echo "$changed" | sed -n 's#^\(apps/[^/]*\)/.*#\1#p' | sort -u | tr '/' '.' | tr '\n' ' ')
    labels=$apps
    for m in "$@"; do
      covered=
      for a in $apps; do
        case $m in "$a" | "$a".*) covered=1 ;; esac
      done
      [ -n "$covered" ] || labels="$labels $m"
    done
    ;;
  full)
    labels=
    ;;
  *)
    echo "FACTORY_TEST_SCOPE は related / importers / affected / full のどれか: $scope" >&2
    exit 1
    ;;
esac

# テストを流す。落ちたテストがすべて FACTORY_KNOWN_FAILURES に入っていれば通す
run_tests() {
  out=$(mktemp)
  # パイプの終了コードは tee のものになるので、テストの終了コードはファイルで受け取る
  # （set -e で止まらないように && と || で受ける）
  { DB_NAME=$db uv run python manage.py test "$@" --settings='sample_app.no_db_settings' --keepdb --noinput 2>&1 \
      && echo 0 >"$out.rc" || echo $? >"$out.rc"; } | tee "$out"
  status=$(cat "$out.rc")
  failed=$(sed -n -E 's/^(FAIL|ERROR): ([^ ]+) \(([^)]+)\).*/\2 \3/p' "$out")
  rm -f "$out" "$out.rc"
  if [ "$status" = 0 ]; then
    return 0
  fi
  if [ -z "${FACTORY_KNOWN_FAILURES:-}" ] || [ -z "$failed" ]; then
    return 1
  fi
  unknown=$(printf '%s\n' "$failed" | while read -r name full; do
    printf '%s\n' "$FACTORY_KNOWN_FAILURES" | grep -q -x -F -e "$full" || echo "$name"
  done)
  if [ -n "$unknown" ]; then
    echo "既知でない失敗: $(echo "$unknown" | tr '\n' ' ')"
    return 1
  fi
  echo "既知の失敗のみ（FACTORY_KNOWN_FAILURES）: $(printf '%s\n' "$failed" | cut -d' ' -f1 | tr '\n' ' ')"
  return 0
}

if [ "$scope" = full ]; then
  echo "\$ DB_NAME=$db uv run python manage.py test（全体）"
  run_tests
elif [ -n "$(echo "$labels" | tr -d ' ')" ]; then
  echo "\$ DB_NAME=$db uv run python manage.py test ${labels}（範囲 ${scope}）"
  # shellcheck disable=SC2086
  run_tests $labels
else
  echo "テスト: 対象モジュールなし（範囲 ${scope}）"
fi
