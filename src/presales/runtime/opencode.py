"""OpenCode 运行时：为写材料专门配置的 OpenCode 服务进程。

只配置写作与规划两个代理，二者都没有任何工具；技能、全局配置目录一律不加载
（OpenCode 会从工作目录逐级向上找 .claude/.agents/.opencode，改 HOME 挡不住，所以要显式关掉）。
模型请求发到本机网关（presales.llm.gateway），网关再经 Mac mini 转发。
"""

from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import subprocess
import time
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType
from typing import Any, Self
from urllib.request import ProxyHandler, Request, build_opener

from presales.llm.models import MODELS
from presales.storage.files import write_json

PROVIDER_PACKAGE = "@opencode/ai/providers/openai-compatible"
CONTEXT_LIMIT = 120_000
OUTPUT_LIMIT = 8192
START_ATTEMPTS = 80
START_POLL_SECONDS = 0.25
STOP_WAIT_SECONDS = 6
_HTTP = build_opener(ProxyHandler({}))


@dataclass(frozen=True)
class AgentSpec:
    """一个代理：说明、系统提示、最多步数。

    reads 给出时可以只读这个目录（read / glob / grep），其余一律禁止。
    """

    description: str
    system: str
    steps: int = 2
    reads: str | None = None
    """工作区里允许只读的目录（如“资料库”）；None 表示没有任何工具。"""
    tools: tuple[str, ...] = ()
    """额外放开的工具名（如 MCP 工具 openviking_find）；只放只读的。"""


def agent_permissions(spec: AgentSpec) -> list[dict[str, str]]:
    """代理的权限：先全部禁止，再放开只读目录（规则按顺序，后面的覆盖前面的）。"""
    rules = [{"action": "*", "resource": "*", "effect": "deny"}]
    if spec.reads:
        for pattern in (f"{spec.reads}/*", f"{spec.reads}/**"):
            rules.append({"action": "read", "resource": pattern, "effect": "allow"})
            rules.append({"action": "glob", "resource": pattern, "effect": "allow"})
        # grep 的资源是搜索的正则而不是路径；路径由提示词限定在只读目录里
        rules.append({"action": "grep", "resource": "*", "effect": "allow"})
    rules += [{"action": tool, "resource": "*", "effect": "allow"} for tool in spec.tools]
    return rules


@dataclass(frozen=True)
class ModelRoute:
    """模型请求发往哪里：网关地址前缀（…/model）和访问令牌。"""

    base_url: str
    token: str


def provider_id(provider: str) -> str:
    """OpenCode 配置里的供应商 ID。"""
    return f"presales-{provider}"


def model_ref(provider: str) -> str:
    """OpenCode 里引用一个模型的写法：供应商/模型 ID。"""
    return f"{provider_id(provider)}/{MODELS[provider].model_id}"


def write_config(
    work: Path,
    route: ModelRoute,
    provider: str,
    agents: Mapping[str, AgentSpec],
    mcp: Mapping[str, Any] | None = None,
) -> Path:
    """写出 opencode.json：两家供应商都指向本机网关，代理全部无工具。

    Args:
        work: 工作区目录。
        route: 网关地址与令牌（令牌不写进文件，由环境变量传给进程）。
        provider: 默认文本模型（doubao 或 deepseek）。
        agents: 代理名 → 说明与系统提示。
        mcp: 远程 MCP 服务配置（如 OpenViking）；密钥须写成 {env:…} 引用。

    Returns:
        配置文件路径。
    """
    providers = {
        provider_id(name): {
            "name": spec.label,
            "env": [spec.key_env],
            "package": PROVIDER_PACKAGE,
            "settings": {"baseURL": f"{route.base_url}/{name}"},
            "models": {
                spec.model_id: {
                    "name": spec.label,
                    "limit": {"context": CONTEXT_LIMIT, "output": OUTPUT_LIMIT},
                }
            },
        }
        for name, spec in MODELS.items()
    }
    deny_all = [{"action": "*", "resource": "*", "effect": "deny"}]
    config: dict[str, Any] = {
        "model": model_ref(provider),
        "providers": providers,
        "agents": {
            name: {
                "description": spec.description,
                "mode": "subagent",
                "model": model_ref(provider),
                "system": spec.system,
                "steps": spec.steps,
                "permissions": agent_permissions(spec),
            }
            for name, spec in agents.items()
        },
        "permissions": deny_all,
    }
    if mcp:
        config["mcp"] = dict(mcp)  # 远程 MCP 服务；密钥用 {env:…} 引用，不写进文件
    path = work / "opencode.json"
    write_json(path, config)
    return path


