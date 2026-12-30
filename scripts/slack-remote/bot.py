"""Slack の DM から、この Mac の Claude Code を動かすボット。

- DM の新しい投稿で新しいセッションを始め、そのスレッドの返信で同じセッションを続ける
- 権限の確認は、スレッドに「許可 / 常に許可 / 拒否」のボタンを出して待つ
- Socket Mode で動くので、外から入ってくる口（公開 URL）は要らない

設定は環境変数（README の「設定」）。
"""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import time
import uuid
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any

from claude_agent_sdk import (
    AssistantMessage,
    ClaudeAgentOptions,
    ClaudeSDKClient,
    PermissionResultAllow,
    PermissionResultDeny,
    PermissionUpdate,
    ResultMessage,
    SystemMessage,
    TextBlock,
    ToolPermissionContext,
    ToolUseBlock,
)

log = logging.getLogger("slack-remote")

APPROVAL_TIMEOUT_SEC = 30 * 60
MARKDOWN_BLOCK_LIMIT = 11000
PROGRESS_LINES = 8

SYSTEM_PROMPT_APPEND = """\
あなたは Slack の DM 経由で操作されている。ユーザーはツールの出力やファイルの差分を見られず、\
見えるのはあなたのテキストの返答だけ。返答は Slack で読みやすいよう短くまとめ、\
結果として何が変わったか（ファイル・ブランチ・PR の URL）を最後に書く。\
選択式の質問ツールは使えないので、確かめたいことはテキストで聞いてターンを終える。"""


# ---------- 設定 ----------


@dataclass(frozen=True)
class Config:
    bot_token: str
    app_token: str
    allowed_user_ids: frozenset[str]
    default_cwd: Path
    allowed_roots: tuple[Path, ...]
    state_file: Path
    model: str | None = None

    @classmethod
    def from_env(cls, env: dict[str, str] | None = None) -> Config:
        env = dict(os.environ if env is None else env)
        missing = [k for k in ("SLACK_BOT_TOKEN", "SLACK_APP_TOKEN", "SLACK_ALLOWED_USER_IDS") if not env.get(k)]
        if missing:
            raise SystemExit(f"環境変数が足りません: {', '.join(missing)}")
        home = Path.home()
        default_cwd = Path(env.get("CLAUDE_DEFAULT_CWD", str(home))).expanduser().resolve()
        roots = env.get("SLACK_REMOTE_ALLOWED_ROOTS") or str(default_cwd)
        return cls(
            bot_token=env["SLACK_BOT_TOKEN"],
            app_token=env["SLACK_APP_TOKEN"],
            allowed_user_ids=frozenset(u.strip() for u in env["SLACK_ALLOWED_USER_IDS"].split(",") if u.strip()),
            default_cwd=default_cwd,
            allowed_roots=tuple(Path(r).expanduser().resolve() for r in roots.split(",") if r.strip()),
            state_file=Path(env.get("SLACK_REMOTE_STATE", str(home / ".config/slack-remote/sessions.json"))).expanduser(),
            model=env.get("CLAUDE_MODEL") or None,
        )


# ---------- 入力の読み取り ----------

DIR_LINE = re.compile(r"^\s*dir:\s*(\S+)\s*$", re.IGNORECASE)


def parse_new_message(text: str) -> tuple[str | None, str]:
    """1 行目が `dir: <パス>` なら作業ディレクトリとして取り出し、残りをプロンプトにする。"""
    first, _, rest = text.partition("\n")
    m = DIR_LINE.match(first)
    if not m:
        return None, text.strip()
    return m.group(1), rest.strip()


def resolve_cwd(raw: str | None, cfg: Config) -> Path:
    if raw is None:
        return cfg.default_cwd
    p = Path(raw).expanduser()
    if not p.is_absolute():
        p = cfg.default_cwd / p
    # repos/ の symlink のように実体が外にあっても、置き場所が許可の下なら通す（.. は正規化して判定する）
    p = Path(os.path.abspath(p))
    if not any(p == r or p.is_relative_to(r) for r in cfg.allowed_roots):
        raise ValueError(f"許可された場所の外です: {p}")
    if not p.is_dir():
        raise ValueError(f"ディレクトリがありません: {p}")
    return p


