"""情景（一轮运行的输入）里的固定字段。附件整理和提交校验共用。"""

from __future__ import annotations

import re
import unicodedata

FINANCIAL_FIELDS: dict[str, tuple[float, float]] = {
    "年迁移电量": (1, 100_000_000),
    "综合价差": (0.001, 100),
    "系统建设投资": (1, 100_000_000),
    "固定年运营费": (0, 100_000_000),
    "系统折旧年限": (1, 40),
    "折现率": (0, 100),
    "测算期": (1, 100),
}
"""测算参数：字段名 → 允许范围（基本单位：kWh、元/kWh、元、元、年）。"""

MODEL_DEFAULTS = {"折现率": 8, "测算期": 10}
"""未另行指定时采用的模型口径；整理单与情景中的折现率以百分数填写。"""

FINANCIAL_UNITS = {
    "年迁移电量": "kWh",
    "综合价差": "元/kWh",
    "系统建设投资": "元",
    "固定年运营费": "元",
    "系统折旧年限": "年",
    "测算期": "年",
    "折现率": "%",
}

_VALUE_PREFIX = r"\s*(?:[:|]\s*)?(?:(?:采用|取值为|取|为|按)\s*)?"
_VALUE_END = r"(?=\s*(?:$|[，。；,;、|）)]))"
_ASSUMPTIONS = {
    "折现率": re.compile(r"折现率" + _VALUE_PREFIX + r"(\d+(?:\.\d+)?)\s*%" + _VALUE_END, re.M),
    "测算期": re.compile(
        r"(?:测算期限?|测算年限)" + _VALUE_PREFIX + r"(\d+)\s*年" + _VALUE_END, re.M
    ),
}


def stated_values(name: str, source: str) -> set[float]:
    """读取明确指定的测算口径，不把区间、待选值或其他参数当成指定值。"""
    values = _ASSUMPTIONS[name].findall(unicodedata.normalize("NFKC", source))
    return {float(v) for v in values}


FIGURE_SLOT_MEANINGS = {
    "11": "站区接入示意（现状与各站区关系）",
    "21": "平台总体架构（分层、数据流向、人工审批点）",
    "22": "试点推进流程（阶段、放行依据、回退）",
}
"""技术图位 → 画什么。图里不写数字。"""
