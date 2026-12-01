#!/usr/bin/env python3
"""PostToolUse 钩子：草稿落盘后立即扫口语化表达，阻断级命中即拦停。

为什么要做成钩子而不是靠出件前自查：口语痕迹的特点是**写的时候察觉不到**。
某综合能源首稿写完自我感觉良好，用户一眼看出"要用书面语言来写，这里面存在很多"，
全文 52 处。等到出件前再扫，已经写了三万字，改起来是逐段返工；落盘即扫，
写偏一句当场就知道。

约定（与 Claude Code 钩子协议一致）：
  退出 0 → 放行（无命中，或仅提示级）
  退出 2 → 阻断，stderr 内容回传给模型，要求先改再往下写

只检查草稿目录下的 .md。其他文件（配置、脚本、方法论）不管——方法论文档里
本来就要引用口语词作反面例子，扫它是自我矛盾。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHECKER = HERE / "check_colloquial.py"


def _touched_path(payload: dict) -> Path | None:
    ti = payload.get("tool_input") or {}
    p = ti.get("file_path") or ti.get("path") or ti.get("notebook_path")
    return Path(p) if p else None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0  # 拿不到载荷不阻断流程

    path = _touched_path(payload)
    if path is None or path.suffix.lower() != ".md":
        return 0
    # 只管草稿：方法论与契约文档里会引用口语词作反面例子，扫它们是自我矛盾
    if "草稿" not in path.parts:
        return 0
    if not path.exists():
        return 0

    proc = subprocess.run(
        [sys.executable, str(CHECKER), str(path)],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    # 闸协议（assets/contracts/闸协议.md）：0 通过 / 1 提示 / 2 阻断。只有阻断才拦，
    # 与本文件开头的说明一致。之前任何非零都拦，提示级命中（如「先看」）在出件时被当成阻断
    # （2026-12-01 真实运行发现：写作闸放行了提示级，出件钩子却拦停）。
    if proc.returncode in (0, 1):
        return 0

    out = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    print("【口语化闸·blocking】草稿存在口语或文学化措辞，先改了再往下写：\n"
          f"{out}\n"
          "书面替换见 assets/contracts/口语词表.json；"
          "确属用户指定句式或引用原文时，在该行加 <!-- 口语豁免 --> 并注明理由。",
          file=sys.stderr)
    return 2


if __name__ == "__main__":
    sys.exit(main())
