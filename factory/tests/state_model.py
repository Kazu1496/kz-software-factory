"""job の状態遷移を、factory/bin/job の実際のコードを動かして全部たどる（明示状態のモデル検査）。

別の言語でモデルを書かず、本物の cmd_next・cmd_task・cmd_advance・cmd_feedback・cmd_answer・cmd_resolve などを、
到達できるすべての状態から打つ。モデルとコードがずれないので、遷移を変えると、この検査の結果も変わる。

確かめる性質（説明と限界: notes/harness/state-model.md）:
  next      job next が出した行は、そのまま実行できる（拒否されない）
  stall     自動で進む行も、待つ相手の書かれた行も無い状態が無い
  dead      どの状態からも done に着ける
  livelock  人が何もしなければ、必ず人の番か終わりで止まる（自動の手順だけで回り続けない）
  safety    PR を出すとき・done にするときに、検証・答え・作り直しが残っていない
  residue   拒否されたコマンドは、job の記録もファイルも変えない

使い方: python3 factory/tests/state_model.py [--record <フォルダ>] [<シナリオ>...]
  見つかった違反を、最初の状態からの手順付きで出す。
  --record: 合格したシナリオの指紋（実行したコードと設定のハッシュ）をフォルダに残し、次に同じ指紋なら飛ばす。
"""

import ast
import contextlib
import functools
import hashlib
import importlib.machinery
import importlib.util
import io
import json
import os
import re
import shutil
import sys
import tempfile
import time
import types
from collections import deque
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parents[2]
JOB_ID = "MDL-1/w"
HUMAN_WAITS = ("wait human", "wait answers", "wait step", "wait take-review")
TERMINAL = ("done", "abandoned")

PLAN = """# plan-{name}

## 受け入れ条件

| AC | 受け入れ条件 |
|---|---|
{acs}

## API 契約

なし

## リスク

{risk}

## 影響面

{surfaces}

## 道

{lane}

## 種別

{kind}

## やること

文言 0

## タスク分割

| タスク | リポ | ブランチ | 起点 | 依存 | 担当パス | AC |
|---|---|---|---|---|---|---|
{rows}
"""

# 1 つのシナリオに全部の割り込みを入れると、互いに関係の無いものの組み合わせで状態が増えるだけなので、割り込みの種類で分ける。
#   asks: 同時に開く問い（と、反映していない答え）の数の上限 / shape: 答えで影響面も変わる / posts: 人のレビューの投稿 /
#   stop: 権限の拒否などで、どの工程からでも needs-human に止める（上限・ESCALATE で止まる道は、これが無くても入る） /
#   env: 人が画面を起動・停止する / mutate: レビュアーが worktree を変える / reviewers: 役割の同じレビュアーを間引く
A, F = ("a", "be", [], None), ("f", "fe", [], None)
SCENARIOS = {
    "standard": dict(tasks=[A], asks=1, shape=True),
    "standard-posts": dict(tasks=[A], reviewers=["code"], posts=True),
    "standard-high": dict(tasks=[A], surfaces="money", risk="high", reviewers=["code", "adversarial"], mutate=True, asks=1),
    "refactor": dict(tasks=[A], kind="refactor", asks=1, reviewers=["code"], stop=True),
    "light": dict(tasks=[A], lane="light", reviewers=["code", "security"], asks=1, shape=True, env=True),
    "light-posts": dict(tasks=[A], lane="light", reviewers=["code", "security"], posts=True),
    "stacked": dict(tasks=[A, ("b", "be", ["a"], "a")], reviewers=["code"], asks=1),
    "screen": dict(tasks=[A, F], surfaces="ui", reviewers=["ux"]),
    "screen-answers": dict(tasks=[F], surfaces="ui", reviewers=["code"], asks=1),
    "tiny": dict(tasks=[A], kind="refactor", reviewers=["code"]),
    "bugfix": dict(tasks=[F], kind="bugfix", reviewers=["code"], extra={"repro_on_screen": True, "e2e": ["s1"]}, stop=True),
}


class MemPath(type(Path())):
    """work のフォルダの代わりになる、メモリ上のファイル（数十万回の読み書きをディスクでやらないため）。
    ここに無い操作を job が使い始めたら、本物のファイルが無いので例外になる。"""

    FILES, MTIMES, DIRS = {}, {}, set()

    def _text(self):
        if str(self) not in self.FILES:
            raise FileNotFoundError(str(self))
        return self.FILES[str(self)]

    def _parents(self):
        return {str(p) for p in self.parents}

    def read_text(self, *_, **__):
        return self._text()

    def read_bytes(self):
        return self._text().encode()

    def write_text(self, text, *_, **__):
        if str(self.parent) not in self.DIRS:
            raise FileNotFoundError(str(self.parent))
        self.FILES[str(self)], self.MTIMES[str(self)] = text, time.time()

    def exists(self, **_):
        return self.is_file() or self.is_dir()

    def is_file(self, **_):
        return str(self) in self.FILES

    def is_dir(self, **_):
        return str(self) in self.DIRS

    def is_symlink(self):
        return False

    def mkdir(self, mode=0o777, parents=False, exist_ok=False):
        if self.exists() and not exist_ok:
            raise FileExistsError(str(self))
        if not parents and str(self.parent) not in self.DIRS:
            raise FileNotFoundError(str(self.parent))
        self.DIRS.update({str(self), *self._parents()})

    def unlink(self, missing_ok=False):
        if not (self.is_file() or missing_ok):
            raise FileNotFoundError(str(self))
        self.FILES.pop(str(self), None)

    def replace(self, target):
        if self.is_dir():
            for path in [p for p in self.FILES if p.startswith(f"{self}/")]:
                self.FILES[str(target) + path[len(str(self)):]] = self.FILES.pop(path)
            self.DIRS.discard(str(self))
            self.DIRS.add(str(target))
        else:
            text = self._text()
            self.unlink()
            type(self)(target).write_text(text)

    rename = replace

    def glob(self, pattern, **_):
        depth, rx = pattern.count("/"), re.compile(re.escape(pattern).replace(r"\*", "[^/]*"))
        for path in sorted({*self.FILES, *self.DIRS}):
            rel = path[len(str(self)) + 1:] if path.startswith(f"{self}/") else ""
            if rel.count("/") == depth and rx.fullmatch(rel):
                yield type(self)(path)

    def iterdir(self):
        return self.glob("*")

    def stat(self, **_):
        text = self._text()
        return types.SimpleNamespace(st_mtime=self.MTIMES[str(self)], st_size=len(text.encode()))

    @classmethod
    def rmtree(cls, path):
        for p in [p for p in cls.FILES if p.startswith(f"{path}/")]:
            del cls.FILES[p]
        cls.DIRS -= {d for d in cls.DIRS if d == str(path) or d.startswith(f"{path}/")}


