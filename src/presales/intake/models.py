"""附件输入的数据模型：提取块、交底草稿。"""

from __future__ import annotations

from typing import Literal

from pydantic import BaseModel, Field

BlockKind = Literal["text", "heading", "table", "note"]
ItemStatus = Literal["ok", "待确认", "用户确认", "自动采用"]
"""自动采用：直接出初稿时系统按原样采用的待确认条目（核对说明留在 note）。"""
ParamOrigin = Literal["资料", "联网检索", "估算"]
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
    origin: ParamOrigin = "资料"
    """数值从哪来：资料原文；资料里没有时联网检索（references 有链接）或按行业经验估算。
    只在确认页和机制层显示，成品里只出现 quote 这句正式表述。"""
    references: list[dict[str, str]] = Field(default_factory=list)
    """联网检索的来源：title、url。"""


class ResourceRow(BaseModel):
    """资源清单一行：名称、规模口径、确认依据。"""

    cells: list[str]
    sources: list[str] = Field(default_factory=list)
    status: ItemStatus = "ok"
    note: str = ""
    origin: ParamOrigin = "资料"
    """资料原文；资料里没有资源清单时联网检索或按经验估算（只在确认页和机制层显示）。"""
    references: list[dict[str, str]] = Field(default_factory=list)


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

    def adopted(self) -> Draft:
        """直接出初稿：所有“待确认”按原样采用，核对说明保留在 note（只在机制层）。"""

        def take(status: ItemStatus) -> ItemStatus:
            return "自动采用" if status == "待确认" else status

        return self.model_copy(
            update={
                "financial": {k: p.model_copy(update={"status": take(p.status)})
                              for k, p in self.financial.items()},
                "sections": {s: [i.model_copy(update={"status": take(i.status)}) for i in items]
                             for s, items in self.sections.items()},
                "resources": [r.model_copy(update={"status": take(r.status)})
                              for r in self.resources],
            }
        )  # fmt: skip

    def open_items(self) -> list[str]:
        """还“待确认”的条目，确认前必须清零。"""
        found = [f"测算参数：{k}" for k, p in self.financial.items() if p.status == "待确认"]
        for section, items in self.sections.items():
            found += [f"{section}：{i.text[:20]}" for i in items if i.status == "待确认"]
        found += [f"资源：{r.cells[0][:20]}" for r in self.resources if r.status == "待确认"]
        return found
