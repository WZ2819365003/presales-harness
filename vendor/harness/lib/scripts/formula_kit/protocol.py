#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""退出码协议：同一套判据要同时满足两个 harness 的既定协议。

## 为什么要这一层（README 第一节 ③）

判据只有一份，消费它的 harness 有三个，而它们的退出码约定不一样：

  patent  专利 harness：0 通过 / 1 未通过。十二道闸都是这个约定，改不动。
  three   售前与投标：0 通过 / 1 仅提示级 / 2 有阻断级或执行错误。

原来两边各写一份脚本，各自把退出码写死在 main 里；一旦哪边的判据改了，
另一边不会跟着动。这里把"判据 → 退出码"的映射单拎出来：判据只负责产出
带级别的 Finding，退出码由协议决定。

**执行错误**（异常、围栏未闭合、台账损坏）必须是"最坏"的那个码：
three 下返 2、patent 下返 1。承自售前的教训——钩子只消费退出码、不解析
stdout，执行错误若返 0 或返"提示级"，钩子会静默放行一份根本没查过的稿。
"""
from __future__ import annotations

PATENT = "patent"
THREE = "three"
PROTOCOLS = (PATENT, THREE)

BLOCK = "阻断"
HINT = "提示"


def exit_code(findings, protocol: str = THREE) -> int:
    """按协议把 Finding 列表映射成退出码。findings 只需有 `.level`。"""
    if protocol not in PROTOCOLS:
        raise ValueError("未知协议 %r，只认 %s" % (protocol, "/".join(PROTOCOLS)))
    findings = list(findings or [])
    if protocol == PATENT:
        return 1 if findings else 0
    if any(getattr(f, "level", HINT) == BLOCK for f in findings):
        return 2
    return 1 if findings else 0


def error_code(protocol: str = THREE) -> int:
    """执行错误的退出码：three 下 2、patent 下 1。"""
    return 2 if protocol == THREE else 1


def add_protocol_args(ap) -> None:
    """四个 CLI 共用的两个参数。

    `--files` **不给就报错，不猜路径**：路径由各 harness 的薄包装提供
    （专利 `草稿/[0-9][0-9]_*.md`、售前 `项目/草稿/*.md`、投标另有一套）。
    共用模块一旦自己猜路径，就等于把三个 harness 的目录约定焊死在这里，
    以后谁改目录谁踩雷；而猜错的后果是"扫到 0 个文件、闸返 0"——又一次假绿。
    """
    ap.add_argument("--files", nargs="+", default=None,
                    help="要检查的 md 文件（必填；共用模块不猜路径）")
    ap.add_argument("--protocol", choices=list(PROTOCOLS), default=THREE,
                    help="退出码协议：patent=0/1，three=0/1/2（缺省）")


def require_files(args, ap) -> list:
    from pathlib import Path
    if not args.files:
        ap.error("必须用 --files 指定要检查的文件（共用模块不猜路径）")
    return [Path(x) for x in args.files]
