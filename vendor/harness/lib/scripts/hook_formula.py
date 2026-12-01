#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PostToolUse 钩子：公式落盘后立即查语法残骸与符号是否交代。

调两道闸，各按闸清单的 `进hook` 过滤：

  check_formula_sanity  --hook   内容层：符号有没有交代（symbol_undefined）
  check_formula_syntax  --hook   语法层：LaTeX 完不完整（latex_syntax）

**为什么健全性闸只挂 symbol_undefined 这一类**：七类失效模式里，
`symbol_two_units` / `symbol_two_definitions` / `symbol_two_notations`
本质是**跨公式**判据——同一符号在别的章节被标了另一种单位，
单看这一个文件看不出来，只能等出件时全量跑。
而"这条公式里出现的符号有没有写符号说明行"是**单文件、单公式**就能判的，
落盘即报几乎零成本，且这是最高频的一类（当前稿改造时抓到 13 处）。

**为什么语法闸也要挂**：语法残骸（`\\x08egin{cases}` 这类被写入路径吃掉反斜杠的
控制字符残骸）在出件时才查太晚——生图与装配都会拿着坏公式先跑一轮，
等终审发现，九张图与一份 docx 已经白出。它同样是单文件可判的。

阻断：符号没交代读者读不懂、语法残骸渲染出来是乱码，都属"写错了一个东西"，
当场改成本最低。

🔴 **钩子只消费退出码，不解析人类可读输出。**
旧实现按 stdout 是否含 `symbol_undefined` 判断，两头都错——
围栏未闭合这类执行错误返 2 但不含该串，钩子会**静默放行**（实测确认）；
反过来文件名里恰好含该串又会误阻断。
过滤交给闸的 `--hook`（按闸清单的 `命中键` 精确匹配），钩子只做退出码映射。

两道闸取**最坏**的那个码：任一阻断即阻断。逐条打印各自的输出，
好让人知道是哪一层的问题（语法层的残骸多半可以 `--fix` 自动修）。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from check_formula_syntax import has_formula  # noqa: E402 —— "有没有公式"只有一处实现

CHECKERS = [("公式闸", "check_formula_sanity.py"),
            ("公式语法闸", "check_formula_syntax.py")]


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
        return 0

    path = _touched_path(payload)
    if path is None or path.suffix.lower() != ".md":
        return 0
    if "草稿" not in path.parts or not path.exists():
        return 0
    # 没有公式就别跑——绝大多数章节不含公式，跑了纯属浪费
    if not has_formula(path):
        return 0

    worst = 0
    for label, prog in CHECKERS:
        proc = subprocess.run([sys.executable, str(HERE / prog), str(path), "--hook"],
                              capture_output=True, text=True, cwd=str(ROOT))
        rc = proc.returncode
        if rc == 0:
            continue
        worst = max(worst, rc)
        out = (proc.stdout or "").strip() or (proc.stderr or "").strip()
        if rc >= 2:
            print(f"【{label}·blocking】{path.name}：\n{out}", file=sys.stderr)
        else:
            print(f"【{label}·提示】{path.name}：\n{out}", file=sys.stderr)

    if worst >= 2:
        print("每个语义符号都要有 `符号|说明（单位）` 行——索引 i/j/k/t 不用写；"
              "语法残骸可先跑 `check_formula_syntax.py <草稿> --fix` 自动修。"
              "见 块级要素契约 的公式五条硬规矩。", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
