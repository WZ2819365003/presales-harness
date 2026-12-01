#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""skill 硬匹配钩子（PreToolUse）的行为约定。

四件事各钉一条用例，它们正是这个钩子唯一该做的四件事：
① 未 ack 写草稿 → 2（铁律变硬机制）；② ack 后 → 0（一项目一确认，不是每次都拦）；
③ 写框架层 `lib/` → 0（测试与子代理大量改框架文件，拦它们等于让 harness 不能维护）；
④ 坏载荷 → 0（钩子挂在所有写操作上，误伤一次就会被整个关掉）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "lib" / "scripts" / "hook_skill_match.py"


def run_hook(payload) -> subprocess.CompletedProcess:
    raw = payload if isinstance(payload, str) else json.dumps(payload, ensure_ascii=False)
    return subprocess.run([sys.executable, str(HOOK)], input=raw,
                          capture_output=True, text=True, cwd=str(ROOT))


def write_evt(path: Path, content: str = "## 甲节\n\n正文。\n") -> dict:
    return {"tool_name": "Write", "tool_input": {"file_path": str(path), "content": content}}


def test_未ack写草稿被拦(as_current_project):
    draft = next(iter(sorted((as_current_project / "草稿").glob("*.md"))))
    p = run_hook(write_evt(draft))
    assert p.returncode == 2, p.stdout + p.stderr
    err = p.stderr
    assert "逐块撰写" in err
    assert "skills/逐块撰写/SKILL.md" in err
    # 提示里必须带上 skill 自己登记的必跑命令与解锁命令，否则被拦的人不知道下一步做什么
    assert "check_granularity.py" in err
    assert ".skill_ack_逐块撰写" in err


def test_ack后放行(as_current_project):
    draft = next(iter(sorted((as_current_project / "草稿").glob("*.md"))))
    (as_current_project / "配置" / ".skill_ack_逐块撰写").write_text("", encoding="utf-8")
    p = run_hook(write_evt(draft))
    assert p.returncode == 0, p.stdout + p.stderr


def test_测算章草稿命中收益测算而非逐块撰写(as_current_project):
    draft = as_current_project / "草稿" / "06_测算.md"
    (as_current_project / "配置" / ".skill_ack_逐块撰写").write_text("", encoding="utf-8")
    p = run_hook(write_evt(draft))
    assert p.returncode == 2, p.stdout + p.stderr
    assert "收益测算" in p.stderr
    assert "build_cost_model.py" in p.stderr


def test_大纲命中方案总纲(as_current_project):
    p = run_hook(write_evt(as_current_project / "预处理" / "大纲.md"))
    assert p.returncode == 2, p.stdout + p.stderr
    assert "方案总纲" in p.stderr


def test_写框架层脚本不拦(as_current_project):
    p = run_hook(write_evt(ROOT / "lib" / "scripts" / "x.py", "print(1)\n"))
    assert p.returncode == 0, p.stdout + p.stderr
    assert p.stderr == ""


def test_写别的项目不拦(as_current_project, tmp_path):
    other = tmp_path / "别的地方" / "草稿" / "01.md"
    p = run_hook(write_evt(other))
    assert p.returncode == 0, p.stdout + p.stderr


def test_坏JSON载荷不误伤(as_current_project):
    for raw in ("{不是 json", "", "[]", "null"):
        p = run_hook(raw)
        assert p.returncode == 0, f"载荷 {raw!r} 应放行，实得 {p.returncode}"


def test_非写工具不拦(as_current_project):
    draft = next(iter(sorted((as_current_project / "草稿").glob("*.md"))))
    evt = {"tool_name": "Read", "tool_input": {"file_path": str(draft)}}
    assert run_hook(evt).returncode == 0
