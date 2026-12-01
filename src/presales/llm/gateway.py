"""本机模型网关：一个只监听 127.0.0.1、只转发模型请求的小服务。

OpenCode 和评分代理把它当作模型供应商的地址，带随机令牌访问；网关再经 Mac mini 转发。
它不依赖 Web App，也不改动任何全局变量。
"""

from __future__ import annotations

import json
import re
import secrets
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, ClassVar

from presales.llm import mini_bridge
from presales.llm.local_ark import LocalArk
from presales.llm.models import MODELS

ROUTE = re.compile(r"^/model/(doubao|deepseek)/chat/completions$")


@dataclass(frozen=True)
class Gateway:
    """运行中的网关：供应商地址前缀与访问令牌。"""

    url: str
    token: str


class _GatewayServer(ThreadingHTTPServer):
    token: str = ""
    local_ark: LocalArk | None = None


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
        mini_bridge.forward(
            self,
            provider,
            MODELS[provider].model_id,
            self.server.token,
            upstream=ark.forward if ark else None,
        )

    def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
        """不往终端打印每次请求。"""


@contextmanager
def serve_gateway(*, local_ark: LocalArk | None = None) -> Iterator[Gateway]:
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
    server.local_ark = local_ark
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield Gateway(f"http://127.0.0.1:{server.server_port}/model", server.token)
    finally:
        server.shutdown()
        server.server_close()
