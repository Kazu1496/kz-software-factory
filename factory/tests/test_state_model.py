"""状態遷移の検査器（state_model.py）が、違反を見つけられることと、状態のまとめ方で振る舞いを変えないこと。
全シナリオは .github/workflows/factory-state-model.yml が流す（1 本に数分かかるので、ここでは小さいものだけ）。"""

import json
import random
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

import state_model as S


def replay(world, text, files, steps):
    """手を打った結果: (受け付けたか, 工程)。"""
    world.put(text, files)
    try:
        for step in steps:
            step()
    except world.m.Refused:
        return False, world.job["stage"]
    return True, world.job["stage"]


class StateModelTest(unittest.TestCase):
    def test_small_scenarios_have_no_violation(self):
        for name in ("tiny", "refactor"):
            with self.subTest(name):
                self.assertEqual(S.explore(name).violations, {})

    def test_workflow_runs_every_scenario(self):
        text = (S.WORKSPACE / ".github/workflows/factory-state-model.yml").read_text()
        light = re.search(r"LIGHT: (.+)", text)[1].split()
        heavy = re.search(r"scenario: \[(.+)\]", text)[1].split(", ")
        self.assertEqual(sorted([*light, *heavy, "tiny"]), sorted(S.SCENARIOS))

    def test_finds_a_missing_transition(self):
        def patch(m):
            m.JOB_TRANSITIONS["reviewing"].discard("building")

        kinds = {kind for kind, _ in S.explore("tiny", patch=patch).violations}
        self.assertIn("next", kinds)

    def test_finds_a_dead_end_and_a_stall(self):
        def patch(m):
            m.review_page_lines = lambda job: []
            real = m.cmd_next

            def broken(job_id):  # 統合の gate が落ちたときの行を出さない
                job = m.load(job_id)
                if job["stage"] == "integrating" and m.first_line(m.integration_dir(job) / "checks.md") == "GATE: FAIL":
                    return
                real(job_id)
            m.cmd_next = broken

        kinds = {kind for kind, _ in S.explore("tiny", patch=patch).violations}
        self.assertLessEqual({"stall", "dead"}, kinds)

    def test_finds_an_endless_loop(self):
        def patch(m):
            m.CI_MAX_REWORK = 10 ** 9
            real = m.cmd_ci

            def forgets(job_id):  # 作り直した回数を数えない
                code = real(job_id)
                job = m.load(job_id)
                job.pop("ci_rework", None)
                m.save(job)
                return code
            m.cmd_ci = forgets

        kinds = {kind for kind, _ in S.explore("tiny", patch=patch).violations}
        self.assertIn("livelock", kinds)

    def test_normalizing_does_not_change_behaviour(self):
        """状態を normalize しながら進めても、しないで進めても、出る手と受け付けるかどうかが同じ。"""
        def plain(label):
            return re.sub(r"\d+", "N", label.split("  #")[0])

        for name in [n for n in S.SCENARIOS if n != "tiny"]:
            world, rng = S.World(name), random.Random(name)
            try:
                for _ in range(20):
                    raw = world.initial()
                    raw, small, path = (raw[0], dict(raw[1])), raw, []
                    for _ in range(60):
                        if json.loads(small[0])["stage"] in S.TERMINAL:
                            break
                        got = []
                        for text, files in (raw, (small[0], dict(small[1]))):
                            world.put(text, files)
                            moves = world.moves(world.next())
                            got.append([(plain(label), steps) for label, _, steps, _ in moves])
                        self.assertEqual([x for x, _ in got[0]], [x for x, _ in got[1]], f"{name}: {path}")
                        # normalize した側を先に試し、受け付けたら両方を進める
                        k = rng.randrange(len(got[0]))
                        label = got[0][k][0]
                        path.append(label)
                        b = replay(world, small[0], dict(small[1]), got[1][k][1])
                        after = world.normalize(world.job, world.read()) if b[0] else small
                        a = replay(world, raw[0], raw[1], got[0][k][1])
                        self.assertEqual(a, b, f"{name}: {path}")
                        if a[0]:
                            raw, small = (world.text, world.read()), after
            finally:
                world.close()


class RecordTest(unittest.TestCase):
    """合格の記録: 検査が通るコードが変わったときだけ流し直す。"""

    CODE = """import os
LIMIT = 1
def used(a=1):
    \"\"\"説明\"\"\"
    return a  # 注釈
def unused(b):
    return b
class C:
    def m(self):
        return 1
    def n(self):
        return 2
"""

    def changed(self, old, new):
        self.assertIn(old, self.CODE)
        used = {"<module>", "used", "C", "C.m"}
        return S.code_text(self.CODE, used) != S.code_text(self.CODE.replace(old, new), used)

    def test_ignores_what_the_run_does_not_execute(self):
        for old, new in (("# 注釈", "# 別の注釈"), ("説明", "別の説明"), ("return b", "return b + 1"), ("return 2", "return 3")):
            with self.subTest(old):
                self.assertFalse(self.changed(old, new))

    def test_notices_what_can_change_the_run(self):
        for old, new in (("return a", "return a + 1"), ("a=1", "a=2"), ("LIMIT = 1", "LIMIT = 2"), ("return 1", "return 3"),
                         ("import os", "import os, sys"), ("def unused(b)", "def used(b)"), ("def n(self)", "def __eq__(self)")):
            with self.subTest(old):
                self.assertTrue(self.changed(old, new))

    def test_skips_only_after_the_same_code_passed(self):
        with tempfile.TemporaryDirectory() as d:
            def run(root=S.WORKSPACE):
                r = subprocess.run([sys.executable, str(root / "factory/tests/state_model.py"), "--record", d, "tiny"],
                                   capture_output=True, text=True)
                return r.returncode, "飛ばす" in r.stdout

            self.assertEqual(run(), (0, False))
            self.assertEqual(run(), (0, True))
            seen = json.loads((Path(d) / "tiny.json").read_text())["seen"]
            self.assertIn("cmd_next", seen["code"]["factory/bin/job"])
            self.assertEqual(seen["data"], ["factory/config.json"])
            with tempfile.TemporaryDirectory() as copy:
                root = Path(copy).resolve()
                shutil.copytree(S.WORKSPACE / "factory", root / "factory")
                shutil.copytree(S.WORKSPACE / "products", root / "products")
                self.assertEqual(run(root), (0, True))
                job = root / "factory/bin/job"
                broken = job.read_text().replace('"reviewing": {"', '"reviewing": {"x", "', 1)
                self.assertNotEqual(broken, job.read_text())
                job.write_text(broken)
                self.assertFalse(run(root)[1])


if __name__ == "__main__":
    unittest.main()