def load_job_module():
    """factory/bin/job を読み込む。環境変数は読み込みの間だけ変える（同じプロセスで流れるほかのテストに漏らさない）。"""
    env = {"FACTORY_SKIP_TICKET_SYNC": "1", "FACTORY_SKIP_TESTDB": "1", "FACTORY_CI_POLL_SEC": "0", "FACTORY_CI_GRACE_SEC": "0",
           "FACTORY_CI_SETTLE_SEC": "0"}
    loader = importlib.machinery.SourceFileLoader("factory_job_model", str(WORKSPACE / "factory/bin/job"))
    mod = importlib.util.module_from_spec(importlib.util.spec_from_loader("factory_job_model", loader))
    dont, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        with mock.patch.dict(os.environ, env):
            loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = dont
    return mod


class World:
    """1 つの状態（job.json とファイル）を置いて、本物のコマンドを打つ場所。"""

    def __init__(self, name):
        self.conf = {"kind": "feature", "risk": "low", "surfaces": "none", "lane": "standard", "extra": {}, "asks": 0,
                     "shape": False, "mutate": False, "posts": False, "env": False, "stop": False, **SCENARIOS[name]}
        self.root = Path(tempfile.mkdtemp(prefix="factory-model-"))
        self.m = load_job_module()
        self.work = MemPath("/model/MDL-1/works/w")
        self.jd = self.work / "job"
        self.text = "null"
        self.ci_result, self.seq = "pass", 0
        self.shared = dict(vars(self.m.RP))  # ほかのテストも読むモジュールなので、close で差し替えを戻す
        self.stub()

    def close(self):
        vars(self.m.RP).update(self.shared)
        shutil.rmtree(self.root, ignore_errors=True)

    # ---- 外の世界（git・GitHub・画面）だけを差し替える ----

    def stub(self):
        m = self.m
        pack = self.root / "pack"
        (pack / "adapters").mkdir(parents=True)
        repo = {"remote": "x/y", "ci_checks": "^test$", "light_lane": True}
        self.prod = m.P.Product(pack, {
            "name": "mdl", "ticket": {"pattern": r"MDL-\d+", "design_docs": "notes/mdl/design-docs"},
            "branch": {"pattern": "f/{ticket}", "hint": "", "bases": ["origin/main"]},
            "repos": {"be": {**repo, "path": "repos/be", "role": "be"}, "fe": {**repo, "path": "repos/fe", "role": "fe"}},
            "adapters": {"env": "adapters/env.sh", "regression-e2e": "adapters/e2e.sh"},
            "steps": {"before-done": [{"skill": "s1", "label": "工程"}]}})

        def head(t):
            return f"c{t['round']}"

        def prepare_worktree(job, tid):
            path = self.root / "wt" / tid
            path.mkdir(parents=True, exist_ok=True)
            job["tasks"][tid].update(worktree=str(path), base="origin/main")

        def prepare_integration(job):
            job["integration"] = {"branch": "i"}
            job["shot_tasks"], job["shot_by_hand"] = m.find_shot_tasks(job)

        def push(job):
            for tid, t in job["tasks"].items():
                t["pr"] = f"https://github.com/x/y/pull/{sorted(job['tasks']).index(tid) + 1}"
            return []

        def env_down(job):
            job["env"] = job["env_before"] = None

        def env_up(job, *_):
            job["env"] = {"branch": "i"}
            m.save(job)

        def env_before(job):
            if job["stage"] != "accepting" or not job.get("env") or not m.shoots(job) or job.get("env_before"):
                m.refuse("変更の前の画面を起動できない")
            job["env_before"] = {"branch": "b"}
            m.save(job)

        def checks(*_):
            return None if self.ci_result == "error" else [
                {"name": "test", "bucket": self.ci_result, "watched": True, "test": True, "link": ""}]

        def run(cmd, cwd=None, check=True):
            text = " ".join(map(str, cmd))
            for pattern, out in (("branch --show-current", None), ("rev-list --count", "1"), ("trace-ac.py", ""),
                                 ("spec-sync.py", ""), ("--json isDraft", "false")):
                if pattern in text:
                    at = f"{text} {cwd or ''} "
                    branch = next((t["branch"] for t in self.job["tasks"].values() if f"{t['worktree']} " in at), "") if out is None else out
                    return m.subprocess.CompletedProcess(cmd, 0, branch, "")
            raise AssertionError(f"差し替えていないコマンド: {text}")

        real_route = m.route

        def route(*args, **kw):
            picked = real_route(*args, **kw)
            return {r: v for r, v in picked.items() if r in self.conf["reviewers"]} if self.conf.get("reviewers") else picked

        const = {
            "route": route,
            "product_of": lambda job: self.prod, "parse_job_id": lambda arg: (self.prod, "MDL-1", "w"), "work_dir": lambda job_id: self.work, "now": lambda: "t", "log": lambda job, event: None, "run": run,
            "load": lambda job_id, verify=True: self.job, "save": self.save,
            "check_rules": lambda prod: None, "prepare_worktree": prepare_worktree, "setup_worktree": lambda *a: None,
            "worktree_clean": lambda t: True, "head": head, "current_head": head,
            "pr_problems": lambda job, tid: [], "thread_problems": lambda job, tid: [], "forbid_problems": lambda job, tid: [],
            "decisions_stamp": lambda job, tid: "d", "prepare_integration": prepare_integration,
            "screen_changes": lambda job, t: ["x"] if t["repo"] == "fe" else [],
            "push_and_open_prs": push, "env_down": env_down, "env_finish_up": env_up, "env_before_up": env_before,
            "envs_in_use": lambda: [], "destroy_envs": env_down, "is_self_pr": lambda *a: None, "ticket_hint": lambda job: "",
            "worktree_snapshot": lambda job: {tid: {"head": head(t), "status": "M" if (self.jd / "mutated").exists() else ""}
                                              for tid, t in job["tasks"].items()},
            "prepare_attack_test_db": lambda *a: None, "attack_db_line": lambda *a: "",
            "ci_checks": checks, "ci_dispatch_target": lambda *a: (None, None), "ledger_add": lambda *a: None,
            "ledger_rows": lambda *a: None, "ledger_decide": lambda *a: None, "append_spec_change": lambda *a: "",
        }
        for name, value in const.items():
            if not hasattr(m, name):
                raise AssertionError(f"factory/bin/job に {name} が無い（検査の差し替えを直す）")
            setattr(m, name, value)
        m.shutil = types.SimpleNamespace(rmtree=MemPath.rmtree, copy2=lambda src, dst: dst.write_text(src.read_text()))
        m.os = types.SimpleNamespace(environ=os.environ, getpid=os.getpid, kill=os.kill, replace=lambda src, dst: src.replace(dst))
        m.Path = m.RP.Path = lambda p: MemPath(p) if str(p).startswith("/model/") else Path(p)
        m.CONFIG["max_rounds"], m.CI_MAX_REWORK = 2, 1  # 上限の手前・ちょうど・超えたあとの 3 通りが出れば足りる
        m.RP.requirements = lambda *a, **k: {}
        m.RP.seeds = lambda *a: {}
        m.RP.stop_pages = lambda *a: []

    def save(self, job):
        self.text = json.dumps(job, ensure_ascii=False, sort_keys=True)

    # ---- 状態の出し入れ ----

    def initial(self):
        c, m = self.conf, self.m
        by_plan = {}
        for tid, repo, deps, base in c["tasks"]:
            by_plan.setdefault(repo, []).append((tid, repo, deps, base))
        files, n = {}, 0
        for plan, tasks in by_plan.items():
            rows, acs = [], []
            for tid, repo, deps, base in tasks:
                n += 1
                acs.append(f"| AC-{n} | x |")
                rows.append(f"| {tid} | {repo} | f/MDL-{n} | {base or 'origin/main'} | {', '.join(deps) or '—'} | {tid}/* | AC-{n} |")
            files[f"plan-{plan}.md"] = PLAN.format(name=plan, acs="\n".join(acs), rows="\n".join(rows), risk=c["risk"],
                                                  surfaces=c["surfaces"], lane=c["lane"], kind=c["kind"])
        files.update({f"job/spec-v1/{k}": v for k, v in list(files.items())})
        self.put("null", files)
        tasks, errors = m.read_tasks(sorted(self.work.glob("plan-*.md")))
        assert not errors, errors
        surfaces = m.read_surfaces(sorted(self.work.glob("plan-*.md")))[0]
        reviewers = m.route(c["risk"], surfaces, m.kind_profile(c["kind"], self.prod, c["lane"]))
        job = {"id": JOB_ID, "product": "mdl", "ticket": "MDL-1", "slug": "w", "stage": "building", "spec_version": 1, "kind": c["kind"],
               "lane": c["lane"], "risk": c["risk"], "surfaces": surfaces, "reviewers": reviewers,
               "attackers": m.default_attackers(reviewers)[:1], "review_round": 1, "review_used": 0, "questions": {}, "answers": {},
               "practice": False, **c["extra"],
               "tasks": {tid: {**t, "ticket": "MDL-1", "stage": "queued", "round": 0, "used": 0, "base": None, "worktree": None,
                               "test_db": None, "pr": None, "answers_seen": [], "pending": []} for tid, t in tasks.items()}}
        return self.freeze(job, files)

    @property
    def job(self):
        return json.loads(self.text)

    def put(self, text, files):
        self.text = text
        MemPath.FILES.clear()
        MemPath.DIRS.clear()
        MemPath.DIRS.update(self.dirs(files))
        at = time.time()
        for path, body in files.items():
            MemPath.FILES[f"{self.work}/{path}"], MemPath.MTIMES[f"{self.work}/{path}"] = body, at
        if text != "null":
            job = self.job
            for d in (self.m.review_dir(job), self.m.approve_dir(job)):  # 工程に入ったときに作られるフォルダ
                d.mkdir(parents=True, exist_ok=True)

    @functools.lru_cache(maxsize=100_000)
    def dirs_of(self, path):
        return MemPath(f"{self.work}/{path}")._parents()

    def dirs(self, files):
        return {str(self.jd), *self.jd._parents()}.union(*(self.dirs_of(p) for p in files))

    def read(self):
        n = len(str(self.work)) + 1
        return {p[n:]: text for p, text in MemPath.FILES.items()}

    def write(self, rel, text):
        path = self.jd / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)

    @staticmethod
    def freeze(job, files):
        return json.dumps(job, ensure_ascii=False, sort_keys=True), tuple(sorted(files.items()))

    def normalize(self, job, files):
        """通し番号（round・spec の版・答えの番号）を詰め、もう読まれない記録を捨てる。状態を有限にするためで、
        コマンドは番号の大小ではなく「今と同じか」だけを見るので、受け付けるかどうかは変わらない（test_state_model が確かめる）。"""
        if job["stage"] in TERMINAL:
            return self.freeze({"stage": job["stage"]}, {})
        rnd, m, stage = job["review_round"], self.m, job["stage"]
        for key in ("history", "ended", "abandoned", "lane_left", "budget_resolved", "attack_test_db_failed"):
            job.pop(key, None)
        # タスクの round は増えるだけ。今と違う round の検証の記録は、もう引き継がれない
        rounds = {tid: t["round"] for tid, t in job["tasks"].items()}

        def current(rec):
            return all(rounds[tid] == n for tid, n in rec["rounds"].items())

        ver = job.get("verified") or {}
        ver["review"] = {r: v for r, v in (ver.get("review") or {}).items() if current(v)}
        for key in ("accept", "shots"):
            if key in ver and not current(ver[key]):
                del ver[key]
        if "accept" in ver and ver["accept"]["spec"] != job["spec_version"] and not any(
                t["stage"] == "blocked" or t["pending"] for t in job["tasks"].values()):
            del ver["accept"]
        if "approve" in ver and ver["approve"]["spec"] != job["spec_version"]:
            del ver["approve"]
        if job.get("shots_skip") and not current(job["shots_skip"]):
            del job["shots_skip"]
        for key in ("review_waived", "review_carried", "review_spec", "worktree_baseline", "ci"):
            if key in job and job[key].get("round") != rnd:
                del job[key]
        job["agents_started"] = {k: "t" for k in job.get("agents_started", {})
                                 if k.endswith(f"@{rnd}") and stage not in ("building", "integrating", "accepting")
                                 and (m.is_light(job) or stage in ("reviewing", "approving") or stage == "needs-human"
                                      and job["needs_human"]["from"] in ("reviewing", "approving"))}
        if not m.accepts(job):
            job.pop("accept_used", None)
        job["review_pages"] = {k: v for k, v in job.get("review_pages", {}).items() if v["round"] == rnd}
        for key in ("accept", "shots", "integration"):
            n = job.get(f"{key}_round", 0)
            if f"{key}_started" in job:
                job[f"{key}_started"] = {"1": "t"} if str(n) in job[f"{key}_started"] and stage not in ("building", "integrating") else {}
        steps = {}
        for k, s in job.get("steps", {}).items():
            if s["state"] == "running" or s["review_round"] == rnd:
                steps[k] = {**s, "review_round": rnd, "summary": ""}
        job["steps"] = steps
        if job["stage"] != "needs-human":
            job.pop("needs_human", None)
        elif "needs_human" in job:
            job["needs_human"]["reason"] = "r"
            # どこから止まったかを見るのは resolve だけで、レビュー・approver・タスクの上限のほかは区別しない
            if job["needs_human"]["from"] not in ("reviewing", "approving") and not job["needs_human"]["from"].startswith("task "):
                job["needs_human"]["from"] = "building"
        if "ci_rework" in job:
            job["ci_rework"] = min(job["ci_rework"], m.CI_MAX_REWORK + 1)
        if "pr_shots" in job:
            job["pr_shots"] = "shots/round-1"

        # 問いと答え: 終わったものを捨て、番号を詰める
        opened = [q for q in sorted(job["questions"], key=m.id_num) if job["questions"][q]["status"] == "OPEN"]
        job["questions"] = {f"Q-{i}": job["questions"][q] for i, q in enumerate(opened, 1)}
        live = sorted({a for t in job["tasks"].values() for a in t["pending"]}, key=m.id_num)
        amap = {a: f"A-{i}" for i, a in enumerate(live, 1)}
        job["answers"] = {amap[a]: {**job["answers"][a], "questions": [], "spec_version": 0} for a in live}
        for t in job["tasks"].values():
            t["pending"] = [amap[a] for a in t["pending"]]
            t["answers_seen"] = sorted(amap[a] for a in t["answers_seen"] if a in amap)

        # ファイル: 今の round と、まだ参照される round だけ
        keep = {}
        reviews = {rnd: 1}
        refs = {v["round"] for v in ver["review"].values()} | set((job.get("review_carried") or {}).get("by", {}).values())
        for r in ver["review"]:
            refs.add(m.latest_review(job, r)[0])
        reviews = {n: i for i, n in enumerate(sorted((refs | {rnd}) - {0}), 1)}
        specs = {n: i for i, n in enumerate(sorted({job["spec_version"], *(v["spec"] for v in ver["review"].values()),
                                                    *([ver["accept"]["spec"]] if "accept" in ver else []),
                                                    *([job["review_spec"]["spec"]] if "review_spec" in job else []),
                                                    *([job["light_review"]["spec"]] if job.get("light_review") else [])}), 1)}
        simple = {"integration": job.get("integration_round", 0), "acceptance": job.get("accept_round", 0), "shots": job.get("shots_round", 0)}
        for path, text in files.items():
            if not path.startswith("job/"):
                keep[path] = text
                continue
            rel = path[4:]
            if x := re.fullmatch(r"spec-v(\d+)/(.+)", rel):
                if int(x[1]) in specs:
                    keep[f"job/spec-v{specs[int(x[1])]}/{x[2]}"] = text
            elif x := re.fullmatch(r"review/round-(\d+)/(.+)", rel):
                if int(x[1]) in reviews and not x[2].endswith("human.md"):
                    keep[f"job/review/round-{reviews[int(x[1])]}/{x[2]}"] = (
                        text if stage in ("reviewing", "needs-human") or text.startswith("VERDICT: PASS") else "VERDICT: CHANGES\n")
            elif x := re.fullmatch(r"approve/round-(\d+)/decision\.md", rel):
                if int(x[1]) == rnd:
                    keep[f"job/approve/round-{reviews[rnd]}/decision.md"] = text
            elif x := re.fullmatch(r"(integration|acceptance|shots)/round-(\d+)/(checks|result|regression|shots)\.(md|json)", rel):
                # 作り直し中は、前の回の失敗の中身を読まない（統合からは、受け入れ・撮影の回が新しくなる）
                old = stage == "building" or stage == "integrating" and x[1] != "integration"
                if int(x[2]) == simple[x[1]] and not (old and re.search("FAIL|NG|BLOCKED|blocked|{}", text)):
                    keep[f"job/{x[1]}/round-1/{x[3]}.{x[4]}"] = text
            elif x := re.fullmatch(r"tasks/(\w+)/round-(\d+)/checks\.md", rel):
                if int(x[2]) == rounds[x[1]] and job["tasks"][x[1]]["stage"] != "build":
                    keep[f"job/tasks/{x[1]}/round-1/checks.md"] = re.sub(r"COMMIT: \w+", "COMMIT: c1", text)
            elif x := re.fullmatch(r"answers/(A-\d+)\.md", rel):
                if x[1] in amap:
                    keep[f"job/answers/{amap[x[1]]}.md"] = "a\n"
            elif re.fullmatch(r"acceptance/viewpoints-[\w.-]+\.md|mutated", rel) or rel.endswith(("review.data.json", "review.posted.json")):
                if rel == "mutated" and not (stage in ("reviewing", "approving") or stage == "needs-human"
                                             and job["needs_human"]["from"] in ("reviewing", "approving")):
                    continue
                keep[path] = text
            elif re.fullmatch(r"tasks/\w+/build\.md", rel) and "BLOCKED" in text and job["tasks"][rel.split("/")[1]]["stage"] == "blocked":
                keep[path] = text

        # 投稿: 反映したものは、最後の判定が今の head のものかだけが効く
        untaken = {tid for tid, _ in m.untaken_posts(self.job)}
        for tid in rounds:
            path = f"job/review-page/{tid}/review.posted.json"
            if tid not in untaken:
                keep.pop(path, None)
            else:
                data = json.loads(keep[path])
                post = data["posts"][-1]
                post.update(at="n", head="c1" if post["head"] == f"c{rounds[tid]}" else "old")
                keep[path] = json.dumps(data)
        posts = {}
        for tid, recs in job.get("review_posts", {}).items():
            last = recs[-1]
            fresh = last["head"] == f"c{rounds[tid]}"
            posts[tid] = [{"key": "k", "head": "c1" if fresh else "old", "verdict": last["verdict"], "taken": "t"}]
        job["review_posts"] = posts

        # 番号の付け替え
        for tid, t in job["tasks"].items():
            t["round"] = min(t["round"], 1)
        for v in [*ver["review"].values(), *([ver["accept"]] if "accept" in ver else [])]:
            v["rounds"] = {tid: min(n, 1) for tid, n in v["rounds"].items()}
            v["spec"] = specs[v["spec"]]
        for v in ver["review"].values():
            v["round"] = reviews[v["round"]]
        for key in ("accept", "shots"):
            if key in ver:
                ver[key]["round"] = 1
        for rec in filter(None, (ver.get("shots"), job.get("shots_skip"))):
            rec["rounds"] = {tid: 1 for tid in rec["rounds"]}
        if "approve" in ver:
            ver["approve"] = {"round": reviews[rnd], "spec": specs[job["spec_version"]]}
        job["verified"] = ver
        new = reviews[rnd]
        for key in ("review_waived", "review_carried", "review_spec", "worktree_baseline", "ci"):
            if key in job:
                job[key]["round"] = new
        if "worktree_baseline" in job:
            job["worktree_baseline"]["tasks"] = {tid: {**b, "head": "c1"} for tid, b in job["worktree_baseline"]["tasks"].items()}
        if "review_carried" in job:
            job["review_carried"]["by"] = {r: reviews[n] for r, n in job["review_carried"]["by"].items()}
        if "review_spec" in job:
            job["review_spec"]["spec"] = specs[job["review_spec"]["spec"]]
        if job.get("light_review"):
            job["light_review"] = {"round": 1, "spec": specs[job["light_review"]["spec"]]}
        job["agents_started"] = {k.replace(f"@{rnd}", f"@{new}"): v for k, v in job["agents_started"].items()}
        for tid, v in job["review_pages"].items():
            data = self.jd / "review-page" / tid / "review.data.json"
            ready = data.exists() and data.stat().st_mtime >= v["at_epoch"]
            if not ready:
                keep.pop(f"job/review-page/{tid}/review.data.json", None)
            job["review_pages"][tid] = {"round": new, "at": "t", "at_epoch": 0}
        for s in job["steps"].values():
            s["review_round"] = new
        for key, n in (("integration_round", simple["integration"]), ("accept_round", simple["acceptance"]), ("shots_round", simple["shots"])):
            if key in job:
                job[key] = min(n, 1)
        job["review_round"], job["spec_version"] = new, specs[job["spec_version"]]
        return self.freeze(job, keep)

    # ---- コマンド ----

    def call(self, fn, *args, **kw):
        with contextlib.redirect_stdout(io.StringIO()) as out, contextlib.redirect_stderr(io.StringIO()):
            result = fn(*args, **kw)
        return result if result is not None else out.getvalue()

    def next(self):
        text = self.call(self.m.cmd_next, JOB_ID)
        return [ln for ln in text.splitlines() if ln.strip()]

    # ---- 打てる手 ----
    # (名前, 誰が, 手順, 拒否されてはいけないか)。誰が: auto = 自動（オーケストレーターとエージェント）/ human = 人 / event = 割り込み

    def moves(self, lines):
        m, job = self.m, self.job
        out = []

        def add(name, who, *steps, must=False):
            out.append((name, who, steps, must))

        def cmd(fn, *args, **kw):
            return lambda: self.call(fn, JOB_ID, *args, **kw)

        def put(rel, text):
            return lambda: self.write(rel, text)

        rnd = job["review_round"]
        reviewing = False
        for line in lines:
            words = line.split("  #")[0].split()
            # 並列に動くレビュアーは、互いに別のファイルに書くだけなので、1 つの順番で代表させる（割り込みは途中のどの状態にも入る）
            if words[:1] in (["review"], ["attack"]) or words[:2] in (["wait", "review"], ["wait", "attack"]):
                if reviewing:
                    continue
                reviewing = True
            if not words or words[0] == "#":
                if "worktree を変えた" in line:
                    add("変更を戻す", "auto", lambda: (self.jd / "mutated").unlink())
                continue
            verb, args = words[0], words[1:]
            if verb in ("start", "rebuild"):
                add(line, "auto", cmd(m.cmd_task, args[0], "build"), must=True)
            elif verb == "reopen":
                add(line, "auto", cmd(m.cmd_task, args[0], "rework"), must=True)
            elif verb == "block":
                add(line, "auto", cmd(m.cmd_task, args[0], "blocked", "上限"), must=True)
            elif verb == "design-accept":
                add(line, "auto", cmd(m.cmd_design_accept, args[0]), must=True)
            elif verb == "gate" and args[0] == "integration":
                for v in ("PASS", "FAIL"):
                    add(f"統合の gate {v}", "auto", put(f"integration/round-{job['integration_round']}/checks.md", f"GATE: {v}\n"))
            elif verb == "gate":
                t = job["tasks"][args[0]]
                path = f"tasks/{args[0]}/round-{t['round']}/checks.md"
                add(f"gate {args[0]} PASS → done", "auto", put(path, f"GATE: PASS\nCOMMIT: c{t['round']}\n"),
                    cmd(m.cmd_task, args[0], "done"), must=True)
                retry = t["used"] < m.max_rounds(job)
                add(f"gate {args[0]} FAIL → {'build' if retry else 'blocked'}", "auto", put(path, "GATE: FAIL\n"),
                    cmd(m.cmd_task, args[0], "build") if retry else cmd(m.cmd_task, args[0], "blocked", "上限"), must=True)
            elif verb == "advance":
                add(line, "auto", cmd(m.cmd_advance, args[0], "理由" if args[0] == "needs-human" else None), must=True)
            elif verb == "env":
                add(line, "auto", cmd(m.cmd_env, args[0]), must=True)
            elif verb == "accept":
                add(line, "auto", cmd(m.cmd_accept_start), must=True)
            elif verb == "regress":
                for v in ("PASS", "FAIL"):
                    add(f"回帰の E2E {v}", "auto", put(f"acceptance/round-{job['accept_round']}/regression.md", f"REGRESS: {v}\n"))
            elif verb == "shots":
                add(line, "auto", cmd(m.cmd_shots_start), must=True)
            elif verb == "resume":
                add(line, "auto", put(f"shots/round-{job['shots_round']}/shots.json", self.shots()))
            elif verb in ("review", "attack"):
                add(line, "auto", cmd(m.cmd_started, f"{verb}-{args[0]}"), must=True)
            elif verb == "approve":
                add(line, "auto", cmd(m.cmd_started, "approve"), must=True)
            elif verb == "review-page":
                add(line, "auto", cmd(m.cmd_review_page, args[0]), must=True)
            elif verb == "ci":
                for v in ("pass", "fail", "error"):
                    add(f"ci {v}", "auto", lambda v=v: self.ci(v), must=True)
            elif verb == "wait" and args[0] in job["tasks"]:
                tid = args[0]
                add(f"builder {tid} READY", "auto", lambda tid=tid: self.builder_ready(tid), cmd(m.cmd_task, tid, "gate"), must=True)
                add(f"builder {tid} BLOCKED", "auto", put(f"tasks/{tid}/build.md", "STATUS: BLOCKED\n"),
                    cmd(m.cmd_task, tid, "blocked"), must=True)
            elif verb == "wait" and args[0] == "design-accept":
                add(f"観点 {args[1]}", "auto", put(f"acceptance/viewpoints-{args[1]}", "v\n"))
            elif verb == "wait" and args[0] == "accept":
                acs = sorted(a for t in job["tasks"].values() for a in t["ac"])
                path = f"acceptance/round-{job['accept_round']}/result.md"
                for v, body in (("PASS", ""), ("BLOCKED", ""), *(("NG", f"| R | {a} | NG |\n") for a in acs)):
                    add(f"受け入れ {v} {body.strip()}", "auto", put(path, f"ACCEPT: {v}\n{body}"))
            elif verb == "wait" and args[0] == "shots":
                for name, text in (("ok", self.shots()), ("blocked", '{"blocked": "x"}'), ("invalid", "{}")):
                    add(f"撮影 {name}", "auto", put(f"shots/round-{job['shots_round']}/shots.json", text))
            elif verb == "wait" and args[0] == "attack":
                add(f"敵役 {args[1]}", "auto", put(f"review/round-{rnd}/adversarial/{args[1]}.md", "x\n"))
            elif verb == "wait" and args[0] == "review":
                r, bodies = args[1], [("PASS", "VERDICT: PASS\n")]
                for tid in sorted(job["tasks"]):
                    bodies.append((f"CHANGES {tid}", f"VERDICT: CHANGES\n\n## Findings\n1. {tid}/x.py:1 確度: 5\n"))
                if r == "code" and m.is_light(job):
                    bodies += [("PASS（auth に触れる）", "VERDICT: PASS\nSURFACES: auth\n"),
                               ("CHANGES（確度が低い）", "VERDICT: CHANGES\n\n## Findings\n1. a/x.py:1 確度: 1\n")]
                for name, text in bodies:
                    add(f"レビュー {r} {name}", "auto", put(f"review/round-{rnd}/review-{r}.md", text))
            elif verb == "wait" and args[0] == "approve":
                for v in ("APPROVE", "ESCALATE"):
                    add(f"approver {v}", "auto", put(f"approve/round-{rnd}/decision.md", f"{v}\n\n## 人に確かめること\nx\n"))
            elif verb == "wait" and args[0] == "review-page":
                add(f"レビュー画面 {args[1]}", "auto", put(f"review-page/{args[1]}/review.data.json", "{}"))
            elif verb not in ("wait", "hold", "none", "cleanup"):
                raise AssertionError(f"next の知らない行（検査に手を足す）: {line}")

        stage = job["stage"]
        if stage in TERMINAL:
            return out
        tids = sorted(job["tasks"])
        # 割り込み: 問い（書き損ねた new-*.md が後から起票されることもあるので、どの工程でも）・オーケストレーターが拒否で止める
        waiting = sum(len(t["pending"]) for t in job["tasks"].values())
        if not m.open_questions(job) and waiting < self.conf["asks"]:
            for tid in tids:
                add(f"問い {tid}", "event", lambda tid=tid: self.ask(tid), must=True)
        if stage != "needs-human" and self.conf["stop"]:
            add("止める（needs-human）", "event", cmd(m.cmd_advance, "needs-human", "拒否された"), must=True)
        if self.conf["mutate"] and stage in ("reviewing", "approving") and job.get("worktree_baseline", {}).get("round") == rnd and not (self.jd / "mutated").exists():
            add("レビュアーが worktree を変える", "event", put("mutated", "x"))
        # 人: 答え・決定・指摘・投稿
        others = [t for t in tids if len(tids) > 1]
        for qid in m.open_questions(job):
            add(f"答え {qid} 仮決定どおり", "human", cmd(m.cmd_answer, [qid], True, "x"), must=True)
            for what in ("text", "shape") if self.conf["shape"] else ("text",):
                for plan in sorted({t["plan"] for t in job["tasks"].values()}):
                    for flag in ("rework", "keep") if others else ("rework",):
                        picks = {flag: [t for t in others if t != job["questions"][qid]["task"]]}
                        add(f"答え {qid} {plan} の {what} を変える {flag}", "human", lambda p=plan, w=what: self.edit_plan(p, w),
                            cmd(m.cmd_answer, [qid], False, "x", **picks))
        if stage in ("human-review", "needs-human"):
            for targets in [[], *([[t] for t in tids] if others else [])]:
                add(f"feedback {' '.join(targets)}", "human", cmd(m.cmd_feedback, targets, "x"), must=True)
        if stage in ("reviewing", "needs-human"):
            add("resolve", "human", cmd(m.cmd_resolve, "x"))
        if stage == "needs-human":
            for to in sorted(m.transitions(job) - {"building"}):
                add(f"needs-human から {to}", "human", cmd(m.cmd_advance, to))
        if stage in ("accepting", "needs-human") and m.shoots(job):
            add("shots-skip", "human", cmd(m.cmd_shots_skip, "x"))
        if stage == "human-review":
            add("done", "human", cmd(m.cmd_advance, "done"))
            add("before-done を記録", "human", cmd(m.cmd_step, "before-done", "done", "x"), must=True)
            if self.conf["env"]:
                add("画面を起動", "human", cmd(m.cmd_env, "up"))
            if job.get("env"):
                add("画面を止める", "human", cmd(m.cmd_env, "down"), must=True)
            if self.conf["posts"]:
                if m.untaken_posts(job):
                    add("take-review", "human", cmd(m.cmd_take_review, {}), must=True)
                else:
                    for tid in tids:
                        for v in ("ok", "fix_next"):
                            add(f"投稿 {tid} {v}", "human", lambda tid=tid, v=v: self.post(tid, v))
        return out

    def shots(self):
        return json.dumps({"tasks": {tid: {"none": "変わらない"} for tid in self.job["shot_tasks"]}}, ensure_ascii=False)

    def ci(self, result):
        """job ci。終了コード 2 なら、オーケストレーターは出力を理由に止める（この手の中では止めず、続きは next に任せる）。"""
        self.ci_result = result
        code = self.call(self.m.cmd_ci, JOB_ID)
        if code == 2 and result == "error":
            self.call(self.m.cmd_advance, JOB_ID, "needs-human", "CI を待てない")

    def builder_ready(self, tid):
        self.call(self.m.cmd_inbox, JOB_ID, tid)
        self.write(f"tasks/{tid}/build.md", "STATUS: READY\n\n## 答えへの対応\n" + "\n".join(self.job["tasks"][tid]["pending"]) + "\n")

    def ask(self, tid):
        # 同じ文面の問いは二重に起票されないので、毎回変える
        self.write("questions/new-a.md", f"OPEN blocking\nTASK: {tid}\nAC: AC-1\nSPEC: x\n\n## 問い\nx{len(self.job['questions'])}\n\n## 仮決定\ny\n")
        self.call(self.m.cmd_ask, JOB_ID, "questions/new-a.md")

    def edit_plan(self, plan, what):
        path = self.work / plan
        text = path.read_text()
        text = re.sub(r"文言 (\d)", lambda x: f"文言 {1 - int(x[1])}", text)
        if what == "shape":
            text = text.replace("## 影響面\n\nnone", "## 影響面\n\nauth")
        path.write_text(text)

    def post(self, tid, intent):
        self.seq += 1
        self.write(f"review-page/{tid}/review.posted.json", json.dumps({"posts": [
            {"head": f"c{self.job['tasks'][tid]['round']}", "at": f"p{self.seq}", "event": "COMMENT", "intent": intent, "badges": {"must": 1}}]}))

    # ---- 状態の性質 ----

    def safety(self):
        """PR を出している・done の状態で、残っていてはいけないもの。"""
        m, job, bad = self.m, self.job, []
        if job["stage"] == "done":
            if m.pending_tasks(job):
                bad.append("反映していない答えがあるのに done")
            if m.open_questions(job):
                bad.append("答えの無い問いがあるのに done")
            if any(t["stage"] != "done" for t in job["tasks"].values()):
                bad.append("終わっていないタスクがあるのに done")
            if m.untaken_posts(job):
                bad.append("反映していない投稿があるのに done")
            if m.page_tasks(job) and ((job.get("ci") or {"failed": 1}).get("failed") or job["ci"]["round"] != job["review_round"]):
                bad.append("CI が通っていないのに done")
        return bad

    def entry_safety(self, old):
        """human-review に入った直後に、検証が揃っているか。"""
        m, job, bad = self.m, self.job, []
        if job["stage"] != "human-review" or old == "human-review":
            return bad
        if m.pending_tasks(job) or m.open_questions(job):
            bad.append("答え待ちを残して PR を出した")
        if any(t["stage"] != "done" for t in job["tasks"].values()):
            bad.append("終わっていないタスクを残して PR を出した")
        if m.is_light(job):
            if not m.light_reviewed(job) or m.lane_breaks(job):
                bad.append("軽い道のレビューを通さずに PR を出した")
            return bad
        verdicts = m.review_verdicts(job)
        if any(v != "VERDICT: PASS" and r not in m.waived_reviewers(job) for r, v in verdicts.items()):
            bad.append(f"レビューが揃わずに PR を出した: {verdicts}")
        if m.accepts(job) and m.first_line(m.accept_dir(job) / "result.md") != "ACCEPT: PASS":
            bad.append("受け入れテストを通さずに PR を出した")
        if m.regresses(job) and m.first_line(m.accept_dir(job) / "regression.md") != "REGRESS: PASS":
            bad.append("回帰の E2E を通さずに PR を出した")
        if m.first_line(m.integration_dir(job) / "checks.md") != "GATE: PASS":
            bad.append("統合の gate を通さずに PR を出した")
        return bad


