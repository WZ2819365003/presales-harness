"""这一轮的公共环境（RunContext）；一节要写什么（SectionSpec）定义在 presales.domain.section。

把它们打包成对象，函数参数就不会越来越长（开发规范 13.2 第 4 条）。
"""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Any

from presales.config import AppConfig
from presales.domain.evidence import Evidence
from presales.domain.section import FINANCE_KIND, SectionSpec
from presales.runtime.sessions import ChapterSessions

if TYPE_CHECKING:
    from presales.agents.library import Library

__all__ = ["FINANCE_KIND", "EventFn", "RunContext", "SectionSpec"]

EventFn = Callable[..., None]
"""记录一条进度事件：event(标签, 消息, 详情="", ag=结构化事件)。

ag 的格式见 presales.domain.run_events。
"""


@dataclass
class RunContext:
    """这一轮的公共环境。"""

    work: Path
    job: Mapping[str, Any]
    event: EventFn
    sessions: ChapterSessions
    config: AppConfig
    engine: Path
    lessons_text: str = ""
    image_generator: Callable[[str], tuple[bytes, dict[str, Any]]] | None = None
    evidence: Evidence | None = None
    customer_text: str | None = None
    """附件输入的运行：整理前的客户原文（input/客户原文.md），交底和规划都以它为准。"""
    library: Library | None = None
    """资料多时整理出的三层资料库：规划看各资料概览，写作看总览并按需翻查（替代整份客户原文）。"""
    requirements: list[dict[str, str]] | None = None
    """资料里的具体要求（R1、R2……）：规划逐条分到小节，写作逐条落实。资料多少都有。"""
    web_ask: Callable[[str], Mapping[str, Any]] | None = None
    """联网搜索（豆包自带）：大纲后补公开参考用。回放和没配豆包时为 None。"""
    web_refs: str = ""
    """联网检索到的公开参考清单（行业公开数据，不是本客户数据）：取参和写作都看。"""

    @property
    def logs(self) -> Path:
        """逐稿日志目录。"""
        return self.work / "logs"
