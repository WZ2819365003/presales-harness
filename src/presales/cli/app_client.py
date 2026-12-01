"""和本地 App（app.py）通信：提交运行、查询状态、重试、跟踪进度。"""

from __future__ import annotations

import json
import sys
import time
from typing import Any
from urllib.error import HTTPError
from urllib.request import Request, urlopen

POLL_SECONDS = 2
TIMEOUT_SECONDS = 10


class AppError(RuntimeError):
    """App 返回了错误。"""


class AppClient:
    """本地 App 的 HTTP 客户端。"""

    def __init__(self, base_url: str) -> None:
        """base_url 形如 http://127.0.0.1:8765。"""
        self.base_url = base_url.rstrip("/")

    def call(self, path: str, value: Any = None) -> Any:
        """GET（value 为空）或 POST JSON。

        Raises:
            AppError: App 返回错误。
        """
        body = json.dumps(value).encode() if value is not None else None
        request = Request(  # noqa: S310 - 只访问本机 App
            self.base_url + path, data=body, headers={"Content-Type": "application/json"}
        )
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:  # noqa: S310
                return json.load(response)
        except HTTPError as error:
            raise AppError(json.load(error).get("error", str(error))) from error

    def follow(self, run_id: str, *, watch: bool) -> dict[str, Any]:
        """打印运行事件；watch 时一直跟到运行结束。返回最后的状态。"""
        seen = 0
        last = None
        while True:
            state = self.call("/api/projects/" + run_id)
            for event in state["events"][seen:]:
                print(event["time"], event["label"], event["message"], flush=True)
                if event.get("detail"):
                    print(event["detail"], flush=True)
            seen = len(state["events"])
            if last != state["status"]:
                print(run_id, state["status"], flush=True)
            last = state["status"]
            if not watch or not last.endswith("_running"):
                if last == "error":
                    print(state["error"], file=sys.stderr)
                return state
            time.sleep(POLL_SECONDS)
