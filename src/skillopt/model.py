"""插件的数据结构与适配器接口。"""

from __future__ import annotations

import hashlib
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Protocol

# 信号来源
FEEDBACK, GATE, FAILURE = "用户反馈", "AI闸", "运行失败"
# 问题类别
PROJECT, SKILL, PROGRAM, WATCH = "项目个性化", "通用Skill缺陷", "程序缺陷", "待观察"
CATEGORIES = (PROJECT, SKILL, PROGRAM)
# 候选修改的状态
# 问题的状态：关闭后又在更晚的运行里出现，算复发
OPEN, CLOSED, RECURRED = "未解决", "已关闭", "复发"
PENDING, APPROVED, APPLIED, ROLLED_BACK, REJECTED = "待审", "已批准", "已应用", "已回滚", "已否决"


def digest(*parts: str) -> str:
    """稳定的短编号。"""
    return hashlib.sha256("\x1f".join(parts).encode()).hexdigest()[:12]


@dataclass(frozen=True)
class Signal:
    """一条问题信号：用户的一句修改意见、AI 闸的一条退改意见或一次运行失败。

    Attributes:
        source: 来源（用户反馈 / AI闸 / 运行失败）。
        project: 所属项目（同一客户、同一份方案的各版算一个项目）。
        run: 运行编号。
        text: 原话或原始意见。
        key: 问题键：同一类问题的归并依据；用户反馈由模型归一后补上。
        where: 出在哪（章节、闸名）。
        context: 关联上下文（原文片段、版本、闸的输出摘录等），只放够判断的量。
        at: 运行发生的时间（ISO 格式，带时区）；用来分辨问题关闭前的历史记录和关闭后的复发。
    """

    source: str
    project: str
    run: str
    text: str
    key: str = ""
    where: str = ""
    context: dict[str, Any] = field(default_factory=dict)
    at: str = ""

    @property
    def id(self) -> str:
        """信号编号：同一来源、运行、位置、原文只收一次；同一项目重提的同一条反馈只算一次。"""
        scope = self.project if self.source == FEEDBACK else self.run
        return digest(self.source, scope, self.where, self.text)

    def to_json(self) -> dict[str, Any]:
        """存盘格式。"""
        return {"id": self.id, **asdict(self)}


@dataclass
class Case:
    """归并后的一个问题：同一问题键下的全部信号，加上分类和根因。"""

    key: str
    signals: list[str]
    projects: list[str]
    category: str = ""
    cause: str = ""
    skill: str = ""
    note: str = ""
    status: str = OPEN
    closed_at: str = ""

    @property
    def id(self) -> str:
        """问题编号。"""
        return digest("case", self.key)


@dataclass
class Proposal:
    """一条候选 Skill 修改：把 skill 文件里的 old 换成 new（old 为空表示追加到末尾）。"""

    case: str
    skill: str
    old: str
    new: str
    reason: str
    base_sha: str
    status: str = PENDING
    applied_sha: str = ""
    history: list[dict[str, str]] = field(default_factory=list)

    @property
    def id(self) -> str:
        """候选修改编号。"""
        return digest("proposal", self.case, self.skill, self.old, self.new)


class Adapter(Protocol):
    """接入一个 Harness 要实现的三件事。"""

    name: str

    def collect(self, ref: str) -> list[Signal]:
        """读一轮运行（ref 是运行编号或目录）里的信号，带上上下文。"""
        ...

    def skills(self) -> dict[str, Path]:
        """允许修改的 Skill 文件：名字 → 路径。不在这里的文件插件不碰。"""
        ...

    def ask(self, prompt: str) -> str:
        """调一次模型，返回文本。"""
        ...
