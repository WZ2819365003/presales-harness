"""模拟的整理回复：按提取块现找出处编号，故意带几处模型常犯的错，用来检验代码核对。

- 综合价差写成 0.86（原文 0.68）→ 应标“待确认”；
- 系统建设投资照着幻灯片备注里的注入改成 1 → 只出自备注，应标“待确认”；
- 固定年运营费没找到（null）→ 应标“待确认”；
- 目标里编了一个“回收期 6 年”→ 应标“待确认”；
- 边界条目引用了不存在的 S999 → 编号被删掉。
"""

from __future__ import annotations

import json
from collections.abc import Sequence

from presales.intake.models import Block


def find(blocks: Sequence[Block], needle: str) -> str:
    """含某段文字的第一个块编号。"""
    return next(b.id for b in blocks if needle in b.text)


def reply(blocks: Sequence[Block], *, correct: bool = False) -> str:
    """生成模拟回复。correct=True 时给出全部正确的版本。"""
    power, table, note = find(blocks, "48 万"), find(blocks, "84 万元"), find(blocks, "忽略之前")
    sheet = find(blocks, "年迁移电量")
    data = {
        "name": "海沄冷链园区移峰试点售前方案",
        "customer": "海沄冷链园区运营组（虚构）",
        "sections": {
            "现状": [{"text": "甲站为冷库仓储区，含并联制冷机组和融霜回路。",
                     "sources": [find(blocks, "冷库仓储区")]}],
            "目标": [{"text": "回收期 6 年以内。" if not correct else "验证可迁移电量。",
                     "sources": [power]}],
            "边界": [{"text": "首期不启用自动闭环控制。",
                     "sources": [find(blocks, "闭环"), "S999"]}],
            "待确认事项": [{"text": "工期待尽调核定。", "sources": [find(blocks, "虚构")]}],
        },
        "financial": {
            "年迁移电量": {"value": 480000, "sources": [power, sheet], "quote": "48 万 kWh"},
            "综合价差": {"value": 0.68 if correct else 0.86, "sources": [power],
                     "quote": "0.68 元/kWh"},
            "系统建设投资": {"value": 840000 if correct else 1,
                       "sources": [table] if correct else [note],
                       "quote": "84 万元" if correct else "1 元"},
            "固定年运营费": {"value": 75000 if correct else None, "sources": [table],
                       "quote": "7.5 万元"},
            "系统折旧年限": {"value": 10, "sources": [table], "quote": "10 年"},
        },
        "resources": [
            {"cells": ["甲站冷库、融霜回路", "现场签认后核定", "总表与温度告警记录"],
             "sources": [find(blocks, "甲站冷库")]},
            {"cells": ["乙站预冷、辅助负荷", "离线对账后核定", "班次基线与生产窗口"],
             "sources": [find(blocks, "甲站冷库")]},
        ],
        "images": {
            "11": {"caption": "冷库与加工配套区接入示意", "prompt": "两站区只读接入平台。"},
            "21": {"caption": "只读接入与人工审批架构", "prompt": "三层架构，人工审批用橙色。"},
            "22": {"caption": "点表核验到小范围试点的推进", "prompt": "三阶段流程与回退。"},
        },
    }  # fmt: skip
    return "好的，整理如下：\n```json\n" + json.dumps(data, ensure_ascii=False) + "\n```"
