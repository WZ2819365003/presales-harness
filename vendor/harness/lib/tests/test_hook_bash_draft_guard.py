#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Bash 落盘补检钩子（A4 前半）：挂在文件变化上，不挂在工具名上。

实测反例（问题清单 N6）：四道内容钩子只挂 Write|Edit，全程 heredoc 落盘零触发。
本测试验：首次只建快照不判；Bash 后草稿变了才跑闸；阻断级返 2、只提示返 0；
flow_guard_off 只提示；非 Bash 事件静默。全部在 conftest 的最小项目上跑，不碰真实项目。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "lib" / "scripts" / "hook_bash_draft_guard.py"


def _fire(event: dict) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, str(HOOK)], input=json.dumps(event),
                          capture_output=True, text=True, cwd=str(ROOT))
    return proc.returncode, (proc.stderr or "") + (proc.stdout or "")


BASH = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "echo"}}


def _drafts(root: Path) -> list[Path]:
    return sorted((root / "草稿").glob("*.md"))


def test_first_run_only_builds_snapshot(as_current_project):
    root = as_current_project
    rc, out = _fire(BASH)
    assert rc == 0 and out.strip() == ""
    assert (root / "中间件" / ".草稿快照.json").exists()


def test_unchanged_drafts_are_silent(as_current_project):
    _fire(BASH)                       # 建快照
    rc, out = _fire(BASH)
    assert rc == 0 and "补检" not in out


def test_bash_written_colloquial_is_blocked(as_current_project):
    root = as_current_project
    _fire(BASH)
    f = _drafts(root)[0]
    f.write_text(f.read_text(encoding="utf-8") + "\n\n说到底这一节其实就是把事情做完了。\n", encoding="utf-8")
    rc, out = _fire(BASH)
    assert rc == 2, out
    assert "补检" in out and "说到底" in out and f.name in out


def test_same_change_not_reported_twice(as_current_project):
    root = as_current_project
    _fire(BASH)
    f = _drafts(root)[0]
    f.write_text(f.read_text(encoding="utf-8") + "\n\n说到底这一节其实就是把事情做完了。\n", encoding="utf-8")
    assert _fire(BASH)[0] == 2
    rc, out = _fire(BASH)             # 草稿没再变
    assert rc == 0 and "补检" not in out


def test_flow_guard_off_downgrades_to_warning(as_current_project):
    root = as_current_project
    _fire(BASH)
    (root / "配置" / "flow_guard_off").write_text("留痕：测试", encoding="utf-8")
    f = _drafts(root)[0]
    f.write_text(f.read_text(encoding="utf-8") + "\n\n说到底这一节其实就是把事情做完了。\n", encoding="utf-8")
    rc, out = _fire(BASH)
    assert rc == 0 and "只提示不阻断" in out


def test_non_bash_event_is_silent(as_current_project):
    rc, out = _fire({"hook_event_name": "PostToolUse", "tool_name": "Write",
                     "tool_input": {"file_path": "x.md", "content": "说到底"}})
    assert rc == 0 and out.strip() == ""


def test_hook_is_mounted_on_bash_matcher():
    d = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    groups = d["hooks"]["PostToolUse"]
    bash = [g for g in groups if g.get("matcher") == "Bash"]
    assert bash and any("hook_bash_draft_guard.py" in h["command"] for h in bash[0]["hooks"]), \
        "钩子没挂在 PostToolUse(Bash) 上——建了没入口等于没建"
