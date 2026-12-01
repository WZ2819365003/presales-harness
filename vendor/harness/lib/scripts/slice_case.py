#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""【已迁出】案例切片改由知识库抽取 harness 产出——本文件只剩一个指路的薄壳。

K4（2026-10-01，知识库计划 v2 §9.2 / D2）：`assets/案例资源库/<案例>/切片/` 由知识库导出时
用售前方言切片器（知识库 `lib/extract/slicer_shouqian.py`，**原样**迁入自本文件，输出逐字节锁定）
一并写出，指纹记在 `assets/KB_EXPORT_STAMP.json`。售前要在本地重放切片逻辑（测试、排查）时，
用 vendored 副本 `from kb_vendor import slicer_shouqian`，其 `slice_case` 与原函数同源。
迁出前的原文件备份在 `知识库抽取harness/台账/K4备份/通用售前方案Harness/lib/scripts/`。

**为什么留壳而不删**：契约完整性闸登记着它，各案例 `写作样例.md` 与 `fetch_reference.py`
的提示文字也指着它；删掉会让这些指针悬空。壳的 CLI 打印知识库的导出命令并返 2。
**不转发库函数**：K4 之后售前内部已没有 import 本模块的地方；保留旧名字可调，等于在
导出戳之外再开一条写 `切片/` 的第二写路径（理由同 `docx_case_ingest.py` 文件头）。

切片怎么来（在知识库里做）：

  cd ../知识库抽取harness && ./kb 导出 --target 售前 --write

用法：
    python3 lib/scripts/slice_case.py [任意参数]   # 只打印上面的知识库入口
退出码：恒 2（本入口已停用）
"""
from __future__ import annotations

import sys
from pathlib import Path

KB_EXPORT_CMD = "cd ../知识库抽取harness && ./kb 导出 --target 售前 --write"


def main(argv: list[str] | None = None) -> int:
    print(f"❌ {Path(__file__).name} 已停用（K4）：案例切片由知识库导出时一并产出，"
          "本 harness 不再自己写 切片/。")
    print(f"   在知识库里做：{KB_EXPORT_CMD}")
    print("   新案例还没入库的，先按 lib/scripts/docx_case_ingest.py 文件头的三步入库。")
    return 2


def __getattr__(name: str):
    """旧名字的属性访问一律报错指路（PEP 562）。"""
    if name.startswith("__"):
        raise AttributeError(name)
    raise AttributeError(
        f"slice_case.{name} 已迁出（K4）：本地重放改用 `from kb_vendor import slicer_shouqian`"
        f"（slicer_shouqian.{name}）；写案例库一律走知识库：{KB_EXPORT_CMD}")


if __name__ == "__main__":
    sys.exit(main())