class Result:
    def __init__(self, name):
        self.name, self.states, self.edges, self.violations, self.taken, self.seconds = name, 0, 0, {}, set(), 0.0

    def add(self, kind, what, trace):
        """同じ違反は、いちばん短い手順の 1 件だけ残す。"""
        key = (kind, what)
        if key not in self.violations:
            self.violations[key] = trace


def explore(name, limit=800_000, progress=False, patch=None):
    """シナリオの全状態を幅優先でたどり、性質を確かめる。patch(job のモジュール) は、わざと壊して検査器を確かめるとき用。"""
    world, res = World(name), Result(name)
    if patch:
        patch(world.m)
    began = time.monotonic()
    try:
        first = world.initial()
        ids, states, parent = {first: 0}, [first], [None]
        succ = []  # 状態ごとの [(行き先, 誰が)]
        stage = ["building"]
        queue = deque([0])

        def trace(i, *more):
            path = []
            while parent[i] is not None:
                i, label = parent[i]
                path.append(label)
            return [*reversed(path), *more]

        while queue:
            i = queue.popleft()
            text, files = states[i][0], dict(states[i][1])
            old = stage[i]
            if old in TERMINAL:
                succ.append([])
                continue
            world.put(text, files)
            out = []
            lines = world.next()
            moves = world.moves(lines)
            if old not in TERMINAL and not any(who == "auto" for _, who, _, _ in moves) \
                    and not any(ln.startswith(HUMAN_WAITS) for ln in lines):
                res.add("stall", f"{old}: next が次に動く人も手も出さない（{' / '.join(lines) or '空'}）", trace(i))
            for label, who, steps, must in moves:
                world.put(text, files)
                try:
                    for n, step in enumerate(steps):
                        if n == len(steps) - 1:
                            before = (world.text, world.read())
                        step()
                except world.m.Refused as e:
                    why = str(e).splitlines()[0]
                    if must:
                        res.add("next" if who == "auto" else "command", f"{old}: 「{label.split('  #')[0]}」が拒否された: {why}", trace(i, label))
                    if (world.text, world.read()) != before:
                        res.add("residue", f"{old}: 拒否されたのに記録が変わった: {label.split('  #')[0]}（{why}）", trace(i, label))
                    continue
                raw_files = world.read()
                new = world.job["stage"]
                res.taken.add((world.job["lane"], old, new))
                for bad in world.entry_safety(old) + world.safety():
                    res.add("safety", f"{old} → {new}: {bad}", trace(i, label))
                state = world.normalize(world.job, raw_files)
                j = ids.get(state)
                if j is None:
                    j = ids[state] = len(states)
                    if j >= limit:
                        raise AssertionError(f"{name}: 状態が {limit} を超えた。シナリオか normalize を見直す。ここまでの違反: {res.violations}")
                    states.append(state)
                    parent.append((i, label.split("  #")[0]))
                    stage.append(new)
                    queue.append(j)
                out.append((j, who))
                res.edges += 1
            succ.append(out)
            if progress and len(succ) % 2000 == 0:
                print(f"  {name}: {len(succ)} / {len(states)}", file=sys.stderr)

        res.states = len(states)
        check_reach(res, states, succ, stage, trace)
        check_livelock(res, succ, stage, trace)
        res.table = {(lane, a, b) for lane, table in (("standard", world.m.JOB_TRANSITIONS), ("light", world.m.LIGHT_TRANSITIONS))
                     for a, to in table.items() for b in to}
    finally:
        world.close()
    res.seconds = time.monotonic() - began
    return res


