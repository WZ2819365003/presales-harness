"""从写作请求的 SSE 中摘出公开正文，按章会话和调用批次登记。"""

from __future__ import annotations

import json
import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager

from presales.domain.section import DraftPart

Emit = Callable[[tuple[str, int, int], object, str], None]
_MAX_PREVIEW = 65536


class TextResponse:
    """每个响应有独立身份，公开正文首段立即提交，后续至多每秒刷新。"""

    def __init__(self, emit: Emit, identity: DraftPart) -> None:
        self.emit = emit
        self.key = (identity.section, identity.draft, identity.part)
        self.text = ""
        self.sent = 0
        self.last = 0.0
        self.response_id = object()

    def feed(self, line: bytes) -> None:
        """只接收第一个候选的 delta.content，不记录工具参数、推理或请求正文。"""
        if not line.startswith(b"data:"):
            return
        if line[5:].strip() == b"[DONE]":
            self.flush()
            return
        try:
            data = json.loads(line[5:])
        except ValueError:
            return
        choices = data.get("choices") if isinstance(data, dict) else None
        if not isinstance(choices, list):
            return
        for choice in choices:
            if not isinstance(choice, dict) or not isinstance(choice.get("delta"), dict):
                continue
            text = choice["delta"].get("content")
            if choice.get("index", 0) == 0 and isinstance(text, str):
                self.text += text[: _MAX_PREVIEW - len(self.text)]
        if not self.sent or time.monotonic() - self.last >= 1:
            self.flush()

    def flush(self) -> None:
        """将最后一段余量交给运行事件流。"""
        if len(self.text) > self.sent:
            self.emit(self.key, self.response_id, self.text)
            self.sent = len(self.text)
            self.last = time.monotonic()


class DraftStreams:
    """按真实会话登记显式稿次。"""

    def __init__(self, emit: Emit) -> None:
        self.emit = emit
        self.lock = threading.Lock()
        self.active: dict[str, DraftPart] = {}

    @contextmanager
    def bind(self, session: str, identity: DraftPart) -> Iterator[None]:
        """只在该次写作请求期间接收对应会话的正文。"""
        with self.lock:
            self.active[session] = identity
        try:
            yield
        finally:
            with self.lock:
                self.active.pop(session, None)

    def response(self, session: str) -> TextResponse | None:
        """为该 HTTP 响应建立独立缓冲；工具往返或供应商重试替换同一批次文本。"""
        with self.lock:
            binding = self.active.get(session)
        return TextResponse(self.emit, binding) if binding else None
