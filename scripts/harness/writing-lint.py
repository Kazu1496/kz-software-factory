#!/usr/bin/env python3
"""人が読む文章を rules/references/writing-guide.md の機械で判定できる規則で検査し、違反を突き返す（センサー）。

ガイドを読ませるだけでは、決まり文句・冗長な述語・表記の揺れが PR や Jira に出ていく。書き手の注意に頼らず、
書き込む前（外に出る文）か書いた直後（ワークスペースの .md）に止める。型・結論が先か・具体性のような判断の要る規則は扱わない。

hook として 2 つ登録する（.claude/settings.json）:
  PreToolUse: 外に出る文を書き込む前に検査し、違反があれば拒否する
      Bash の gh pr・gh issue（create・edit・comment・review）、gh api の body、git commit のメッセージ
      MCP の Jira（起票・編集・コメント）、Confluence（作成・更新）、Slack（送信・予約・下書き・canvas）
      Confluence の更新と Jira の編集は、直前に読んだ版に無い行だけを見る（他人の書いた行で止めない）
  PostToolUse（Write・Edit・MultiEdit）: ワークスペースの .md に書いた部分を検査し、違反があれば直すよう返す
      対象は notes/・rules/・products/・factory/・docs/ と README.md。design-docs/・prototype/・_archive/・.claude/ と、
      悪い例を並べる rules/references/ は除く。前からある行（Edit の old_string・Write なら HEAD の版）は見ない

Slack の返信の下書きと、slack-mention の見張りの回が送る返信は、本人の書き方に合わせるので VOICE_OFF の規則を見ない。

手で流すとき: writing-lint.py <ファイル>...（- で標準入力）。違反があれば終了コード 1。

検査しない部分: コードブロック・インラインコード・URL・HTML のタグとコメント・「」と『』の中（悪い例や画面の文言の引用）・
引用（> で始まる行）・Co-Authored-By と Generated with の署名の行・Confluence の DB の編集の封筒の見出しの行
（operation_type, で始まる。列名は DB のもので直せない）。
誤検知の行は <!-- writing-lint: ignore 理由 --> で飛ばす（理由が要る。1 つの文章で MAX_IGNORES 行まで）。
.md の 1 行目に <!-- writing-lint: off --> と書くと、その文書は見ない（外に出る文では効かない）。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from pathlib import Path

J = "ぁ-んァ-ヶー一-龥々"  # 和文の字
MAX_SENTENCE = 100  # ガイドは「およそ 80 字を超えたら分ける」。言い切れない幅を持たせる
MAX_COMMAS = 3
MAX_SHOWN = 20
MAX_IGNORES = 3

# (ID, 名前, 正規表現, 直し方)。ID はガイドの癖の番号か節の名前
RULES: list[tuple[str, str, str, str]] = [
    ("癖1", "添え物の句", r"を実現(します|する)|に貢献(します|する)|を可能に(します|する)", "事実で文を終える"),
    ("癖2", "出どころの無い権威づけ", r"一般的に.{0,20}(言われ|とされ)|ベストプラクティス", "出どころを書くか消す"),
    ("癖3", "決まり文句", r"重要です|重要である|が鍵と(なる|なり)|鍵を握|シームレス|包括的|堅牢|多角的|さまざまな|様々な",
     "何がどう効くかに書き換える"),
    ("癖4", "冗長な述語", r"ことができ|ことが可能|となっております|させていただ|"
     r"(確認|実施|対応|作成|実行|検証|調査|変更|設定|処理|修正|削除|追加)を行(う|い|っ|わ)",
     "「できる」「です」「確かめる」「〜する」に縮める"),
    ("癖5", "だけでなく構文", r"だけでなく|のみならず|単に.{1,20}ではなく", "言いたいほうだけを書く"),
    ("癖9", "〜性の高い", r"性(が|の)高い|性(が|の)低い", "何ができるかを書く"),
    ("癖13", "チャットボットの決まり文句", r"お役に立て|お気軽に|ご不明(点|な点)", "消す"),
    ("癖14", "前置きの称賛や同意", r"素晴らしい(ご)?(質問|指摘|提案)|ご指摘の(とおり|通り)|おっしゃる(とおり|通り)", "用件から書く"),
    ("癖15", "詰め物", r"ということに注意が必要|という点については|基本的には|という形で", "削る"),
    ("癖17", "一般論の締め", r"今後も.{0,15}(続けて|努めて|取り組んで)(いき|まいり)", "具体的な次の手か事実で終える"),
    ("癖18", "抽象的な比喩の名詞", r"エコシステム|北極星|フライホイール|レバレッジ", "具体的な語にする"),
    ("癖22", "副詞", r"非常に|かなり|しっかり|大幅に|とても", "削るか、数字か強い動詞にする"),
    ("癖23", "硬い語", r"を?活用(する|し|して)|を利用(する|し|して)|を実施(する|し|して)|を把握(する|し|して)",
     "「使う」「する」「分かる」にする"),
    ("癖25", "矢印での述語の代用", r"[→⇒]", "「A を B に変える」のように文で書く（表とコードの中は除く）"),
    ("癖28", "予告", r"以下で説明|以下に示(し|す)|結論から(言|述べ)|それでは.{0,6}(説明|見て)", "予告を消して本題から書く"),
    ("時点", "時点を指す語", r"最近|現時点|現在は|現状(は|では)|近いうちに|近日中|今後|昨今", "日付か版で書く（2026-12-15 時点で〜）"),
    ("否定", "二重否定", r"ないわけではな|なくはな|ないことはな|ないとは限らな|ないでもな", "肯定の形で書く"),
    ("手順", "読み手を責める語", r"簡単に|するだけで", "消す"),
    ("構造", "列挙を「など」で終える", rf"など|(?<=[{J}])等",
     "全部書くか、「例:」と書いて例を挙げる"),
    ("読み違い", "「の」の 3 連続", r"(?:[一-龥ァ-ヶーA-Za-z0-9]+ ?の ?){3}[一-龥ァ-ヶーA-Za-z0-9]", "動詞を使って分ける"),
    ("読み違い", "スラッシュでの並列", rf"[{J}]+/[{J}]+", "「と」「か」でつなぐか、「・」で並べる"),
    ("表記", "ひらがなで書く語", r"出来(る|な|た|ま)|下さい|既に|未だ|為(に|の)|([うくぐすつぬぶむるたい]|の)事(が|を|は|も|に|で)|([うくぐすつぬぶむるたい]|の)時(は|に|、)",
     "こと・とき・ため・できる・すでに・まだ・ください にする"),
    ("表記", "全角の英数字", r"[０-９Ａ-Ｚａ-ｚ]", "半角で書く"),
    ("表記", "和文と英数字の間の空白", rf"[{J}][A-Za-z0-9]|[A-Za-z0-9][{J}]", "和文と半角の英数字の間に半角スペースを入れる"),
    ("表記", "句読点", r"[，．]", "「、」と「。」を使う"),
    ("表記", "半角の括弧", rf"\([^()]*[{J}][^()]*\)", "和文の中の括弧は全角の「（）」にする"),
    ("表記", "日付の形", r"\b\d{4}/\d{1,2}/\d{1,2}\b|\d{1,2}月\d{1,2}日", "2026-12-15 の形で書く"),
    ("癖12", "飾りの絵文字", "[\U0001F300-\U0001FAFF\u2600-\u27BF\u2B50\u2B55]", "消す（意味を決めた印の 🔴 🟡 🟢 は使ってよい）"),
]
# 本人の名前で送る Slack の返信では見ない規則。本人の過去の投稿に普通に出てくる書き方
VOICE_OFF = {"冗長な述語", "副詞", "硬い語", "時点を指す語", "列挙を「など」で終える", "スラッシュでの並列", "和文と英数字の間の空白", "日付の形"}
VOICE_DM = "文案: `"  # slack-mention の digest が、返信の文案を自分の DM に載せるときの書き出し
# 「等」を含む熟語。列挙を締める「等」と取り違えないよう、規則を当てる前に伏せる
TO_COMPOUNDS = ("冪等", "同等", "対等", "平等", "均等", "高等", "上等", "下等", "初等", "中等", "劣等", "優等", "一等", "二等",
                "三等", "特等", "等しい", "等しく", "等級", "等価", "等分", "等号", "等式", "等比", "等差", "等間隔", "等身大",
                "等倍", "等速")
TO_COMPOUND = re.compile("|".join(TO_COMPOUNDS))
LINK_TEXT = re.compile(r"\[(こちら|ここ|このリンク|リンク)\]\(")
HEDGES = re.compile(r"かもしれ|と思われ|と考えられ|可能性が|おそらく|たぶん|ようだ|らしい")
DESU = re.compile(r"(です|ます|でした|ました|ません|でしょう|ください)[。！]?$")
DEARU = re.compile(r"[うくぐすつぬぶむるただい][。]?$")
ALLOWED_EMOJI = {"🔴", "🟡", "🟢"}
SIGNATURE = re.compile(r"Co-Authored-By:|Generated with \[?Claude Code", re.I)
IGNORE = re.compile(r"<!--\s*writing-lint: ignore\s+(\S[^>]*?)\s*-->")
OFF = re.compile(r"\A\s*<!--\s*writing-lint: off\s*-->")
DB_CSV_HEADER = re.compile(r"operation_type,")


def mask(line: str) -> str:
    """検査しない部分を消す。インラインコードと URL は英字に置き換え、和文との間の空白の検査に残す"""
    line = re.sub(r"<!--.*?-->", "", line)
    line = re.sub(r"`[^`]*`", "CODE", line)
    line = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", line)
    line = re.sub(r"https?://\S+", "URL", line)
    line = re.sub(r"<[^>]+>", "", line)
    line = re.sub(r"「[^「」]*」", "「…」", line)
    line = re.sub(r"『[^『』]*』", "『…』", line)
    return TO_COMPOUND.sub(lambda m: m.group(0).replace("等", "ト"), line)


def sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=[。！？])|\s\|\s|^\||\|$", text) if s and s.strip()]


def lint(text: str, allow_off: bool = False, voice: bool = False) -> list[str]:
    """違反を「L<行> [ID 名前] `抜き出し` → 直し方」の形で返す。allow_off はワークスペースの .md だけ、voice は本人の書き方の返信だけ"""
    if allow_off and OFF.match(text):
        return []
    out: list[str] = []
    ignored = 0
    fence = None
    last_heading = None
    endings: list[tuple[int, str]] = []  # (行, desu|dearu)

    def hit(n: int, rid: str, name: str, excerpt: str, fix: str) -> None:
        out.append(f"L{n} [{rid} {name}] `{excerpt.strip()[:40]}` → {fix}")

    for n, raw in enumerate(text.splitlines(), 1):
        stripped = raw.strip()
        if fence is not None:
            if stripped.startswith(fence):
                fence = None
            elif re.match(r"\$ \S", stripped):
                hit(n, "例", "コードのプロンプト", stripped, "行頭の $ を消し、コピーして動く形にする")
            continue
        m = re.match(r"(`{3,}|~{3,})(.*)", stripped)
        if m:
            fence = m.group(1)
            if not m.group(2).strip():
                hit(n, "例", "言語の無いコードブロック", stripped, "```bash のように言語を書く")
            continue
        if (not stripped or stripped.startswith(">") or SIGNATURE.search(raw) or re.fullmatch(r"[|:\-\s]+", stripped)
                or DB_CSV_HEADER.match(stripped)):
            continue
        if IGNORE.search(re.sub(r"`[^`]*`", "", raw)):
            ignored += 1
            continue
        if LINK_TEXT.search(raw):
            hit(n, "構造", "行き先の分からないリンク", LINK_TEXT.search(raw).group(0), "リンクの文言を行き先の名前にする")
        h = re.match(r"(#{1,6})\s", stripped)
        if h:
            level = len(h.group(1))
            if last_heading is not None and level > last_heading + 1:
                hit(n, "構造", "見出しの階層の飛び", stripped, f"h{last_heading + 1} を挟むか階層を上げる")
            last_heading = level
        line = mask(raw)
        is_table = stripped.startswith("|")
        for rid, name, pat, fix in RULES:
            if (rid == "癖25" and is_table) or (voice and name in VOICE_OFF):
                continue
            for mm in re.finditer(pat, line):
                if rid == "癖12" and mm.group(0) in ALLOWED_EMOJI:
                    continue
                hit(n, rid, name, line[max(0, mm.start() - 8):mm.end() + 8], fix)
                break
        if h or is_table:
            continue
        body = re.sub(r"^([-*+]|\d+\.)\s+", "", line.strip())
        for s in sentences(body):
            if len(s) > MAX_SENTENCE:
                hit(n, "癖20", "長い文", s[:40], f"{len(s)} 字。{MAX_SENTENCE} 字以内に分ける")
            if s.count("、") > MAX_COMMAS:
                hit(n, "読み違い", "読点の多い文", s[:40], f"読点が {s.count('、')} つ。{MAX_COMMAS} つまでにする")
            if len(HEDGES.findall(s)) >= 2:
                hit(n, "癖16", "重ねたぼかし", s[:40], "ぼかしは 1 文に 1 つ。確度は根拠か数字で示す")
            t = s.strip()
            if DESU.search(t):
                endings.append((n, "desu"))
            elif re.search(f"[{J}]", t) and DEARU.search(t):
                endings.append((n, "dearu"))
    kinds = {k for _, k in endings}
    if len(kinds) == 2:
        minority = min(kinds, key=lambda k: sum(1 for _, x in endings if x == k))
        n = next(n for n, k in endings if k == minority)
        hit(n, "癖26", "文体の混在", "です・ます と だ・である", "1 つの文章ではどちらかに揃える")
    if ignored > MAX_IGNORES:
        out.append(f"L0 [検査 ignore の多用] `{ignored} 行` → ignore は {MAX_IGNORES} 行まで。文を直す")
    return out


def line_of(violation: str) -> int:
    return int(violation[1:violation.index(" ")])


def norm(line: str) -> str:
    """前からある行かどうかを比べる形。タグ・空白・行頭の記号を落とす"""
    line = re.sub(r"<[^>]+>", "", line)
    line = re.sub(r"^\s*([-*+>#]+|\d+\.)\s*", "", line)
    return re.sub(r"\s+", "", line)


def lint_new(text: str, known: set[str], allow_off: bool = False) -> list[str]:
    """known（前からある行）に無い行の違反だけを返す"""
    lines = text.splitlines()
    return [v for v in lint(text, allow_off)
            if not 0 < line_of(v) <= len(lines) or norm(lines[line_of(v) - 1]) not in known or not norm(lines[line_of(v) - 1])]


def report(violations: list[str]) -> str:
    shown = violations[:MAX_SHOWN]
    more = f"\n…ほか {len(violations) - MAX_SHOWN} 件" if len(violations) > MAX_SHOWN else ""
    return ("文章が rules/references/writing-guide.md の規則に反している。直してから書き直す"
            "（他人の文を写すときは > の引用にする。誤検知の行だけ <!-- writing-lint: ignore 理由 --> を書く）:\n"
            + "\n".join(f"- {v}" for v in shown) + more)


# ---- hook の入口 ----

BASH_TARGET = re.compile(r"\bgh\s+(pr|issue)\s+(create|edit|comment|review)\b|\bgh\s+api\b.*\bbody=|"
                         r"\bgit(\s+-C\s+\S+)?\s+commit(?![-\w])")
HEREDOC = re.compile(r"<<-?\s*(['\"]?)(\w+)\1[^\n]*\n(.*?)\n\s*\2\b", re.S)
QUOTED_ARG = re.compile(r"(?:-m|--message|-b|--body|-t|--title|-f\s+body=|-F\s+body=|--field\s+body=|--raw-field\s+body=)"
                        r"[\s=]*(\"(?:\\.|[^\"\\])*\"|'[^']*')")
FILE_ARG = re.compile(r"(?:--body-file|--file|-F)\s+([^\s-][^\s]*)")
MCP_TARGET = re.compile(r"^mcp__.*__(createJiraIssue|editJiraIssue|addOrEditJiraIssueComment|createConfluenceContent|"
                        r"updateConfluenceContent|slack_send_message|slack_schedule_message|slack_send_message_draft|"
                        r"slack_create_canvas|slack_update_canvas)$")
ID_KEYS = re.compile(r"(?i)(^|_)(id|key|url|type|format|channel|ts|status|version)$|(Id|Key|Url|Type|Format|Name)$")
MD_INCLUDE = re.compile(r"^(notes|rules|products|factory|docs)/.*\.md$|(^|/)README\.md$")
MD_EXCLUDE = re.compile(r"(^|/)(design-docs|prototype|_archive|node_modules|\.claude)/|^rules/references/")


def texts_from_bash(cmd: str, cwd: str) -> list[str]:
    target = BASH_TARGET.search(cmd)
    if not target:
        return []
    cmd = cmd[target.start():]  # 前にある heredoc（python のスクリプト等）は本文ではない
    texts = [m.group(3) for m in HEREDOC.finditer(cmd)]
    rest = HEREDOC.sub("", cmd)
    for m in QUOTED_ARG.finditer(rest):
        v = m.group(1)[1:-1]
        if not v.startswith("$("):
            texts.append(v.replace('\\"', '"').replace("\\n", "\n"))
    for m in FILE_ARG.finditer(rest):
        p = Path(cwd or ".") / m.group(1)
        if m.group(1) != "-" and p.is_file() and p.stat().st_size < 1_000_000:
            texts.append(p.read_text(errors="replace"))
    return texts


def strings_in(value, key: str = "") -> list[str]:
    if isinstance(value, str):
        return [value] if not ID_KEYS.search(key) and re.search(f"[{J}]", value) else []
    if isinstance(value, dict):
        return [s for k, v in value.items() for s in strings_in(v, k)]
    if isinstance(value, list):
        return [s for v in value for s in strings_in(v, key)]
    return []


UPDATE_READS = {"updateConfluenceContent": "getConfluenceContent", "editJiraIssue": "getJiraIssue"}


def read_lines(transcript: str, read_tool: str) -> set[str] | None:
    """transcript から read_tool の結果の行を集める。読んでいなければ None"""
    try:
        with open(transcript, encoding="utf-8") as f:
            entries = [json.loads(line) for line in f if line.strip()]
    except (OSError, json.JSONDecodeError):
        return None
    ids = {c.get("id") for d in entries if d.get("type") == "assistant"
           for c in (d.get("message") or {}).get("content") or []
           if isinstance(c, dict) and c.get("type") == "tool_use" and (c.get("name") or "").endswith("__" + read_tool)}
    known: set[str] = set()
    found = False
    for d in entries:
        for c in (d.get("message") or {}).get("content") or []:
            if isinstance(c, dict) and c.get("type") == "tool_result" and c.get("tool_use_id") in ids:
                found = True
                body = c.get("content")
                parts = [body] if isinstance(body, str) else [x.get("text", "") for x in body or [] if isinstance(x, dict)]
                for part in parts:
                    for line in re.split(r"\n|\\n", part):
                        known.add(norm(line))
    return known if found else None


def repo_relative(path: str) -> str | None:
    p = Path(path)
    try:
        top = subprocess.run(["git", "-C", str(p.parent), "rev-parse", "--show-toplevel"],
                             capture_output=True, text=True, timeout=5).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return None
    if not top:
        return None
    try:
        return str(p.resolve().relative_to(Path(top).resolve()))
    except ValueError:
        return None


def written_md(tool: str, ti: dict) -> list[tuple[str, set[str]]]:
    """（書いた文, 前からある行）の組"""
    path = ti.get("file_path") or ""
    if not path.endswith(".md"):
        return []
    rel = repo_relative(path)
    project = os.environ.get("CLAUDE_PROJECT_DIR")
    if rel is None or not MD_INCLUDE.search(rel) or MD_EXCLUDE.search(rel):
        return []
    if project and not Path(path).resolve().is_relative_to(Path(project).resolve()):
        return []
    def lines(t: str) -> set[str]:
        return {norm(x) for x in t.splitlines()}

    if tool == "Write":
        old = subprocess.run(["git", "-C", str(Path(path).parent), "show", f"HEAD:./{Path(path).name}"],
                             capture_output=True, text=True).stdout
        return [(ti.get("content") or "", lines(old))]
    if tool == "Edit":
        return [(ti.get("new_string") or "", lines(ti.get("old_string") or ""))]
    if tool == "MultiEdit":
        return [(e.get("new_string") or "", lines(e.get("old_string") or "")) for e in ti.get("edits") or []]
    return []


def hook() -> int:
    data = json.load(sys.stdin)
    tool, ti = data.get("tool_name") or "", data.get("tool_input") or {}
    event = data.get("hook_event_name")
    if event == "PreToolUse":
        if tool == "Bash":
            texts = texts_from_bash(ti.get("command") or "", data.get("cwd") or "")
        elif MCP_TARGET.match(tool):
            texts = strings_in(ti)
        else:
            return 0
        read_tool = UPDATE_READS.get(tool.rsplit("__", 1)[-1])
        if read_tool:
            known = read_lines(data.get("transcript_path") or "", read_tool)
            if known is None:
                return 0  # 読まずに更新するのは fresh-read-gate が止める
            violations = [v for t in texts for v in lint_new(t, known)]
        else:
            voice = tool.endswith("__slack_send_message_draft") or (
                tool.endswith("__slack_send_message")
                and (bool(os.environ.get("SLACK_MENTION_SELF")) or str(ti.get("message")).startswith(VOICE_DM)))
            violations = [v for t in texts for v in lint(t, voice=voice)]
        if violations:
            print(json.dumps({"hookSpecificOutput": {
                "hookEventName": "PreToolUse", "permissionDecision": "deny",
                "permissionDecisionReason": report(violations)}}, ensure_ascii=False))
        return 0
    if event == "PostToolUse" and tool in ("Write", "Edit", "MultiEdit"):
        violations = [v for t, known in written_md(tool, ti) for v in lint_new(t, known, allow_off=True)]
        if violations:
            print(json.dumps({"decision": "block", "reason": f"{ti.get('file_path')} に書いた部分の" + report(violations)},
                             ensure_ascii=False))
    return 0


def main(argv: list[str]) -> int:
    if argv[:1] == ["--hook"]:
        return hook()
    if not argv:
        print(__doc__.strip(), file=sys.stderr)
        return 2
    found = False
    for name in argv:
        text = sys.stdin.read() if name == "-" else Path(name).read_text(errors="replace")
        for v in lint(text, allow_off=True):
            found = True
            print(f"{name}:{v}")
    return 1 if found else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