def check_reach(res, states, succ, stage, trace):
    """どの状態からも done に着けるか（後ろ向きにたどる）。"""
    pred = [[] for _ in states]
    for i, out in enumerate(succ):
        for j, _ in out:
            pred[j].append(i)
    ok = {i for i, s in enumerate(stage) if s == "done"}
    if not ok:
        res.add("dead", "done に着く道が 1 つも無い", [])
    todo = list(ok)
    while todo:
        for i in pred[todo.pop()]:
            if i not in ok:
                ok.add(i)
                todo.append(i)
    for i, s in enumerate(stage):
        if i not in ok:
            res.add("dead", f"{s}: ここから done に着けない", trace(i))


def check_livelock(res, succ, stage, trace):
    """自動の手だけの輪が無いか（深さ優先で、たどっている途中の状態に戻るか）。"""
    color = [0] * len(succ)
    for root in range(len(succ)):
        if color[root]:
            continue
        color[root] = 1
        stack = [(root, iter(succ[root]))]
        while stack:
            i, it = stack[-1]
            for j, who in it:
                if who != "auto":
                    continue
                if color[j] == 1:
                    res.add("livelock", f"{stage[j]}: 自動の手だけで同じ状態に戻る", trace(i, f"→ {stage[j]} に戻る"))
                elif color[j] == 0:
                    color[j] = 1
                    stack.append((j, iter(succ[j])))
                    break
            else:
                color[i] = 2
                stack.pop()


