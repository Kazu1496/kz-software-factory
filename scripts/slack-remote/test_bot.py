import asyncio
from pathlib import Path

import pytest
from claude_agent_sdk import (
    AssistantMessage,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolPermissionContext,
    ToolUseBlock,
)

import bot
from claude_agent_sdk.types import PermissionRuleValue


def make_cfg(tmp_path: Path) -> bot.Config:
    (tmp_path / "work" / "repo").mkdir(parents=True)
    return bot.Config.from_env({
        "SLACK_BOT_TOKEN": "x", "SLACK_APP_TOKEN": "y", "SLACK_ALLOWED_USER_IDS": "U1, U2",
        "CLAUDE_DEFAULT_CWD": str(tmp_path / "work"),
        "SLACK_REMOTE_STATE": str(tmp_path / "state.json"),
    })


class FakeSlack:
    def __init__(self):
        self.posts, self.updates, self.reactions = [], [], []

    async def chat_postMessage(self, **kw):
        self.posts.append(kw)
        return {"ts": f"p{len(self.posts)}"}

    async def chat_update(self, **kw):
        self.updates.append(kw)

    async def reactions_add(self, **kw):
        self.reactions.append(kw["name"])


def fake_client_factory(script, seen_options):
    """script(options) が返すメッセージ列を流す ClaudeSDKClient の偽物。"""

    class FakeClient:
        def __init__(self, options):
            self.options = options
            seen_options.append(options)

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def query(self, prompt):
            self.prompt = prompt

        async def interrupt(self):
            pass

        async def receive_response(self):
            async for m in script(self.options, self.prompt):
                yield m

    return FakeClient


def result(sid="s1", is_error=False):
    return ResultMessage(subtype="success", duration_ms=1, duration_api_ms=1, is_error=is_error,
                         num_turns=1, session_id=sid, total_cost_usd=0.01)


def test_config_requires_tokens():
    with pytest.raises(SystemExit):
        bot.Config.from_env({})


def test_parse_new_message():
    assert bot.parse_new_message("dir: repo\nやって") == ("repo", "やって")
    assert bot.parse_new_message("やって\n二行目") == (None, "やって\n二行目")


def test_resolve_cwd_limits_to_roots(tmp_path):
    cfg = make_cfg(tmp_path)
    assert bot.resolve_cwd(None, cfg) == cfg.default_cwd
    assert bot.resolve_cwd("repo", cfg) == cfg.default_cwd / "repo"
    with pytest.raises(ValueError, match="外"):
        bot.resolve_cwd(str(tmp_path), cfg)
    with pytest.raises(ValueError, match="外"):
        bot.resolve_cwd("../", cfg)
    with pytest.raises(ValueError, match="ありません"):
        bot.resolve_cwd("nope", cfg)


def test_resolve_cwd_accepts_symlink_placed_under_root(tmp_path):
    cfg = make_cfg(tmp_path)
    (tmp_path / "outside").mkdir()
    (cfg.default_cwd / "linked").symlink_to(tmp_path / "outside")
    assert bot.resolve_cwd("linked", cfg) == cfg.default_cwd / "linked"


def test_change_tools_show_content():
    s = bot.summarize_tool_input("Edit", {"file_path": "a.py", "old_string": "x = 1", "new_string": "x = 2"}, 2500)
    assert "a.py" in s and "- x = 1" in s and "+ x = 2" in s
    assert "```" not in bot.summarize_tool_input("Write", {"file_path": "a.md", "content": "```py\n```"}, 2500)


def test_chunk_splits_on_newline():
    parts = bot.chunk("a" * 5 + "\n" + "b" * 5, limit=8)
    assert parts == ["aaaaa", "bbbbb"]


def test_session_store_survives_reload(tmp_path):
    s = bot.SessionStore(tmp_path / "s.json")
    s.put("C:1", "sid", tmp_path)
    assert bot.SessionStore(tmp_path / "s.json").get("C:1") == {"session_id": "sid", "cwd": str(tmp_path)}


async def test_run_posts_text_and_saves_session(tmp_path):
    cfg = make_cfg(tmp_path)
    store = bot.SessionStore(cfg.state_file)
    seen = []

    async def script(options, prompt):
        yield SystemMessage(subtype="init", data={"session_id": "s1"})
        yield AssistantMessage(content=[ToolUseBlock(id="t", name="Bash", input={"command": "git status"})], model="m")
        yield AssistantMessage(content=[TextBlock(text=f"echo:{prompt}")], model="m")
        yield result("s1")

    runner = bot.Runner(cfg, store, bot.Approvals(), fake_client_factory(script, seen))
    slack = FakeSlack()
    runner.submit("C:1", bot.Poster(slack, "C", "1"), cfg.default_cwd, None, "1", "hello")
    await runner.threads["C:1"].worker

    assert seen[0].resume is None and seen[0].cwd == str(cfg.default_cwd)
    assert any(p.get("blocks", [{}])[0].get("text") == "echo:hello" for p in slack.posts)
    assert "git status" in slack.updates[0]["blocks"][0]["elements"][0]["text"]
    assert "完了" in slack.updates[-1]["text"]
    assert slack.reactions == ["eyes", "white_check_mark"]
    assert store.get("C:1")["session_id"] == "s1"

    # 同じスレッドの続きは resume で開く
    runner.submit("C:1", bot.Poster(slack, "C", "1"), cfg.default_cwd, "s1", "2", "next")
    await runner.threads["C:1"].worker
    assert seen[1].resume == "s1"


