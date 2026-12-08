"""直接调用原 Harness 的钩子脚本：章节落盘与收尾预检。

原先由 OpenCode 主代理跑一轮模型、再调用插件工具完成
（hooks.js 的 harness_commit / harness_closeout）。
这里由代码直接调用同样的钩子脚本、传同样的事件、写同样格式的追踪记录，检查标准不变，
但不再需要那轮模型调用，也就能离线回放。
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import sys
from datetime import UTC, datetime
from pathlib import Path

from presales.storage.files import write_json

POST_WRITE_HOOKS = (
    "hook_flow_guard",
    "hook_colloquial",
    "hook_granularity",
    "hook_report_style",
    "hook_formula",
)
# 章号两位数：过渡期最多 9 章（见 scenario/outline.py）
CHAPTER_KEY = re.compile(r"^0[1-9]$")
DRAFT_NAME = re.compile(r"^0[1-9]_[^/\\]+\.md$")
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


def _receipt_path(work: Path, chapter: str) -> Path:
    return work / "logs" / f"chapter-{chapter}-hooks.json"


def _receipt(draft: Path, content: bytes) -> dict[str, str]:
    return {"draft": draft.name, "sha256": hashlib.sha256(content).hexdigest()}


def chapter_checked(work: Path, chapter: str) -> bool:
    """只有草稿、候选稿和写后检查回执一致才允许续跑复用。"""
    draft, candidate = chapter_paths(work, chapter)
    try:
        receipt = json.loads(_receipt_path(work, chapter).read_text())
        content = draft.read_bytes()
        expected = _receipt(draft, content)
        same = {k: receipt.get(k) for k in expected} == expected
        return content == candidate.read_bytes() and same
    except (FileNotFoundError, ValueError):
        return False


def commit_chapter(work: Path, chapter: str) -> None:
    """把已审候选稿落盘为正式草稿，并跑五个写后钩子；任一不放行即回滚。

    Raises:
        HookBlockedError: 有钩子没放行（此时草稿已恢复原状）。
    """
    draft, candidate = chapter_paths(work, chapter)
    previous = draft.read_bytes() if draft.is_file() else None
    content = candidate.read_bytes()
    receipt_path = _receipt_path(work, chapter)
    receipt_path.parent.mkdir(parents=True, exist_ok=True)
    receipt_path.unlink(missing_ok=True)
    checked = False
    try:
        draft.write_bytes(content)
        for name in POST_WRITE_HOOKS:
            run_hook(work, name, "PostToolUse", file_path=draft)
        write_json(receipt_path, _receipt(draft, content))
        checked = True
    finally:
        if not checked:
            if previous is None:
                draft.unlink(missing_ok=True)
            else:
                draft.write_bytes(previous)


def release_chapter(work: Path, chapter: str, reason: str) -> None:
    """钩子没放行时按初稿放行：照已审候选稿落盘，回执里记下未通过的原因。

    续跑时 chapter_checked 照常认这份回执，不会重复检查和改写。
    """
    draft, candidate = chapter_paths(work, chapter)
    content = candidate.read_bytes()
    draft.write_bytes(content)
    receipt = {**_receipt(draft, content), "released_with": reason[-2000:]}
    write_json(_receipt_path(work, chapter), receipt)
    _trace(work, {"hook": "release", "event": "Released", "file": str(draft.relative_to(work)),
                  "status": 0, "detail": reason[-500:]})  # fmt: skip


def release_reason(work: Path, chapter: str) -> str | None:
    """本章回执若是按初稿放行，返回当时未通过的原因；正常通过或没有回执返回 None。"""
    try:
        receipt = json.loads(_receipt_path(work, chapter).read_text())
    except (FileNotFoundError, ValueError):
        return None
    return receipt.get("released_with")


def closeout(work: Path) -> str:
    """跑收尾钩子（出件预检），返回预检说明文字。"""
    output = run_hook(work, "hook_stop_dryrun", "Stop")
    if not output:
        return "预检完成。"
    return json.loads(output).get("hookSpecificOutput", {}).get("additionalContext", "预检完成。")
