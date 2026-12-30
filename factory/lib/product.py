"""プロダクトパック（products/<名前>/product.json）を読む。

エンジン（factory/bin/*）はプロダクトの名前・リポ名・チケットの形を持たない。job のチケットの形から
パックを選び、リポの一覧・ブランチの形・起点・設計資料の置き場所・アダプタをパックから読む。

product.json の項目は products/README.md を参照。
"""

from __future__ import annotations

import fnmatch
import json
import os
import re
import subprocess
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
# テストでは FACTORY_ROOT で repos/ と notes/ の置き場所を、FACTORY_PRODUCTS でパックの置き場所を差し替える
ROOT = Path(os.environ.get("FACTORY_ROOT") or WORKSPACE)
PRODUCTS = Path(os.environ.get("FACTORY_PRODUCTS") or WORKSPACE / "products")
SLUG = r"[a-z0-9][a-z0-9-]*"
SKILLS = WORKSPACE / ".claude" / "skills"
# パックが skill を宣言できる工程。before-done: human-review のあと done の前（設計セッションが skill を回し、
# 最後に `job step <job> before-done done` で記録する。記録が無いと advance done が拒否する）
STEPS = {"before-done": "human-review のあと done の前"}
# job の時点（チケットのステータスを進める契機）。パックの ticket_status.targets がこれごとに「どの役のチケットをどこまで」を決める。
# 順に進む。reviewed・merged は GitHub の PR の事実（gh）で決まり、job の工程には無い（done のあとに起きる）
MILESTONES = {
    "created": "job create（設計ゲートを通した）",
    "pr-opened": "PR を出した（human-review）",
    "human-ok": "人の OK（job done）",
    "reviewed": "PR がほかの人のレビューで Approve された",
    "merged": "PR がマージされた",
}


class ProductError(Exception):
    pass


