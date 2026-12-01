"""已核验事实的章节分发规则与输入清单。

每节看到两层事实（2026-12-01 盲评后改）：
- 本章全部已核验事实（放在“客户交底”槽，每个会话只发一次）：事实不缺。测算参数的数值只给第三章，
  其他章只列参数名，免得非测算节越界写现金流；
- 本节主述的事实（放在“小节事实”槽）：按规划分给本节的那部分，提醒模型重点展开。
盲评结论见 docs/评估/2026-12-01-小节事实盲评.md。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

from pydantic import BaseModel, Field

CUSTOMER_TEXT = "客户原文.md"
"""附件输入的运行里，整理模型读到的客户原文（存于运行的 input/ 下）。评分以它为准核对事实。"""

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
            if self.quote:
                # 口径限定语（如“不代表保底电量”）在原文里，测算节离不开它（第二轮盲评发现）
                body += f"；原文：{self.quote}"
        return f"- [{self.id}] {body}（出处 {origin}）"


class Evidence(BaseModel):
    """归档时冻结的事实集合。"""

    version: int = 1
    facts: tuple[Fact, ...]


class SectionEvidence(BaseModel):
    """一个小节实际注入的事实及其哈希：本节主述的部分，加上本章全部事实。"""

    fact_ids: list[str] = Field(default_factory=list)
    source_ids: list[str] = Field(default_factory=list)
    text: str
    sha256: str
    shared_text: str = ""
    shared_sha256: str = ""


FINANCE_CHAPTER = "3"
_KIND_ORDER = ("现状", "目标", "边界", "待确认事项", "资源", "测算")


def chapter_text(evidence: Evidence, chapter: str) -> str:
    """本章能看到的全部已核验事实，按类型分组。测算数值只给第三章。"""
    blocks = []
    for kind in _KIND_ORDER:
        facts = [f for f in evidence.facts if f.kind == kind]
        if not facts:
            continue
        if kind == "测算" and chapter != FINANCE_CHAPTER:
            names = "、".join(f.text for f in facts)
            blocks.append(f"测算参数：{names}（数值只在第三章展开，本章不写具体数字）")
            continue
        blocks.append(f"{kind}：\n" + "\n".join(f.line() for f in facts))
    return "\n\n".join(blocks)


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
    shared = {chapter: chapter_text(evidence, chapter) for chapter in {k[0] for k in points}}
    records = {}
    everywhere = {f.id for f in evidence.facts if len(_owners(f, points)) == len(points) > 1}
    for key, facts in routed.items():
        # 分给所有节的事实（共享边界）已在本章全部事实里，主述清单里不再重复（第二轮盲评发现是噪音）
        facts = [f for f in facts if f.id not in everywhere]
        text = "\n".join(fact.line() for fact in facts)
        whole = shared[key[0]]
        records[key] = SectionEvidence(
            fact_ids=[fact.id for fact in facts],
            source_ids=sorted({source for fact in facts for source in fact.sources}),
            text=text,
            sha256=hashlib.sha256(text.encode()).hexdigest(),
            shared_text=whole,
            shared_sha256=hashlib.sha256(whole.encode()).hexdigest(),
        )
    return records
