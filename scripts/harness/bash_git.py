"""Bash のコマンドの文字列から、git の操作と対象のフォルダ・ブランチを読む部品（hook が使う）。"""

import os
import re
import subprocess

START = r"(?:^|[;&|({\n]|\b(?:then|do|else)\b)\s*(?:(?:!|time|command|\w+=\S*)\s+)*"  # コマンドの始まり
ARG = r"(?:\"[^\"]*\"|'[^']*'|[^\s;&|)]+)"
GIT = rf"git(?P<opts>(?:\s+(?:-[cC]\s+{ARG}|--?[\w-]+(?:={ARG})?))*)"  # サブコマンドの前のオプションまで
SWITCH = re.compile(rf"{START}{GIT}\s+(?:checkout|switch)\s+(?P<flags>(?:-\S+\s+)*)(?P<name>{ARG})")
UNKNOWN = "ブランチは不明"
CD = re.compile(rf"{START}(?:cd|pushd)\s+({ARG})")


def git(directory, *args):
    res = subprocess.run(["git", "-C", str(directory), *args], capture_output=True, text=True)
    return res.stdout.strip() if res.returncode == 0 else ""


def expand(cmd):
    """コマンドの中で決めた変数を、使う場所の直前の値に置き換える。決まらない変数は残す。"""
    env = {}

    def put(m):
        if m["name"]:
            value = re.sub(r"\$\{?(\w+)\}?", lambda v: env.get(v[1]) or v[0], m["value"].strip("\"'"))
            env[m["name"]] = None if re.search(r"[$`]", value) else value
            return m[0]
        return env.get(m["use"]) or m[0]

    return re.sub(r"(?<![\w$-])(?P<name>[A-Za-z_]\w*)=(?P<value>[^\s;&|)]*)|\$(?:\{(?=\w+\}))?(?P<use>[A-Za-z_]\w*)\}?", put, cmd)


def git_calls(cmd, cwd, ops):
    """コマンドの中の git <ops>（正規表現）の [(フォルダ, 操作, ブランチ, 引数)]。フォルダが決まらなければ None、ブランチは今のままなら None。"""
    cmd = re.sub(r"<<-?\s*[\"']?(\w+)[\"']?([^\n]*)\n.*?\n\s*\1\b", r"\2", cmd, flags=re.S)  # heredoc の中身
    cmd = expand(re.sub(r"\$\{PWD\}|\$PWD\b", lambda _: str(cwd), re.sub(r"\\\n|\d?>&\d", " ", cmd)))
    call = re.compile(rf"{START}(?P<git>{GIT}\s+(?P<op>{ops})(?![-\w])(?P<args>[^;&|\n)]*))")
    out = []
    for m in call.finditer(cmd):
        outer = cmd[:m.start("git")]
        while (inner := re.sub(r"\([^()]*\)", "", outer)) != outer:  # 閉じた括弧の中の cd は、外に効かない
            outer = inner
        where = cwd
        for step in [*CD.findall(outer), *re.findall(rf"(?:-C\s+|--git-dir=)({ARG})", m["opts"])]:
            where = os.path.join(where, os.path.expandvars(os.path.expanduser(step.strip("\"'"))))
        if re.search(r"[$`]", where):
            out.append((None, m["op"], UNKNOWN, m["args"]))
            continue
        branch = None
        while not os.path.isdir(where):  # これから作るフォルダは、リポだけを親で見る
            where, branch = os.path.dirname(where) or ".", UNKNOWN
        for sw in SWITCH.finditer(outer):  # 同じコマンドで切り替えるブランチ
            name = sw["name"].strip("\"'")
            creates = re.search(r"(?:^|\s)(?:-[bBcC]|--create|--force-create|--orphan)\s", sw["flags"])
            if creates or ("--" not in sw["flags"].split() and git(where, "rev-parse", "-q", "--verify", f"refs/heads/{name}")):
                branch = UNKNOWN if CD.search(outer, sw.end()) or "$" in name else name
        out.append((where, m["op"], branch, m["args"]))
    return out