def server_env(
    work: Path, config_path: Path, route: ModelRoute, extra: Mapping[str, str] | None = None
) -> dict[str, str]:
    """OpenCode 服务进程的环境：隔离的 HOME 与数据目录、关掉配置发现、密钥只是网关令牌。"""
    home = work / ".native-state"
    home.mkdir(exist_ok=True, mode=0o700)
    env = {
        "PATH": os.environ.get("PATH", ""),
        "HOME": str(home),
        "LANG": "en_US.UTF-8",
        "OPENCODE_SERVER_USERNAME": "opencode",
        "OPENCODE_SERVER_PASSWORD": secrets.token_hex(24),
        "OPENCODE_DISABLE_PROJECT_CONFIG": "1",
        "OPENCODE_DISABLE_CLAUDE_CODE": "1",
        "OPENCODE_CONFIG": str(config_path),
    }
    env.update({spec.key_env: route.token for spec in MODELS.values()})
    env.update(
        extra or {}
    )  # 例如 OpenViking 的密钥：只进 OpenCode 进程环境，配置文件里用 {env:…} 引用
    env.update(
        {
            f"XDG_{name}_HOME": str(home / name.lower())
            for name in ("DATA", "CONFIG", "STATE", "CACHE")
        }
    )
    return env


def _free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class OpencodeStartError(RuntimeError):
    """OpenCode 服务没能启动。"""


class OpencodeServer:
    """一个运行中的 OpenCode 服务；用 with 语句启动与关闭。"""

    def __init__(self, binary: Path, work: Path, env: Mapping[str, str]) -> None:
        """准备服务（还没启动）。"""
        self.binary = str(binary)
        self.work = work
        self.env = dict(env)
        self.url = ""
        self._process: subprocess.Popen[bytes] | None = None
        self._log = None

    def __enter__(self) -> Self:
        """启动服务并等它就绪。"""
        port = _free_port()
        self.url = f"http://127.0.0.1:{port}"
        self._log = (self.work / "native-server.log").open("a")
        self._process = subprocess.Popen(
            [self.binary, "serve", "--hostname", "127.0.0.1", "--port", str(port)],
            cwd=self.work,
            env=self.env,
            stdout=self._log,
            stderr=subprocess.STDOUT,
        )
        for _ in range(START_ATTEMPTS):
            try:
                self.request("/api/info", timeout=1)
            except OSError:
                if self._process.poll() is not None:
                    break
                time.sleep(START_POLL_SECONDS)
            else:
                return self
        self.__exit__(None, None, None)
        raise OpencodeStartError("OpenCode 本地服务器启动失败，见 native-server.log。")

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """关闭服务。"""
        if self._process and self._process.poll() is None:
            self._process.terminate()
            try:
                self._process.wait(timeout=STOP_WAIT_SECONDS)
            except subprocess.TimeoutExpired:
                self._process.kill()
                self._process.wait()
        if self._log:
            self._log.close()

    def request(self, path: str, payload: Any = None, timeout: float = 12) -> Any:
        """调用 OpenCode 服务的 HTTP 接口。"""
        credentials = "opencode:" + self.env["OPENCODE_SERVER_PASSWORD"]
        headers = {"Authorization": "Basic " + base64.b64encode(credentials.encode()).decode()}
        data = None
        if payload is not None:
            headers["Content-Type"] = "application/json"
            data = json.dumps(payload).encode()
        with _HTTP.open(
            # 地址由本类拼成 http://127.0.0.1:端口，不会是 file: 等协议
            Request(self.url + path, data=data, headers=headers),  # noqa: S310
            timeout=timeout,
        ) as resp:
            body = resp.read()
        return json.loads(body) if body else None
