"""进度事件总线：Worker 发布，API 订阅后用 SSE 推给网页。

Redis 版用发布订阅频道 run:{编号}:events；内存版给单元测试用。
事件丢了也不要紧：status.json 和数据库里有全量事件，SSE 连上时先补发历史再接实时。
"""

from __future__ import annotations

import json
import queue
import threading
from collections import defaultdict
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any, Protocol

import redis

POLL_SECONDS = 1.0


def channel(run_id: str) -> str:
    """某轮运行的事件频道名。"""
    return f"presales:run:{run_id}:events"


class EventBus(Protocol):
    """事件总线接口。"""

    def publish(self, run_id: str, event: dict[str, Any]) -> None:
        """发布一条事件。"""
        ...

    def subscribe(self, run_id: str) -> Any:
        """订阅；返回上下文管理器，进入后得到“取下一条事件（超时返回 None）”的函数。"""
        ...


class RedisBus:
    """Redis 发布订阅实现。"""

    def __init__(self, client: redis.Redis) -> None:
        """绑定 Redis 客户端。"""
        self._client = client

    def publish(self, run_id: str, event: dict[str, Any]) -> None:
        """发布事件；Redis 不可用时静默（事件已落盘，网页重连会补发）。"""
        try:
            self._client.publish(channel(run_id), json.dumps(event, ensure_ascii=False))
        except redis.RedisError:
            return

    @contextmanager
    def subscribe(self, run_id: str) -> Iterator[Any]:
        """订阅某轮运行的事件。"""
        pubsub = self._client.pubsub(ignore_subscribe_messages=True)
        pubsub.subscribe(channel(run_id))

        def next_event() -> dict[str, Any] | None:
            message = pubsub.get_message(timeout=POLL_SECONDS)
            return json.loads(message["data"]) if message else None

        try:
            yield next_event
        finally:
            pubsub.close()


class MemoryBus:
    """进程内实现，测试用。"""

    def __init__(self) -> None:
        """创建空总线。"""
        self._subscribers: dict[str, list[queue.Queue]] = defaultdict(list)
        self._guard = threading.Lock()

    def publish(self, run_id: str, event: dict[str, Any]) -> None:
        """发布事件。"""
        with self._guard:
            targets = list(self._subscribers[run_id])
        for target in targets:
            target.put(event)

    @contextmanager
    def subscribe(self, run_id: str) -> Iterator[Any]:
        """订阅事件。"""
        inbox: queue.Queue = queue.Queue()
        with self._guard:
            self._subscribers[run_id].append(inbox)

        def next_event() -> dict[str, Any] | None:
            try:
                return inbox.get(timeout=POLL_SECONDS)
            except queue.Empty:
                return None

        try:
            yield next_event
        finally:
            with self._guard:
                self._subscribers[run_id].remove(inbox)
