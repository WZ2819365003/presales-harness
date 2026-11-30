"""Forward model calls over SSH when this Mac's network cannot reach both API hosts."""
from __future__ import annotations

import hmac
import base64
import json
import os
import shlex
import subprocess

IMAGE_MODEL = "doubao-seedream-5-0-pro-260628"
IMAGE_REMOTE = r'''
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
'''

SSH = ["ssh", "-o", "BatchMode=yes", "-o", "ConnectTimeout=8", "mac-mini-dev"]
REMOTE = r'''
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
'''
PROBE = r'''
import json
from pathlib import Path
p=Path.home()/"Developer/config/local/providers.json"
d=json.loads(p.read_text())
print(json.dumps({i:bool(d.get(i,{}).get("api_key")) for i in ("doubao","deepseek")}))
'''


def command(code, *args):
    script = 'source "$HOME/.local/share/remote-dev/env.sh" && exec python3 -c '
    return [*SSH, script + " ".join(shlex.quote(s) for s in (code, *args))]


def probe():
    result = subprocess.run(command(PROBE), capture_output=True, text=True, timeout=12)
    if result.returncode:
        raise RuntimeError("无法从 Mac mini 读取模型配置状态。")
    return json.loads(result.stdout)


def image(prompt):
    if not isinstance(prompt,str) or not 1 <= len(prompt.strip()) <= 2600:
        raise ValueError("生图提示词长度无效。")
    completed=subprocess.run(command(IMAGE_REMOTE,IMAGE_MODEL),input=json.dumps({"prompt":prompt}),
                             capture_output=True,text=True,timeout=150)
    if completed.returncode:
        raise RuntimeError("Mini 生图转发无响应。")
    response=json.loads(completed.stdout)
    if "error" in response:
        raise RuntimeError(f"豆包生图 HTTP {response['status']} {response.get('code') or ''}：{response['error'][:450]}")
    result=response["result"]
    data=base64.b64decode(result["data"][0]["b64_json"],validate=True)
    if not data or len(data)>24_000_000:
        raise RuntimeError("豆包返回的图像大小无效。")
    return data, {"model":result.get("model",IMAGE_MODEL),"request_id":response["request_id"],
                  "size":result["data"][0].get("size"),"usage":result.get("usage",{})}


def forward(handler, provider, model):
    token = os.environ.get("PRESALES_GATEWAY_TOKEN", "")
    if (not token or handler.headers.get("Host") not in {f"127.0.0.1:{handler.server.server_port}"}
        or not hmac.compare_digest(handler.headers.get("Authorization", ""), "Bearer " + token)):
        return handler.json({"error":"模型转发认证失败。"},401)
    try:
        size = int(handler.headers.get("Content-Length", "0"))
        if not 0 < size <= 2_000_000:
            return handler.json({"error":"模型请求过大。"},413)
        body = handler.rfile.read(size)
        parsed = json.loads(body)
        if parsed.get("model") != model:
            return handler.json({"error":"模型不在此端点允许列表。"},400)
    except (ValueError, OSError):
        return handler.json({"error":"模型请求无效。"},400)
    with subprocess.Popen(command(REMOTE, provider, model), stdin=subprocess.PIPE,
                          stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        try:
            process.stdin.write(body)
            process.stdin.close()
            header = process.stdout.readline()
            if not header:
                return handler.json({"error":{"message":"Mini 模型转发无响应。"}},502)
            status, content_type = json.loads(header)
            handler.send_response(status)
            handler.send_header("Content-Type", content_type)
            handler.send_header("Connection", "close")
            handler.end_headers()
            handler.close_connection = True
            for line in process.stdout:
                handler.wfile.write(line)
                handler.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass
        finally:
            if process.poll() is None:
                process.terminate()
