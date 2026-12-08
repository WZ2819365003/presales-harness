"""已核验事实的章节分发规则与输入清单。

附件输入的运行（2026-12-02 长材料对照后改）：交底槽先给整理前的客户原文，再附整理要点作索引。
整理会把原文概括掉数字和门槛（对照里 18 条关键事实成稿只剩 3 条），写作必须能看到原文。
原文就是整理模型读到的那份（按角色分层、不超过整理上限），所以总能放进交底槽，不需要再分拣。
见 docs/评估/2026-12-02-长材料上下文对照.md。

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
"""四章模板的测算章章号；大纲换了位置时由调用方传入。"""
_KIND_ORDER = ("现状", "目标", "边界", "待确认事项", "资源", "测算")


def chapter_text(evidence: Evidence, *, finance: bool) -> str:
    """本章能看到的全部已核验事实，按类型分组。测算数值只给测算章。"""
    blocks = []
    for kind in _KIND_ORDER:
        facts = [f for f in evidence.facts if f.kind == kind]
        if not facts:
            continue
        if kind == "测算" and not finance:
            names = "、".join(f.text for f in facts)
            blocks.append(f"测算参数：{names}（数值只在测算章展开，本章不写具体数字）")
            continue
        blocks.append(f"{kind}：\n" + "\n".join(f.line() for f in facts))
    return "\n\n".join(blocks)


def brief_text(
    evidence: Evidence,
    original: str | None = None,
    library: str | None = None,
    *,
    finance: bool,
) -> str:
    """交底槽内容：有资料库时给资料库导引；有客户原文时原文在前；最后都附整理要点。"""
    facts = chapter_text(evidence, finance=finance)
    if library:
        return (
            library.strip()
            + "\n\n整理要点（已核验，便于查找；与原文不一致时以原文为准）：\n"
            + facts
        )
    if not original:
        return facts
    return (
        "客户原文（按资料原样；数字、门槛、条件以这里为准）：\n"
        + original.strip()
        + "\n\n整理要点（已核验，便于查找；与原文不一致时以原文为准）：\n"
        + facts
    )


def _pairs(text: str) -> set[str]:
    return {text[i : i + 2] for i in range(len(text) - 1) if text[i : i + 2].isalpha()}


def _owners(
    fact: Fact, points: Mapping[str, set[str]], finance: str | None, resource: str
) -> Sequence[str]:
    if fact.kind == "测算":
        return tuple(key for key in points if finance and key.startswith(finance))
    if fact.kind == "资源":
        return (resource if resource in points else min(points),)
    if fact.kind == "边界" and any(term in fact.text for term in _SHARED_BOUNDARIES):
        return tuple(points)
    default = _DEFAULT_OWNER[fact.kind]
    if default not in points:
        # 大纲里没有这一节（比如第 1 章只有 1 节）：落到同一章的第一节，再不行落到第一节
        same = sorted(k for k in points if k[0] == default[0])
        default = same[0] if same else min(points)
    words = _pairs(fact.text)
    ranked = {key: len(words & terms) for key, terms in points.items()}
    owner = max(ranked, key=lambda key: (ranked[key], key == default))
    return (owner if ranked[owner] else default,)


def compile_sections(  # noqa: PLR0913
    evidence: Evidence,
    topics: Mapping[str, str],
    original: str | None = None,
    library: str | None = None,
    *,
    finance: str | None = FINANCE_CHAPTER,
    resource: str = "11",
) -> dict[str, SectionEvidence]:
    """用规划的主述内容找到事实归属，沿用固定规则保护测算和明确边界。

    Args:
        evidence: 冻结的事实。
        topics: 小节编号 → 规划给本节的主述内容。
        original: 整理前的客户原文；给了就放进每章交底（shared_text）。
        library: 资料库导引（总览、目录、翻查方法）；给了就代替客户原文。
        finance: 测算章章号（测算事实只给它）；没有测算章是 None，测算事实不分给任何节。
        resource: 资源类事实给哪一节（放现状接入图的那节）。
    """
    points = {key: _pairs(topic) for key, topic in topics.items()}
    routed: dict[str, list[Fact]] = {key: [] for key in points}
    for fact in evidence.facts:
        for key in _owners(fact, points, finance, resource):
            routed[key].append(fact)
    shared = {
        chapter: brief_text(evidence, original, library, finance=chapter == finance)
        for chapter in {k[0] for k in points}
    }
    records = {}
    everywhere = {
        f.id
        for f in evidence.facts
        if len(_owners(f, points, finance, resource)) == len(points) > 1
    }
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
