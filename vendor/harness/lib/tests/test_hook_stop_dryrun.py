#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A5 Stop 钩子（`hook_stop_dryrun.py`）回归。

三件事：①收到 Stop 事件、当前项目有草稿时，退出码恒 0 且 stdout 是
`hookSpecificOutput.additionalContext` 里带各闸 ✅/⚠️/❌ 摘要的 JSON；
②草稿里混入阻断级口语词（如「说到底」）时，摘要里能看到"阻断"字样，
但钩子本身仍不阻断（退出码仍是 0——Stop 上阻断会把用户卡死）；
③没有草稿（或没有当前项目）时安静退出、不打印任何 JSON。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
HOOK = SCRIPTS / "hook_stop_dryrun.py"


def _run_hook(event: dict) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(HOOK)],
        input=json.dumps(event, ensure_ascii=False),
        capture_output=True, text=True,
    )


def _additional_context(stdout: str) -> str:
    payload = json.loads(stdout.strip())
    return payload["hookSpecificOutput"]["additionalContext"]


def test_stop_event_reports_gate_summary(as_current_project):
    """最小项目本就合规：跑一次 dry-run，退出码 0，摘要里能看到逐闸的 ✅/⚠️/❌ 一行。"""
    proc = _run_hook({"hook_event_name": "Stop"})
    assert proc.returncode == 0, proc.stderr
    ctx = _additional_context(proc.stdout)
    assert as_current_project.name in ctx
    # 至少能看到几条逐闸摘要行（标记符任一种即可，不锁定具体哪几条通过/告警）
    assert any(mark in ctx for mark in ("✅", "⚠️", "❌"))
    # 末行结论三选一
    assert any(h in ctx for h in ("dry-run 全绿", "有提示级命中", "有阻断级命中"))


def test_blocking_colloquial_word_shows_up_as_blocking(as_current_project):
    """草稿塞进阻断级口语「说到底」后，摘要须含"阻断"字样；钩子仍不阻断（exit 仍 0）。"""
    drafts = sorted((as_current_project / "草稿").glob("*.md"))
    assert drafts, "最小项目夹具应至少带一份草稿"
    target = drafts[0]
    target.write_text(
        target.read_text(encoding="utf-8") + "\n\n说到底，这是为了验证阻断级命中会被摘要转述。\n",
        encoding="utf-8",
    )
    proc = _run_hook({"hook_event_name": "Stop"})
    assert proc.returncode == 0, "Stop 钩子必须恒返 0，即使 dry-run 本身返 2"
    ctx = _additional_context(proc.stdout)
    assert "阻断" in ctx
    assert "❌" in ctx


def test_non_stop_event_is_silent(as_current_project):
    """只在 Stop 事件上跑；别的事件类型不该触发 dry-run、不该有输出。"""
    proc = _run_hook({"hook_event_name": "PostToolUse"})
    assert proc.returncode == 0
    assert proc.stdout.strip() == ""


def test_empty_draft_dir_is_silent(as_current_project):
    """草稿/ 为空时无话可说：不跑 dry-run、不打印 JSON、退出码仍 0。"""
    for f in (as_current_project / "草稿").glob("*.md"):
        f.unlink()
    proc = _run_hook({"hook_event_name": "Stop"})
    assert proc.returncode == 0, proc.stderr
    assert proc.stdout.strip() == ""


def test_malformed_stdin_does_not_crash():
    """异常一律吞掉返 0——收尾这一步不该因为钩子本身出错而卡住会话。"""
    proc = subprocess.run(
        [sys.executable, str(HOOK)],
        input="不是合法 JSON",
        capture_output=True, text=True,
    )
    assert proc.returncode == 0
