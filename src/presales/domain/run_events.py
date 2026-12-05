"""运行看板用的结构化事件：格式照 AG-UI 协议（https://docs.ag-ui.com），只用其中几种。

每条进度事件除了给人看的标签和消息，还可以带一个 ``ag`` 字段，前端据此还原流程状态，不再解析文字。
这里只造字典，不依赖 ag-ui-protocol 包；测试里用它的官方模型逐条校验，保证格式兼容。

用到的类型：

| 类型 | 什么时候 | 例子 |
|---|---|---|
| RUN_STARTED / RUN_FINISHED / RUN_ERROR | 整轮开始、交付、失败或暂停 | ``run_error(..)`` |
| STEP_STARTED / STEP_FINISHED | 一个步骤开始、结束 | ``step_started("section:21")`` |
| CUSTOM | 步骤里的细节：稿次、检查结论、模型调用、图、发布 | ``custom("section.checked", {...})`` |

步骤名：``stage:write``、``stage:publish``、``stage:diagnose``（阶段），``material``（取材），
``plan``（统稿规划），``section:<小节号>``（一节的写作与检查）。
"""

from __future__ import annotations

import re
from typing import Any

AgEvent = dict[str, Any]

STAGE = "stage:"
SECTION = "section:"
MATERIAL = "material"
PLAN = "plan"


def run_started(run_id: str) -> AgEvent:
    """整轮开始。AG-UI 要求 threadId，这里一轮就是一个线程。"""
    return {"type": "RUN_STARTED", "threadId": run_id, "runId": run_id}


def run_finished(run_id: str, **result: Any) -> AgEvent:
    """整轮交付。"""
    event: AgEvent = {"type": "RUN_FINISHED", "threadId": run_id, "runId": run_id}
    if result:
        event["result"] = result
    return event


def run_error(message: str, code: str) -> AgEvent:
    """整轮失败或暂停；code 是阶段名或 budget。"""
    return {"type": "RUN_ERROR", "message": message[:500], "code": code}


def step_started(name: str, **detail: Any) -> AgEvent:
    """一个步骤开始。"""
    return _with_metadata({"type": "STEP_STARTED", "stepName": name}, detail)


def step_finished(name: str, **detail: Any) -> AgEvent:
    """一个步骤结束。"""
    return _with_metadata({"type": "STEP_FINISHED", "stepName": name}, detail)


def custom(name: str, value: Any) -> AgEvent:
    """步骤里的细节。"""
    return {"type": "CUSTOM", "name": name, "value": value}


def model_call(row: dict[str, Any]) -> AgEvent:
    """账本里的一次模型调用 → 事件（只带看板要用的字段，不带正文和哈希）。"""
    slots = {k: v for k, v in (row.get("slots") or {}).items() if isinstance(v, int)}
    tokens = row.get("tokens") or {}
    name = str(row.get("call") or "")
    identity = row.get("draft_part") or {}
    if "draft_part" not in row and (found := re.match(r"材料-(\d\d)-(\d+)", name)):
        # 旧账本没有显式稿次，只能从历史调用名恢复。
        identity = {"section": found[1], "draft": int(found[2])}
    return custom(
        "model.call",
        {
            "call": name,
            "section": identity.get("section"),
            "draft": identity.get("draft"),
            "role": row.get("role"),
            "chapter": row.get("chapter"),
            "continued": bool(row.get("continued")),
            "seconds": row.get("seconds"),
            "slots": slots,
            "tokens": {k: tokens.get(k, 0) for k in ("input", "output", "cache_read")},
            "cost": row.get("cost") or 0.0,
            "replayed": bool(row.get("replayed")),
        },
    )


def _with_metadata(event: AgEvent, detail: dict[str, Any]) -> AgEvent:
    if detail:
        event["metadata"] = detail
    return event