# ---- 合格の記録（変わっていなければ飛ばす） ----

class Trace:
    """シナリオを流す間に、実行したこのリポの関数と、読んだこのリポのファイルを集める（1 プロセスに 1 つ）。"""

    def __init__(self):
        self.funcs, self.files, self.on = {}, set(), True
        mon = sys.monitoring
        mon.use_tool_id(mon.COVERAGE_ID, "state_model")
        mon.register_callback(mon.COVERAGE_ID, mon.events.PY_START, self.started)
        mon.set_events(mon.COVERAGE_ID, mon.events.PY_START)
        sys.addaudithook(self.audit)

    @staticmethod
    def rel(path):
        path = os.path.realpath(path)
        inside = path.startswith(f"{WORKSPACE}{os.sep}") and "__pycache__" not in path
        return os.path.relpath(path, WORKSPACE) if inside else None

    def started(self, code, _offset):
        if not code.co_filename.startswith("<") and (rel := self.rel(code.co_filename)):
            self.funcs.setdefault(rel, set()).add(code.co_qualname.split(".<locals>")[0])
        return sys.monitoring.DISABLE

    def audit(self, event, args):
        if self.on and event == "open" and isinstance(args[0], str) and os.path.isabs(args[0]) and (rel := self.rel(args[0])):
            self.files.add(rel)

    def close(self):
        self.on = False
        sys.monitoring.set_events(sys.monitoring.COVERAGE_ID, 0)
        sys.monitoring.free_tool_id(sys.monitoring.COVERAGE_ID)
        code = {p: sorted(names) for p, names in self.funcs.items()}
        return {"code": code, "data": sorted(self.files - set(code))}


