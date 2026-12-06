"""从本机使用方舟 API，供本机网关转发文本和生成图片。"""

from __future__ import annotations

import json
import os
import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass, field
from http.client import HTTPException
from typing import Any
from urllib.error import HTTPError
from urllib.request import HTTPRedirectHandler, ProxyHandler, Request, build_opener

from dotenv import dotenv_values

from presales.llm import mini_bridge
from presales.llm.models import MODELS
from presales.settings import PROJECT_ROOT

PLAN_URL = "https://ark.cn-beijing.volces.com/api/plan/v3"
PLATFORM_URL = "https://ark.cn-beijing.volces.com/api/v3"


class _NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args: Any, **kwargs: Any) -> None:
        return None


_HTTP = build_opener(ProxyHandler({}), _NoRedirect())


@dataclass(frozen=True)
class LocalArk:
    """本机方舟的访问地址与密钥。"""

    base_url: str
    key: str = field(repr=False)

    def _post(self, path: str, data: bytes, timeout: int) -> Any:
        if not self.base_url.startswith("https://"):
            raise ValueError("本机供应商地址必须使用 HTTPS。")
        request = Request(  # noqa: S310 - HTTPS only, redirects disabled
            self.base_url + path,
            data=data,
            headers={"Authorization": "Bearer " + self.key, "Content-Type": "application/json"},
        )
        return _HTTP.open(request, timeout=timeout)

    def _error(self, error: HTTPError) -> dict[str, str]:
        with error:
            try:
                parsed = json.loads(error.read(65536))
                message = parsed["error"]["message"]
            except (ValueError, TypeError, KeyError):
                message = "方舟接口返回错误"
        return {"message": str(message).replace(self.key, "[密钥已隐藏]")[:500]}

    def forward(
        self, handler: Any, body: bytes, *, on_line: Callable[[bytes], None] | None = None
    ) -> None:
        """转发本机文本请求，保留供应商状态码和流式响应。"""
        payload = json.loads(body)
        if self.base_url == PLAN_URL:
            # Agent Plan 使用 Model Name，项目内部记录仍使用平台版本号。
            payload["model"] = re.sub(
                r"^doubao-seed-(\d+)-(\d+)-pro-\d{6}$",
                r"doubao-seed-\1.\2-pro",
                payload["model"],
            )
        payload["thinking"] = {"type": "disabled"}
        try:
            response = self._post("/chat/completions", json.dumps(payload).encode(), 100)
        except HTTPError as error:
            handler.json({"error": self._error(error)}, error.code)
            return
        except OSError:
            handler.json({"error": {"message": "本机无法连接方舟文本接口。"}}, 502)
            return
        with response:
            handler.send_response(response.status)
            handler.send_header("Content-Type", response.headers.get_content_type())
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.close_connection = True
            for chunk in response:
                handler.wfile.write(chunk)
                handler.wfile.flush()
                if on_line and response.headers.get_content_type() == "text/event-stream":
                    on_line(chunk)

    def web_answer(self, prompt: str, *, max_keyword: int = 3) -> dict[str, Any]:
        """用豆包自带的联网搜索回答一个问题：回答正文、引用链接、搜索次数与用量。

        Raises:
            mini_bridge.MiniBridgeError: 接口出错或连不上。
        """
        model = "doubao-seed-2.1-pro" if self.base_url == PLAN_URL else MODELS["doubao"].model_id
        payload = {
            "model": model,
            "input": prompt,
            "tools": [{"type": "web_search", "max_keyword": max_keyword}],
            "thinking": {"type": "disabled"},
        }
        try:
            with self._post("/responses", json.dumps(payload).encode(), 240) as response:
                data = json.load(response)
        except HTTPError as error:
            raise mini_bridge.MiniBridgeError(
                "联网搜索失败：" + self._error(error)["message"]
            ) from None
        except (OSError, HTTPException, ValueError):
            raise mini_bridge.MiniBridgeError("本机无法连接方舟联网搜索接口。") from None
        return read_web_answer(data)

    def generate_image(self, prompt: str) -> tuple[bytes, dict[str, Any]]:
        """使用同一份本机密钥生成 Seedream 图像。"""
        if not 1 <= len(prompt.strip()) <= 2600:  # noqa: PLR2004
            raise ValueError("生图提示词长度无效。")
        model = "doubao-seedream-5.0-pro" if self.base_url == PLAN_URL else mini_bridge.IMAGE_MODEL
        payload = {
            "model": model,
            "prompt": prompt,
            "size": "2K",
            "response_format": "b64_json",
            "watermark": False,
        }
        try:
            with self._post("/images/generations", json.dumps(payload).encode(), 135) as response:
                return mini_bridge.decode_image(
                    json.load(response), response.headers.get("x-request-id", "")
                )
        except HTTPError as error:
            message = self._error(error)["message"]
            raise mini_bridge.image_http_error(error.code, message) from None
        except (OSError, HTTPException):
            raise mini_bridge.ImageConnectionError("本机无法连接方舟生图接口。") from None


def read_web_answer(data: Mapping[str, Any]) -> dict[str, Any]:
    """从 Responses 接口的回复里取出正文、引用链接（去重保序）、搜索次数与用量。"""
    text, urls = [], []
    for item in data.get("output") or []:
        if item.get("type") != "message":
            continue
        for part in item.get("content") or []:
            text.append(str(part.get("text") or ""))
            for note in part.get("annotations") or []:
                url = str(note.get("url") or "")
                if url.startswith(("https://", "http://")) and url not in urls:
                    urls.append(url)
    usage = data.get("usage") or {}
    return {
        "text": "".join(text),
        "urls": urls,
        "searches": int((usage.get("tool_usage") or {}).get("web_search") or 0),
        "usage": {k: usage.get(k) for k in ("input_tokens", "output_tokens")},
    }


KeySource = Callable[[str], str | None]
_key_source: KeySource | None = None


def use_key_source(source: KeySource | None) -> None:
    """登记“网页配置的密钥”从哪读（服务启动时由 service 层登记，读数据库）。"""
    global _key_source  # noqa: PLW0603 - 进程级登记一次
    _key_source = source


def resolve_key(purpose: str = "writer", source: KeySource | None = None) -> tuple[str, str]:
    """返回（密钥, 来源）。来源：网页配置 / .env / 沿用写作 key / 空串（没配）。

    写作：网页配置 → .env 的 ARK_API_KEY。画图：网页配置 → 沿用写作那把。
    source 不传就用服务启动时登记的那个。
    """
    source = source or _key_source
    stored = (source(purpose) or "").strip() if source else ""
    if stored:
        return stored, "网页配置"
    if purpose == "image":
        key, _ = resolve_key("writer", source)
        return key, "沿用写作 key" if key else ""
    config = dotenv_values(PROJECT_ROOT / ".env")
    key = (os.getenv("ARK_API_KEY") or config.get("ARK_API_KEY") or "").strip()
    return key, ".env" if key else ""


def known_keys() -> list[str]:
    """当前在用的全部密钥明文，供报错信息打码。"""
    return [k for k in {resolve_key("writer")[0], resolve_key("image")[0]} if k]


def load_local_ark(purpose: str = "writer") -> LocalArk | None:
    """读取豆包配置；purpose 是 writer（写作）或 image（画图），各用各的 key。"""
    key, _ = resolve_key(purpose)
    if not key:
        return None
    config = dotenv_values(PROJECT_ROOT / ".env")
    url = os.getenv("PRESALES_DOUBAO_BASE_URL") or config.get("PRESALES_DOUBAO_BASE_URL")
    return LocalArk((url or PLATFORM_URL).rstrip("/"), key)