async def test_permission_buttons(tmp_path):
    cfg = make_cfg(tmp_path)
    approvals = bot.Approvals()
    runner = bot.Runner(cfg, bot.SessionStore(cfg.state_file), approvals)
    slack = FakeSlack()
    th = bot.Thread("C:1", bot.Poster(slack, "C", "1"), cfg.default_cwd, None)
    suggestion = PermissionUpdate(type="addRules", rules=[PermissionRuleValue(tool_name="Bash", rule_content="ls")],
                                  behavior="allow", destination="localSettings")
    ctx = ToolPermissionContext(signal=None, suggestions=[suggestion])

    async def press(action_id):
        while not slack.posts:
            await asyncio.sleep(0)
        rid = slack.posts[-1]["blocks"][1]["elements"][0]["value"]
        assert approvals.resolve(rid, action_id)

    for action_id, expected in [("perm_allow", PermissionResultAllow), ("perm_deny", PermissionResultDeny)]:
        slack.posts.clear()
        res, _ = await asyncio.gather(runner._ask(th, "Bash", {"command": "rm x"}, ctx), press(action_id))
        assert isinstance(res, expected)

    slack.posts.clear()
    res, _ = await asyncio.gather(runner._ask(th, "Bash", {"command": "ls"}, ctx), press("perm_always"))
    # 「このセッションでは常に許可」は settings に書かず、セッションの中だけにする
    assert [u.destination for u in res.updated_permissions] == ["session"]
    assert res.updated_permissions[0].rules == suggestion.rules

    # 選択式の質問は聞かずに断る
    res = await runner._ask(th, "AskUserQuestion", {}, ctx)
    assert isinstance(res, PermissionResultDeny)


async def test_interrupt_closes_pending_approval_and_queue(tmp_path):
    cfg = make_cfg(tmp_path)
    approvals = bot.Approvals()
    runner = bot.Runner(cfg, bot.SessionStore(cfg.state_file), approvals)
    slack = FakeSlack()
    th = runner.threads["C:1"] = bot.Thread("C:1", bot.Poster(slack, "C", "1"), cfg.default_cwd, "s1")

    class Client:
        async def interrupt(self):
            self.interrupted = True

    th.client = Client()
    th.queue.put_nowait(("2", "queued"))
    ask = asyncio.create_task(runner._ask(th, "Bash", {"command": "rm x"}, ToolPermissionContext(signal=None, suggestions=[])))
    while not slack.posts:
        await asyncio.sleep(0)
    assert await runner.interrupt("C:1")
    assert isinstance(await ask, PermissionResultDeny)
    assert th.queue.empty() and th.client.interrupted
    assert "中断" in slack.updates[-1]["text"]


async def test_run_error_marks_progress_finished(tmp_path):
    cfg = make_cfg(tmp_path)

    async def script(options, prompt):
        raise RuntimeError("boom")
        yield  # pragma: no cover

    runner = bot.Runner(cfg, bot.SessionStore(cfg.state_file), bot.Approvals(), fake_client_factory(script, []))
    slack = FakeSlack()
    runner.submit("C:1", bot.Poster(slack, "C", "1"), cfg.default_cwd, None, "1", "x")
    await runner.threads["C:1"].worker
    assert "エラーで終了" in slack.updates[-1]["text"]
    assert slack.reactions == ["eyes", "x"]


async def test_slack_write_failure_does_not_stop_run(tmp_path):
    cfg = make_cfg(tmp_path)

    class FlakySlack(FakeSlack):
        async def chat_update(self, **kw):
            raise RuntimeError("ratelimited")

    async def script(options, prompt):
        yield AssistantMessage(content=[ToolUseBlock(id="t", name="Bash", input={"command": "ls"})], model="m")
        yield AssistantMessage(content=[TextBlock(text="done")], model="m")
        yield result("s1")

    runner = bot.Runner(cfg, bot.SessionStore(cfg.state_file), bot.Approvals(), fake_client_factory(script, []))
    slack = FlakySlack()
    runner.submit("C:1", bot.Poster(slack, "C", "1"), cfg.default_cwd, None, "1", "x")
    await runner.threads["C:1"].worker
    assert any(p.get("blocks", [{}])[0].get("text") == "done" for p in slack.posts)
    assert slack.reactions == ["eyes", "white_check_mark"]


def test_resolve_unknown_request_is_false():
    assert bot.Approvals().resolve("nope", "perm_allow") is False