def code_text(source, used):
    """実行した関数と、関数の外の文だけを文字にする。コメント・docstring・実行していない関数の中身は入れない。
    実行していない関数も名前と引数は残すので、関数を足して別の定義を隠したときも変わる。"""
    tree = ast.parse(source)

    def strip(node, prefix):
        for child in ast.iter_child_nodes(node):
            if isinstance(child, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef)):
                name = prefix + child.name
                if ast.get_docstring(child, clean=False) is not None:
                    child.body = child.body[1:] or [ast.Pass()]
                if isinstance(child, ast.ClassDef):
                    strip(child, name + ".")
                elif name not in used:
                    child.body = [ast.Pass()]
            else:
                strip(child, prefix)

    if ast.get_docstring(tree, clean=False) is not None:
        tree.body = tree.body[1:]
    strip(tree, "")
    return ast.dump(tree)


def fingerprint(name, seen, root=WORKSPACE):
    """seen（Trace の結果）が触れたコードとファイルの、今の中身のハッシュ。読めないファイルがあれば例外。"""
    parts = [name, sys.version]
    for path, used in sorted(seen["code"].items()):
        parts += [path, code_text((root / path).read_text(), set(used))]
    for path in seen["data"]:
        parts += [path, (root / path).read_text()]
    return hashlib.sha256("\0".join(parts).encode()).hexdigest()


