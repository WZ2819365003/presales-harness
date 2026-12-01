#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Stop 钩子：会话收尾自动跑 `release.py --dry-run`，把结果摘要注入 additionalContext。

**为什么要它**（工作包 A5，见 `docs/harness完善规划_2026-09-07.md` 第三节 A5 行）：
投标 harness 在 `Stop` 上挂了 `verify_bid.py` + `hook_flow_guard.py`，收尾自动全量
验收一遍；售前此前无 `Stop` 钩子（`.claude/settings.json` 只有四条 `PostToolUse` 内容
钩子），写完只能等用户手动跑 `npm run 出件 -- --dry-run` 才发现漏项——很容易忘。
本钩子把这一步免掉：会话结束前自动跑一遍 dry-run，把闸摘要送回对话。

**不阻断**：`Stop` 阶段若阻断会把用户卡在一个无法继续对话的状态——这与
`通用投标Harness/lib/scripts/hook_flow_guard.py` 的 `handle_stop()` 只提示不阻断是
同一个理由。本钩子退出码恒为 0；`release.py --dry-run` 本身返 2（有阻断级命中）
时，只把这一事实写进摘要的醒目结论行，钩子自身仍返 0。

**输出协议**：照抄投标 `hook_flow_guard.py` 的 `Stop` 分支——stdout 打印一行
`json.dumps({"hookSpecificOutput": {"hookEventName": "Stop", "additionalContext": …}})`，
不用 `{"decision": "block", ...}`（那是会打断/强制继续对话的协议，`Stop` 上不能用；
`decision` 字段专给"不许结束、逼 Claude 继续"这类场景，本钩子的目的正相反）。
没有话要说时（未落盘草稿、或干脆没有当前项目）不打印任何 JSON，安静退出。

**判据只有一份**：本钩子不重新判任何闸，只调 `release.py --dry-run` 并转述其退出码
与人类可读输出；闸判据留在 `release.py` 与它调用的各 `check_*.py` 里
（同 `lib/scripts/hook_report_style.py` 的"钩子只消费退出码"写法）。

异常一律吞掉返 0——校验失败不该让会话卡在收尾这一步。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HARNESS_ROOT = HERE.parents[1]
CURRENT_PROJECT = HARNESS_ROOT / ".current_project"
LAST_SUMMARY = HARNESS_ROOT / "logs" / ".stop_dryrun_last"


def _context_payload(event: str, msg: str) -> str:
    return json.dumps({"hookSpecificOutput": {
        "hookEventName": event, "additionalContext": msg}}, ensure_ascii=False)


def _gate_lines(stdout_text: str) -> list[str]:
    """从 `release.py --dry-run` 的人类可读输出里挑出各闸一行（`_run()` 打印的
    `  ✅/⚠️ /❌ label　exit=N` 那一行），过滤掉章节标题与细节回显。"""
    marks = ("✅", "⚠️", "❌", "⏭")
    return [ln.strip() for ln in stdout_text.splitlines() if any(m in ln for m in marks)]


def _current_project_root() -> Path | None:
    if not CURRENT_PROJECT.exists():
        return None
    rel = CURRENT_PROJECT.read_text(encoding="utf-8").strip()
    if not rel:
        return None
    proj = (HARNESS_ROOT / rel).resolve()
    return proj if proj.exists() else None


def _dry_run_summary() -> str:
    """项目存在且 `草稿/` 非空时跑 dry-run，返回摘要文本；不满足条件返回空字符串（无话可说）。"""
    proj = _current_project_root()
    if proj is None:
        return ""
    draft_dir = proj / "草稿"
    if not draft_dir.is_dir() or not any(draft_dir.glob("*.md")):
        return ""

    proc = subprocess.run(
        [sys.executable, str(HERE / "release.py"), "--dry-run"],
        capture_output=True, text=True, timeout=60,   # dry-run 实测 3~8 秒，留足冗余
    )
    rc = proc.returncode
    lines = _gate_lines(proc.stdout or "")
    if rc >= 2:
        headline = "❌ 有阻断级命中，未出件——收尾前先处理下面的闸。"
    elif rc == 1:
        headline = "⚠️  有提示级命中，可出件，建议先处理。"
    else:
        headline = "✅ dry-run 全绿，随时可出件。"
    body = "\n".join(lines) if lines else (proc.stdout or proc.stderr or "").strip()[:2000]
    return f"【收尾自检·release --dry-run】项目：{proj.name}\n{body}\n{headline}"


def main() -> int:
    try:
        raw = sys.stdin.read()
        evt = json.loads(raw) if raw.strip() else {}
        event = evt.get("hook_event_name", "") or evt.get("hookEventName", "")
        if event != "Stop":
            return 0
        # additionalContext 在部分宿主里会再唤起一轮对话；那一轮收尾又触发本钩子，
        # 同一份摘要会无限回灌。stop_hook_active 为真、或摘要与上次相同，都不再注入。
        if evt.get("stop_hook_active"):
            return 0
        msg = _dry_run_summary()
        if msg:
            sid = evt.get("session_id") or ""
            if LAST_SUMMARY.exists() and LAST_SUMMARY.read_text(encoding="utf-8") == sid + "\n" + msg:
                return 0
            LAST_SUMMARY.write_text(sid + "\n" + msg, encoding="utf-8")
            print(_context_payload("Stop", msg))
    except Exception as e:                        # noqa: BLE001
        sys.stderr.write(f"【Stop dry-run 钩子异常】{e}。为避免卡住收尾，本次不阻断。\n")
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
