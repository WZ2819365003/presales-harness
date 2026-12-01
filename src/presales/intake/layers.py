"""资料分层（L0 / L1 / L2）与按任务编译上下文。全部本地规则，不调用模型。

资料多了以后不能整份塞给模型，所以每个文件分三层：
- L0 索引：文件名、角色、标题提纲、块数，约一两百字，永远放得下；
- L1 要点：含数字的段落、表格、标题，事实基本都在这里；
- L2 全文：全部提取块（原件在对象存储）。

compile_context 按角色和预算决定每个文件给到哪一层，并留下“上下文清单”说明取舍。
核对数字时永远对照 L2 全文，所以模型只看到 L1 也不影响溯源。

例子：客户交底 6000 字、招标文件 3 万字、历史案例 10 份。预算 4 万字时：
交底给 L2 全文，招标文件给 L1 要点，历史案例只给 L0 索引（它们是写法参考，不是本客户的事实）。
"""

from __future__ import annotations

import re
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

from presales.domain.numbers import numbers_in
from presales.intake.models import Block

Role = Literal["客户交底", "测算表", "招标文件", "技术规范", "历史案例", "其他"]
ROLES: tuple[Role, ...] = ("客户交底", "测算表", "招标文件", "技术规范", "历史案例", "其他")
Layer = Literal["L0", "L1", "L2"]

FACT_ROLES: tuple[Role, ...] = ("客户交底", "测算表")
"""本客户的事实来源：放得下就给全文。"""
REFERENCE_ROLES: tuple[Role, ...] = ("历史案例",)
"""写法参考，不是本客户的事实：整理交底时只给索引。"""
_OUTLINE_HEADINGS = 12
_ROLE_HINTS: tuple[tuple[str, Role], ...] = (
    ("招标", "招标文件"),
    ("标书", "招标文件"),
    ("采购", "招标文件"),
    ("规范", "技术规范"),
    ("标准", "技术规范"),
    ("案例", "历史案例"),
    ("成果", "历史案例"),
    ("测算", "测算表"),
    ("参数", "测算表"),
)


def guess_role(file: str) -> Role:
    """按文件名和类型猜角色；文本栏和不认识的都当客户交底。用户可以在确认页改。"""
    if file == "文本栏":
        return "客户交底"
    for hint, role in _ROLE_HINTS:
        if hint in file:
            return role
    return "测算表" if Path(file).suffix.lower() == ".xlsx" else "客户交底"


@dataclass(frozen=True)
class SourceFile:
    """一个输入来源（文本栏或一个附件）及其三层内容。"""

    file: str
    role: Role
    blocks: tuple[Block, ...]

    @property
    def l0(self) -> str:
        """索引：一行说明这份资料是什么、讲了哪些主题。"""
        headings = [b.text for b in self.blocks if b.kind == "heading"][:_OUTLINE_HEADINGS]
        tables = sum(b.kind == "table" for b in self.blocks)
        outline = "、".join(h[:20] for h in headings) or "（无标题）"
        span = f"{self.blocks[0].id}–{self.blocks[-1].id}" if self.blocks else "无内容"
        chars = sum(len(b.text) for b in self.blocks)
        return (
            f"《{self.file}》角色：{self.role}；{len(self.blocks)} 块（{span}），"
            f"{tables} 张表，约 {chars} 字；提纲：{outline}"
        )

    @property
    def l1(self) -> tuple[Block, ...]:
        """要点：标题、表格、含数字的段落。"""
        return tuple(b for b in self.blocks if b.kind in ("heading", "table") or numbers_in(b.text))

    def chars(self, layer: Layer) -> int:
        """某一层的字数。"""
        if layer == "L0":
            return len(self.l0)
        chosen = self.blocks if layer == "L2" else self.l1
        return sum(len(_line(b)) for b in chosen)


def group_sources(
    blocks: Sequence[Block], roles: dict[str, Role] | None = None
) -> list[SourceFile]:
    """按文件分组并定角色（roles 里给了的以用户为准）。"""
    order: dict[str, list[Block]] = {}
    for block in blocks:
        order.setdefault(block.file, []).append(block)
    chosen = roles or {}
    return [
        SourceFile(file, chosen.get(file) or guess_role(file), tuple(items))
        for file, items in order.items()
    ]


def _line(block: Block) -> str:
    return f"[{block.id}]（{block.file} · {block.locator}）{block.text}"


@dataclass(frozen=True)
class Compiled:
    """编译好的上下文：给模型的正文，以及每个文件给到了哪一层。"""

    text: str
    manifest: dict[str, Layer]
    chars: int


class ContextTooLargeError(ValueError):
    """连事实资料的要点（L1）都放不下。"""


def _wanted(source: SourceFile) -> Layer:
    if source.role in FACT_ROLES:
        return "L2"
    if source.role in REFERENCE_ROLES:
        return "L0"
    return "L1"


def compile_context(sources: Sequence[SourceFile], budget: int) -> Compiled:
    """按角色和预算决定每个文件给到哪一层，拼成整理用的原文。

    先按角色定想要的层（事实资料 L2、参考资料 L1、历史案例 L0），超预算就从最大的文件
    开始往下降一层；事实资料最低降到 L1，再放不下就报错（宁可让用户删减，也不静默丢事实）。

    Raises:
        ContextTooLargeError: 事实资料降到 L1 仍超预算。
    """
    layers: dict[str, Layer] = {s.file: _wanted(s) for s in sources}
    floor = {s.file: ("L1" if s.role in FACT_ROLES else "L0") for s in sources}
    text = _render(sources, layers)
    while len(text) > budget:
        demotable = [s for s in sources if layers[s.file] != floor[s.file]]
        if not demotable:
            raise ContextTooLargeError(
                f"事实资料的要点已有 {len(text)} 字，超过整理上限 {budget} 字；请删减或拆分附件。"
            )
        biggest = max(demotable, key=lambda s: s.chars(layers[s.file]))
        layers[biggest.file] = "L1" if layers[biggest.file] == "L2" else "L0"
        text = _render(sources, layers)
    return Compiled(text, layers, len(text))


def _render(sources: Sequence[SourceFile], layers: dict[str, Layer]) -> str:
    """按选定的层拼出原文：先索引，再逐个文件的全文或要点。"""
    index = "\n".join(f"- {s.l0}" for s in sources)
    body = []
    for source in sources:
        layer = layers[source.file]
        if layer == "L0":
            continue
        chosen = source.blocks if layer == "L2" else source.l1
        label = "全文" if layer == "L2" else "要点（含数字的段落、表格、标题）"
        body.append(f"--- 《{source.file}》{label} ---")
        body += [_line(b) for b in chosen]
    return f"资料索引：\n{index}\n\n" + "\n".join(body)


def clean_role(value: str) -> Role:
    """把用户给的角色名规整成合法角色，不认识的当“其他”。"""
    value = re.sub(r"\s", "", value)
    for role in ROLES:
        if role == value:
            return role
    return "其他"