def passed_before(folder, name):
    try:
        rec = json.loads((folder / f"{name}.json").read_text())
        return rec["fingerprint"] == fingerprint(name, rec["seen"])
    except (OSError, SyntaxError, ValueError, KeyError):  # 記録が無い・読めない・形が違うなら流す
        return False


def main(argv):
    folder = None
    if argv[:1] == ["--record"]:
        folder, argv = Path(argv[1]), argv[2:]
        folder.mkdir(parents=True, exist_ok=True)
    bad, taken, table = 0, set(), set()
    for name in argv or SCENARIOS:
        if folder and passed_before(folder, name):
            print(f"{name}: 前に合格したときから、検査が通るコードが変わっていないので飛ばす")
            continue
        seen = Trace() if folder else None
        res = explore(name, progress=True)
        seen = seen and seen.close()
        print(f"{name}: 状態 {res.states}・遷移 {res.edges}・違反 {len(res.violations)}（{res.seconds:.0f} 秒）")
        for (kind, what), path in res.violations.items():
            bad += 1
            print(f"  [{kind}] {what}\n      手順: " + " ⇒ ".join(path))
        if seen and not res.violations:
            (folder / f"{name}.json").write_text(json.dumps({"fingerprint": fingerprint(name, seen), "seen": seen}, ensure_ascii=False))
        taken |= res.taken
        table |= res.table
    if not argv and not folder:  # 全シナリオを流したときだけ、使われない遷移が分かる
        print("表にあるのに一度も通らなかった遷移: " + (", ".join(f"{lane} {a} → {b}" for lane, a, b in sorted(table - taken)) or "なし"))
    return 1 if bad else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
