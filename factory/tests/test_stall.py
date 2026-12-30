"""job の止まりの判定（factory/lib/stall.py）と、insights・セッションの読み取り・ダッシュボードの通知とのつなぎのテスト。

履歴の文言は factory/bin/job の log() が書く形にそろえる。文言を変えたらここも直す。
実行: factory/tests/run.sh（ワークスペースのルートで）
"""

import json
import os
import sys
import tempfile
import time
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest import mock

WORKSPACE = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WORKSPACE / "factory" / "lib"))
import interventions as I  # noqa: E402
import sessions as S  # noqa: E402
import stall as ST  # noqa: E402

from factory.tests.test_dashboard import load_dashboard  # noqa: E402

CONF = {"start_min": 60, "idle_min": 60, "machine_min": 180, "human_min": 240}
MIN = 60
CREATE = "create: 種別 feature / タスク api, web / リスク medium"


def at(text):
    return datetime.strptime(f"2026-{text}", "%Y-%m-%d %H:%M").replace(tzinfo=timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def epoch(text):
    return S.epoch(at(text))


def job(*events, stage="building", ended=None, tasks=("api", "web")):
    return {"id": "BOARD-1/x", "stage": stage, "created": at(events[0][0]), "ended": ended and at(ended),
            "tasks": {t: {} for t in tasks}, "history": [{"at": at(a), "event": e} for a, e in events]}


def team_day():
    """週の利用上限で止まった job（build のまま 91.5 時間）。"""
    return job(("12-17 03:10", CREATE), ("12-17 03:12", "task api: queued → build（round 1）"),
               ("12-17 04:00", "task api: build → gate"), ("12-17 04:10", "task api: gate → done"),
               ("12-17 05:22", "task web: rework → build（round 4）"), ("12-21 00:49", "task web: build → gate"),
               ("12-21 01:00", "building → integrating（統合 round 1）"), ("12-21 01:10", "integrating → reviewing"),
               ("12-21 01:40", "reviewing → approving"), ("12-21 01:50", "approving → human-review（PR: …）"),
               ("12-21 01:55", "review-page web（round 1）"), ("12-21 03:16", "human-review → done"),
               stage="done", ended="12-21 03:16")


def session(**kw):
    return {"session_id": "abcdef0123", "name": "factory: BOARD-1/x", "live": True, "status": "idle", "active_at": 0, "error": None, **kw}


class PastTest(unittest.TestCase):
    def spans(self, j):
        return [(s["role"], round(s["sec"] / 3600, 1)) for s in ST.stalls(j, CONF)]

    def test_team_day_builder_gap(self):
        self.assertEqual(self.spans(team_day()), [("builder", 91.5)])

    def test_team_day_is_not_autonomous(self):
        t = I.summarize(team_day())["totals"]
        self.assertEqual(round(t["stall_sec"] / 3600, 1), 91.5)
        self.assertLess(t["autonomy"], 0.1)

    def test_never_started_until_first_build(self):
        j = job(("12-21 15:38", CREATE), ("12-23 05:38", "task api: queued → build（round 1）"), ("12-23 06:00", "task api: build → gate"))
        self.assertEqual(self.spans(j), [("start", 38.0)])

    def test_queued_wait_is_one_span_across_records(self):
        j = job(("12-21 10:06", CREATE), ("12-21 15:19", "retarget api: #87 のマージ先 origin/main を取り込んだ"),
                ("12-23 08:01", "task api: queued → build（round 1）"))
        self.assertEqual(self.spans(j), [("start", 45.9)])

    def test_normal_build_gate_and_ci_are_not_stalls(self):
        j = job(("12-21 10:00", CREATE), ("12-21 10:10", "task api: queued → build（round 1）"),
                ("12-21 11:00", "task api: build → gate"), ("12-21 13:30", "task api: gate → done"),
                ("12-21 13:31", "building → integrating（統合 round 1）"), ("12-21 14:30", "integrating → reviewing"),
                ("12-21 15:50", "reviewing → approving"), ("12-21 15:55", "approving → human-review（PR: …）"),
                ("12-21 16:40", "ci 通過"), ("12-21 16:45", "review-page api（round 1）"),
                ("12-21 18:00", "take-review: OK api"), ("12-21 18:30", "human-review → done"))
        self.assertEqual(self.spans(j), [])

    def test_long_review_wait_counts_as_human(self):
        j = job(("12-21 10:00", CREATE), ("12-21 10:10", "approving → human-review（PR: …）"),
                ("12-21 10:20", "review-page api（round 1）"), ("12-21 10:25", "ticket-status: BOARD-1 → Waiting Review"),
                ("12-21 18:20", "human-review → done"))
        self.assertEqual(self.spans(j), [("human", 8.0)])

    def test_review_wait_and_decision_wait_are_separate(self):
        j = job(("12-21 10:00", CREATE), ("12-21 10:10", "approving → human-review（PR: …）"), ("12-21 10:20", "review-page api（round 1）"),
                ("12-21 20:20", "human-review → needs-human（…）"), stage="needs-human")
        self.assertIsNone(ST.judge(j, epoch("12-21 21:00"), conf=CONF))
        self.assertEqual(self.spans(j), [("human", 10.0)])

    def test_time_after_done_is_not_counted(self):
        j = job(("12-21 10:00", CREATE), ("12-21 10:10", "human-review → done"), ("12-23 10:00", "cleanup（…）"))
        self.assertEqual(self.spans(j), [])

    def test_wait_already_counted_is_not_doubled(self):
        j = job(("12-21 10:00", CREATE), ("12-21 10:10", "task api: queued → build（round 1）"),
                ("12-21 10:20", "task api: build → blocked（job を needs-human へ）"),
                ("12-21 20:20", "needs-human → building（feedback-1.md、rework: api）"), ("12-21 20:30", "human-review → done"),
                stage="done", ended="12-21 20:30")
        t = I.summarize(j)["totals"]
        self.assertEqual((t["wait_sec"], t["stall_sec"]), (10 * 3600, 0))


class JudgeTest(unittest.TestCase):
    BUILD = (("12-17 03:10", CREATE), ("12-17 05:22", "task web: queued → build（round 1）"))

    def judge(self, j, now, **kw):
        return ST.judge(j, epoch(now), conf=CONF, **kw)

    def limit(self, text="12-17 05:22"):
        return {"at": epoch(text) + 31, "first_at": epoch(text) + 31, "kind": "rate_limit", "limit": "seven_day", "resets_at": epoch("12-18 20:00"), "text": "limit"}

    def test_usage_limit_is_a_stall_at_once_with_reset_time(self):
        s = session(active_at=epoch("12-17 05:22") + 31, error=self.limit())
        got = self.judge(job(*self.BUILD), "12-17 05:30", session=s)
        self.assertEqual((got["state"], got["role"]), ("stalled", "builder"))
        self.assertIn("週の利用上限", got["reason"])
        self.assertIn(ST.clock(epoch("12-18 20:00")), got["next"])
        self.assertIn("factory: BOARD-1/x", got["next"])

    def test_after_reset_the_next_is_the_person(self):
        s = session(active_at=epoch("12-17 05:22") + 31, error=self.limit())
        before = self.judge(job(*self.BUILD), "12-17 05:30", session=s)
        after = self.judge(job(*self.BUILD), "12-19 05:30", session=s)
        self.assertIn("戻った", after["reason"])
        self.assertIn("「続けて」", after["next"])
        self.assertEqual(before["since"], after["since"])

    def test_limit_stall_is_notified_when_hit_and_when_reset(self):
        def at(now, **err):
            s = session(active_at=epoch("12-17 05:22") + 31, error={**self.limit(), **err})
            return self.judge(job(*self.BUILD), now, session=s)
        times = ("12-17 05:30", "12-18 19:59", "12-18 20:00", "12-19 05:30", "12-21 00:00")
        keys = [at(t)["key"] for t in times]
        self.assertEqual((len(set(keys[:2])), len(set(keys[2:])), len(set(keys))), (1, 1, 2))
        sent = []
        dashboard = load_dashboard()
        notifier = dashboard.Notifier(send=sent.append)
        notifier.tick([])
        for t in times:
            notifier.tick(dashboard.attention("BOARD-1/x", {"stage": "building"}, at(t)))
        self.assertEqual(len(sent), 2)
        self.assertIn("戻った", sent[1]["body"])
        self.assertEqual(at("12-17 05:30", resets_at=None)["key"], at("12-21 00:00", resets_at=None)["key"])

    def test_stopping_again_after_resuming_is_another_stall(self):
        first = self.judge(job(*self.BUILD), "12-17 05:30", session=session(active_at=epoch("12-17 05:22") + 31, error=self.limit()))
        again = self.judge(job(*self.BUILD), "12-18 23:10",
                           session=session(active_at=epoch("12-18 23:00") + 31, error=self.limit("12-18 23:00")))
        self.assertEqual(first["since"], again["since"])
        self.assertNotEqual(first["key"], again["key"])

    def test_limit_followed_by_work_is_not_a_stall(self):
        s = session(active_at=epoch("12-17 06:00"), error=self.limit())
        self.assertIsNone(self.judge(job(*self.BUILD), "12-17 06:05", session=s))
        self.assertIsNone(self.judge(job(*self.BUILD), "12-17 05:30", session=session(status="busy", error=self.limit())))

    def test_working_builder_is_not_a_stall(self):
        for s in (session(status="busy", active_at=epoch("12-17 05:30")), session(active_at=epoch("12-17 07:50"))):
            self.assertIsNone(self.judge(job(*self.BUILD), "12-17 08:00", session=s))

    def test_idle_session_is_a_stall_with_what_to_send(self):
        got = self.judge(job(*self.BUILD), "12-17 06:30", session=session(active_at=epoch("12-17 05:22")))
        self.assertEqual(got["state"], "stalled")
        self.assertIn("「続けて」", got["next"])

    def test_session_waiting_for_an_answer(self):
        got = self.judge(job(*self.BUILD), "12-17 06:30", session=session(status="waiting", active_at=epoch("12-17 05:22")))
        self.assertIn("質問・許可", got["next"])

    def test_running_process_is_not_a_stall(self):
        self.assertIsNone(self.judge(job(*self.BUILD), "12-17 12:00", process_alive=True))

    def test_unknown_when_it_cannot_tell(self):
        self.assertIsNone(self.judge(job(*self.BUILD), "12-17 08:00"))
        self.assertEqual(self.judge(job(*self.BUILD), "12-17 08:30")["state"], "unknown")
        busy = session(status="busy", active_at=epoch("12-17 08:29"))
        self.assertEqual(self.judge(job(*self.BUILD), "12-17 08:30", session=busy)["state"], "unknown")

    def test_short_ci_wait_is_not_a_stall(self):
        j = job(("12-17 05:00", CREATE), ("12-17 05:10", "approving → human-review（PR: …）"), stage="human-review")
        self.assertIsNone(self.judge(j, "12-17 05:50", session=session(active_at=epoch("12-17 05:10"))))

    def test_never_started(self):
        j = job(("12-21 15:38", CREATE))
        self.assertIsNone(self.judge(j, "12-21 16:30"))
        got = self.judge(j, "12-21 16:40")
        self.assertEqual((got["state"], got["role"]), ("stalled", "start"))
        self.assertIn("/factory run BOARD-1/x", got["next"])

    def test_long_human_wait_keeps_since_across_records(self):
        ev = [("12-17 05:00", CREATE), ("12-17 05:10", "approving → human-review（PR: …）"), ("12-17 05:20", "review-page api（round 1）")]
        self.assertIsNone(self.judge(job(*ev, stage="human-review"), "12-17 09:10"))
        first = self.judge(job(*ev, stage="human-review"), "12-17 09:30")
        later = self.judge(job(*ev, ("12-17 09:40", "ticket-status: BOARD-1 → Waiting Review"), stage="human-review"), "12-17 10:00")
        self.assertEqual((first["state"], first["role"], first["since"]), ("stalled", "human", later["since"]))

    def test_light_lane_waits_for_the_person_once_ci_passes(self):
        """軽い道はレビュー画面を作らないので、CI が通ったら人の番。"""
        ev = [("12-17 05:00", CREATE), ("12-17 05:10", "reviewing → human-review（PR: …）"), ("12-17 05:20", "ci 通過")]
        light = {**job(*ev, stage="human-review"), "lane": "light"}
        self.assertEqual(ST.stretches(light)[-1]["role"], "human")
        self.assertEqual(ST.stretches({**light, "lane": "standard"})[-1]["role"], "ci")
        self.assertEqual(ST.judge(light, epoch("12-17 12:00"), session())["next"], "人: PR をレビューする")

    def test_owner_overrides_who_moves_next(self):
        ev = [("12-17 05:00", CREATE), ("12-17 05:10", "approving → human-review（PR: …）"), ("12-17 05:20", "review-page api（round 1）")]
        owner = {"role": "wrap", "what": "レビューの投稿の反映", "next": "設計セッション", "since": "2026-12-17T18:00:00+09:00"}
        self.assertIsNone(self.judge(job(*ev, stage="human-review"), "12-17 10:00", owner=owner))
        self.assertEqual(self.judge(job(*ev, stage="human-review"), "12-17 13:30", owner=owner)["next"], "設計セッション")

    def test_finished_job_is_never_stalled(self):
        self.assertIsNone(self.judge(team_day(), "12-28 00:00"))


class JobSessionsTest(unittest.TestCase):
    """トランスクリプトから、job を動かしているセッションと、利用上限で止まったことを読む。"""

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "reg").mkdir()
        (self.root / "t").mkdir()
        for p in (mock.patch.dict(os.environ, {"FACTORY_TRANSCRIPTS": str(self.root / "t")}),
                  mock.patch.object(S, "SESSIONS_DIR", self.root / "reg"),
                  mock.patch.object(S, "DESKTOP_SESSIONS_DIR", self.root / "desktop")):
            p.start()
            self.addCleanup(p.stop)
        for cache in (S._scans, S._job_cache, S._titles):
            cache.clear()

    def write(self, name, rows):
        p = self.root / "t" / name
        p.parent.mkdir(parents=True, exist_ok=True)
        with open(p, "a") as f:
            f.writelines(json.dumps(r, ensure_ascii=False) + "\n" for r in rows)
        return p

    def user(self, text):
        return {"type": "user", "timestamp": "2026-12-17T03:10:00Z", "message": {"role": "user", "content": text}}

    def limit(self):
        return {"type": "assistant", "timestamp": "2026-12-17T05:22:31.914Z", "isApiErrorMessage": True, "error": "rate_limit",
                "quotaLimits": {"rateLimitType": "seven_day", "resetsAt": 1797624000},
                "message": {"id": "e", "model": "<synthetic>", "content": [{"type": "text", "text": "You've hit your weekly limit"}]}}

    def test_limit_is_read_and_cleared_by_later_work(self):
        self.write("s1.jsonl", [self.user("/factory run BOARD-1/x"), self.limit()])
        desktop = self.root / "desktop" / "a" / "b"
        desktop.mkdir(parents=True)
        (desktop / "local_1.json").write_text(json.dumps({"cliSessionId": "s1", "title": "factory: BOARD-1/x"}))
        got = S.job_sessions({"BOARD-1/x": Path("/w/job")})["BOARD-1/x"]
        self.assertEqual((got["error"]["kind"], got["error"]["limit"], got["error"]["resets_at"]), ("rate_limit", "seven_day", 1797624000))
        self.assertEqual((got["name"], got["live"]), ("factory: BOARD-1/x", False))
        self.write("s1.jsonl", [{"type": "assistant", "timestamp": "2026-12-21T00:40:00Z",
                                 "message": {"id": "m", "model": "claude-opus-5-6", "content": [{"type": "text", "text": "続けます"}]}}])
        self.assertIsNone(S.job_sessions({"BOARD-1/x": Path("/w/job")})["BOARD-1/x"]["error"])

    def test_session_is_found_from_its_subagent_and_counts_its_activity(self):
        self.write("s2.jsonl", [self.user("この 2 つを回して")])
        self.write("s2/subagents/agent-1.jsonl", [self.user("Task: api. Job folder: /w/job/")])
        got = S.job_sessions({"BOARD-1/x": Path("/w/job"), "BOARD-2/y": Path("/w/other")})
        self.assertEqual(list(got), ["BOARD-1/x"])
        self.assertLess(time.time() - got["BOARD-1/x"]["active_at"], 60)

    def test_retry_that_hits_the_limit_again_is_the_same_stall(self):
        self.write("s1.jsonl", [self.user("/factory run BOARD-1/x"), self.limit(), self.user("続けて"),
                                {**self.limit(), "timestamp": "2026-12-17T09:00:00Z"}])
        err = S.job_sessions({"BOARD-1/x": Path("/w/job")})["BOARD-1/x"]["error"]
        self.assertEqual((err["first_at"], err["at"]), (S.epoch("2026-12-17T05:22:31.914Z"), S.epoch("2026-12-17T09:00:00Z")))

    def test_other_session_that_helped_once_is_not_taken_for_the_factory(self):
        self.write("s1.jsonl", [self.user("/factory run BOARD-1/x"), self.limit()])
        self.write("design.jsonl", [{**self.user("別の相談"), "timestamp": "2026-12-20T00:00:00Z"}])
        sub = self.write("design/subagents/agent-1.jsonl", [self.user("Job folder: /w/job/")])
        os.utime(sub, (S.epoch("2026-12-17T04:00:00Z"),) * 2)
        self.assertEqual(S.job_sessions({"BOARD-1/x": Path("/w/job")})["BOARD-1/x"]["session_id"], "s1")

    def test_session_read_before_factory_run_is_found_later(self):
        self.write("s1.jsonl", [self.user("こんにちは")])
        self.assertEqual(S.job_sessions({"BOARD-1/x": Path("/w/job")}), {})
        self.write("s1.jsonl", [self.user("/factory run BOARD-1/x")])
        self.assertIn("BOARD-1/x", S.job_sessions({"BOARD-1/x": Path("/w/job")}))


class DashboardStallTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.D = load_dashboard()

    def stall(self, **kw):
        return {"state": "stalled", "role": "builder", "since": "2026-12-17T05:22:00Z", "sec": 1, "reason": "r", "next": "n",
                "key": "2026-12-17T05:22:00Z/1", **kw}

    def owner(self, stage="human-review", posts=(), ok=(), step=None, questions=None, verdicts=None):
        j = {"stage": stage, "questions": questions or {}}
        with mock.patch.multiple(self.D.J, page_tasks=lambda _: ["api", "web"], untaken_posts=lambda _: list(posts),
                                 ok_tasks=lambda _: set(ok), before_done_waiting=lambda _: step,
                                 review_verdicts=lambda _: verdicts or {}):
            return self.D.stall_owner(j)

    def test_owner_of_human_review(self):
        self.assertIsNone(self.owner())
        got = self.owner(posts=[("api", {"at": "2026-12-17T09:00:00+09:00"}), ("web", {"at": "2026-12-17T01:00:00Z"})])
        self.assertEqual((got["role"], got["since"]), ("wrap", "2026-12-17T01:00:00Z"))
        partial = self.owner(ok=["api"])
        self.assertEqual(partial["role"], "human")
        self.assertIn("web", partial["next"])
        self.assertIn("done", self.owner(ok=["api", "web"])["next"])
        step = {"label": "テストチケット", "command": "/sample-test-ticket", "state": "pending"}
        self.assertEqual(self.owner(ok=["api", "web"], step=step)["role"], "wrap")

    def test_owner_of_reviewing_waits_for_answers_only_after_all_pass(self):
        q = {"Q-1": {"status": "OPEN"}}
        self.assertIsNone(self.owner("reviewing", questions=q, verdicts={"code": None}))
        self.assertIn("Q-1", self.owner("reviewing", questions=q, verdicts={"code": "VERDICT: PASS"})["next"])
        q["Q-1"]["reply"] = {"at": "x"}
        self.assertEqual(self.owner("reviewing", questions=q, verdicts={"code": "VERDICT: PASS"})["role"], "wrap")

    def test_same_stall_is_notified_once(self):
        sent = []
        n = self.D.Notifier(send=sent.append)
        n.tick([])
        for sec in (1, 2, 3):
            n.tick(self.D.attention("BOARD-1/x", {"stage": "building"}, self.stall(sec=sec, reason=f"{sec} 分")))
        self.assertEqual([e["title"] for e in sent], ["止まっている: BOARD-1/x"])
        n.tick(self.D.attention("BOARD-1/x", {"stage": "building"}, self.stall(key="2026-12-17T05:22:00Z/2")))
        self.assertEqual(len(sent), 2)

    def test_unknown_is_shown_but_not_notified(self):
        self.assertEqual(self.D.attention("BOARD-1/x", {"stage": "building"}, self.stall(state="unknown")), [])

    def test_long_human_wait_replaces_the_original_event(self):
        j = {"stage": "needs-human", "needs_human": {"at": "2026-12-17T05:22:00Z", "reason": "x"}}
        self.assertEqual([e["kind"] for e in self.D.attention("BOARD-1/x", j)], ["needs-human"])
        self.assertEqual([e["kind"] for e in self.D.attention("BOARD-1/x", j, self.stall(role="human"))], ["stalled"])


if __name__ == "__main__":
    unittest.main()
