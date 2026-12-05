"""写作会话池：由代码直接创建 OpenCode 会话，每章一个、规划一个，数量有硬上限。

* 同一章的各节与退改在同一个会话里续写。
* 每条消息按固定槽位与预算拼装（presales.domain.messages）。
* 每次调用的槽位构成与 token 用量写入上下文账本 logs/context-ledger.jsonl。
* 每次真实调用的请求与回复录入 logs/cassette.jsonl，供以后零成本回放。
"""

from __future__ import annotations

import hashlib
import json
import re
import subprocess
import threading
import time
from collections.abc import Callable, Iterable, Mapping
from contextlib import AbstractContextManager, nullcontext
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any, Protocol
from uuid import uuid4

from presales import observability
from presales.config import ContextConfig
from presales.domain import messages
from presales.domain.section import DraftPart
from presales.llm import openviking
from presales.runtime.budget import BudgetMeter

CALL_TIMEOUT_SECONDS = 240
_LABEL_UNSAFE = re.compile(r"[^\w-]")
_ERROR_CHARS = 300
_STDERR_CHARS = 800


class SessionCapExceededError(RuntimeError):
    """会话数超过上限。"""


class AgentCallError(RuntimeError):
    """代理调用失败或违规（例如调用了工具）。"""


class Server(Protocol):
    """会话池需要的 OpenCode 服务信息。"""

    binary: str
    url: str
    env: dict[str, str]

    def request(self, path: str, payload: Any = None, timeout: float = 12) -> Any:
        """调用 OpenCode 服务的 HTTP 接口。"""
        ...


@dataclass(frozen=True)
class Outcome:
    """解析后的调用结果。"""

    events: list[dict[str, Any]]
    tools: list[Any]
    text: str


@dataclass(frozen=True)
class Transport:
    """一次调用的原始结果。"""

    stdout: str
    returncode: int
    stderr: str
    replayed: bool


def _now() -> str:
    return datetime.now().astimezone().isoformat(timespec="seconds")