def summarize_tool_input(tool_name: str, data: dict[str, Any], limit: int = 300) -> str:
    """ツールの入力を、Slack に出す要約にする。"""
    if tool_name in CHANGE_TOOLS and limit >= 1000:
        return summarize_change(data, limit)
    for key in ("command", "file_path", "path", "pattern", "url", "description", "prompt"):
        if isinstance(data.get(key), str) and data[key]:
            s = data[key]
            break
    else:
        s = json.dumps(data, ensure_ascii=False)
    s = " ".join(s.split())
    return s if len(s) <= limit else s[: limit - 1] + "…"


CHANGE_TOOLS = ("Edit", "Write", "MultiEdit", "NotebookEdit")


def summarize_change(data: dict[str, Any], limit: int) -> str:
    """承認の判断に要るよう、パスに加えて書き換える中身を出す。"""
    parts = [str(data.get("file_path") or data.get("notebook_path") or "")]
    for e in data.get("edits") or [data]:
        if "old_string" in e:
            parts.append(f"- {e.get('old_string', '')}\n+ {e.get('new_string', '')}")
    for key in ("content", "new_source"):
        if key in data:
            parts.append(str(data[key]))
    s = "\n".join(parts).replace("```", "` ` `")
    return s if len(s) <= limit else s[: limit - 1] + "…"


def chunk(text: str, limit: int = MARKDOWN_BLOCK_LIMIT) -> list[str]:
    """Slack の 1 ブロックに収まるよう、なるべく改行で切る。"""
    out: list[str] = []
    while len(text) > limit:
        cut = text.rfind("\n", 0, limit)
        if cut <= 0:
            cut = limit
        out.append(text[:cut])
        text = text[cut:].lstrip("\n")
    if text:
        out.append(text)
    return out


# ---------- セッションの保存 ----------


class SessionStore:
    """スレッド（channel:thread_ts）→ セッション ID・作業ディレクトリ。再起動しても続けられるようファイルに残す。"""

    def __init__(self, path: Path):
        self.path = path
        self._data: dict[str, dict[str, str]] = {}
        if path.exists():
            self._data = json.loads(path.read_text())

    def get(self, key: str) -> dict[str, str] | None:
        return self._data.get(key)

    def put(self, key: str, session_id: str, cwd: Path) -> None:
        self._data[key] = {"session_id": session_id, "cwd": str(cwd)}
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(".tmp")
        tmp.write_text(json.dumps(self._data, ensure_ascii=False, indent=1))
        tmp.replace(self.path)


# ---------- Slack への書き出し（テストで差し替えられるよう薄く包む） ----------


class Poster:
    def __init__(self, client: Any, channel: str, thread_ts: str):
        self.client, self.channel, self.thread_ts = client, channel, thread_ts

    async def text(self, md: str) -> None:
        for part in chunk(md):
            try:
                await self.client.chat_postMessage(
                    channel=self.channel,
                    thread_ts=self.thread_ts,
                    text=part[:3000],
                    blocks=[{"type": "markdown", "text": part}],
                )
            except Exception:  # 書き出せなくても Claude の実行は止めない
                log.exception("post failed")

    async def blocks(self, text: str, blocks: list[dict]) -> str:
        r = await self.client.chat_postMessage(channel=self.channel, thread_ts=self.thread_ts, text=text, blocks=blocks)
        return r["ts"]

    async def update(self, ts: str | None, text: str, blocks: list[dict] | None = None) -> None:
        if ts is None:
            return
        try:
            await self.client.chat_update(channel=self.channel, ts=ts, text=text, blocks=blocks or [])
        except Exception:  # 途中経過の表示なので、失敗しても実行は止めない
            log.exception("update failed")

    async def react(self, ts: str, name: str) -> None:
        try:
            await self.client.reactions_add(channel=self.channel, timestamp=ts, name=name)
        except Exception:  # 付け済みなど。表示だけなので無視する
            log.debug("reaction %s failed", name, exc_info=True)


