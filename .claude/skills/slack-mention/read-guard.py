#!/usr/bin/env python3
"""slack-investigator・slack-answer-verifier の PreToolUse hook。読み取りを、決めた場所の中だけに縛る。

メンションの本文には他人が書いた文が入る。それに従ってしまっても、手元のほかのファイルを読んだり、コマンドを動かしたりできないようにする。

- Bash: `rg` 1 つだけ。パイプ・リダイレクト・変数・コマンド置換と、ALLOWED に無いオプションは拒否
- Read・Grep・Glob と rg のパス: 本番ブランチの写し・notes・products と、このセッションの大きなツール結果だけ

判定できない入力は拒否する（終了コード 2）。
"""

import json
import os
import re
import shlex
import sys
from pathlib import Path

SHORT_FLAGS = re.compile(r"-[cFhHiIlnoSsUw]+")
SHORT_NUMBER = re.compile(r"-[ABCmM]\d+")
LONG_FLAGS = {"--files", "--fixed-strings", "--ignore-case", "--line-number", "--files-with-matches", "--count",
              "--multiline", "--no-heading", "--word-regexp", "--only-matching"}
WITH_VALUE = {"-A", "-B", "-C", "-e", "-g", "-m", "-M", "-t", "--glob", "--type", "--max-count", "--max-columns", "--sort"}


class Denied(Exception):
    pass


def roots(data):
    project = Path(os.environ.get("CLAUDE_PROJECT_DIR") or data["cwd"])
    found = [project / ".dev/slack-mention/repos", project / "notes", project / "products"]
    if data.get("transcript_path"):
        found.append(Path(data["transcript_path"]).with_suffix("") / "tool-results")
    return [p.resolve() for p in found]


def check_path(raw, data):
    path = (Path(data["cwd"]) / raw).resolve()
    if not any(path == root or path.is_relative_to(root) for root in roots(data)):
        raise Denied(f"読んでよい場所の外: {raw}（.dev/slack-mention/repos/・notes/・products/ だけ）")


def reject_shell_syntax(command):
    quote = None
    for char in command:
        if quote:
            if char == quote:
                quote = None
            elif quote == '"' and char in "$`\\":
                raise Denied('" の中で $・`・\\ は使えない。パターンは \' で囲む')
        elif char in "'\"":
            quote = char
        elif char in "$`\\;|&<>(){}*?~#\n":
            raise Denied(f"rg 1 つだけを動かせる（使えない文字: {char!r}）。パターンと glob は ' で囲む")


def check_command(command, data):
    reject_shell_syntax(command)
    words = shlex.split(command)
    if not words or words[0] != "rg":
        raise Denied("使えるコマンドは rg だけ")
    positional, has_pattern, rest = [], False, iter(words[1:])
    for word in rest:
        if word == "--":
            positional += rest
        elif word in WITH_VALUE:
            if next(rest, None) is None:
                raise Denied(f"{word} の値が無い")
            has_pattern |= word == "-e"
        elif word.startswith("-"):
            name, eq, _ = word.partition("=")
            if not (word in LONG_FLAGS or SHORT_FLAGS.fullmatch(word) or SHORT_NUMBER.fullmatch(word) or (eq and name in WITH_VALUE)):
                raise Denied(f"使えないオプション: {word}")
            has_pattern |= word == "--files"
        else:
            positional.append(word)
    paths = positional if has_pattern else positional[1:]
    if not paths:
        raise Denied("探す場所を書く（例: rg -n 'パターン' .dev/slack-mention/repos/backend）")
    for path in paths:
        check_path(path, data)


def main():
    try:
        data = json.load(sys.stdin)
        tool, args = data["tool_name"], data["tool_input"]
        if tool == "Bash":
            check_command(args["command"], data)
        else:
            check_path(args.get("file_path") or args.get("path") or ".", data)
    except Denied as e:
        print(e, file=sys.stderr)
        return 2
    except Exception as e:  # 壊れた入力を通さない
        print(f"read-guard: 判定できない: {e!r}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