class Product:
    def __init__(self, directory: Path, data: dict):
        self.dir = directory
        self.data = data
        self.name = data["name"]
        self.ticket_pattern = data["ticket"]["pattern"]
        self.design_docs = ROOT / data["ticket"]["design_docs"]
        # 見送りで別のチケットに回したと読むキー（人の PR レビューのスレッドを resolve する）。無ければ ticket.pattern
        self.defer_patterns = data["ticket"].get("defer_patterns") or [self.ticket_pattern]
        self.ticket_url = data["ticket"].get("url")  # 例 https://tickets.example.com/browse/{ticket}。無ければリンクを出さない
        self.repos = data["repos"]
        for repo, spec in self.repos.items():  # repos/ の symlink の取り違えを job create が拒否できるよう、全リポに要る
            if not re.fullmatch(r"[\w.-]+/[\w.-]+", str(spec.get("remote") or "")):
                raise ValueError(f"repos.{repo}.remote が無いか `owner/name` の形ではない（{repo_path_hint(spec)} の origin で確かめて書く）")
            pbt = spec.get("pbt")
            if pbt is not None:  # gate が読む形（壊れていると gate が checks.md を書く前に落ちる）
                req = pbt.get("requires") or {}
                if not (isinstance(pbt.get("patterns"), list) and pbt["patterns"] and isinstance(req.get("files"), list)
                        and req["files"] and isinstance(req.get("pattern"), str)):
                    raise ValueError(f"repos.{repo}.pbt は {{\"patterns\": [正規表現], \"requires\": {{\"files\": [glob], \"pattern\": 正規表現}}}} の形で書く")
                if not isinstance(pbt.get("markers", []), list):
                    raise ValueError(f"repos.{repo}.pbt.markers は正規表現の並びで書く")
                for pattern in [*pbt["patterns"], req["pattern"], *pbt.get("markers", [])]:
                    try:
                        re.compile(pattern)
                    except re.error as e:
                        raise ValueError(f"repos.{repo}.pbt の正規表現が壊れている: {pattern!r}（{e}）") from None
        self.bases = data["branch"]["bases"]
        self._branch_re = re.compile(data["branch"]["pattern"].replace("{ticket}", f"(?P<ticket>{self.ticket_pattern})", 1)
                                     .replace("{ticket}", f"(?:{self.ticket_pattern})"))
        self.pr = data.get("pr", {})  # PR のタイトル・本文の形（任意。title_pattern・ticket_link）
        self.task_ticket_specs = data.get("task_tickets", [])  # タスク分割に足す欄（案件・テストチケットなど）
        # 工程 → 呼び出す skill（{"skill", "label"}、または順に回すその並び）。無い工程は飛ばす
        self.steps = {name: (spec if isinstance(spec, list) else [spec])
                      for name, spec in (data.get("steps") or {}).items()}
        # job の時点ごとに進めるチケットのステータス（任意）。無いパックはステータスを扱わない
        self.ticket_status = data.get("ticket_status") or {}
        # work が実装する要件のチケット（SAMPLE は REQ）に求める記録（任意。継承しない）。無いパックは確かめない
        self.requirement = data.get("requirement") or {}
        # 設計の段で Jira に書く項目（任意。継承しない）。{item, kinds, headings?, link_pattern?, forbidden?, rule?, where?}。job create が記録を求める
        self.design_records = data.get("design_records") or []
        # 影響面（plan の「## 影響面」）のどれかに当たる job では、gate がリポの pbt の設定でプロパティベーステストを求める（任意。継承しない）
        self.pbt_surfaces = data.get("pbt_surfaces") or []
        # plan の「## API 契約」を突き合わせるリポの API の決まり（任意。継承しない。無いパックは照合しない）
        self.api_contract = data.get("api_contract") or {}
        if self.api_contract and {k: type(v) for k, v in self.api_contract.items()} != {"source": str, "prefix": str, "verbs": list, "except": list}:
            raise ValueError("api_contract は source（決まりの場所）・prefix（対象のパス）・verbs（動詞のリスト）・except（照合しない入口のリスト）で書く")

    # ---- チケット・ブランチ 00000000-0000-4000-8000-000000000001-------------
    def url_for(self, ticket: str) -> str | None:
        return self.ticket_url.replace("{ticket}", ticket) if self.ticket_url else None

    def owns_ticket(self, ticket: str) -> bool:
        return re.fullmatch(self.ticket_pattern, ticket) is not None

    def branch_ok(self, branch: str) -> bool:
        return self._branch_re.fullmatch(branch) is not None

    def branch_ticket(self, branch: str) -> str | None:
        """ブランチ名の `{ticket}` の部分。PR のチケット（job のチケットと違うことがある）。パターンに無ければ None。"""
        m = self._branch_re.fullmatch(branch)
        return m.group("ticket") if m and "ticket" in m.groupdict() else None

    def pr_spec(self, repo: str | None = None) -> dict:
        """PR の形（title_pattern・title_hint・ticket_link）。リポの `pr` があれば、パックの `pr` をその項目だけ上書きする
        （PR のタイトルの慣習がリポごとに違うとき）。"""
        return {**self.pr, **((self.repos.get(repo) or {}).get("pr") or {})} if repo else dict(self.pr)

    def pr_problems(self, ticket: str | None, title: str, body: str, forbidden: list[str],
                    sections: list[tuple[str, str, str]] = (), repo: str | None = None,
                    worktree: str | Path | None = None) -> list[str]:
        """PR のタイトル・本文がパックの形に合わないところ。ticket は PR のチケット（分からなければ None で、
        チケットを使う確認を飛ばす）、forbidden は書いてはいけない語（ブランチ名・job 名）、
        sections は (本文の見出し, 欄の名前, チケット)。その見出しの節にそのチケットのリンクが要る。
        repo はタスクのリポ（リポの `pr` があれば、その形で確かめる。リポの pull_request_template の見出しも照合する）、
        worktree はそのテンプレートを読む場所（無ければリポのチェックアウト）。"""
        errors = []
        spec = self.pr_spec(repo)
        pattern = spec.get("title_pattern")
        if pattern and ticket and not re.fullmatch(pattern.replace("{ticket}", re.escape(ticket)), title):
            errors.append(f"タイトルが {spec.get('title_hint') or pattern} の形ではない（チケットは {ticket}）: {title!r}")
        for word in forbidden:
            if word in title:
                errors.append(f"タイトルにブランチ名・job 名 {word!r} が入っている: {title!r}")
        if self.ticket_url:
            link = re.escape(self.ticket_url).replace(re.escape("{ticket}"), r"([^\s)\]>|?#]+)")
            for key in re.findall(link, body):
                m = re.match(self.ticket_pattern, key)
                if m and m.group(0) != key:
                    errors.append(f"チケットのリンクのキーが {key!r}（チケットの番号のあとに余計な文字。ブランチ名・job 名を書いていないか）")
            first = re.search(link, body)
            if spec.get("ticket_link") and ticket and (not first or first.group(1) != ticket):
                errors.append(f"本文で最初のチケットのリンクが {self.url_for(ticket)} ではない（"
                              f"{'今は ' + first.group(1) if first else 'リンクが無い'}。リポの Actions が最初のリンクをブランチ名の番号に書き換える）")
            for heading, column, value in sections:
                text = section_text(body, heading)
                if text is None:
                    errors.append(f"本文に「{heading}」の見出しが無い（{column} {value} のリンクを書く）")
                elif not re.search(re.escape(self.url_for(value)) + r"(?![\w-])", text):
                    errors.append(f"「{heading}」に{column}のリンク {self.url_for(value)} が無い")
        errors += self.template_problems(body, repo, worktree)
        return errors

    def template_problems(self, body: str, repo: str | None, worktree: str | Path | None) -> list[str]:
        """リポの pull_request_template（repo_rules のうち名前に pull_request_template を含むもの）に対して、
        本文が持たない `##` 見出しと、本文に残っているテンプレートの注意書き（HTML コメント。リポの `pr.template_keep` にあるものは残してよい）。
        テンプレートが無ければ空。"""
        if not repo or repo not in self.repos:
            return []
        root = Path(worktree) if worktree else self.repo_path(repo)
        have = {m.group(1).strip() for m in re.finditer(r"^##[ \t]+(.+?)\s*$", body, re.M)}
        errors = []
        for pattern in self.repos[repo].get("repo_rules", []):
            if "pull_request_template" not in pattern:
                continue
            for path in sorted(root.glob(pattern)):
                if not path.is_file():
                    continue
                text = path.read_text()
                want = [m.group(1).strip() for m in re.finditer(r"^##[ \t]+(.+?)\s*$", text, re.M)]
                missing = [h for h in want if h not in have]
                if missing:
                    errors.append(f"pr.md にリポのテンプレート {path.name} の見出しが無い: "
                                  + "、".join(f"## {h}" for h in missing) + "（テンプレートの見出しをそのまま使う）")
                keep = self.pr_spec(repo).get("template_keep", [])
                kept = [c for c in re.findall(r"<!--.*?-->", text, re.S) if c.strip() in body and c.strip() not in keep]
                if kept:
                    errors.append(f"pr.md にテンプレート {path.name} の注意書き（HTML コメント）が残っている: {kept[0][:40]!r}（消す）")
        return errors

    # ---- 工程の skill 00000000-0000-4000-8000-000000000001------------------
    def steps_for(self, name: str) -> list[dict]:
        """工程（STEPS のどれか）でパックが順に回す skill（{"skill", "label"}）の並び。宣言が無ければ空（その工程は飛ばす）。"""
        return [spec for spec in self.steps.get(name) or [] if spec and spec.get("skill")]

    def step(self, name: str) -> dict | None:
        """工程で最初に回す skill。宣言が無ければ None。"""
        specs = self.steps_for(name)
        return specs[0] if specs else None

    def step_problems(self) -> list[str]:
        """steps の書き方の誤り（知らない工程・skill が無い・同じ skill を 2 回）。"""
        errors = []
        for name, specs in self.steps.items():
            if name not in STEPS:
                errors.append(f"{self.name}: 知らない工程 {name!r}（{', '.join(STEPS)} のどれか）")
                continue
            skills = [str(spec.get("skill", "")) for spec in specs if spec is not None]
            for skill in skills:
                if not (SKILLS / skill / "SKILL.md").is_file():
                    errors.append(f"{self.name}: 工程 {name} の skill が無い: {SKILLS}/{skill}/SKILL.md")
            for spec in specs:
                check = (spec or {}).get("done_check")
                if check is not None and not ((WORKSPACE / str(check)).is_file() and os.access(WORKSPACE / str(check), os.X_OK)):
                    errors.append(f"{self.name}: 工程 {name} の done_check が無いか実行できない: {WORKSPACE / str(check)}")
            if len(set(skills)) != len(skills):
                errors.append(f"{self.name}: 工程 {name} に同じ skill が 2 回ある（記録が分けられない）")
        return errors

    # ---- チケットのステータス 00000000-0000-4000-8000-000000000001-----------
    def ticket_role(self, column: str) -> str | None:
        """タスクのチケットの欄（PR のチケットは "pr"、ほかは task_tickets の column）の役（workflows の名前）。扱わなければ None。"""
        return (self.ticket_status.get("roles") or {}).get(column)

    def ticket_target(self, role: str, milestone: str) -> str | None:
        """時点 milestone までに、役 role のチケットを進めておくステータス（その時点以前で最後に決まっているもの）。無ければ None。"""
        targets = self.ticket_status.get("targets") or {}
        found = None
        for m in MILESTONES:
            found = (targets.get(m) or {}).get(role) or found
            if m == milestone:
                return found
        return found

    def ticket_workflow(self, role: str) -> list[dict]:
        """役のワークフロー（[{"status", "next" | "auto"}]。next は次のステータスへの遷移名、auto は Jira の自動化が
        次のステータスへ進める段の説明（人もエージェントも遷移させず、待って確かめる）。最後の段はどちらも無い）。"""
        return list((self.ticket_status.get("workflows") or {}).get(role) or [])

    def ticket_path(self, role: str, target: str) -> list[tuple[str, str, str]]:
        """ワークフローの先頭から target までの [(今のステータス, 遷移名, 自動化の説明)]。今のステータスから target までの分を順に進める。
        自動化の段は遷移させずに待つ。遷移名も自動化も空の段は、まだ確かめていない（見つからなければ人に伝えて止まる）。"""
        path = []
        for step in self.ticket_workflow(role):
            if step["status"] == target:
                return path
            path.append((step["status"], step.get("next") or "", step.get("auto") or ""))
        return path

    def ticket_direct_only(self, role: str) -> bool:
        """役のチケットを、base が branch.bases の PR（ほかの PR に積んでいない PR）の事実だけで進めるか。"""
        return role in (self.ticket_status.get("direct_prs_only") or [])

    @property
    def base_branches(self) -> set[str]:
        """branch.bases のブランチ名（origin/ を除く）。"""
        return {b.split("/", 1)[1] if b.startswith("origin/") else b for b in self.bases}

    def ticket_order(self, role: str, status: str) -> int:
        """ワークフローでのステータスの位置（無ければ -1）。"""
        names = [s["status"] for s in self.ticket_workflow(role)]
        return names.index(status) if status in names else -1

    def ticket_status_problems(self) -> list[str]:
        """ticket_status の書き方の誤り（知らない時点・役・ワークフローに無いステータス・遷移名の抜け）。"""
        ts = self.ticket_status
        if not ts:
            return []
        errors = []
        workflows = ts.get("workflows") or {}
        columns = {"pr"} | {spec["column"] for spec in self.task_ticket_specs}
        records = {spec["item"] for spec in self.design_records}
        for column, role in (ts.get("roles") or {}).items():
            if column not in columns | records:
                errors.append(f"{self.name}: ticket_status.roles の欄 {column!r} が無い（pr か task_tickets の column か design_records の item）")
            if role not in workflows:
                errors.append(f"{self.name}: ticket_status.roles の役 {role!r} に workflows が無い")
        for role, steps in workflows.items():
            for i, step in enumerate(steps):
                if not step.get("status"):
                    errors.append(f"{self.name}: workflows.{role} の {i + 1} 段目に status が無い")
                if i == len(steps) - 1 and (step.get("next") or step.get("auto")):
                    errors.append(f"{self.name}: workflows.{role} の最後の段 {step.get('status')} に next か auto がある（先の段を書く）")
                if step.get("next") and step.get("auto"):
                    errors.append(f"{self.name}: workflows.{role} の段 {step.get('status')} に next と auto の両方がある（どちらか 1 つ）")
        for role in ts.get("order") or []:
            if role not in workflows:
                errors.append(f"{self.name}: ticket_status.order の役 {role!r} に workflows が無い")
        for role in ts.get("direct_prs_only") or []:
            if role not in workflows:
                errors.append(f"{self.name}: ticket_status.direct_prs_only の役 {role!r} に workflows が無い")
        for milestone, by_role in (ts.get("targets") or {}).items():
            if milestone not in MILESTONES:
                errors.append(f"{self.name}: ticket_status.targets の知らない時点 {milestone!r}（{', '.join(MILESTONES)} のどれか）")
                continue
            for role, status in (by_role or {}).items():
                if role not in workflows:
                    errors.append(f"{self.name}: targets.{milestone} の役 {role!r} に workflows が無い")
                elif self.ticket_order(role, status) < 0:
                    errors.append(f"{self.name}: targets.{milestone}.{role} の {status!r} が workflows.{role} に無い")
        for column, step in (ts.get("by_step") or {}).items():
            if column not in columns:
                errors.append(f"{self.name}: ticket_status.by_step の欄 {column!r} が無い")
            if step not in STEPS:
                errors.append(f"{self.name}: ticket_status.by_step.{column} の知らない工程 {step!r}")
        guide = ts.get("guide")
        if guide and not (self.dir / guide).is_file():
            errors.append(f"{self.name}: ticket_status.guide が無い: {self.dir / guide}")
        return errors

    # ---- 要件のチケットの記録（requirement）-----------------------------------
    @property
    def requirement_pattern(self) -> str:
        return self.requirement.get("pattern") or ""

    def owns_requirement(self, key: str) -> bool:
        return bool(self.requirement_pattern) and re.fullmatch(self.requirement_pattern, key) is not None

    def requirement_fields(self) -> dict[str, str]:
        """記録に要る項目 → Jira 等の項目 ID（例 {"business": "customfield_10001"}）。"""
        return dict(self.requirement.get("fields") or {})

    def asset_target(self, rec: dict) -> bool:
        """要件が資産計上の判断の対象か（対象事業が asset.business で、開発規模の値に asset.sizes のどれかを含む）。"""
        asset = self.requirement.get("asset") or {}
        return bool(asset) and self.asset_business(rec) \
            and any(s in str(rec.get("size") or "") for s in asset.get("sizes") or [])

    def asset_business(self, rec: dict) -> bool:
        """要件の対象事業が、資産計上の対象の事業か（止めたときにペンディング・開発中止の指定が要る）。"""
        asset = self.requirement.get("asset") or {}
        return bool(asset.get("business")) and str(rec.get("business") or "").strip() == asset["business"]

    @property
    def asset_notify(self) -> str:
        """資産性の判断の依頼を送る先（Slack のチャンネルの URL）。記録するメッセージの URL はこれで始まる。"""
        return (self.requirement.get("asset") or {}).get("notify") or ""

    def requirement_spec_problems(self) -> list[str]:
        """requirement の書き方の誤り。"""
        req = self.requirement
        if not req:
            return []
        errors = []
        if not req.get("pattern"):
            errors.append(f"{self.name}: requirement.pattern が無い（要件のチケットの番号の正規表現）")
        fields = req.get("fields") or {}
        for name in ("business", "size"):
            if not fields.get(name):
                errors.append(f"{self.name}: requirement.fields.{name} が無い（Jira 等の項目 ID）")
        asset = req.get("asset")
        if asset:
            for name in ("business", "sizes", "notify"):
                if not asset.get(name):
                    errors.append(f"{self.name}: requirement.asset.{name} が無い")
        guide = req.get("guide")
        if guide and not (self.dir / guide).is_file():
            errors.append(f"{self.name}: requirement.guide が無い: {self.dir / guide}")
        return errors

    @property
    def branch_hint(self) -> str:
        return self.data["branch"].get("hint") or self.data["branch"]["pattern"]

    # ---- リポ 00000000-0000-4000-8000-000000000001-------------------------
    def repo_path(self, repo: str) -> Path:
        return ROOT / self.repos[repo]["path"]

    def remote_problem(self, repo: str) -> str | None:
        """リポの origin がパックの `remote` と違えば理由（`repos/` の symlink が別のリポを指している）。合えば None。"""
        path = self.repo_path(repo)
        res = subprocess.run(["git", "-C", str(path), "config", "--get", "remote.origin.url"], capture_output=True, text=True)
        url = res.stdout.strip()
        want = self.repos[repo]["remote"]
        if normalize_remote(url) == want.lower():
            return None
        return (f"{repo}: {path} の origin が {url or '（無い）'} で、パックの remote {want} と違う"
                f"（repos/ の symlink が別のリポを指していないか。`readlink {path}` を確かめ、{want} のチェックアウトに張り替える）")

    def role(self, repo: str) -> str:
        return self.repos.get(repo, {}).get("role", "")

    def setup_script(self, repo: str) -> Path | None:
        """worktree を切ったあとの準備のスクリプト（repos.<リポ>.setup。パックからの相対）。無ければ None。"""
        rel = self.repos.get(repo, {}).get("setup")
        return self.dir / rel if rel else None

    def flag(self, repo: str, key: str) -> bool:
        return bool(self.repos.get(repo, {}).get(key, False))

    def screen_globs(self, repo: str) -> list[str]:
        """画面の見た目に関わるファイルの glob（repos.<リポ>.screens）。無ければ、fe のリポは全部・ほかは無し。"""
        spec = self.repos.get(repo, {})
        return spec.get("screens", ["*"] if self.role(repo) == "fe" else [])

    def screen_files(self, repo: str, files: list[str]) -> list[str]:
        """files のうち、画面の見た目に関わるもの（テストは除く）。"""
        tests = self.repos.get(repo, {}).get("test_globs", [])
        return [f for f in files if any(fnmatch.fnmatch(f, g) for g in self.screen_globs(repo))
                and not any(fnmatch.fnmatch(f, g) for g in tests)]

    def can_shoot(self, repo: str) -> bool:
        """env アダプタがこのリポの画面を起動できるか。起動できないリポは repos.<リポ>.env を false にする（撮影は人）。"""
        return self.adapter("env") is not None and self.repos.get(repo, {}).get("env", True)

    def test_db_name(self, ticket: str, suffix: str) -> str:
        prefix = self.data.get("test_db_prefix", "")
        return f"{prefix}{ticket.lower().replace('-', '')}_{suffix.replace('-', '_')}"

    # ---- アダプタ・チェック 00000000-0000-4000-8000-000000000001---------------
    def adapter(self, kind: str) -> Path | None:
        """env・testdb・login のスクリプト。パックに無ければ None（その工程は飛ばす）。"""
        rel = self.data.get("adapters", {}).get(kind)
        return self.dir / rel if rel else None

    @property
    def checks_dir(self) -> Path:
        return Path(os.environ.get("FACTORY_CHECKS_DIR") or self.dir / "checks")

    @property
    def login_account(self) -> str:
        return os.environ.get("FACTORY_ACCEPT_LOGIN") or self.data.get("accept", {}).get("login_account", "")

    @property
    def accept_enabled(self) -> bool:
        """env アダプタがあっても受け入れテストを流さないパックは accept.enabled を false にする（画面はスクリーンショットにだけ使う）。"""
        return bool(self.data.get("accept", {}).get("enabled", True))

    @property
    def accept_be_base(self) -> str:
        """FE だけの job の受け入れテストで起動する BE の既定の起点（plan の「## 受け入れテストの BE」が無いとき）。無ければ空。"""
        return self.data.get("accept", {}).get("be_base", "")

    @property
    def e2e_dir(self) -> Path | None:
        """E2E のリグレッションシナリオのリポ（e2e.repo。ROOT からのパス）。シナリオのパスはここからの相対。無ければ None。"""
        repo = self.data.get("e2e", {}).get("repo")
        return ROOT / repo if repo else None

    @property
    def e2e_repos(self) -> dict[str, str]:
        """E2E を流す画面に要るリポと、job に無いときに切る起点（e2e.repos）。"""
        return dict(self.data.get("e2e", {}).get("repos", {}))

    def repos_of_role(self, role: str) -> list[str]:
        return sorted(r for r in self.repos if self.role(r) == role)

    def chain_dirs(self) -> list[Path]:
        """このパックと継承元（extends）のディレクトリ。チェック・アダプタ・ルールが継承元のファイルを使うので、改変チェックは全部を見る。"""
        dirs, cur, seen = [self.dir], self, {self.name}
        while cur.data.get("extends"):
            cur = by_name(cur.data["extends"])
            if cur.name in seen:
                break
            seen.add(cur.name)
            dirs.append(cur.dir)
        return dirs

    # ---- job の置き場所 00000000-0000-4000-8000-000000000001-----------------
    def job_files(self):
        if not self.design_docs.is_dir():
            return []
        return [p for p in self.design_docs.glob("*/works/*/job/job.json") if self.owns_ticket(p.parents[3].name)]


