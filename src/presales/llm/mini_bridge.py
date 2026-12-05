"""经 SSH 把模型和生图请求转发到 Mac mini，由 Mini 读取私有配置调用供应商。

API Key 只存在 Mini 上；本机只转发请求、回传结果，并把回传里可能出现的 Key 打码。
"""

from __future__ import annotations

import base64
import hmac
import json
import shlex
import subprocess
from collections.abc import Callable
from typing import Any

IMAGE_MODEL = "doubao-seedream-5-0-pro-260628"
IMAGE_REMOTE = r"""
import json, sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

settings = json.loads((Path.home() / "Developer/config/local/providers.json").read_text())["doubao"]
key = settings["api_key"].strip()
body = {"model":settings.get("image_model") or sys.argv[1], "prompt":json.load(sys.stdin)["prompt"],
        "size":"2K", "response_format":"b64_json", "watermark":False}
request = Request("https://ark.cn-beijing.volces.com/api/v3/images/generations",
                  data=json.dumps(body, ensure_ascii=False).encode(),
                  headers={"Authorization":"Bearer "+key, "Content-Type":"application/json"})
try:
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=135) as response:
        print(json.dumps({"request_id":response.headers.get("x-request-id", ""), "result":json.load(response)}))
except HTTPError as error:
    try:
        detail = json.load(error).get("error", {})
    except ValueError:
        detail = {}
    print(json.dumps({"status":error.code, "code":detail.get("code"),
                      "error":str(detail.get("message", "Upstream image error")).replace(key,"[redacted]")}))
except OSError:
    print(json.dumps({"status":502,"error":"Mini image upstream transport error"}))
"""

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "mac-mini-dev"]
REMOTE = r"""
import json, sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

settings = json.loads((Path.home() / "Developer/config/local/providers.json").read_text())["doubao"]
key = settings["api_key"].strip()
body = {"model":settings.get("image_model") or sys.argv[1], "prompt":json.load(sys.stdin)["prompt"],
        "size":"2K", "response_format":"b64_json", "watermark":False}
request = Request("https://ark.cn-beijing.volces.com/api/v3/images/generations",
                  data=json.dumps(body, ensure_ascii=False).encode(),
                  headers={"Authorization":"Bearer "+key, "Content-Type":"application/json"})
try:
    with build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=135) as response:
        print(json.dumps({"request_id":response.headers.get("x-request-id", ""), "result":json.load(response)}))
except HTTPError as error:
    try:
        detail = json.load(error).get("error", {})
    except ValueError:
        detail = {}
    print(json.dumps({"status":error.code, "code":detail.get("code"),
                      "error":str(detail.get("message", "Upstream image error")).replace(key,"[redacted]")}))
except OSError:
    print(json.dumps({"status":502,"error":"Mini image upstream transport error"}))
"""

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "mac-mini-dev"]
REMOTE = r"""
import json, sys
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import Request, build_opener, ProxyHandler, HTTPRedirectHandler

class NoRedirect(HTTPRedirectHandler):
    def redirect_request(self, *args, **kwargs):
        return None

provider, model = sys.argv[1:]
settings = json.loads((Path.home() / "Developer/config/local/providers.json").read_text())
base = {"doubao":"https://ark.cn-beijing.volces.com/api/v3", "deepseek":"https://api.deepseek.com"}
body = json.load(sys.stdin)
body["model"] = model
body["thinking"] = {"type":"disabled"}
key = settings[provider]["api_key"].strip()
request = Request(base[provider] + "/chat/completions",
                  data=json.dumps(body, ensure_ascii=False).encode(),
                  headers={"Authorization":"Bearer "+key, "Content-Type":"application/json"})
try:
    response = build_opener(ProxyHandler({}), NoRedirect()).open(request, timeout=100)
except HTTPError as error:
    response = error
except OSError:
    print(json.dumps([502, "application/json"]), flush=True)
    print('{"error":{"message":"Mini upstream transport error"}}', flush=True)
    sys.exit(0)
with response:
    print(json.dumps([response.status, response.headers.get_content_type()]), flush=True)
    if response.headers.get_content_type() == "text/event-stream":
        for line in response:
            sys.stdout.buffer.write(line)
            sys.stdout.buffer.flush()
    elif response.status >= 400:
        parsed = json.loads(response.read())
        error = parsed.get("error", {})
        print(json.dumps({"error":{"message":str(error.get("message","Upstream error")).replace(key,"[redacted]")}}))
    else:
        sys.stdout.buffer.write(response.read())
"""

PROBE = r"""
import json
from pathlib import Path
p=Path.home()/"Developer/config/local/providers.json"
d=json.loads(p.read_text())
print(json.dumps({i:bool(d.get(i,{}).get("api_key")) for i in ("doubao","deepseek")}))
"""

MAX_REQUEST_BYTES = 2_000_000
MAX_IMAGE_BYTES = 24_000_000


class MiniBridgeError(RuntimeError):
    """Mac mini 转发失败。"""


class ImageConnectionError(MiniBridgeError):
    """生图连接或暂时的上游异常，可以有限重试。"""


