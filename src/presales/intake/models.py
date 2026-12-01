"""附件输入的数据模型：提取块、交底草稿。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

BlockKind = Literal["text", "heading", "table", "note"]
ItemStatus = Literal["ok", "待确认", "用户确认"]
SECTIONS = ("现状", "目标", "边界", "待确认事项")


class Block(BaseModel):
    """提取出的一段原文。id 形如 S001，整理和溯源都靠它。"""

    id: str
    file: str
    locator: str
    kind: BlockKind
    text: str


class Item(BaseModel):
    """交底里的一条：文字、出处、状态。"""

    text: str
    sources: list[str] = Field(default_factory=list)
    status: ItemStatus = "ok"
    note: str = ""


class Param(BaseModel):
    """一个测算参数：值（基本单位）、出处、原文摘句、状态。"""

    value: float | None = None
    sources: list[str] = Field(default_factory=list)
    quote: str = ""
    status: ItemStatus = "待确认"
    note: str = ""


class ResourceRow(BaseModel):
    """资源清单一行：名称、规模口径、确认依据。"""

    cells: list[str]
    sources: list[str] = Field(default_factory=list)
    status: ItemStatus = "ok"


class Figure(BaseModel):
    """一个技术图位：图题和生图提示词（不含数字）。"""

    caption: str
    prompt: str


class Draft(BaseModel):
    """AI 整理出的交底草稿，用户在确认页改完再提交。"""

    name: str = ""
    customer: str = ""
    sections: dict[str, list[Item]] = Field(default_factory=dict)
    financial: dict[str, Param] = Field(default_factory=dict)
    resources: list[ResourceRow] = Field(default_factory=list)
    images: dict[str, Figure] = Field(default_factory=dict)

    def open_items(self) -> list[str]:
        """还“待确认”的条目，确认前必须清零。"""
        found = [f"测算参数：{k}" for k, p in self.financial.items() if p.status == "待确认"]
        for section, items in self.sections.items():
            found += [f"{section}：{i.text[:20]}" for i in items if i.status == "待确认"]
        found += [f"资源：{r.cells[0][:20]}" for r in self.resources if r.status == "待确认"]
        return found
