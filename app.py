"""Local presales workspace. Run on loopback with python3 app.py."""
from __future__ import annotations

import argparse
import json
import os
import re
import secrets
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, quote, urlsplit

import pipeline
import mini_gateway
import runtime
from presales.config import default_config, token_prices
from presales.domain.run_id import is_run_dir_name, new_run_id
from presales.llm.local_ark import LocalArk, load_local_ark
from presales.provenance import stamp
from presales.settings import load_settings
from presales.storage.run_sync import sync_to_ledger

ROOT = runtime.ROOT
WEB = ROOT / "web"
STORE = Path(os.environ.get("PRESALES_DATA_DIR", str(ROOT / ".runtime/projects"))).resolve()
LOCAL_PROVIDERS = {}
LOCK = threading.RLock()
POOL = ThreadPoolExecutor(max_workers=2)
TITLES = {"outline_running":"拟定大纲", "approval":"待确认", "draft_running":"生成与审查",
          "ready":"已发布", "error":"需要处理"}
ASSETS = {"/": ("index.html", "text/html"), "/app.js": ("app.js", "text/javascript"),
          "/style.css": ("style.css", "text/css")}


def timestamp():
    return datetime.now().astimezone().isoformat(timespec="seconds")


def root(job_id):
    return STORE / job_id


def get(job_id):
    if not is_run_dir_name(job_id):
        raise FileNotFoundError
    return json.loads((root(job_id) / "status.json").read_text())


def save(job):
    runtime.dump(root(job["id"]) / "status.json", job)


def required(payload, field, size, label):
    text = payload.get(field)
    if not isinstance(text, str) or not text.strip() or len(text.strip()) > size:
        raise ValueError(f"{label}须填写，最多 {size} 个字符。")
    return text.strip()


def title(payload, field, label, size=60):
    value = required(payload, field, size, label)
    if re.search(r'[\\/\r\n<>:"|?*#]', value) or ".." in value or value.startswith("."):
        raise ValueError(f"{label}请使用普通标题文字。")
    return value


def create(payload):
    materials = payload.get("workflow") == "materials"
    job = {
        "id": new_run_id(datetime.now().astimezone(), os.urandom(10)),
        "created": timestamp(), "events": [], **stamp(default_config()),
        "name": title(payload, "name", "项目名称"),
        "customer": required(payload, "customer", 100, "客户名称"),
        "chapter": "四章售前决策方案" if materials else title(payload, "chapter", "章节名称", 42),
        "brief": required(payload, "brief", 12000, "客户交底"),
        "writer": payload.get("writer"), "reviewer": payload.get("reviewer"),
        "status": "outline_running",
    }
    phase = "outline"
    if materials:
        from materials.workflow import validate
        if not os.environ.get("PRESALES_GATEWAY_TOKEN"):
            raise ValueError("多章流程需要配置本机豆包密钥，或使用 --from-mini 启动。")
        phase = "materials"
        text = payload.get("writer") or ("doubao" if "doubao" in LOCAL_PROVIDERS else "deepseek")
        job.update(validate(payload), workflow="materials", writer=text, reviewer=text,
                   status="materials_running")
    for key in ("writer", "reviewer"):
        provider = job[key]
        if not isinstance(provider, str) or provider not in runtime.MODELS:
            raise ValueError("请选择可用的模型。")
        if not os.environ.get(runtime.MODELS[provider][3]):
            raise ValueError(f"{runtime.MODELS[provider][0]}的 API Key 未载入。")
    with LOCK:
        root(job["id"]).mkdir(mode=0o700)
        save(job)
    POOL.submit(worker, job["id"], phase)
    return job