def context_block(text: str) -> list[dict]:
    return [{"type": "context", "elements": [{"type": "mrkdwn", "text": text}]}]


# ---------- 承認待ち ----------


class Approvals:
    def __init__(self) -> None:
        self._pending: dict[str, asyncio.Future[str]] = {}
        self._owner: dict[str, str] = {}

    def open(self, owner: str = "") -> tuple[str, asyncio.Future[str]]:
        rid = uuid.uuid4().hex
        fut: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._pending[rid] = fut
        self._owner[rid] = owner
        return rid, fut

    def resolve(self, rid: str, decision: str) -> bool:
        fut = self._pending.pop(rid, None)
        self._owner.pop(rid, None)
        if fut is None or fut.done():
            return False
        fut.set_result(decision)
        return True

    def cancel_owner(self, owner: str, decision: str) -> None:
        for rid in [r for r, o in self._owner.items() if o == owner]:
            self.resolve(rid, decision)

    def close(self, rid: str) -> None:
        self._pending.pop(rid, None)
        self._owner.pop(rid, None)


def approval_blocks(rid: str, tool_name: str, summary: str, title: str | None) -> list[dict]:
    head = title or f"{tool_name} を使ってよいですか？"
    return [
        {"type": "section", "text": {"type": "mrkdwn", "text": f":lock: *{head}*\n```{summary}```"}},
        {
            "type": "actions",
            "elements": [
                {"type": "button", "action_id": "perm_allow", "value": rid, "style": "primary",
                 "text": {"type": "plain_text", "text": "許可"}},
                {"type": "button", "action_id": "perm_always", "value": rid,
                 "text": {"type": "plain_text", "text": "このセッションでは常に許可"}},
                {"type": "button", "action_id": "perm_deny", "value": rid, "style": "danger",
                 "text": {"type": "plain_text", "text": "拒否"}},
            ],
        },
    ]


DECISION_LABEL = {"perm_allow": "許可", "perm_always": "常に許可", "perm_deny": "拒否",
                  "timeout": "時間切れで拒否", "interrupted": "中断"}


def session_only(suggestions: list[PermissionUpdate] | None) -> list[PermissionUpdate]:
    """CLI の提案は settings に書く先のこともあるので、ボタンの文言どおりセッションの中だけにする。"""
    return [replace(u, destination="session") for u in suggestions or []]


# ---------- 1 スレッドの実行 ----------


@dataclass
class Thread:
    key: str
    poster: Poster
    cwd: Path
    session_id: str | None
    queue: asyncio.Queue[tuple[str, str]] = field(default_factory=asyncio.Queue)  # (message ts, prompt)
    client: ClaudeSDKClient | None = None
    worker: asyncio.Task | None = None


