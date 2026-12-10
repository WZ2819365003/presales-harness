"""写作消息的拼装：固定槽位、字符预算、一个会话只发一次的槽位、退改意见精简。

上下文由代码强制治理：每个槽位有预算，超了截断并记账；事实输入（交底）超预算直接报错。
"""

from __future__ import annotations

import hashlib
from collections.abc import Mapping, Sequence

from presales.config import ContextConfig

HEAD = "_head"
SLOT_ORDER = (
    "衔接",
    "定稿摘要",
    "小节目标",
    "分工",
    "成稿要求",
    "经验",
    "禁用词",
    "交底",
    "公开参考",
    "小节事实",
    "样板",
    "契约",
    "退改",
)
SLOT_TITLES = {
    "衔接": "本会话之外已定稿的同章小节（只供衔接，不要改写）",
    "小节目标": "小节目标",
    "成稿要求": "成稿要求",
    "禁用词": "以下词语会被口语闸阻断，一律不用",
    "交底": "客户交底（唯一事实输入）",
    "小节事实": (
        "本节主述的已核验事实（重点展开；其余事实见上面的客户交底，主述在别节的只作一句指回。"
        "数字和单位保持原样，出处编号用于核对，不写进成稿）"
    ),
    "公开参考": (
        "联网检索到的公开参考（行业公开资料，不是本客户数据。用到时写明是行业公开数据或同类项目"
        "参考并带上适用条件，不当作客户的实际情况；P 编号只供对照，不写进正文；"
        "测算数字以测算结果为准，这里的数不另算）"
    ),
    "样板": "匿名认可样板，只用于段落和图表骨架",
    "契约": "块级契约",
    "退改": "退改意见",
    "分工": "全文分工（由统稿规划确定，必须遵守）",
    "定稿摘要": "其他章已定稿小节的摘要卡（已讲过的只作一句指回）",
    "经验": "往次运行积累的写作经验（这些问题曾导致退改，务必避免）",
}
_KEEP_PREFIXES = ("❌", "↳", "…", "第 ")
_KEEP_STARTS = ("需要插图", "篇幅建议", "缺少必需的决策表")
_KEEP_CONTAINS = ("开篇必须", "正文太短")
_SELFREF_HINT = "问题：句子用「本节/本章/本表」等文档部件作主语，改用业务对象作主语。"
_FALLBACK_CHARS = 200


class FactInputTooLongError(ValueError):
    """事实输入超出预算：不能截断，只能报错。"""


def compose(
    slots: Mapping[str, str], sent: set[str], context: ContextConfig
) -> tuple[str, dict[str, int | bool]]:
    """按固定顺序和预算拼出一条写作消息。

    Args:
        slots: 槽位名 → 内容；"_head" 为放在最前面的指令。
        sent: 本会话已发过的槽位名，会被更新（只发一次的槽位第二次只写一句提示）。
        context: 预算与规则。

    Returns:
        (消息正文, 账本：各槽位实际字符数，截断的槽位另记“·截断”)。

    Raises:
        FactInputTooLongError: 不可截断的槽位超出预算。
    """
    parts: list[str] = []
    ledger: dict[str, int | bool] = {}
    head = slots.get(HEAD, "")
    if head:
        parts.append(head)
        ledger["标题"] = len(head)
    for name in SLOT_ORDER:
        text = (slots.get(name) or "").strip()
        if not text:
            continue
        if name in context.send_once and name in sent:
            parts.append(f"{SLOT_TITLES[name]}：同本会话第一条消息，不再重复。")
            ledger[name] = 0
            continue
        budget = context.budgets.get(name, context.budgets["交底"])
        is_cut = len(text) > budget
        if is_cut and (name in context.never_cut or name == "小节事实"):
            raise FactInputTooLongError(
                f"{name}长 {len(text)} 字，超出预算 {budget}，不能截断事实输入。"
            )
        if is_cut:
            text = text[:budget] + "……（超出预算截断）"
            ledger[name + "·截断"] = True
        parts.append(f"{SLOT_TITLES[name]}：\n{text}")
        ledger[name] = len(text)
        sent.add(name)
    return "\n\n".join(parts) + "\n", ledger


def _is_actionable(line: str) -> bool:
    stripped = line.strip()
    return (
        stripped.startswith(_KEEP_PREFIXES)
        or line.startswith(_KEEP_STARTS)
        or any(word in line for word in _KEEP_CONTAINS)
    )


def compact_feedback(problems: Sequence[str], budget: int) -> str:
    """只留下写作代理要改的东西：命中句、规则、改法；去重后截到预算内。"""
    out: list[str] = []
    for problem in problems:
        lines = problem.splitlines()
        keep = [ln.strip() for ln in lines if _is_actionable(ln)]
        if "文档部件自指" in problem:
            keep.append(_SELFREF_HINT)
        out.extend(keep or [lines[0][:_FALLBACK_CHARS] if lines else problem[:_FALLBACK_CHARS]])
    return "\n".join(dict.fromkeys(x for x in out if x))[:budget]


def request_sha(agent: str, message: str) -> str:
    """录制回放的匹配键：代理角色 + 完整消息。"""
    return hashlib.sha256(f"{agent}\n{message}".encode()).hexdigest()
