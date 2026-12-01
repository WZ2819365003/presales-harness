#!/usr/bin/env python3
"""PostToolUse 钩子：草稿落盘后立即报出薄小节。

为什么要做成钩子：颗粒度和口语是同一类问题——**写的时候察觉不到**。
算电协同一稿九章写完自我感觉良好，量出来叶子小节只有认可稿的一半；
等到出件前再量，已经写了两万字，补起来是逐节返工。落盘即量，写薄一节当场就知道。

**本钩子只提示不阻断（恒返回 0）。** 与口语闸不同：口语是写错了一个词，当场就该改；
颗粒度是"这一节还没写完"，而一节本来就可能分几次写完——中途阻断会把正常的
增量写作判成违规，很快就会有人把钩子关掉。硬拦点放在整章收口（`release.py`／
`--dry-run` 的③′ 闸与 skills/逐块撰写 的三关），那时"没写完"才真的是问题。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
CHECKER = HERE / "check_granularity.py"


def _touched_path(payload: dict) -> Path | None:
    ti = payload.get("tool_input") or {}
    p = ti.get("file_path") or ti.get("path") or ti.get("notebook_path")
    return Path(p) if p else None


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:
        return 0

    path = _touched_path(payload)
    if path is None or path.suffix.lower() != ".md":
        return 0
    if "草稿" not in path.parts or not path.exists():
        return 0

    proc = subprocess.run(
        [sys.executable, str(CHECKER), str(path)],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    rc = proc.returncode
    if rc == 0:
        return 0
    body = (proc.stdout or "").strip() or (proc.stderr or "").strip()

    # **按退出码分流，不解析输出内容。**
    # 旧实现数 stdout 里以 `·` 开头的行来判"有没有薄小节"——
    # 配置损坏、阈值真源读不动这类执行错误（闸返 2）一行 `·` 都不会有，
    # 于是钩子静默返 0，机制看着挂着、其实什么都没查。
    if rc >= 2 and ("解析失败" in body or "真源" in body or "执行错误" in body):
        print(f"【颗粒度闸·执行错误】{path.name}：\n{body}\n"
              "闸自己没跑起来——配置或阈值真源坏了，先修它。", file=sys.stderr)
        return 2

    # 薄小节本身**只提示不阻断**：一节本就可能分几次写完，
    # 中途阻断会把正常的增量写作判成违规，很快就会有人把钩子关掉。
    # 硬拦点在整章收口（release.py，含 --dry-run）。
    print(f"【颗粒度闸·提示】{path.name}：\n{body}\n"
          "补槽位不补字数——槽4边界段（异常/失效/约束）最常缺，见 "
          "assets/contracts/块级要素契约.md 第二节。本节确已写完可忽略本提示。",
          file=sys.stderr)
    return 0


if __name__ == "__main__":
    sys.exit(main())
