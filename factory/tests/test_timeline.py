"""job のステップ（工程 × round）と、成果物・判断・仮決定・コストの振り分け（factory/lib/timeline.py・costs.py）のテスト。

履歴の文言は factory/bin/job の log() が書く形にそろえる。トランスクリプトは Claude Code のサブエージェントの形
（<セッション>/subagents/agent-*.jsonl と .meta.json）を最小限で作る。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import json
import os
import sys
import tempfile
import unittest
from unittest import mock
from pathlib import Path

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import costs as C  # noqa: E402
import timeline as T  # noqa: E402

PRICES = {"claude-opus-5-5": {"input": 4.0, "output": 20.0, "cache_write_5m": 5.0, "cache_write_1h": 8.0, "cache_read": 0.2}}


def h(at, event):
    return {"at": f"2026-11-28T{at}:00Z", "event": event}


def sample_job():
    return {
        "id": "TASK-9001/sample", "stage": "done", "spec_version": 2,
        "created": "2026-11-28T10:00:00Z", "ended": "2026-11-28T15:00:00Z",
        "tasks": {"api": {"repo": "backend"}},
        "questions": {"Q-1": {"task": "api", "blocking": True, "asked": "2026-11-28T10:20:00Z", "status": "ANSWERED", "answer": "A-1"},
                      "Q-2": {"task": "api", "blocking": False, "asked": "2026-11-28T10:30:00Z", "status": "OPEN"}},
        "answers": {"A-1": {"questions": ["Q-1"], "matches": False, "changed": ["plan-be.md"], "spec_version": 2,
                            "at": "2026-11-28T12:30:00Z"}},
        "agents_started": {"review-code@1": "2026-11-28T11:30:00Z", "approve@2": "2026-11-28T13:40:00Z"},
        "history": [
            h("10:00", "create: タスク api / リスク high"),
            h("10:01", "task api: queued → build（round 1）"),
            h("10:20", "ask Q-1（api、blocking）"),
            h("10:50", "task api: build → gate"),
            h("11:00", "building → integrating（統合 round 1（factory/x））"),
            h("11:10", "integrating → reviewing"),
            h("12:00", "reviewing → building（rework: api）"),
            h("12:01", "task api: rework → build（round 2）"),
            h("12:30", "answer A-1（Q-1、作り直し: api）"),
            h("13:00", "building → integrating（統合 round 2（factory/x））"),
            h("13:30", "integrating → approving"),
            h("14:00", "approving → human-review（PR: api https://github.com/o/r/pull/1）"),
            h("15:00", "human-review → done"),
        ],
    }


class TimelineCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        self.jd = root / "job"
        files = {
            "spec-v1/plan-be.md": "# plan\n", "spec-v2/plan-be.md": "# plan v2\n",
            "tasks/api/build.md": "STATUS: READY\n\n## 仮決定\n- Q-2（未回答）: 空の番号はダミーとみなさない\n- 一覧の並びは更新日の新しい順（spec に無い）\n",
            "tasks/api/round-1/checks.md": "GATE: PASS\n", "tasks/api/round-2/checks.md": "GATE: FAIL\n",
            "tasks/api/round-2/checks.log": "log\n",
            "integration/round-1/checks.md": "GATE: PASS\n",
            "review/round-1/review-code.md": "VERDICT: CHANGES\n\n## Findings\n1. a.py:1 x\n2. b.py:2 y\n",
            "approve/round-2/decision.md": "APPROVE\n\n## Summary\n- ok\n",
            "questions/Q-1.md": "ANSWERED\n\n## 問い\n対象を絞るか\n\n## 仮決定\nA。絞る\n",
            "questions/Q-2.md": "OPEN non-blocking\n\n## 問い\n空はダミーか\n\n## 仮決定\nダミーとみなさない\n",
            "answers/A-1.md": "ANSWERED spec-v2\n\n## 答え\n絞ったうえで名義も外す\n",
        }
        for rel, text in files.items():
            p = self.jd / rel
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        (self.jd / "job.json").write_text(json.dumps(sample_job()))
        self.transcripts = root / "transcripts"
        os.environ["FACTORY_TRANSCRIPTS"] = str(self.transcripts)

    def tearDown(self):
        os.environ.pop("FACTORY_TRANSCRIPTS", None)
        self.tmp.cleanup()

    def transcript(self, name, agent, prompt, messages):
        d = self.transcripts / "session" / "subagents"
        d.mkdir(parents=True, exist_ok=True)
        lines = [{"type": "user", "message": {"content": prompt}, "timestamp": "2026-11-28T00:00:00.000Z"}]
        for i, (at, out) in enumerate(messages):
            lines.append({"type": "assistant", "timestamp": f"2026-11-28T{at}:00.000Z",
                          "message": {"id": f"{name}-{i}", "model": "claude-opus-5-5",
                                      "usage": {"input_tokens": 0, "output_tokens": out, "cache_read_input_tokens": 1_000_000}}})
        (d / f"{name}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        (d / f"{name}.meta.json").write_text(json.dumps({"agentType": agent}))

    def timeline(self):
        return T.timeline(sample_job(), self.jd, PRICES)


class StepsTest(TimelineCase):
    def test_steps_follow_job_transitions_and_count_passes(self):
        steps = self.timeline()["steps"]
        self.assertEqual([s["stage"] for s in steps],
                         ["building", "integrating", "reviewing", "building", "integrating", "approving", "human-review", "done"])
        self.assertEqual([s["pass"] for s in steps], [1, 1, 1, 2, 2, 2, 2, 2])
        self.assertEqual(steps[0]["rounds"], ["api r1"])
        self.assertEqual(steps[1]["rounds"], ["統合 r1"])
        self.assertIn("review r1", steps[2]["rounds"])

    def test_artifacts_are_placed_in_the_step_that_made_them(self):
        steps = self.timeline()["steps"]
        where = {f["path"]: s["i"] for s in steps for f in s["files"]}
        self.assertEqual(where["spec-v1/plan-be.md"], 0)
        self.assertEqual(where["questions/Q-1.md"], 0)
        self.assertEqual(where["tasks/api/round-1/checks.md"], 0)
        self.assertEqual(where["integration/round-1/checks.md"], 1)
        self.assertEqual(where["review/round-1/review-code.md"], 2)
        self.assertEqual(where["tasks/api/round-2/checks.md"], 3)
        self.assertEqual(where["answers/A-1.md"], 3)
        self.assertEqual(where["spec-v2/plan-be.md"], 3)  # 答えで plan を直した時刻
        self.assertEqual(where["tasks/api/build.md"], 3)  # 最後の build
        self.assertEqual(where["approve/round-2/decision.md"], 5)

    def test_work_files_are_not_primary(self):
        files = {f["path"]: f["primary"] for s in self.timeline()["steps"] for f in s["files"]}
        self.assertTrue(files["tasks/api/round-2/checks.md"])
        self.assertFalse(files["tasks/api/round-2/checks.log"])

    def test_unknown_files_are_job_wide(self):
        self.assertEqual([f["path"] for f in self.timeline()["unplaced"]], ["job.json"])

    def test_decisions_carry_verdicts_findings_and_the_outcome(self):
        steps = self.timeline()["steps"]
        review = {d["who"]: d for d in steps[2]["decisions"]}
        self.assertEqual(review["review-code"]["text"], "VERDICT: CHANGES・指摘 2")
        self.assertEqual(review["review-code"]["tone"], "stop")
        self.assertEqual(review["→ 実装"]["text"], "rework: api")
        human = next(d for d in steps[3]["decisions"] if d["who"].startswith("人の答え"))
        self.assertEqual(human["text"], "作り直し: 絞ったうえで名義も外す")
        gate = next(d for d in steps[3]["decisions"] if d["kind"] == "gate")
        self.assertEqual((gate["text"], gate["tone"]), ("GATE: FAIL", "stop"))

    def test_provisional_lists_questions_and_builder_decisions(self):
        prov = self.timeline()["provisional"]
        self.assertEqual([(q["id"], q["status"], q["provisional"]) for q in prov["questions"]],
                         [("Q-1", "作り直し", "A。絞る"), ("Q-2", "未回答", "ダミーとみなさない")])
        self.assertEqual([(b["question"], b["text"]) for b in prov["builder"]],
                         [("Q-2", "Q-2（未回答）: 空の番号はダミーとみなさない"), (None, "一覧の並びは更新日の新しい順（spec に無い）")])


class CostTest(TimelineCase):
    def test_a_resumed_builder_is_split_by_message_time(self):
        prompt = f"Job: TASK-9001/sample. Job folder: {self.jd}/. Task: api. Repo: backend."
        self.transcript("builder", "factory-builder", prompt, [("10:10", 1000), ("12:10", 2000)])
        steps = self.timeline()["steps"]
        self.assertEqual(steps[0]["cost"]["output"], 1000)
        self.assertEqual(steps[3]["cost"]["output"], 2000)
        self.assertIn("factory-builder（api）", steps[3]["by_agent"])
        self.assertEqual(steps[3]["cost"]["models"]["claude-opus-5-5"]["output"], 2000)
        merged = C.merge(C.merge(C.empty(), steps[0]["cost"]), steps[3]["cost"])
        self.assertEqual(merged["models"]["claude-opus-5-5"]["messages"], 2)
        # 出力 1000 × $20/M + キャッシュ読込 1M × $0.2/M
        self.assertAlmostEqual(steps[0]["cost"]["usd"], 0.02 + 0.2)

    def test_messages_before_the_job_was_created_are_prior(self):
        prompt = f"Job: TASK-9001/sample. Job folder: {self.jd}/."
        self.transcript("old", "factory-review-code", prompt, [("09:00", 500)])
        tl = self.timeline()
        self.assertEqual(tl["cost"]["prior"]["output"], 500)
        self.assertEqual(sum(s["cost"]["output"] for s in tl["steps"]), 0)
        # 前の試行の分は、今の job の合計とエージェントごとにも入れない
        self.assertEqual(tl["cost"]["total"]["messages"], 0)
        self.assertEqual(tl["cost"]["by_agent"], {})

    def main_session(self, name, user_texts, messages):
        """メインのセッションのトランスクリプト（直下の *.jsonl）。user_texts の後に assistant のメッセージが続く。"""
        self.transcripts.mkdir(parents=True, exist_ok=True)
        lines = [{"type": "user", "message": {"content": t}} for t in user_texts]
        for i, (at, out) in enumerate(messages):
            lines.append({"type": "assistant", "timestamp": f"2026-11-28T{at}:00.000Z",
                          "message": {"id": f"{name}-{i}", "model": "claude-opus-5-5", "usage": {"output_tokens": out}}})
        (self.transcripts / f"{name}.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")

    def test_the_factory_run_session_counts_as_the_orchestrator(self):
        self.main_session("orch", ["<system-reminder>x</system-reminder>", "Task:\n/factory run TASK-9001/sample\n"],
                          [("10:05", 700), ("12:05", 300)])
        self.main_session("cmd", ["<command-name>/factory</command-name>\n<command-args>run TASK-9001/sample</command-args>"],
                          [("12:06", 40)])
        self.main_session("design", ["<command-name>/factory-design</command-name>\n<command-args>TASK-9001</command-args>",
                                     "/factory run TASK-9002/other"], [("10:06", 9999)])
        tl = self.timeline()
        self.assertEqual(tl["cost"]["by_agent"][C.ORCHESTRATOR]["output"], 1040)
        self.assertEqual(tl["steps"][0]["cost"]["output"], 700)
        self.assertEqual(tl["cost"]["total"]["output"], 1040)

    def test_factory_run_late_in_a_session_is_not_the_orchestrator(self):
        self.main_session("late", [f"q{i}" for i in range(C.ORCHESTRATOR_SCAN_USERS)] + ["/factory run TASK-9001/sample"],
                          [("10:05", 700)])
        self.assertEqual(self.timeline()["cost"]["total"]["messages"], 0)

    def test_split_prior(self):
        msgs = [{"at": "2026-11-28T09:59:59Z"}, {"at": "2026-11-28T10:00:00Z"}, {"at": "Z"}]
        now, prior = C.split_prior(msgs, "2026-11-28T10:00:00Z")
        self.assertEqual([m["at"] for m in prior], ["2026-11-28T09:59:59Z"])
        self.assertEqual(len(now), 2)
        self.assertEqual(C.split_prior(msgs, None), (msgs, []))

    def test_other_jobs_transcripts_are_ignored(self):
        self.transcript("other", "factory-builder", "Job: X. Job folder: /elsewhere/job/.", [("10:10", 999)])
        self.assertEqual(self.timeline()["cost"]["total"]["messages"], 0)

    def test_split_lines_of_one_message_count_once_with_the_largest_output(self):
        prompt = f"Job folder: {self.jd}/."
        d = self.transcripts / "s" / "subagents"
        d.mkdir(parents=True)
        msg = lambda out: {"type": "assistant", "timestamp": "2026-11-28T10:10:00.000Z",  # noqa: E731
                           "message": {"id": "m1", "model": "claude-opus-5-5", "usage": {"output_tokens": out}}}
        (d / "a.jsonl").write_text("\n".join(json.dumps(x) for x in [{"type": "user", "message": {"content": prompt}},
                                                                       msg(10), msg(300), msg(20)]) + "\n")
        msgs = C.messages(self.jd, PRICES)
        self.assertEqual([m["tokens"]["output"] for m in msgs], [300])
        self.assertEqual(msgs[0]["agent"], "unknown")

    def test_a_transcript_whose_first_line_is_an_attachment_still_counts(self):
        """#453: 2 本目以降のサブエージェントは 1 行目が queued_command の attachment で、プロンプトは 2 行目以降。"""
        d = self.transcripts / "s" / "subagents"
        d.mkdir(parents=True)
        msg = lambda mid, at, out: {"type": "assistant", "timestamp": f"2026-11-28T{at}:00.000Z",  # noqa: E731
                                    "message": {"id": mid, "model": "claude-opus-5-5", "usage": {"output_tokens": out}}}
        lines = [{"type": "attachment", "attachment": {"type": "queued_command", "prompt": "x"}},
                 msg("early", "10:09", 50),
                 {"type": "user", "message": {"content": f"Job: TASK-9001/sample. Job folder: {self.jd}/. Task: api."}},
                 msg("m1", "10:10", 700)]
        (d / "a.jsonl").write_text("\n".join(json.dumps(x) for x in lines) + "\n")
        (d / "a.meta.json").write_text(json.dumps({"agentType": "factory-builder"}))
        msgs = C.messages(self.jd, PRICES)
        self.assertEqual([m["tokens"]["output"] for m in msgs], [50, 700])
        self.assertEqual({(m["agent"], m["task"]) for m in msgs}, {("factory-builder", "api")})

    def test_unchanged_transcripts_are_not_read_again(self):
        prompt = f"Job folder: {self.jd}/. Task: api."
        self.transcript("builder", "factory-builder", prompt, [("10:10", 100)])
        self.assertEqual(len(C.messages(self.jd, PRICES)), 1)
        with mock.patch.object(C, "_read_subagent", side_effect=AssertionError("読み直した")):
            self.assertEqual(len(C.messages(self.jd, PRICES)), 1)
        # 書き足されたトランスクリプトは読み直す
        self.transcript("builder", "factory-builder", prompt, [("10:10", 100), ("10:20", 200)])
        msgs = C.messages(self.jd, PRICES)
        self.assertEqual([m["tokens"]["output"] for m in msgs], [100, 200])
        self.assertEqual({(m["agent"], m["task"]) for m in msgs}, {("factory-builder", "api")})

    def test_cache_hit(self):
        self.assertEqual(C.cache_hit({"input": 10, "cache_write": 30, "cache_read": 60}), 0.6)
        self.assertIsNone(C.cache_hit(C.empty()))


if __name__ == "__main__":
    unittest.main()