def worker(job_id, phase):
    def event(label, message, detail=""):
        with LOCK:
            job = get(job_id)
            entry = {"label":label, "message":message, "time":timestamp()}
            if detail:
                entry["detail"] = detail[:10000]
            job["events"].append(entry)
            save(job)

    work = root(job_id) / "workspace"
    try:
        job = get(job_id)
        if phase == "outline":
            event("建档", "正在运行 Harness 建档、预检和案例登记。")
            result = {"outline":pipeline.outline(work, job, event), "status":"approval"}
        elif phase == "materials":
            from materials.workflow import execute
            result = {**execute(work, job, event, os.environ["PRESALES_GATEWAY_TOKEN"], ark=LOCAL_PROVIDERS.get("doubao")), "status":"ready"}
        else:
            event("大纲确认", "已记录人工确认，开始逐块撰写。")
            result = {**pipeline.draft_and_release(work, job, event), "status":"ready"}
    except Exception as error:
        if isinstance(error, subprocess.TimeoutExpired):
            message = "后台操作超时，请重试。"
        else:
            message = str(error) or type(error).__name__
        for _, _, _, key in runtime.MODELS.values():
            value = os.environ.get(key)
            if value:
                message = message.replace(value, "[密钥已隐藏]")
        if phase == "materials":
            event("失败", "多章流程暂停，可从已保存的进度续跑。", message)
        result = {"status":"error", "error":message[:6600], "retry_phase":phase}

    with LOCK:
        job = get(job_id)
        job.pop("error", None)
        job.update(result)
        save(job)
    print(sync_to_ledger(load_settings(), root(job_id), token_prices(default_config())), flush=True)


def action(job_id, operation, payload):
    with LOCK:
        job = get(job_id)
        if operation == "approve" and job["status"] == "approval":
            job["outline"].update(title=title(payload, "title", "小节标题", 42),
                                  scope=required(payload, "scope", 500, "撰写范围"))
            phase = "draft"
        elif operation == "retry" and job["status"] == "error":
            phase = job["retry_phase"]
        else:
            raise ValueError("当前状态不能执行此操作，请刷新项目。")
        job["status"] = phase + "_running"
        job.pop("error", None)
        save(job)
    POOL.submit(worker, job_id, phase)
    return job


class Handler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def send(self, data, kind, status=200, filename=None):
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Content-Security-Policy", "default-src 'self'; frame-ancestors 'none'; base-uri 'none'")
        if filename:
            self.send_header("Content-Disposition", f"attachment; filename*=UTF-8''{quote(filename)}")
        self.end_headers()
        self.wfile.write(data)

    def json(self, value, status=200):
        self.send(json.dumps(value, ensure_ascii=False).encode(), "application/json; charset=utf-8", status)

    def do_GET(self):
        if self.headers.get("Host") not in ALLOWED_HOSTS:
            return self.json({"error":"请求来源不匹配。"}, 403)
        path = urlsplit(self.path).path
        try:
            if path in ASSETS:
                name, kind = ASSETS[path]
                self.send((WEB / name).read_bytes(), kind + "; charset=utf-8")
            elif path == "/api/length-scale":
                from materials import length
                self.json(length.scale())
            elif path == "/api/example/materials":
                name = parse_qs(urlsplit(self.path).query).get("name", ["cold-chain"])[0]
                if name not in ("cold-chain", "biopharma"):
                    raise FileNotFoundError(name)
                self.json(json.loads((Path(__file__).parent / f"config/scenarios/{name}.json").read_text()))
            elif path == "/api/providers":
                self.json({k:{"label":m[0], "ready":bool(os.environ.get(m[3]))} for k,m in runtime.MODELS.items()})
            elif path == "/api/projects":
                jobs = [get(p.name) for p in STORE.iterdir() if (p / "status.json").is_file()]
                self.json([{key:j[key] for key in ("id","name","customer","status","created")}
                           for j in sorted(jobs, key=lambda j:j["created"], reverse=True)])
            else:
                match = re.fullmatch(r"/api/projects/([A-Za-z0-9-]{24,40})(/download)?", path)
                if not match:
                    raise FileNotFoundError
                job = get(match[1])
                if match[2]:
                    if job["status"] != "ready":
                        raise FileNotFoundError
                    filename = job["filename"]
                    doc = root(job["id"]) / "交付" / filename
                    if not doc.is_file():
                        doc = root(job["id"]) / "workspace/project/输出" / filename
                    self.send(doc.read_bytes(), "application/vnd.openxmlformats-officedocument.wordprocessingml.document", filename=filename)
                else:
                    self.json(job)
        except FileNotFoundError:
            self.json({"error":"项目或文件不存在。"}, 404)

    def do_POST(self):
        model_path = re.fullmatch(r"/model/(doubao|deepseek)/chat/completions", self.path)
        if model_path:
            alias = model_path[1]
            provider = LOCAL_PROVIDERS.get(alias)
            if LOCAL_PROVIDERS and provider is None:
                return self.json({"error":"本机未配置此模型。"}, 404)
            return mini_gateway.forward(
                self, alias, runtime.MODELS[alias][1], os.environ.get("PRESALES_GATEWAY_TOKEN", ""),
                upstream=provider.forward if provider else None,
            )
        if self.headers.get("Host") not in ALLOWED_HOSTS or (
            self.headers.get("Origin") and self.headers["Origin"] != "http://" + self.headers["Host"]
        ):
            return self.json({"error":"请求来源不匹配。"}, 403)
        try:
            size = int(self.headers.get("Content-Length", "0"))
            if self.headers.get_content_type() != "application/json" or not 0 < size < 120000:
                raise ValueError("提交内容格式或长度无效。")
            payload = json.loads(self.rfile.read(size))
            if not isinstance(payload, dict):
                raise ValueError("提交内容格式无效。")
            if self.path == "/api/projects":
                value = create(payload)
            else:
                match = re.fullmatch(r"/api/projects/([A-Za-z0-9-]{24,40})/(approve|retry)", self.path)
                if not match:
                    raise FileNotFoundError
                value = action(match[1], match[2], payload)
            self.json(value, 202)
        except (ValueError, UnicodeError) as error:
            self.json({"error":str(error)}, 400)
        except FileNotFoundError:
            self.json({"error":"项目不存在。"}, 404)


