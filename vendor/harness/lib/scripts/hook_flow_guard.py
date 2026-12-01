#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""流程守卫钩子（A4 后半）：草稿落盘前先问"上游产物齐了没有"。

两件事：
  1. SessionStart：开场打印六阶段顺序 + 当前项目的下一步（`harness_run.py next`），
     让"先出大纲、确认后再动笔"在会话一开始就摆在眼前，而不是写完两章才被闸打回。
  2. PostToolUse(Write|Edit|MultiEdit)：落盘文件若是当前项目 `草稿/*.md`，
     调 `harness_run.draft_missing_depends()` 查产物级依赖——
       · 所有章草稿：`预处理/大纲.md` + `配置/大纲已确认`（大纲铁律的机器落点）
       · 测算章草稿：另加 `配置/锁定载荷.json`（P3a 的产物，测算完了才写测算章）
     缺任一 → 返 2 并把缺什么、正门命令是什么回传。Bash 落盘那条路由
     `hook_bash_draft_guard.py` 调同一函数，判据只此一份。

**判据不在这里**——本钩子只 import `harness_run` 的 STAGES / DRAFT_DEPENDS / draft_missing_depends，
不另抄一份阶段表（规格第六节）。`harness_run` 的 `_paths` 是惰性加载的，
所以 import 期不会读 `.current_project`。

逃生口（留痕）：项目 `配置/flow_guard_off` 存在，或环境变量 `HARNESS_FLOW_GUARD=off` → 只提示不阻断。
不判的情形一律返 0：非草稿路径、`.current_project` 失效、钩子自身异常（异常不阻断，避免误伤）。
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

DRAFT_TOOLS = ("Write", "Edit", "MultiEdit")


def _hr():
    import harness_run  # noqa: WPS433 —— 惰性：只在真要判时才碰 .current_project
    return harness_run


def _project_root() -> Path | None:
    try:
        root = _hr()._data_root()
    except Exception:  # noqa: BLE001
        return None
    return root if root and Path(root).is_dir() else None


def guard_off(project: Path) -> bool:
    return (project / "配置" / "flow_guard_off").exists() or \
        os.environ.get("HARNESS_FLOW_GUARD", "").lower() == "off"


def draft_name_of(path_str: str, project: Path) -> str | None:
    """落盘路径若是本项目 `草稿/<章>.md`（非 `_` 前缀工作稿）→ 文件名；否则 None。"""
    if not path_str:
        return None
    p = Path(path_str)
    if not p.is_absolute():
        p = (Path.cwd() / p)
    try:
        rel = p.resolve().relative_to(project.resolve())
    except ValueError:
        return None
    parts = rel.parts
    if len(parts) != 2 or parts[0] != "草稿" or not parts[1].endswith(".md") or parts[1].startswith("_"):
        return None
    return parts[1]


def guide_for(draft: str, missing: list[str]) -> str:
    """缺什么 → 该走哪扇正门。措辞与 harness_run next 一致，不另起一套说法。"""
    lines = [f"【流程守卫】草稿 `{draft}` 的上游产物还没齐：" + "、".join(f"`{m}`" for m in missing)]
    if any(m.startswith("预处理/大纲") for m in missing):
        lines.append("  · 先出 `预处理/大纲.md`（每节：写什么、块型、分量档、配几图几表），跑 `python3 lib/scripts/harness_run.py run p2`。")
    if any(m.endswith("大纲已确认") for m in missing):
        lines.append("  · 大纲铁律：用户确认后 `touch 配置/大纲已确认`，P3 才进得去——不确认不动笔。")
    if any("锁定载荷" in m for m in missing):
        lines.append("  · 这是测算章：先跑 P3a（`python3 lib/scripts/harness_run.py run p3a`，产出 `配置/锁定载荷.json`），测算完了再写测算相关章节；其他章不用等。")
    lines.append("  · 确需先落草稿（如大纲期的配套片段）：`touch 配置/flow_guard_off` 或 `HARNESS_FLOW_GUARD=off`（留痕），之后记得补跑 `harness_run.py run p3`。")
    return "\n".join(lines)


def on_session_start() -> tuple[int, str]:
    HR = _hr()
    order = " → ".join(f"{k.upper()} {v['name']}" for k, v in HR.STAGES.items())
    msg = [f"【售前 harness 流程守卫·已就位】写方案走编排器 `harness_run.py`，草稿落盘前查大纲确认与锁定载荷。",
           f"阶段顺序：{order}（P3a 与 P3 并行；测算章草稿等 P3a）。"]
    try:
        r = subprocess.run([sys.executable, str(SCRIPTS / "harness_run.py"), "next"],
                           capture_output=True, text=True, cwd=str(ROOT), timeout=60)
        nxt = (r.stdout or "").strip().splitlines()
        if nxt:
            msg.append("当前项目：" + " / ".join(ln.strip() for ln in nxt[:3]))
    except Exception:  # noqa: BLE001
        pass
    return 0, "\n".join(msg)


def on_draft_write(file_path: str) -> tuple[int, str]:
    project = _project_root()
    if project is None:
        return 0, ""
    draft = draft_name_of(file_path, project)
    if draft is None:
        return 0, ""
    missing = _hr().draft_missing_depends(draft)
    if not missing:
        return 0, ""
    guide = guide_for(draft, missing)
    if guard_off(project):
        return 0, "（流程守卫已被 flow_guard_off 放行，仅提示）\n" + guide
    return 2, guide


def main() -> int:
    try:
        evt = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        return 0
    event = evt.get("hook_event_name", "") or evt.get("hookEventName", "")
    if event == "SessionStart":
        rc, out = on_session_start()
        if out:
            print(out)
        return rc
    if event == "PostToolUse" and evt.get("tool_name") in DRAFT_TOOLS:
        fp = (evt.get("tool_input") or {}).get("file_path", "") or ""
        rc, out = on_draft_write(fp)
        if out:
            print(out, file=sys.stderr)
        return rc
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        sys.exit(0)