class Runner:
    def __init__(self, cfg: Config, store: SessionStore, approvals: Approvals, client_factory=ClaudeSDKClient):
        self.cfg, self.store, self.approvals = cfg, store, approvals
        self.client_factory = client_factory
        self.threads: dict[str, Thread] = {}

    def submit(self, key: str, poster: Poster, cwd: Path, session_id: str | None, msg_ts: str, prompt: str) -> None:
        th = self.threads.get(key)
        if th is None:
            th = self.threads[key] = Thread(key, poster, cwd, session_id)
        th.queue.put_nowait((msg_ts, prompt))
        if th.worker is None or th.worker.done():
            th.worker = asyncio.create_task(self._drain(th))

    async def interrupt(self, key: str) -> bool:
        th = self.threads.get(key)
        if th is None or th.client is None:
            return False
        while not th.queue.empty():  # 実行中に送られていた続きも流さない
            th.queue.get_nowait()
        self.approvals.cancel_owner(key, "interrupted")
        await th.client.interrupt()
        return True

    async def _drain(self, th: Thread) -> None:
        while not th.queue.empty():
            msg_ts, prompt = th.queue.get_nowait()
            try:
                await self._run_one(th, msg_ts, prompt)
            except Exception as e:
                log.exception("run failed")
                await th.poster.react(msg_ts, "x")
                await th.poster.text(f":warning: 実行に失敗しました: `{type(e).__name__}: {e}`")

    def _options(self, th: Thread) -> ClaudeAgentOptions:
        async def can_use_tool(tool_name: str, data: dict[str, Any], ctx: ToolPermissionContext):
            return await self._ask(th, tool_name, data, ctx)

        return ClaudeAgentOptions(
            cwd=str(th.cwd),
            resume=th.session_id,
            model=self.cfg.model,
            permission_mode="default",
            can_use_tool=can_use_tool,
            setting_sources=["user", "project", "local"],
            system_prompt={"type": "preset", "preset": "claude_code", "append": SYSTEM_PROMPT_APPEND},
        )

    async def _run_one(self, th: Thread, msg_ts: str, prompt: str) -> None:
        await th.poster.react(msg_ts, "eyes")
        started = time.monotonic()
        steps: list[str] = []
        progress_ts = await th.poster.blocks("実行中", context_block(f":hourglass_flowing_sand: 実行中… `{th.cwd}`"))

        async def show_progress(head: str) -> None:
            body = "\n".join(steps[-PROGRESS_LINES:])
            await th.poster.update(progress_ts, head, context_block(f"{head}\n{body}" if body else head))

        async def on_tool(block: ToolUseBlock) -> None:
            steps.append(f":wrench: {block.name}: `{summarize_tool_input(block.name, block.input, 120)}`")
            await show_progress(":hourglass_flowing_sand: 実行中…")

        result: ResultMessage | None = None
        try:
            result = await self._stream(th, prompt, on_tool)
        finally:  # 例外でも「実行中」のまま残さない（理由と ❌ は _drain が出す）
            if result is not None:
                th.session_id = result.session_id
                self.store.put(th.key, result.session_id, th.cwd)
            elapsed = int(time.monotonic() - started)
            ok = result is not None and not result.is_error
            cost = f" · ${result.total_cost_usd:.2f}" if result and result.total_cost_usd else ""
            head = f"{':white_check_mark: 完了' if ok else ':x: エラーで終了'} · {elapsed}s{cost} · session `{th.session_id}`"
            await show_progress(head)
        await th.poster.react(msg_ts, "white_check_mark" if ok else "x")

    async def _stream(self, th: Thread, prompt: str, on_tool) -> ResultMessage | None:
        result: ResultMessage | None = None
        async with self.client_factory(options=self._options(th)) as client:
            th.client = client
            try:
                await client.query(prompt)
                async for msg in client.receive_response():
                    if isinstance(msg, SystemMessage) and msg.subtype == "init":
                        sid = msg.data.get("session_id")
                        if sid:
                            th.session_id = sid
                            self.store.put(th.key, sid, th.cwd)
                    elif isinstance(msg, AssistantMessage) and msg.parent_tool_use_id is None:
                        for block in msg.content:
                            if isinstance(block, TextBlock) and block.text.strip():
                                await th.poster.text(block.text)
                            elif isinstance(block, ToolUseBlock):
                                await on_tool(block)
                    elif isinstance(msg, ResultMessage):
                        result = msg
            finally:
                th.client = None
        return result

    async def _ask(self, th: Thread, tool_name: str, data: dict[str, Any], ctx: ToolPermissionContext):
        if tool_name == "AskUserQuestion":
            return PermissionResultDeny(message="Slack 経由のため選択式の質問は使えません。テキストで質問してターンを終えてください。")
        rid, fut = self.approvals.open(th.key)
        summary = summarize_tool_input(tool_name, data, 2500)
        try:
            ts = await th.poster.blocks(f"権限の確認: {tool_name}", approval_blocks(rid, tool_name, summary, ctx.title))
        except Exception:
            log.exception("approval post failed")
            self.approvals.close(rid)
            return PermissionResultDeny(message="Slack に確認を出せなかったので拒否しました。")
        try:
            decision = await asyncio.wait_for(fut, APPROVAL_TIMEOUT_SEC)
        except asyncio.TimeoutError:
            decision = "timeout"
        finally:
            self.approvals.close(rid)
        await th.poster.update(ts, f"{tool_name}: {DECISION_LABEL[decision]}",
                               context_block(f":lock: {tool_name} `{summarize_tool_input(tool_name, data, 150)}` → *{DECISION_LABEL[decision]}*"))
        if decision == "perm_allow":
            return PermissionResultAllow()
        if decision == "perm_always":
            return PermissionResultAllow(updated_permissions=session_only(ctx.suggestions))
        return PermissionResultDeny(message="ユーザーが Slack で拒否しました。別の方法を提案するか、理由を聞いてください。")


