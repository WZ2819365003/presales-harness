"""本机模型网关：一个只监听 127.0.0.1、只转发模型请求的小服务。

OpenCode 和评分代理把它当作模型供应商的地址，带随机令牌访问；网关再经 Mac mini 转发。
它不依赖 Web App，也不改动任何全局变量。
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from collections.abc import Callable, Iterator
from contextlib import AbstractContextManager, contextmanager, nullcontext
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar, Protocol

from presales import observability
from presales.domain.section import DraftPart
from presales.llm import mini_bridge
from presales.llm.local_ark import LocalArk
from presales.llm.models import MODELS

ROUTE = re.compile(r"^/model/(doubao|deepseek)/chat/completions$")


class ResponseObserver(Protocol):
    """单次响应旁路读取公开文本。"""

    def feed(self, line: bytes) -> None:
        """观察一行模型响应。"""
        ...

    def flush(self) -> None:
        """提交本次响应的剩余正文。"""
        ...


class StreamObserver(Protocol):
    """可选的运行观察器，未装配时网关直接透传。"""

    def response(self, session: str) -> ResponseObserver | None:
        """返回此次响应的观察器。"""
        ...

    def bind(self, session: str, identity: DraftPart) -> AbstractContextManager[None]:
        """在本次调用期间关联稿次。"""
        ...


@contextmanager
def _response_tap(
    streams: StreamObserver, session: str
) -> Iterator[Callable[[bytes], None] | None]:
    preview = streams.response(session)
    if preview is None:
        yield None
        return
    active = True

    def forward_line(line: bytes) -> None:
        nonlocal active
        if active:
            try:
                preview.feed(line)
            except Exception:  # noqa: BLE001 - 此响应停止采集，上游响应仍须完整交付
                active = False
                observability.log.warning("observer_stream_failed")

    try:
        yield forward_line
    finally:
        if active:
            preview.flush()


@dataclass(frozen=True)
class Gateway:
    """运行中的网关：供应商地址前缀与访问令牌。"""

    url: str
    token: str


class _GatewayServer(ThreadingHTTPServer):
    token: str = ""
    local_ark: LocalArk | None = None
    streams: StreamObserver | None


class _Handler(BaseHTTPRequestHandler):
    server: _GatewayServer
    protocol_version: ClassVar[str] = "HTTP/1.1"

    def json(self, value: Any, status: int = 200) -> None:
        data = json.dumps(value, ensure_ascii=False).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(data)
        self.close_connection = True

    def do_POST(self) -> None:  # noqa: N802 - http.server 规定的方法名
        match = ROUTE.match(self.path)
        if match is None:
            self.json({"error": "不存在的路由。"}, 404)
            return
        provider = match.group(1)
        ark = self.server.local_ark
        if ark is not None and provider != "doubao":
            self.json({"error": "本机网关只配置了豆包。"}, 404)
            return
        streams = self.server.streams
        session = self.headers.get("x-opencode-session-id", "")
        tap = (
            observability.optional_observer(lambda: _response_tap(streams, session))
            if streams
            else nullcontext()
        )
        with tap as on_line:
            mini_bridge.forward(
                self,
                provider,
                MODELS[provider].model_id,
                self.server.token,
                upstream=ark.forward if ark else None,
                on_line=on_line,
            )

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """不往终端打印每次请求。"""


@contextmanager
def serve_gateway(
    *, local_ark: LocalArk | None = None, streams: StreamObserver | None = None
) -> Iterator[Gateway]:
    """启动本机网关，退出时关闭。

    Yields:
        网关地址与令牌。

    Raises:
        mini_bridge.MiniBridgeError: Mac mini 上没有配齐两家模型。
    """
    if local_ark is None and not all(mini_bridge.probe().values()):
        raise mini_bridge.MiniBridgeError("Mini 未配置两家模型。")
    server = _GatewayServer(("127.0.0.1", 0), _Handler)
    server.token = secrets.token_hex(32)
    server.streams = streams
    server.local_ark = local_ark
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Gateway(f"http://127.0.0.1:{server.server_port}/model", server.token)
    finally:
        server.shutdown()
        server.server_close()
