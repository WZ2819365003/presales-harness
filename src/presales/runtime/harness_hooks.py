"""直接调用原 Harness 的钩子脚本：章节落盘与收尾预检。

原先由 OpenCode 主代理跑一轮模型、再调用插件工具完成
（hooks.js 的 harness_commit / harness_closeout）。
这里由代码直接调用同样的钩子脚本、传同样的事件、写同样格式的追踪记录，检查标准不变，
但不再需要那轮模型调用，也就能离线回放。
"""

from __future__ import annotations

import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

POST_WRITE_HOOKS = (
    "hook_flow_guard",
    "hook_colloquial",
    "hook_granularity",
    "hook_report_style",
    "hook_formula",
)
CHAPTER_KEY = re.compile(r"^0[1-4]$")
DRAFT_NAME = re.compile(r"^0[1-4]_[^/\\]+\.md$")
HOOK_TIMEOUT_SECONDS = 65


class HookBlockedError(RuntimeError):
    """钩子没有放行。"""


def _trace(work: Path, entry: dict) -> None:
    row = {"time": datetime.now(UTC).isoformat(), **entry}
    with (work / "native-hooks.jsonl").open("a") as out:
        out.write(json.dumps(row, ensure_ascii=False) + "\n")


def run_hook(work: Path, name: str, event: str, *, file_path: Path | None = None) -> str:
    """运行一个钩子脚本。

    Args:
        work: 工作区根目录（含 lib/scripts）。
        name: 钩子名，如 hook_colloquial。
        event: 钩子事件名，如 PostToolUse、Stop。
        file_path: 被检查的文件，没有时留空。

    Returns:
        钩子的标准输出（去掉首尾空白）。

    Raises:
        HookBlockedError: 钩子返回非零退出码。
    """
    payload = {
        "hook_event_name": event,
        "session_id": "direct",
        "cwd": str(work),
        "tool_name": "Write",
        "tool_input": {"file_path": str(file_path or "")},
    }
    result = subprocess.run(
        [sys.executable, str(work / "lib/scripts" / f"{name}.py")],
        cwd=work,
        input=json.dumps(payload),
        capture_output=True,
        text=True,
        timeout=HOOK_TIMEOUT_SECONDS,
        env={"PATH": _path_env(), "LANG": "en_US.UTF-8", "PYTHONDONTWRITEBYTECODE": "1"},
        check=False,
    )
    detail = (result.stderr or result.stdout or "")[-2300:]
    relative = str(file_path.relative_to(work)) if file_path else ""
    _trace(
        work,
        {
            "hook": name,
            "event": event,
            "sessionID": "direct",
            "file": relative,
            "status": result.returncode,
            "detail": detail,
        },
    )
    if result.returncode != 0:
        raise HookBlockedError((result.stderr or result.stdout or name)[-2600:])
    return (result.stdout or "").strip()


def _path_env() -> str:
    """子进程需要 PATH 才能找到 node 等工具；这是运行时层唯一读取的环境变量。"""
    return os.environ.get("PATH", "")


def chapter_paths(work: Path, chapter: str) -> tuple[Path, Path]:
    """取某章的正式草稿路径与已审候选稿路径。

    Raises:
        HookBlockedError: 章节号不对，或该章还没进入已审清单。
    """
    if not CHAPTER_KEY.match(chapter):
        raise HookBlockedError(f"未知章节号：{chapter}")
    approvals = json.loads((work / "approved.json").read_text())
    row = approvals.get(chapter)
    if not row or not DRAFT_NAME.match(row.get("draft", "")):
        raise HookBlockedError(f"第 {chapter} 章尚未通过复核。")
    project = work / "project"
    return project / "草稿" / row["draft"], project / "中间件" / "已审" / row["draft"]


def commit_chapter(work: Path, chapter: str) -> None:
    """把已审候选稿落盘为正式草稿，并跑五个写后钩子；任一不放行即回滚。

    Raises:
        HookBlockedError: 有钩子没放行（此时草稿已恢复原状）。
    """
    draft, candidate = chapter_paths(work, chapter)
    previous = draft.read_bytes() if draft.is_file() else None
    draft.write_bytes(candidate.read_bytes())
    try:
        for name in POST_WRITE_HOOKS:
            run_hook(work, name, "PostToolUse", file_path=draft)
    except HookBlockedError:
        if previous is None:
            draft.unlink(missing_ok=True)
        else:
            draft.write_bytes(previous)
        raise


def closeout(work: Path) -> str:
    """跑收尾钩子（出件预检），返回预检说明文字。"""
    output = run_hook(work, "hook_stop_dryrun", "Stop")
    if not output:
        return "预检完成。"
    return json.loads(output).get("hookSpecificOutput", {}).get("additionalContext", "预检完成。")