def normalize_remote(url: str) -> str:
    """git の remote の URL（https・ssh・scp 形式・`.git` 付き）を、小文字の `owner/name` にそろえる。読めなければ空。"""
    m = re.search(r"[:/]([^/:\s]+)/([^/:\s]+?)(?:\.git)?/*$", url.strip())
    return f"{m.group(1)}/{m.group(2)}".lower() if m else ""


def repo_path_hint(spec: dict) -> str:
    return spec.get("path", "repos/<名前>")


def section_text(body: str, heading: str) -> str | None:
    """Markdown の見出しが heading で始まる節の本文（次の同じか上の階層の見出しまで）。"""
    lines = body.splitlines()
    for i, line in enumerate(lines):
        m = re.match(r"(#+)\s*(.*)", line)
        if m and m.group(2).startswith(heading):
            level, out = len(m.group(1)), []
            for nxt in lines[i + 1:]:
                n = re.match(r"(#+)\s", nxt)
                if n and len(n.group(1)) <= level:
                    break
                out.append(nxt)
            return "\n".join(out)
    return None


def load_all() -> tuple[list[Product], dict[str, str]]:
    """読めたパックと、読めなかったパック（ディレクトリ名 → 理由）。壊れたパックがほかのプロダクトを止めないように分ける。"""
    good, broken = [], {}
    for path in sorted(PRODUCTS.glob("*/product.json")):
        try:
            good.append(Product(path.parent, json.loads(path.read_text())))
        except (KeyError, TypeError, ValueError, re.error) as e:
            broken[path.parent.name] = f"{path}: 読めない（{type(e).__name__}: {e}）"
    return good, broken


