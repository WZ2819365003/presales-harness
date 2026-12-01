"""评分结果的解析、格式校验与篇幅上限。"""

from __future__ import annotations

import json
import re
from collections.abc import Mapping
from typing import Any

from presales.config import ScoringConfig

WEIGHTS = {
    "facts": ("交底与事实", 25),
    "decision": ("投资决策", 20),
    "delivery": ("可实施性", 15),
    "finance": ("测算与决策联系", 20),
    "visuals": ("图表与版式", 15),
    "writing": ("报告表达", 5),
}
SEVERITIES = ("critical", "important", "minor")
SCOPES = ("brief", "content", "figure", "layout", "finance")
MIN_QUOTE_CHARS = 3
ISSUE_RANGE = (1, 5)


class ScoreFormatError(ValueError):
    """评分结果不符合格式要求。"""


def parse_json_reply(text: str) -> Any:
    """取模型回复里的 JSON：优先最后一行单行对象，否则去掉代码块围栏后整体解析。"""
    matches = re.findall(r"(?m)^\s*(\{[^\n]+\})\s*$", text)
    if matches:
        return json.loads(matches[-1])
    return json.loads(re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip(), flags=re.I))


def _escape_inner_quotes(raw: str) -> str:
    out: list[str] = []
    in_string = False
    i = 0
    while i < len(raw):
        ch = raw[i]
        if ch == "\\" and in_string:
            out.append(raw[i : i + 2])
            i += 2
            continue
        if ch == '"':
            if not in_string:
                in_string = True
            else:
                rest = raw[i + 1 :].lstrip()
                if not rest or rest[0] in ",:}]":
                    in_string = False
                else:
                    ch = '\\"'  # 值里面的英文引号
        out.append(ch)
        i += 1
    return "".join(out)


def loads_lenient(text: str) -> Any:
    """宽容地解析评分 JSON：修补尾逗号和值里未转义的英文引号。"""
    try:
        return parse_json_reply(text)
    except ValueError:
        pass
    raw = text[text.find("{") : text.rfind("}") + 1] if "{" in text else text
    raw = re.sub(r",\s*([}\]])", r"\1", raw)
    return json.loads(_escape_inner_quotes(raw))


def _check_dimension(key: str, row: Mapping[str, Any], evidence: Mapping[str, str]) -> None:
    points = row.get("points")
    if type(points) is not int or not 0 <= points <= WEIGHTS[key][1]:
        raise ScoreFormatError(f"{key} 分值超出范围。")
    quote = row.get("quote")
    if (
        not isinstance(quote, str)
        or len(quote) < MIN_QUOTE_CHARS
        or quote not in evidence.get(row.get("evidence", ""), "")
    ):
        raise ScoreFormatError(f"{key} 引文未命中 {row.get('evidence')}；结果引文 {quote}")
    if not isinstance(row.get("reason"), str) or not row["reason"]:
        raise ScoreFormatError(f"{key} 缺少评分理由。")


def _check_issue(n: int, issue: Mapping[str, Any], evidence: Mapping[str, str]) -> None:
    if issue.get("evidence") not in evidence:
        raise ScoreFormatError(f"第 {n} 条改进项的 evidence {issue.get('evidence')} 不是证据编号。")
    if issue.get("severity") not in SEVERITIES:
        allowed = "/".join(SEVERITIES)
        raise ScoreFormatError(
            f"第 {n} 条改进项 severity 只能取 {allowed}，收到 {issue.get('severity')}。"
        )
    if issue.get("scope") not in SCOPES:
        raise ScoreFormatError(
            f"第 {n} 条改进项 scope 只能取 {'/'.join(SCOPES)}，收到 {issue.get('scope')}。"
        )
    if any(not isinstance(issue.get(k), str) or not issue[k] for k in ("problem", "fix")):
        raise ScoreFormatError(f"第 {n} 条改进项缺少 problem 或 fix。")


def validate_answer(answer: Mapping[str, Any], evidence: Mapping[str, str]) -> int:
    """校验评分结果：六个维度齐全、分值在范围内、引文出自证据、改进项格式正确。

    Returns:
        总分。

    Raises:
        ScoreFormatError: 任一项不符合要求（信息会反馈给评分模型重试）。
    """
    values = answer.get("scores")
    if not isinstance(values, dict) or set(values) != set(WEIGHTS):
        raise ScoreFormatError("评分结果缺少维度或摘要。")
    if not isinstance(answer.get("summary"), str):
        raise ScoreFormatError("评分结果缺少维度或摘要。")
    for key, row in values.items():
        _check_dimension(key, row, evidence)
    issues = answer.get("issues")
    if not isinstance(issues, list) or not ISSUE_RANGE[0] <= len(issues) <= ISSUE_RANGE[1]:
        raise ScoreFormatError("改进项须为一至五条。")
    for n, issue in enumerate(issues, 1):
        _check_issue(n, issue, evidence)
    return sum(row["points"] for row in values.values())


def scale_caps(ratio: Mapping[str, float], rules: ScoringConfig) -> dict[str, int]:
    """成稿明显薄于目标或认可稿时的分数上限。

    有“篇幅目标”达成率时按它衡量正文，否则按决策型认可稿的正文比例；图按认可稿图数比例。
    """
    caps: dict[str, int] = {}
    text = ratio.get("篇幅目标", ratio.get("正文汉字"))
    if text is not None:
        hit = next((c for c in rules.text_caps if text < c.below), None)
        if hit:
            caps.update(decision=hit.decision, delivery=hit.delivery, writing=hit.writing)
    figures = ratio.get("图")
    if figures is not None:
        figure_hit = next((c for c in rules.figure_caps if figures < c.below), None)
        if figure_hit:
            caps["visuals"] = figure_hit.visuals
    return caps
