"""跨运行写作经验的规则：从退改里提取经验、按运行更新命中与降级、选出要注入的经验。

经验库的状态是一个字典：{"经验": {键: 条目}, "已学习运行": [...]}。这里的函数只计算和修改这个
字典，读写文件与加锁由存储层负责。
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

MECHANICAL = "机械检查"
FROM_SCORE = "评分"
ACTIVE, PENDING, DECAYED, REJECTED = "生效", "待确认", "降级", "否决"
_BLOCKING_HIT = re.compile(r"❌[^\n]*「([^」]+)」（([^）]+)）[\s\S]*?↳ 改为：([^\n]+)")
_SELFREF_LINE = re.compile(r"本(?:节|章|小节|表|图)")
_SELFREF_SAMPLE = re.compile(r".{0,8}本(?:节|章|小节|表|图).{0,8}")
_KEEP_RUNS = 10
_KEEP_SAMPLES = 3
_KEEP_LEARNED = 200
_SCORE_KEY_CHARS = 24
_SCORE_RULE_CHARS = 160
_SCORE_SAMPLE_CHARS = 80


@dataclass(frozen=True)
class Hit:
    """一次退改里提取出的一条经验。"""

    key: str
    category: str
    rule: str
    sample: str = ""


def extract_hits(problem: str, body_lines: Sequence[str]) -> list[Hit]:
    """从一条阻断级检查意见里提取经验。提示级命中可能是误判，不学。"""
    hits = []
    for word, category, fix in _BLOCKING_HIT.findall(problem):
        if word == "文档部件自指密度":
            continue
        replacement = re.sub(r"^改为", "", fix.strip())
        hits.append(Hit(f"词:{word}", category, f"不用「{word}」，改用：{replacement}。", word))
    if "文档部件自指" in problem:
        line = next((ln for ln in body_lines if _SELFREF_LINE.search(ln)), "")
        sample = _SELFREF_SAMPLE.search(line)
        hits.append(
            Hit(
                "自指",
                "版面语气",
                "不用「本节/本章/本表」等文档部件作主语，让业务对象作主语。",
                sample.group(0) if sample else "",
            )
        )
    if problem.startswith("开篇必须"):
        hits.append(
            Hit(
                "标题格式",
                "结构",
                "从指定的 ## 标题开始，三级标题只用规划给定的单元标题，不加编号。",
            )
        )
    if problem.startswith("正文太短"):
        hits.append(
            Hit(
                "篇幅不足",
                "篇幅",
                "按规划的单元体量写足，每个单元写到对象、判据、责任方、产物或异常处置。",
            )
        )
    if "缺少必需的决策表" in problem:
        hits.append(Hit("缺表", "结构", "叙述小节至少一个能辅助判断的 Markdown 表格。"))
    return hits


def _new_entry(hit: Hit, run_id: str, now: str) -> dict[str, Any]:
    return {
        "类别": hit.category,
        "规则": hit.rule,
        "示例": [hit.sample] if hit.sample else [],
        "来源": MECHANICAL,
        "状态": ACTIVE,
        "命中次数": 1,
        "未命中运行": 0,
        "首次": now,
        "最近": now,
        "来源运行": [run_id],
    }


def _record_hit(row: dict[str, Any], hit: Hit, run_id: str, now: str) -> bool:
    """更新已有经验的命中；返回是否从降级恢复。"""
    row["命中次数"] += 1
    row["未命中运行"] = 0
    row["最近"] = now
    row["来源运行"] = [*row["来源运行"], run_id][-_KEEP_RUNS:]
    if hit.sample and hit.sample not in row["示例"]:
        row["示例"] = [*row["示例"], hit.sample][-_KEEP_SAMPLES:]
    if row["状态"] == DECAYED:
        row["状态"] = ACTIVE
        return True
    return False


def apply_run(
    state: dict[str, Any], hits: Iterable[Hit], run_id: str, *, now: str, decay_runs: int
) -> dict[str, Any]:
    """用一轮运行的命中更新经验库：新增、累计命中、恢复降级的、给没命中的计数并按需降级。

    Returns:
        摘要：命中、新增、恢复、降级的条数；本轮已学过时返回 {"跳过": True}。
    """
    lessons = state.setdefault("经验", {})
    if run_id in state.get("已学习运行", []):
        return {"新增": 0, "命中": 0, "降级": 0, "跳过": True}
    unique: dict[str, Hit] = {}
    for hit in hits:
        unique.setdefault(hit.key, hit)
    added = restored = decayed = 0
    for key, hit in unique.items():
        if key not in lessons:
            lessons[key] = _new_entry(hit, run_id, now)
            added += 1
        elif _record_hit(lessons[key], hit, run_id, now):
            restored += 1
    for key, row in lessons.items():
        if key in unique or row["来源"] != MECHANICAL:
            continue
        row["未命中运行"] += 1
        if row["状态"] == ACTIVE and row["未命中运行"] >= decay_runs:
            row["状态"] = DECAYED
            decayed += 1
    state["已学习运行"] = [*state.get("已学习运行", []), run_id][-_KEEP_LEARNED:]
    return {"新增": added, "命中": len(unique), "恢复": restored, "降级": decayed}


def apply_score(
    state: dict[str, Any], issues: Iterable[Mapping[str, Any]], run_id: str, *, now: str
) -> int:
    """把评分里严重或重要的内容类问题记为待确认经验；返回新增条数。"""
    lessons = state.setdefault("经验", {})
    added = 0
    for issue in issues:
        if (
            issue.get("severity") not in ("critical", "important")
            or issue.get("scope") != "content"
        ):
            continue
        key = "评分:" + re.sub(r"\W", "", issue["problem"])[:_SCORE_KEY_CHARS]
        if key in lessons:
            lessons[key]["命中次数"] += 1
            lessons[key]["最近"] = now
            continue
        lessons[key] = {
            "类别": "评分意见",
            "规则": issue["fix"][:_SCORE_RULE_CHARS],
            "示例": [issue["problem"][:_SCORE_SAMPLE_CHARS]],
            "来源": FROM_SCORE,
            "状态": PENDING,
            "命中次数": 1,
            "未命中运行": 0,
            "首次": now,
            "最近": now,
            "来源运行": [run_id],
        }
        added += 1
    return added


def select_active(state: Mapping[str, Any], limit: int) -> list[tuple[str, dict[str, Any]]]:
    """选出要注入的生效经验：命中多的在前，同次数时更早出现的在前。"""
    rows = [(k, v) for k, v in state.get("经验", {}).items() if v["状态"] == ACTIVE]
    rows.sort(key=lambda kv: (-kv[1]["命中次数"], kv[1]["最近"]))
    return rows[:limit]


def slot_text(rows: Sequence[tuple[str, Mapping[str, Any]]]) -> str:
    """把经验拼成写作消息里的“经验”槽位。"""
    return "\n".join(
        f"- {row['规则']}"
        + (f"（往次出现过：{'；'.join(row['示例'][-2:])}）" if row["示例"] else "")
        for _, row in rows
    )