# ---------- Slack のイベント ----------


def build_app(cfg: Config):
    from slack_bolt.async_app import AsyncApp

    from slack_sdk.http_retry.builtin_async_handlers import AsyncRateLimitErrorRetryHandler

    app = AsyncApp(token=cfg.bot_token)
    app.client.retry_handlers.append(AsyncRateLimitErrorRetryHandler(max_retry_count=3))  # chat.update の 429 は待って送り直す
    store = SessionStore(cfg.state_file)
    approvals = Approvals()
    runner = Runner(cfg, store, approvals)

    @app.event("message")
    async def on_message(event: dict, client: Any) -> None:
        if event.get("channel_type") != "im" or event.get("bot_id"):
            return
        if event.get("subtype") not in (None, "file_share"):  # 編集・削除などは扱わない
            return
        user, channel, ts = event.get("user"), event["channel"], event["ts"]
        if user not in cfg.allowed_user_ids:
            log.warning("ignored message from %s", user)
            return
        text = (event.get("text") or "").strip()
        if event.get("files"):
            text += "\n\n（Slack に添付されたファイルは、このボットからは読めません）"
        thread_ts = event.get("thread_ts") or ts
        key = f"{channel}:{thread_ts}"
        poster = Poster(client, channel, thread_ts)

        if event.get("thread_ts"):  # スレッドの返信 → 同じセッションを続ける
            if text.lower() in ("stop", "止めて", "中断"):
                ok = await runner.interrupt(key)
                await poster.text("中断しました。" if ok else "実行中の処理はありません。")
                return
            saved = store.get(key)
            th = runner.threads.get(key)
            if saved is None and th is None:
                await poster.text("このスレッドのセッションが見つかりません。DM に新しく投稿して始めてください。")
                return
            cwd = th.cwd if th else Path(saved["cwd"])
            sid = th.session_id if th else saved["session_id"]
            runner.submit(key, poster, cwd, sid, ts, text)
            return

        raw_dir, prompt = parse_new_message(text)  # DM の新しい投稿 → 新しいセッション
        try:
            cwd = resolve_cwd(raw_dir, cfg)
        except ValueError as e:
            await poster.text(f":warning: {e}")
            return
        if not prompt:
            await poster.text("指示の本文がありません。")
            return
        runner.submit(key, poster, cwd, None, ts, prompt)

    async def on_decision(ack: Any, body: dict, client: Any) -> None:
        await ack()
        if body["user"]["id"] not in cfg.allowed_user_ids:
            return
        action = body["actions"][0]
        if not approvals.resolve(action["value"], action["action_id"]):
            await client.chat_update(channel=body["channel"]["id"], ts=body["message"]["ts"],
                                     text="期限切れ", blocks=context_block(":lock: この確認はもう終わっています（再起動・時間切れ）"))

    for action_id in ("perm_allow", "perm_always", "perm_deny"):
        app.action(action_id)(on_decision)

    return app


async def main() -> None:
    from slack_bolt.adapter.socket_mode.async_handler import AsyncSocketModeHandler

    logging.basicConfig(level=os.environ.get("LOG_LEVEL", "INFO"), format="%(asctime)s %(levelname)s %(name)s %(message)s")
    cfg = Config.from_env()
    log.info("start: default_cwd=%s roots=%s users=%d", cfg.default_cwd, [str(r) for r in cfg.allowed_roots], len(cfg.allowed_user_ids))
    await AsyncSocketModeHandler(build_app(cfg), cfg.app_token).start_async()


if __name__ == "__main__":
    asyncio.run(main())
