#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""【已迁出】案例入库改由知识库抽取 harness 承担——本文件只剩一个指路的薄壳。

K4（2026-10-01，知识库计划 v2 §9.2 / D2）：`assets/案例资源库/`（案例目录、切片、index.json）与
`assets/图表密度基准.json` 改由兄弟目录 `../知识库抽取harness` 生成，它是单一真源；每次导出的
文件指纹记在 `assets/KB_EXPORT_STAMP.json`，开工预检（harness_doctor）只读这个戳判漂移。
原实现（parse_docx 及案例目录写出器）已**原样**迁入知识库的 `lib/parsers/ooxml_doc.py`；
售前运行时还要用的解析器，以 vendored 副本放在 `lib/scripts/kb_vendor/`
（知识库侧 `./kb vendor --to 售前` 同步，`KB_VENDOR_VERSION` 记指纹）。
迁出前的原文件备份在 `知识库抽取harness/台账/K4备份/通用售前方案Harness/lib/scripts/`。

**为什么留壳而不删**：契约完整性闸登记着它，案例库与历史文档也有指向它的文字；
删掉会让这些指针悬空。壳的 CLI 打印知识库的三步入库命令并返 2（闸协议：执行错误级）。

**为什么不转发库函数**（是决定，不是遗漏）：K4 之后售前内部已没有任何地方 import 本模块——
`measure_against_anchor` 与测试都直接 `from kb_vendor import ooxml_doc`。若在这里 re-export，
写案例目录的那个函数就会以旧名字继续可调，等于静默重开一条绕过导出戳、直接写
`assets/案例资源库/` 的第二写路径。所以旧名字的属性访问一律报错并指路（见文末 `__getattr__`），
而不是悄悄能用。只读解析请直接用副本：`from kb_vendor import ooxml_doc`，
其 `parse_docx` 与原函数逐字节同源（知识库 K0 golden 锁定）。

入库在知识库里做，三步（终稿路径请给绝对路径——命令先 cd 进知识库目录）：

  cd ../知识库抽取harness
  ./kb 入库 <终稿.docx> --genre 售前方案 --origin 售前 --alias <案例ID> --alias-target 售前
  ./kb 元数据 设置 售前 <doc_id> '{"case_type":"<项目类型>","tags":["<标签>"]}'
  ./kb 导出 --target 售前 --write

切片、`index.json`、图表密度基准都由第三步同一次导出产出；`npm run ingest:docx` / `npm run 切片` /
`npm run 配图基准` 已改为直接调上面的知识库命令。

用法：
    python3 lib/scripts/docx_case_ingest.py [任意参数]   # 只打印上面的知识库入口
退出码：恒 2（本入口已停用）
"""
from __future__ import annotations

import sys
from pathlib import Path

# 知识库入口命令。放在代码里（而不只写在文档串）：check_wiring 的幽灵扫描按「代码里出现过」
# 认开关，契约与 skill 里引用的这几个 KB 开关因此有据可查。
KB_INGEST_STEPS = (
    "cd ../知识库抽取harness",
    "./kb 入库 <终稿.docx> --genre 售前方案 --origin 售前 --alias <案例ID> --alias-target 售前",
    "./kb 元数据 设置 售前 <doc_id> '{\"case_type\":\"<项目类型>\",\"tags\":[\"<标签>\"]}'",
    "./kb 导出 --target 售前 --write",
)


def main(argv: list[str] | None = None) -> int:
    print(f"❌ {Path(__file__).name} 已停用（K4）：案例入库归知识库抽取 harness，"
          "本 harness 不再自己写 assets/案例资源库/。")
    print("   在知识库里做（三步；终稿路径给绝对路径）：")
    for step in KB_INGEST_STEPS:
        print(f"     {step}")
    print("   切片、index.json、图表密度基准由第三步同一次导出产出。")
    return 2


def __getattr__(name: str):
    """旧名字的属性访问一律报错指路（PEP 562）。理由见文件头「为什么不转发库函数」。"""
    if name.startswith("__"):
        raise AttributeError(name)
    raise AttributeError(
        f"docx_case_ingest.{name} 已迁出（K4）：只读解析改用 `from kb_vendor import ooxml_doc`"
        f"（ooxml_doc.{name}）；写案例库一律走知识库：cd ../知识库抽取harness && ./kb 导出 --target 售前 --write")


if __name__ == "__main__":
    sys.exit(main())
