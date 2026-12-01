#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PostToolUse 钩子：草稿落盘后立即报出体例问题。

**为什么要做成钩子**：60 个检查项此前只有 10 个进钩子，其余全在出件时才报。
后果是——你写完两万字，出件时才知道引子段太薄、标题不合体例、公式没引出句，
补起来是逐节返工。而这 13 项**落盘那一刻就能判**（单文件可判、判据成熟），
放在钩子里几乎零成本。

**判据只有一份**：本钩子不自己判任何东西，它调 `check_report_style --hook`，
由闸按 `assets/contracts/闸清单.json` 的 `进hook` 字段过滤检查项。
钩子和闸各写一份判据，迟早各说各话——这几轮修的正是这类病。

**阻断尺度**（用户 2026-08-20 定）：
- **阻断类**（交叉引用带章号、正文节号、术语不一致、公式无引出句）→ 返 2。
  这四项都是"写错了一个东西"，当场改成本最低，与口语闸同理。
- **提示类**（引子段三项、总述、标题式样、公式引出句体例）→ 打印后返 0。
  它们是"这一节还没写好"，而一节本就可能分几次写完；
  中途阻断会把正常的增量写作判成违规，很快就会有人把钩子关掉。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKER = Path(__file__).resolve().parent / "check_report_style.py"


def _touched_path(payload: dict) -> Path | None:
    ti = payload.get("tool_input") or {}
    for k in ("file_path", "filePath", "path"):
        if ti.get(k):
            return Path(ti[k])
    return None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0  # 拿不到载荷不阻断流程

    path = _touched_path(payload)
    if path is None or path.suffix.lower() != ".md":
        return 0
    # 只管草稿：契约与方法论文档里会引用反面例子，扫它们是自我矛盾
    if "草稿" not in path.parts or not path.exists():
        return 0

    proc = subprocess.run(
        [sys.executable, str(CHECKER), str(path), "--hook"],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    rc = proc.returncode
    if rc == 0:
        return 0

    out = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    if rc >= 2:
        print(f"【报告体闸·blocking】{path.name} 有阻断级体例问题，先改了再往下写：\n{out}\n"
              "改法见 assets/contracts/报告体契约.md 的六条铁律。",
              file=sys.stderr)
        return 2
    print(f"【报告体闸·提示】{path.name}：\n{out}\n"
          "不打断你继续写——出件前会再查一遍。", file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
