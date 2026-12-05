"""一节要写什么：编号、标题、块型、分工范围、样板、篇幅目标、单元、插图数。纯数据。"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

FINANCE_KIND = 11
"""块型 11 是测算块：公式、数字和表格由引擎接入，写作只写口径与风险。"""


@dataclass(frozen=True)
class SectionSpec:
    """一节要写什么。"""

    key: str
    heading: str
    kind: int
    scope: str
    profile: Mapping[str, Any] = field(default_factory=dict)
    card: str = ""
    target: int | None = None
    units: Sequence[Mapping[str, str]] = ()
    figures: int = 0

    @property
    def chapter(self) -> str:
        """所在章（编号第一位）。"""
        return self.key[0]

    @property
    def titles(self) -> list[str]:
        """规划给定的三级单元标题。"""
        return [u["标题"] for u in self.units]

    @property
    def is_finance(self) -> bool:
        """是不是测算块。"""
        return self.kind == FINANCE_KIND


@dataclass(frozen=True)
class DraftPart:
    """正在生成的节、稿次和续写段。"""

    section: str
    draft: int
    part: int = 0