class Ledger:
    """上下文账本：每次模型调用一行。"""

    def __init__(
        self,
        work: Path,
        meter: BudgetMeter | None = None,
        on_record: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        """账本写在 work/logs/context-ledger.jsonl；给了计费表就顺带记费用、查预算。

        on_record：每记一行就把这行交给它（运行看板用来实时推“模型调用”事件）。
        """
        self.path = work / "logs/context-ledger.jsonl"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.meter = meter
        self.on_record = on_record
        self._lock = threading.Lock()

    def record(self, **row: Any) -> None:
        """追加一行。有计费表时先算费用写进这一行，再记账（超预算在写完之后才抛错）。

        Raises:
            BudgetExceededError: 记完这笔后超出预算。
        """
        cost = 0.0
        if self.meter is not None and not row.get("replayed") and "cost" not in row:
            cost = self.meter.price_call(row.get("tokens") or {})
        entry = {"time": _now(), **row, "cost": row.get("cost", cost)}
        line = json.dumps(entry, ensure_ascii=False)
        with self._lock, self.path.open("a") as out:
            out.write(line + "\n")
        if self.on_record is not None:
            self.on_record(entry)
        tokens = row.get("tokens") or {}
        observability.log.info(
            "model_call", call=row.get("call"), role=row.get("role"), chapter=row.get("chapter"),
            input=tokens.get("input"), cache_read=tokens.get("cache_read"),
            output=tokens.get("output"), seconds=row.get("seconds"),
            cost=row.get("cost", cost), replayed=bool(row.get("replayed")),
        )  # fmt: skip
        if self.meter is not None and not row.get("replayed"):
            self.meter.charge(row.get("cost", cost))

    def count(self, *, role: str) -> int:
        """账本里某类调用的条数（续跑时接着编号）。"""
        if not self.path.is_file():
            return 0
        rows = (json.loads(line) for line in self.path.read_text().splitlines() if line.strip())
        return sum(1 for r in rows if r.get("role") == role)

    def spent(self) -> float:
        """账本里已记的费用合计（续跑时作为本轮已花）。"""
        if not self.path.is_file():
            return 0.0
        rows = (json.loads(line) for line in self.path.read_text().splitlines() if line.strip())
        return round(sum(r.get("cost") or 0.0 for r in rows), 6)


def _slot_sha(slots: Mapping[str, str], sizes: Mapping[str, Any]) -> dict[str, str]:
    """这次真正发出去的各槽位内容的哈希（只发一次、这次省略的槽位不算）。"""
    return {
        name: hashlib.sha256(text.strip().encode()).hexdigest()
        for name, text in slots.items()
        if name != "_head" and text and sizes.get(name)
    }


def tokens_of(events: Iterable[Mapping[str, Any]]) -> dict[str, int]:
    """从 OpenCode 事件里合计 token 用量。"""
    total = {"input": 0, "output": 0, "cache_read": 0, "steps": 0}
    for event in events:
        if event.get("type") != "step_finish":
            continue
        tokens = (event.get("part") or {}).get("tokens") or {}
        total["input"] += tokens.get("input", 0)
        total["output"] += tokens.get("output", 0)
        total["cache_read"] += (tokens.get("cache") or {}).get("read", 0)
        total["steps"] += 1
    return total


def parse_events(stdout: str) -> list[dict[str, Any]]:
    """逐行解析 OpenCode 的 JSON 事件，跳过非 JSON 行。"""
    events = []
    for line in stdout.splitlines():
        try:
            events.append(json.loads(line))
        except ValueError:
            continue
    return events


_CASSETTE_LOCK = threading.Lock()


def record_cassette(work: Path, call: Mapping[str, str]) -> None:
    """把一次真实调用（label、agent、chapter、request、text）追加到 logs/cassette.jsonl。"""
    row = {
        "time": _now(),
        **call,
        "request_sha": messages.request_sha(call["agent"], call["request"]),
    }
    path = work / "logs/cassette.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with _CASSETTE_LOCK, path.open("a") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


class ChapterSessions:
    """会话池。键是“章”（规划用 "plan"），每个键一个会话，总数不超过上限。"""

    def __init__(
        self, server: Server | None, work: Path, ledger: Ledger, cap: int, context: ContextConfig
    ) -> None:
        """创建会话池。

        Args:
            server: 运行中的 OpenCode 服务；回放版传 None。
            work: 工作区。
            ledger: 上下文账本。
            cap: 会话数上限。
            context: 槽位预算。
        """
        self.server, self.work, self.ledger, self.cap = server, work, ledger, cap
        self.context = context
        self.sessions: dict[str, str] = {}
        self.sent: dict[str, set[str]] = {}
        self.lock = threading.Lock()
        self.watch_draft: Callable[[str, DraftPart], AbstractContextManager[None]] | None = None
        self.read_agents: frozenset[str] = frozenset()
        """被授予只读目录（资料库）的代理：它们调用只读工具不算出错。"""

    def _reserve(self, chapter: str) -> None:
        with self.lock:
            if chapter in self.sessions:
                return
            if len(self.sessions) >= self.cap:
                raise SessionCapExceededError(
                    f"写作会话数已达上限 {self.cap}，拒绝为第 {chapter} 章再开会话。"
                )
            self.sessions[chapter] = ""
            self.sent[chapter] = set()

    def ask(
        self,
        chapter: str,
        label: str,
        slots: Mapping[str, str],
        *,
        agent: str = "writer",
        draft_part: DraftPart | None = None,
    ) -> tuple[str, dict[str, Any]]:
        """在某章的会话里发一条消息，返回 (回复正文, 回执)。

        Raises:
            SessionCapExceededError: 要新开会话但已到上限。
            AgentCallError: 调用失败、没有正文，或代理调用了工具。
        """
        self._reserve(chapter)
        message, slot_sizes = messages.compose(slots, self.sent[chapter], self.context)
        session = self.sessions[chapter]
        started = time.time()
        with observability.tracer.start_as_current_span(f"chat {agent}") as span:
            watch = nullcontext()
            transport_session = session
            bind = self.watch_draft
            if bind and draft_part is not None:
                transport_session = session or self._create_session(label)
                watch = observability.optional_observer(lambda: bind(transport_session, draft_part))
            with watch:
                result = self._transport(agent, transport_session, message, label)
            span.set_attribute("gen_ai.operation.name", "chat")
            span.set_attribute("gen_ai.agent.name", agent)
            span.set_attribute("presales.call", label)
            span.set_attribute("presales.chapter", chapter)
            if draft_part is not None:
                span.set_attribute("presales.section", draft_part.section)
                span.set_attribute("presales.draft", draft_part.draft)
                span.set_attribute("presales.part", draft_part.part)
            span.set_attribute("presales.message_chars", len(message))
            span.set_attribute("presales.replayed", result.replayed)
            events = parse_events(result.stdout)
            self._write_trace(label, result.stdout)
            sid = next((e["sessionID"] for e in events if e.get("sessionID")), session)
            if not session:
                self.sessions[chapter] = sid
            outcome = _outcome(events)
            tools, text = outcome.tools, outcome.text
            usage = tokens_of(events)
            span.set_attribute("gen_ai.usage.input_tokens", usage["input"] + usage["cache_read"])
            span.set_attribute("gen_ai.usage.output_tokens", usage["output"])
        self.ledger.record(
            call=label, role=agent, chapter=chapter, session=sid, continued=bool(session),
            draft_part=asdict(draft_part) if draft_part else None,
            slots=slot_sizes, message_chars=len(message), tokens=usage, tools=tools,
            request_sha=messages.request_sha(agent, message),
            slot_sha=_slot_sha(slots, slot_sizes),
            seconds=round(time.time() - started, 1), exit=result.returncode,
            replayed=result.replayed,
        )  # fmt: skip
        _raise_if_failed(agent, label, result, outcome, self.read_agents)
        if not result.replayed:
            call = {
                "label": label,
                "agent": agent,
                "chapter": chapter,
                "request": message,
                "text": text,
            }
            record_cassette(self.work, call)
        receipt = {"role": agent, "session": sid, "chapter": chapter, "tokens": usage}
        return text, {**receipt, "replayed": result.replayed}

    def message_counts(self) -> dict[str, int]:
        """每个会话在 OpenCode 里存了多少条消息。续跑前用它判断会话是否“干净”。"""
        if self.server is None:
            return {}
        counts = {}
        for chapter, sid in self.sessions.items():
            if sid:
                response = self.server.request(f"/api/session/{sid}/message")
                data = response.get("data", response) if isinstance(response, dict) else response
                counts[chapter] = len(data) if isinstance(data, list) else -1
        return counts

    def _write_trace(self, label: str, stdout: str) -> None:
        trace = self.work / "logs/opencode"
        trace.mkdir(parents=True, exist_ok=True)
        name = _LABEL_UNSAFE.sub("-", label)[:65] + "-" + uuid4().hex[:8]
        (trace / (name + ".jsonl")).write_text(stdout)

    def _create_session(self, title: str) -> str:
        assert self.server is not None  # noqa: S101 - 调用方已检查
        return _session_id(self.server.request("/api/session", {"title": title}))

    def _transport(self, agent: str, session: str, message: str, label: str) -> Transport:
        """真正调用 OpenCode（回放版会话覆盖这个方法）。"""
        if self.server is None:
            raise AgentCallError("没有可用的 OpenCode 服务。")
        # 先建好带标题的会话：不这样做，OpenCode 会为每个新会话额外调用一次模型来起标题。
        session = session or self._create_session(label)
        cmd = [self.server.binary, "--server", self.server.url, "run", "--format", "json"]
        cmd += ["--agent", agent, "--session", session]
        result = subprocess.run(
            cmd,
            cwd=self.work,
            env=self.server.env,
            input=message,
            text=True,
            capture_output=True,
            timeout=CALL_TIMEOUT_SECONDS,
            check=False,
        )
        return Transport(result.stdout, result.returncode, result.stderr, replayed=False)


def _session_id(response: Any) -> str:
    data = response.get("data", response) if isinstance(response, dict) else {}
    sid = data.get("id") if isinstance(data, dict) else None
    if not sid:
        raise AgentCallError(f"OpenCode 建会话没有返回编号：{str(response)[:200]}")
    return sid


def _outcome(events: list[dict[str, Any]]) -> Outcome:
    tools = [(e.get("part") or {}).get("tool") for e in events if e.get("type") == "tool_use"]
    # 用过工具的代理（翻资料库）：工具调用之前的“我先看看资料”不算正文，
    # 只取最后一次工具调用之后的文字
    last_tool = max((i for i, e in enumerate(events) if e.get("type") == "tool_use"), default=-1)
    text = "".join(
        (e.get("part") or {}).get("text", "")
        for e in events[last_tool + 1 :]
        if e.get("type") == "text"
    ).strip()
    return Outcome(events, tools, text)


READ_TOOLS = frozenset({"read", "glob", "grep", "list", *openviking.tool_names()})
"""只读代理允许用的工具。"""


def _raise_if_failed(
    agent: str, label: str, result: Transport, outcome: Outcome, readers: frozenset[str]
) -> None:
    unexpected = [t for t in outcome.tools if agent not in readers or t not in READ_TOOLS]
    if unexpected:
        raise AgentCallError(f"{agent} 会话出现不允许的工具调用 {unexpected}。")
    if result.returncode or not outcome.text:
        errors = [
            str((e.get("error") or {}).get("message") or e.get("error"))[:_ERROR_CHARS]
            for e in outcome.events
            if e.get("type") == "error"
        ]
        detail = (
            "；".join(errors) or result.stderr[-_STDERR_CHARS:] or f"退出码 {result.returncode}"
        )
        raise AgentCallError(f"{agent} 会话 {label} 失败：{detail}")