def image_http_error(status: int, message: str) -> MiniBridgeError:
    """将暂时性 HTTP 错误和需要修复的请求错误区分开。"""
    kind = ImageConnectionError if status in (408, 429, 500, 502, 503, 504) else MiniBridgeError
    return kind(f"豆包生图 HTTP {status}：{message}")


def build_command(code: str, *args: str) -> list[str]:
    """拼出在 Mini 上执行一段 Python 的 SSH 命令。"""
    script = 'source "$HOME/.local/share/remote-dev/env.sh" && exec python3 -c '
    return [*SSH, script + " ".join(shlex.quote(s) for s in (code, *args))]


def probe() -> dict[str, bool]:
    """查询 Mini 上两家模型是否都配置了 Key。

    Raises:
        MiniBridgeError: 连不上 Mini。
    """
    result = subprocess.run(build_command(PROBE), capture_output=True, text=True, timeout=12)
    if result.returncode:
        raise MiniBridgeError("无法从 Mac mini 读取模型配置状态。")
    return json.loads(result.stdout)


def generate_image(prompt: str) -> tuple[bytes, dict[str, Any]]:
    """经 Mini 调用豆包生图。

    Args:
        prompt: 生图提示词，1 至 2600 字。

    Returns:
        (图像字节, 元数据：model、request_id、size、usage)

    Raises:
        ValueError: 提示词长度无效。
        MiniBridgeError: 转发或生图失败。
    """
    if not 1 <= len(prompt.strip()) <= 2600:  # noqa: PLR2004
        raise ValueError("生图提示词长度无效。")
    try:
        completed = subprocess.run(
            build_command(IMAGE_REMOTE, IMAGE_MODEL),
            input=json.dumps({"prompt": prompt}),
            capture_output=True,
            text=True,
            timeout=150,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise ImageConnectionError("Mini 生图转发连接失败。") from None
    if completed.returncode:
        raise ImageConnectionError("Mini 生图转发无响应。")
    response = json.loads(completed.stdout)
    if "error" in response:
        code = response.get("code") or ""
        raise image_http_error(response["status"], f"{code} {response['error'][:450]}".strip())
    return decode_image(response["result"], response["request_id"])


def decode_image(result: dict[str, Any], request_id: str) -> tuple[bytes, dict[str, Any]]:
    """解码方舟返回的 base64 图片与生成留痕。"""
    data = base64.b64decode(result["data"][0]["b64_json"], validate=True)
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise MiniBridgeError("豆包返回的图像大小无效。")
    meta = {
        "model": result.get("model", IMAGE_MODEL),
        "request_id": request_id,
        "size": result["data"][0].get("size"),
        "usage": result.get("usage", {}),
    }
    return data, meta


def forward(  # noqa: PLR0913 - 网关转发及可选的正文观察器
    handler: Any,
    provider: str,
    model: str,
    token: str,
    *,
    upstream: Callable[..., None] | None = None,
    on_line: Callable[[bytes], None] | None = None,
) -> None:
    """把一次 chat/completions 请求转发到 Mini，并把结果（含流式）原样写回。

    Args:
        handler: http.server 的请求处理器，须提供 json() 方法。
        provider: doubao 或 deepseek。
        model: 本端点允许的模型 ID。
        token: 本机网关令牌，请求须带 Bearer 令牌。
        upstream: 设置时使用本机供应商连接。
        on_line: 按行观察写作请求的 SSE 响应。
    """
    host_ok = handler.headers.get("Host") == f"127.0.0.1:{handler.server.server_port}"
    auth = handler.headers.get("Authorization", "")
    if not token or not host_ok or not hmac.compare_digest(auth, "Bearer " + token):
        handler.json({"error": "模型转发认证失败。"}, 401)
        return
    try:
        size = int(handler.headers.get("Content-Length", "0"))
        if not 0 < size <= MAX_REQUEST_BYTES:
            handler.json({"error": "模型请求过大。"}, 413)
            return
        body = handler.rfile.read(size)
        payload = json.loads(body)
        if not isinstance(payload, dict) or payload.get("model") != model:
            handler.json({"error": "模型不在此端点允许列表。"}, 400)
            return
    except (ValueError, OSError):
        handler.json({"error": "模型请求无效。"}, 400)
        return
    if upstream is not None:
        if on_line is None:
            upstream(handler, body)
        else:
            upstream(handler, body, on_line=on_line)
    else:
        _stream(handler, build_command(REMOTE, provider, model), body, on_line)


def _stream(
    handler: Any, command: list[str], body: bytes, on_line: Callable[[bytes], None] | None = None
) -> None:
    with subprocess.Popen(
        command, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL
    ) as process:
        assert process.stdin is not None  # noqa: S101 - Popen 指定了 PIPE
        assert process.stdout is not None  # noqa: S101
        try:
            process.stdin.write(body)
            process.stdin.close()
            header = process.stdout.readline()
            if not header:
                handler.json({"error": {"message": "Mini 模型转发无响应。"}}, 502)
                return
            status, content_type = json.loads(header)
            handler.send_response(status)
            handler.send_header("Content-Type", content_type)
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.close_connection = True
            for line in process.stdout:
                handler.wfile.write(line)
                handler.wfile.flush()
                if on_line and status == 200 and content_type == "text/event-stream":
                    on_line(line)
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if process.poll() is None:
                process.terminate()