def main():
    global ALLOWED_HOSTS
    parser = argparse.ArgumentParser()
    parser.add_argument("--port", type=int, default=8765)
    parser.add_argument("--providers-stdin", action="store_true")
    parser.add_argument("--from-mini", action="store_true")
    args = parser.parse_args()
    if args.providers_stdin:
        providers = json.load(sys.stdin)
        for name, model in runtime.MODELS.items():
            os.environ[model[3]] = providers[name]["api_key"].strip()
    local_ark = None if args.from_mini else load_local_ark()
    if local_ark:
        LOCAL_PROVIDERS["doubao"] = local_ark
        deepseek = runtime.MODELS["deepseek"]
        deepseek_key = os.environ.get(deepseek[3], "").strip()
        if deepseek_key:
            LOCAL_PROVIDERS["deepseek"] = LocalArk(deepseek[2], deepseek_key)
    if args.from_mini or LOCAL_PROVIDERS:
        configured = mini_gateway.probe() if args.from_mini else dict.fromkeys(LOCAL_PROVIDERS, True)
        token = secrets.token_hex(32)
        os.environ["PRESALES_GATEWAY_TOKEN"] = token
        os.environ["PRESALES_GATEWAY_URL"] = f"http://127.0.0.1:{args.port}/model"
        for name, model in runtime.MODELS.items():
            if configured.get(name):
                os.environ[model[3]] = token
    os.umask(0o077)
    STORE.mkdir(parents=True, exist_ok=True, mode=0o700)
    for folder in STORE.iterdir():
        if (folder / "status.json").is_file():
            task = get(folder.name)
            if task["status"].endswith("_running"):
                phase = task["status"].removesuffix("_running")
                task.update(status="error", retry_phase=phase, error="服务在任务运行时重启。可以重试当前阶段。")
                save(task)
    ALLOWED_HOSTS = {f"127.0.0.1:{args.port}",f"localhost:{args.port}"}
    server = ThreadingHTTPServer(("127.0.0.1",args.port), Handler)
    print(f"售前方案工作台 http://127.0.0.1:{args.port}", flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    main()
