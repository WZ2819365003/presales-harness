"""取材：图位表、写法样板召回、块级要素契约。"""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

from presales.runtime import harness
from presales.scenario.template import scrub

# 小节编号 → (图范式, 文件名, 图题, 引出句)。11/21/22 为技术图位，31/32/41 为测算图。
FIGURE_SLOTS = {
    "11": (
        "范式五 实物拓扑效果图",
        "fig01_1.png",
        "甲乙站区资源和量测接入示意",
        "甲、乙站区资源及其只读量测接入关系如下图所示。",
    ),
    "21": (
        "范式一 架构与分层图",
        "fig02_1.png",
        "园区协同平台分层及人工审批",
        "平台各层分工与人工审批所处位置如下图所示。",
    ),
    "22": (
        "范式二 流程与关系图",
        "fig02_2.png",
        "现场试点阶段及放行条件",
        "试点各阶段的先后关系与放行条件如下图所示。",
    ),
    "31": (
        "范式三 数据分析图",
        "fig03_1.png",
        "稳定年收益、现金支出与净额",
        "稳定运营年毛收益、固定运营现金支出和净额的关系如下图所示。",
    ),
    "32": (
        "范式三 数据分析图",
        "fig03_2.png",
        "试算期累计净现金流走势",
        "试算参数下的累计净现金流年度走势如下图所示。",
    ),
    "41": (
        "范式三 数据分析图",
        "fig04_1.png",
        "迁移电量及价差变动对净现值的影响",
        "分别改变迁移电量或综合价差的单变量敏感性试算结果如下图所示。",
    ),
}


def asset_card(  # noqa: PLR0913
    target: Path, key: str, heading: str, ref: str, kind: int, *, figure: bool | None = None
) -> tuple[str, dict[str, Any]]:
    """召回同块型的认可写法样板，只保留匿名的结构信息（体量、节奏、图表位置）。

    figure：这一节放不放固定图位（不给就按四章模板的节号判断）。
    """
    del ref  # 锚点切片号只用于登记，不参与召回
    if not any((target / "assets/写法样板库").glob("块型*/*.md")):  # 开源版不带认可稿样板
        return "没有写法样板：按块级要素契约写。", {"小节": heading, "样板数": 0, "写法提炼卡": ""}
    args = [heading, "--block-type", f"块型{kind:02}", "--with-table", "--task-id", key, "--write"]
    if key in FIGURE_SLOTS if figure is None else figure:
        args.append("--with-figure")
    harness.run_gate(target, "retrieve_format_reference.py", *args)
    file = target / "project/中间件/retrieval_log" / f"{key}.md"
    before = file.read_text().split("## 样板原文", 1)[0]
    rows = []
    for line in before.splitlines():
        if line.startswith("### "):
            rows.append("### 匿名写法样板 " + str(1 + sum(row.startswith("### ") for row in rows)))
        elif re.match(r"^- \*\*(体量|段落节奏|表放在第几步|图插在哪)\*\*：", line):
            rows.append(line)
    return "只采用匿名结构、体量、段落和图表位置。\n" + "\n".join(rows), {
        "小节": heading,
        "样板数": sum(row.startswith("### ") for row in rows),
        "写法提炼卡": str(file.relative_to(target)),
    }


def get_contract(engine: Path, kind: int) -> tuple[str, str]:
    """块级要素契约：通用填写规则与该块型的要素清单（真实名称已匿名化）。"""
    text = (engine / "assets/contracts/块级要素契约.md").read_text()
    fill = text.split("## 二、", 1)[1].split("## 二·五、", 1)[0]
    parts = re.split(r"(?m)(?=^### 块型 \d+\b)", text)
    block = next(x for x in parts if x.startswith(f"### 块型 {kind} "))
    return scrub("## 二、" + fill), scrub(block.split("\n## 四、", 1)[0])
