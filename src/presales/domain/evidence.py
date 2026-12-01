"""已核验事实的章节分发规则与输入清单。"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, Field

_DEFAULT_OWNER = {"现状": "11", "目标": "12", "边界": "21", "待确认事项": "41"}
_SHARED_BOUNDARIES = (
    "只读",
    "联锁",
    "不直接控制",
    "不直接下发",
    "不下发控制",
    "不启用自动闭环",
    "须人工审批",
    "必须人工批准",
    "收益保证",
    "收益承诺",
)


class Fact(BaseModel):
    """一个已核验或由用户明确确认的项目条目。"""

    id: str
    kind: str
    text: str
    sources: tuple[str, ...] = ()
    confirmed_by_user: bool = False
    value: int | float | None = None
    unit: str | None = None
    quote: str | None = None

    def line(self) -> str:
        """渲染给模型看的事实，保留审计编号和单位。"""
        origin = "、".join(self.sources)
        if self.confirmed_by_user:
            origin = "用户确认" + (f"；参考位置 {origin}" if origin else "")
        body = self.text
        if self.value is not None:
            value = int(self.value) if float(self.value).is_integer() else self.value
            body = f"{self.text} {value} {self.unit}"
        return f"- [{self.id}] {body}（出处 {origin}）"


class Evidence(BaseModel):
    """归档时冻结的事实集合。"""

    version: int = 1
    facts: tuple[Fact, ...]


class SectionEvidence(BaseModel):
    """一个小节实际注入的事实及其哈希。"""

    fact_ids: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    text: str
    sha256: str


def _pairs(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(len(text) - 1) if text[i : i + 2].isalpha()}


def _owners(fact: Fact, points: Mapping[str, set[str]]) -> Sequence[str]:
    if fact.kind == "测算":
        return tuple(key for key in points if key.startswith("3"))
    if fact.kind == "资源":
        return ("11",)
    if fact.kind == "边界" and any(term in fact.text for term in _SHARED_BOUNDARIES):
        return tuple(points)
    default = _DEFAULT_OWNER[fact.kind]
    words = _pairs(fact.text)
    ranked = {key: len(words & terms) for key, terms in points.items()}
    owner = max(ranked, key=lambda key: (ranked[key], key == default))
    return (owner if ranked[owner] else default,)


def compile_sections(evidence: Evidence, topics: Mapping[str, str]) -> dict[str, SectionEvidence]:
    """用规划的主述内容找到事实归属，沿用固定规则保护测算和明确边界。"""
    points = {key: _pairs(topic) for key, topic in topics.items()}
    routed: dict[str, list[Fact]] = {key: [] for key in points}
    for fact in evidence.facts:
        for key in _owners(fact, points):
            routed[key].append(fact)
    records = {}
    for key, facts in routed.items():
        text = "\n".join(fact.line() for fact in facts)
        records[key] = SectionEvidence(
            fact_ids=[fact.id for fact in facts],
            source_ids=sorted({source for fact in facts for source in fact.sources}),
            text=text,
            sha256=hashlib.sha256(text.encode()).hexdigest(),
        )
    return records
