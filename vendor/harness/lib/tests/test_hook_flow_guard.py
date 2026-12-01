#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""流程守卫钩子（A4 后半）：草稿落盘要过产物级依赖，判据来自 harness_run 只此一份。

规格判据 2：`测算章.启用=true` 且无 `锁定载荷.json` 时写测算章草稿被拒（钩子这一处），
写非测算章草稿放行；判据 1 的钩子面：大纲未确认时任何章草稿都被拒。
全部在 conftest 最小项目上跑，不碰真实项目。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HOOK = ROOT / "lib" / "scripts" / "hook_flow_guard.py"
BASH_HOOK = ROOT / "lib" / "scripts" / "hook_bash_draft_guard.py"


def _fire(event: dict, hook: Path = HOOK, env: dict | None = None) -> tuple[int, str]:
    import os
    e = dict(os.environ)
    e.pop("HARNESS_FLOW_GUARD", None)
    if env:
        e.update(env)
    proc = subprocess.run([sys.executable, str(hook)], input=json.dumps(event),
                          capture_output=True, text=True, cwd=str(ROOT), env=e)
    return proc.returncode, (proc.stderr or "") + (proc.stdout or "")


def _write_evt(path: Path) -> dict:
    return {"hook_event_name": "PostToolUse", "tool_name": "Write",
            "tool_input": {"file_path": str(path), "content": "x"}}


def _drafts(root: Path) -> list[Path]:
    return sorted(p for p in (root / "草稿").glob("*.md") if not p.name.startswith("_"))


def _confirm_outline(root: Path) -> None:
    (root / "预处理").mkdir(exist_ok=True)
    (root / "预处理" / "大纲.md").write_text("# 大纲\n\n| 节 | 写什么 | 图表 |\n|---|---|---|\n| 1.1 甲 | 甲 | |\n", encoding="utf-8")
    (root / "配置" / "大纲已确认").write_text("测试确认", encoding="utf-8")


def test_unconfirmed_outline_blocks_any_draft(as_current_project):
    root = as_current_project
    rc, out = _fire(_write_evt(_drafts(root)[0]))
    assert rc == 2, out
    assert "大纲已确认" in out and "不动笔" in out


def test_confirmed_outline_lets_draft_through(as_current_project):
    root = as_current_project
    _confirm_outline(root)
    rc, out = _fire(_write_evt(_drafts(root)[0]))
    assert rc == 0 and out.strip() == "", out


def test_calc_chapter_needs_locked_payload(as_current_project):
    root = as_current_project
    _confirm_outline(root)
    cfg_p = root / "配置" / "项目配置.json"
    cfg = json.loads(cfg_p.read_text(encoding="utf-8"))
    cfg["测算章"] = {"启用": True}
    chapters = cfg["章节"]
    first_key = sorted(chapters)[0]
    chapters[first_key]["测算章"] = True
    cfg_p.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    calc_draft = root / "草稿" / chapters[first_key]["draft"]
    other = [d for d in _drafts(root) if d.name != calc_draft.name][0]

    rc, out = _fire(_write_evt(calc_draft))
    assert rc == 2 and "锁定载荷" in out and "p3a" in out, out
    rc, out = _fire(_write_evt(other))            # 非测算章不等
    assert rc == 0, out

    (root / "配置" / "锁定载荷.json").write_text("{}", encoding="utf-8")
    rc, out = _fire(_write_evt(calc_draft))
    assert rc == 0, out


def test_flow_guard_off_only_warns(as_current_project):
    root = as_current_project
    (root / "配置" / "flow_guard_off").write_text("留痕：测试", encoding="utf-8")
    rc, out = _fire(_write_evt(_drafts(root)[0]))
    assert rc == 0 and "仅提示" in out and "大纲已确认" in out


def test_env_escape_only_warns(as_current_project):
    root = as_current_project
    rc, out = _fire(_write_evt(_drafts(root)[0]), env={"HARNESS_FLOW_GUARD": "off"})
    assert rc == 0 and "仅提示" in out


def test_non_draft_paths_are_silent(as_current_project):
    root = as_current_project
    for p in (root / "配置" / "项目配置.json", root / "草稿" / "_工作稿.md", ROOT / "README.md"):
        rc, out = _fire(_write_evt(p))
        assert rc == 0 and out.strip() == "", (p, out)


def test_session_start_prints_stage_order(as_current_project):
    rc, out = _fire({"hook_event_name": "SessionStart"})
    assert rc == 0
    assert "P0" in out and "P3A" in out and "P5" in out and "harness_run.py" in out


def test_bash_guard_shares_the_same_judgement(as_current_project):
    """Bash 落盘的草稿走 hook_bash_draft_guard，也要被同一函数拦——挂在文件变化上，不挂在工具名上。"""
    root = as_current_project
    bash = {"hook_event_name": "PostToolUse", "tool_name": "Bash", "tool_input": {"command": "echo"}}
    _fire(bash, BASH_HOOK)                                        # 建快照
    f = _drafts(root)[0]
    f.write_text(f.read_text(encoding="utf-8") + "\n\n本段是通过命令行追加的一段合规正文，用来触发快照变化。\n", encoding="utf-8")
    rc, out = _fire(bash, BASH_HOOK)
    assert rc == 2 and "流程守卫" in out and "大纲已确认" in out, out


def test_hook_is_mounted():
    d = json.loads((ROOT / ".claude" / "settings.json").read_text(encoding="utf-8"))
    w = [g for g in d["hooks"]["PostToolUse"] if g.get("matcher") == "Write|Edit|MultiEdit"][0]
    assert any("hook_flow_guard.py" in h["command"] for h in w["hooks"])
    ss = d["hooks"].get("SessionStart", [])
    assert any("hook_flow_guard.py" in h["command"] for g in ss for h in g["hooks"]), "SessionStart 没挂流程守卫"