def all_products() -> list[Product]:
    return load_all()[0]


def by_name(name: str) -> Product:
    good, broken = load_all()
    for p in good:
        if p.name == name:
            return p
    if name in broken:
        raise ProductError(broken[name])
    raise ProductError(f"プロダクトのパックが無い: {name}（{PRODUCTS}/<名前>/product.json）")


def for_ticket(ticket: str, slug: str | None = None, product: str | None = None) -> Product:
    """チケットのパック。チケットの種別はボードで、プロダクトとは限らない（同じ種別を複数のパックが持てる）。

    決め方: 1. product（呼び出しで指定した名前） 2. チケットに合うパックが 1 つならそれ
    3. 複数なら、slug の work のディレクトリ（と、あれば job.json の product）があるパック。
    """
    good, broken = load_all()
    if product:
        p = by_name(product)
        if not p.owns_ticket(ticket):
            raise ProductError(f"チケット {ticket!r} はパック {p.name} のチケット（{p.ticket_pattern}）に合わない"
                               f"（このプロダクトでこの種別のチケットを扱うなら、パックの ticket.pattern に足す）")
        return p
    hits = [p for p in good if p.owns_ticket(ticket)]
    if not hits:
        known = ", ".join(f"{p.name}（{p.ticket_pattern}）" for p in good) or "なし"
        extra = "".join(f"\n- {msg}" for msg in broken.values())
        raise ProductError(f"チケット {ticket!r} に合うプロダクトが無い。パック: {known}"
                           + (f"\n読めないパックがある（これのチケットかもしれない）:{extra}" if broken else ""))
    if len(hits) == 1:
        return hits[0]
    if slug:
        placed = [p for p in hits if (p.design_docs / ticket / "works" / slug).is_dir()]
        if len(placed) == 1:
            return placed[0]
        for p in placed:
            jf = p.design_docs / ticket / "works" / slug / "job" / "job.json"
            try:
                name = json.loads(jf.read_text()).get("product") if jf.exists() else None
            except ValueError:
                name = None
            if name == p.name:
                return p
    raise ProductError(f"チケット {ticket!r} に合うプロダクトが複数ある: {', '.join(p.name for p in hits)}"
                       f"（work をそのプロダクトの design_docs の下に置き、job create に --product <名前> を付ける）")


def parse_job_id(arg: str, product: str | None = None) -> tuple[Product, str, str]:
    """`<チケット>/<work-slug>` を (パック, チケット, slug) にする。product はパックの名前（job create の --product）。"""
    m = re.fullmatch(rf"([^/\s]+)/({SLUG})", arg)
    if not m:
        raise ProductError(f"job は <チケット>/<work-slug> で書く（例: TASK-1234/sample-option）: {arg!r}")
    return for_ticket(m.group(1), m.group(2), product), m.group(1), m.group(2)


def all_job_files() -> list[Path]:
    return sorted({f for p in all_products() for f in p.job_files()})  # design_docs を共有するパックで重ねない
