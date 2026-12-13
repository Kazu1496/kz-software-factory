"""skill と エージェント定義（.claude/skills/・.claude/agents/）の形のテスト。

factory-improve の auto-pr が定義を書き換えるので、frontmatter の欠けと参照切れを CI で止める。文面の良し悪しは見ない。

- frontmatter: SKILL.md とエージェント定義に name と description がある。name はフォルダ名（skill）・ファイル名（エージェント）と同じ
- 参照: 次のものが実在する
  - Markdown のリンク `[..](path)`（コードブロックの中は例なので見ない）
  - バッククォートで囲んだワークスペースのパス（先頭の語が factory/・scripts/・products/・rules/・notes/・
    .github/・.claude/skills/・.claude/agents/ で始まるもの）
  - バッククォートで囲んだ skill の呼び出し（`/factory-design` など）
  プレースホルダ（<名前>・XXX・{..}・$..）とワイルドカードを含むもの、git が無視するパス（design-docs/ など）は見ない。
  `.claude/rules/`・`docs/`・`repos/` の先は対象リポのものなので見ない

実行: PYTHONPATH=factory/tests python3 -m unittest factory/tests/test_definitions.py
"""

import functools
import re
import subprocess
import tempfile
import unittest
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
SKILLS = WORKSPACE / ".claude" / "skills"
AGENTS = WORKSPACE / ".claude" / "agents"
WORKSPACE_PREFIXES = ("factory/", "scripts/", "products/", "rules/", "notes/", ".github/", ".claude/skills/", ".claude/agents/")
# Claude Code に最初からあるコマンド。定義から呼んでいるものだけ足す
BUILTIN_COMMANDS = {"loop"}
PLACEHOLDER = re.compile(r"[<>*{}$]|XXX")
LINK = re.compile(r"\]\(([^)\s]+)\)")
CODE_SPAN = re.compile(r"`([^`]+)`")
FENCE = re.compile(r"^\s*(```|~~~)")


def definition_files():
    files = sorted(SKILLS.rglob("*.md")) + sorted(AGENTS.glob("*.md"))
    return [p for p in files if "__pycache__" not in p.parts]


def frontmatter(text):
    """先頭の --- で囲んだ部分を {キー: 値} にする。値が次の行からの字下げで続く形（> や |）も値ありとみなす。"""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None
    fields, key = {}, None
    for line in lines[1:]:
        if line.strip() == "---":
            return fields
        m = re.match(r"^([A-Za-z_-]+):\s*(.*)$", line)
        if m:
            key = m.group(1)
            fields[key] = m.group(2).strip()
        elif key and line.startswith((" ", "\t")) and line.strip():
            fields[key] = (fields[key] + " " + line.strip()).strip()
    return None


@functools.cache
def ignored_by_git(rel):
    return subprocess.run(["git", "check-ignore", "-q", "--no-index", rel], cwd=WORKSPACE).returncode == 0


def prose_lines(text):
    """コードブロックの外の行を (行番号, 行) で返す。"""
    in_fence = False
    for n, line in enumerate(text.splitlines(), 1):
        if FENCE.match(line):
            in_fence = not in_fence
            continue
        if not in_fence:
            yield n, line


def broken_references(path):
    rel_file = path.relative_to(WORKSPACE) if path.is_relative_to(WORKSPACE) else path
    found = []
    for n, line in prose_lines(path.read_text(encoding="utf-8")):
        for m in LINK.finditer(line):
            target = m.group(1).split("#", 1)[0]
            if not target or re.match(r"^[a-z]+:", target) or PLACEHOLDER.search(target):
                continue
            if not (path.parent / target).exists():
                found.append(f"{rel_file}:{n}: リンク先 {target} が無い（{rel_file.parent}/ からの相対で解く）")
        for m in CODE_SPAN.finditer(line):
            token = m.group(1).split()[0] if m.group(1).split() else ""
            if PLACEHOLDER.search(token):
                continue
            if re.fullmatch(r"/[a-z][a-z0-9-]*", token):
                name = token[1:]
                if name not in BUILTIN_COMMANDS and not (SKILLS / name / "SKILL.md").exists():
                    found.append(f"{rel_file}:{n}: skill {token} が .claude/skills/{name}/SKILL.md に無い")
                continue
            if not token.startswith(WORKSPACE_PREFIXES):
                continue
            target = re.sub(r"[:.,、。]+$", "", token.split("#", 1)[0])
            if ignored_by_git(target):
                continue
            if not (WORKSPACE / target).exists():
                found.append(f"{rel_file}:{n}: パス {target} が無い（ワークスペースのルートからの相対で解く）")
    return found


class FrontmatterTest(unittest.TestCase):
    def test_skills_and_agents_have_name_and_description(self):
        found = []
        targets = [(p, p.parent.name) for p in sorted(SKILLS.glob("*/SKILL.md"))] + [(p, p.stem) for p in sorted(AGENTS.glob("*.md"))]
        self.assertTrue(targets)
        for path, expected in targets:
            rel = path.relative_to(WORKSPACE)
            fields = frontmatter(path.read_text(encoding="utf-8"))
            if fields is None:
                found.append(f"{rel}: 先頭に --- で囲んだ frontmatter が無い")
                continue
            for key in ("name", "description"):
                if not fields.get(key):
                    found.append(f"{rel}: frontmatter に {key} が無い（空）")
            if fields.get("name") and fields["name"] != expected:
                found.append(f"{rel}: name が {fields['name']}。{expected}（{'フォルダ名' if path.name == 'SKILL.md' else 'ファイル名'}）にそろえる")
        self.assertEqual(found, [], "skill・エージェント定義の frontmatter を直す:\n" + "\n".join(found))


class ReferenceTest(unittest.TestCase):
    def test_references_resolve(self):
        found = []
        for path in definition_files():
            found += broken_references(path)
        self.assertEqual(
            found,
            [],
            "定義が参照するファイル・skill が無い。パスを今の場所に直すか、要らなければ参照を消す。"
            "例として書いた架空のパスなら <名前> などのプレースホルダにする:\n" + "\n".join(found),
        )

    def test_detects_broken_link_and_path(self):
        with tempfile.TemporaryDirectory() as tmp:
            md = Path(tmp) / "SKILL.md"
            (Path(tmp) / "here.md").write_text("", encoding="utf-8")
            md.write_text(
                "[ある](here.md) [無い](nothing.md)\n"
                "`factory/tests/run.sh` `factory/no-such-file` `products/<名前>/rules/` `/no-such-skill` `/loop 5m`\n"
                "```\n[例](./works/example/)\n```\n",
                encoding="utf-8",
            )
            got = broken_references(md)
        self.assertEqual(len(got), 3, got)
        self.assertIn("nothing.md", got[0])
        self.assertIn("factory/no-such-file", got[1])
        self.assertIn("/no-such-skill", got[2])


if __name__ == "__main__":
    unittest.main()
