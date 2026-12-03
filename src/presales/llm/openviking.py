"""火山引擎托管的 OpenViking（上下文数据库）客户端：上传资料、等待分层、读摘要与概览。

只用标准库发 HTTP；地址和密钥读本机 .env（OPENVIKING_URL、OPENVIKING_API_KEY），不写进代码和日志。
写作代理检索走 OpenViking 的 MCP 接口（见 mcp_config），密钥用 {env:…} 引用，不落进 opencode.json。
"""

from __future__ import annotations

import json
import os
import time
import urllib.error
import urllib.parse
import urllib.request
import uuid
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from dotenv import dotenv_values

from presales.settings import PROJECT_ROOT

KEY_ENV = "OPENVIKING_API_KEY"
URL_ENV = "OPENVIKING_URL"
SERVER = "openviking"
"""MCP 服务名：OpenCode 里的工具名是 openviking_<工具>。"""
READ_TOOLS = ("find", "search", "read", "grep", "glob", "list", "tree")
"""写作代理可以用的只读工具；写入、删除、上传一律不给。"""
_TERMINAL = ("completed", "failed", "cancelled")
_RATE_LIMIT_RETRIES = 4
_RATE_LIMIT_PAUSE = 30.0
_POLL_SECONDS = 5.0
_TASK_TIMEOUT = 900.0


class VikingError(RuntimeError):
    """OpenViking 调用失败（认证、上传或处理失败）。"""


@dataclass
class Viking:
    """一个 OpenViking 服务。sleep 可替换，测试不用真等。"""

    url: str
    key: str
    sleep: Callable[[float], None] = field(default=time.sleep, repr=False)

    def call(
        self,
        method: str,
        path: str,
        body: Mapping[str, Any] | None = None,
        *,
        query: Mapping[str, str] | None = None,
        upload: tuple[str, bytes] | None = None,
    ) -> Any:
        """发一次请求，返回 result 字段。

        Raises:
            VikingError: HTTP 出错或返回 status 不是 ok。
        """
        url = self.url + path + ("?" + urllib.parse.urlencode(query) if query else "")
        headers = {"X-API-Key": self.key}
        data = None
        if upload is not None:
            boundary = uuid.uuid4().hex
            name, content = upload
            data = (
                (
                    f'--{boundary}\r\nContent-Disposition: form-data; name="file"; '
                    f'filename="{urllib.parse.quote(name)}"\r\n'
                    "Content-Type: application/octet-stream\r\n\r\n"
                ).encode()
                + content
                + f"\r\n--{boundary}--\r\n".encode()
            )
            headers["Content-Type"] = f"multipart/form-data; boundary={boundary}"
        elif body is not None:
            data = json.dumps(body, ensure_ascii=False).encode()
            headers["Content-Type"] = "application/json"
        request = urllib.request.Request(url, data=data, method=method, headers=headers)  # noqa: S310 - 地址来自本机配置
        try:
            with urllib.request.urlopen(request, timeout=120) as response:  # noqa: S310
                payload = json.loads(response.read())
        except urllib.error.HTTPError as error:
            detail = error.read().decode(errors="replace")[:300]
            raise VikingError(
                f"OpenViking {method} {path} 返回 HTTP {error.code}：{detail}"
            ) from None
        except OSError as error:
            raise VikingError(f"连不上 OpenViking：{error}") from None
        if payload.get("status") != "ok":
            raise VikingError(f"OpenViking {method} {path} 出错：{str(payload)[:300]}")
        return payload.get("result")

    def add_file(self, name: str, content: bytes, parent: str) -> None:
        """上传一个文件到 parent 目录下，等它处理完（生成摘要、概览、向量）。

        账号有频率限制：处理失败且是限流时等一会儿重传，最多重试几次。

        Raises:
            VikingError: 上传或处理失败。
        """
        stem = name.rsplit(".", 1)[0]
        for attempt in range(_RATE_LIMIT_RETRIES + 1):
            temp = self.call("POST", "/api/v1/resources/temp_upload", upload=(name, content))
            result = self.call(
                "POST",
                "/api/v1/resources",
                {"temp_file_id": temp["temp_file_id"], "parent": parent, "create_parent": True,
                 "source_name": name},
            )  # fmt: skip
            status = self._wait(result.get("task_id"))
            if status.get("status") == "completed":
                return
            error = str(status.get("error") or status.get("status"))
            if "429" not in error and "RateLimit" not in error or attempt == _RATE_LIMIT_RETRIES:
                raise VikingError(f"OpenViking 处理 {name} 失败：{error[:300]}")
            self.delete(parent.rstrip("/") + "/" + stem)
            self.sleep(_RATE_LIMIT_PAUSE)
        raise VikingError(f"OpenViking 处理 {name} 失败")  # pragma: no cover

    def _wait(self, task_id: str | None) -> Mapping[str, Any]:
        if not task_id:
            return {"status": "completed"}
        waited = 0.0
        while waited < _TASK_TIMEOUT:
            status = self.call("GET", f"/api/v1/tasks/{task_id}") or {}
            if status.get("status") in _TERMINAL:
                return status
            self.sleep(_POLL_SECONDS)
            waited += _POLL_SECONDS
        raise VikingError(f"OpenViking 处理超时（任务 {task_id}）")

    def delete(self, uri: str) -> None:
        """删除一个目录或文件（不存在也不报错）。"""
        try:
            self.call("DELETE", "/api/v1/fs", query={"uri": uri, "recursive": "true"})
        except VikingError:
            return

    def abstract(self, uri: str) -> str:
        """目录的 L0 摘要。"""
        return str(self.call("GET", "/api/v1/content/abstract", query={"uri": uri}) or "")

    def overview(self, uri: str) -> str:
        """目录的 L1 概览。"""
        return str(self.call("GET", "/api/v1/content/overview", query={"uri": uri}) or "")

    def folders(self, uri: str) -> list[dict[str, str]]:
        """目录下的子目录（uri、摘要）。"""
        rows = (
            self.call("GET", "/api/v1/fs/ls", query={"uri": uri, "include_abstract": "true"}) or []
        )
        return [{"uri": r["uri"], "abstract": str(r.get("abstract") or "")}
                for r in rows if r.get("isDir")]  # fmt: skip


def load_viking() -> Viking | None:
    """读取本机 .env 或环境变量里的 OpenViking 地址与密钥；没配就是 None。"""
    config = dotenv_values(PROJECT_ROOT / ".env")
    key = (os.getenv(KEY_ENV) or config.get(KEY_ENV) or "").strip()
    url = (os.getenv(URL_ENV) or config.get(URL_ENV) or "").strip().rstrip("/")
    return Viking(url, key) if key and url else None


def mcp_config(viking: Viking) -> dict[str, Any]:
    """opencode.json 里的 MCP 配置：密钥写成 {env:…} 引用，由 OpenCode 进程环境提供。"""
    return {
        SERVER: {
            "type": "remote",
            "url": viking.url + "/mcp",
            "enabled": True,
            "oauth": False,
            "headers": {"Authorization": "Bearer {env:" + KEY_ENV + "}"},
        }
    }


def tool_names(tools: Sequence[str] = READ_TOOLS) -> list[str]:
    """OpenCode 里的工具名（权限规则和会话校验都用它）。"""
    return [f"{SERVER}_{t}" for t in tools]
