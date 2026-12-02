"""模拟一个和售前完全无关的工作流（电价预测流水线），验证容器树引擎通用。

两种用法：

    uv run python scripts/flow_mock.py fixture          # 生成前端测试样例
    uv run python scripts/flow_mock.py live [--delay 0.8] # 写进账本库

网页打开 #/flows/MOCK-power 实时看。

只用容器树核心和提交入口，不碰售前的任何业务代码。数据全是虚构的。
"""

from __future__ import annotations

import argparse
import json
import time
from pathlib import Path

from presales.flowtree import core
from presales.flowtree.core import (
    declare,
    edge,
    message,
    note,
    replace_children,
    run_status,
    status,
)

FLOW_ID = "MOCK-power"
FIXTURE = Path(__file__).resolve().parents[1] / "frontend/src/flowtree/fixtures/power-price.json"


def _m(text: str) -> dict:
    return message("mock", text)


def steps() -> list[list[core.Op]]:
    """一轮电价预测。

    三路数据并行接入 → 特征 → 运行中长出三个模型 → 集成 → 按月长出回测 → 发布。
    """
    baseline = [
        declare("data", "数据接入", kind="stage", order=0),
        declare("load", "负荷数据", parent="data", order=0),
        declare("weather", "气象数据", parent="data", order=1),
        declare("fuel", "燃料价格", parent="data", order=2),
        declare("features", "特征工程", order=1),
        declare("models", "模型训练", kind="stage", order=2, message=_m("等特征确定候选模型")),
        declare("ensemble", "加权集成", order=3),
        declare("backtest", "滚动回测", kind="stage", order=4, message=_m("等集成后按月展开")),
        declare("publish", "发布次日预测", order=5),
        *(edge(s, "features") for s in ("load", "weather", "fuel")),
        edge("features", "models"),
        edge("models", "ensemble"),
        edge("ensemble", "backtest"),
        edge("backtest", "publish"),
    ]
    models = [("lgbm", "梯度提升树"), ("lstm", "LSTM 序列模型"), ("prophet", "季节分解模型")]
    months = ["2026-09", "2026-10", "2026-11"]
    seq: list[list[core.Op]] = [
        baseline,
        [
            run_status("running"),
            status("data", "running"),
            status("load", "running", _m("拉取 15 分钟负荷")),
        ],
        [status("weather", "running", _m("拉取气象预报"))],
        [status("fuel", "running", _m("拉取煤价、气价"))],
        [status("load", "done", _m("96 点 × 730 天"))],
        [status("fuel", "done", _m("日频，缺 3 天已插值"))],
        [status("weather", "done", _m("12 个站点")), status("data", "done")],
        [status("features", "running", _m("滞后项与节假日"))],
        [status("features", "done", _m("142 个特征"))],
        # 运行期才知道要训练哪些模型：在“模型训练”里长出三个并行任务
        [
            replace_children(
                "models",
                [
                    declare(k, label, parent="models", order=i, origin="runtime")
                    for i, (k, label) in enumerate(models)
                ],
            ),
            note("models", _m("3 个候选模型")),
        ],  # fmt: skip
        [status("models", "running"), status("lgbm", "running", _m("第 1 折"))],
        [status("lstm", "running", _m("第 1 轮"))],
        [status("prophet", "running", _m("拟合季节项"))],
        [note("lgbm", _m("第 3 折"))],
        [status("lstm", "failed", _m("显存不足"))],
        [status("lgbm", "done", _m("MAPE 4.8%"))],
        [status("lstm", "running", _m("降批量重试"))],
        [status("prophet", "done", _m("MAPE 6.1%"))],
        [status("lstm", "done", _m("MAPE 5.2%")), status("models", "done")],
        [status("ensemble", "running", _m("按验证误差定权重"))],
        [status("ensemble", "done", _m("MAPE 4.3%"))],
        [
            replace_children(
                "backtest",
                [
                    declare(f"bt:{m}", f"{m} 回测", parent="backtest", order=i, origin="runtime")
                    for i, m in enumerate(months)
                ],
            ),
            note("backtest", _m("按月 3 段")),
        ],  # fmt: skip
        [status("backtest", "running"), status("bt:2026-09", "running")],
        [status("bt:2026-09", "done", _m("偏差 3.9%")), status("bt:2026-10", "running")],
        [status("bt:2026-10", "returned", _m("国庆假期偏差大，加假日特征重跑"))],
        [status("bt:2026-10", "running", _m("重跑"))],
        [status("bt:2026-10", "done", _m("偏差 4.6%")), status("bt:2026-11", "running")],
        [status("bt:2026-11", "done", _m("偏差 4.1%")), status("backtest", "done")],
        [status("publish", "running", _m("写入交易系统"))],
        [status("publish", "done", _m("次日 96 点已发布")), run_status("done")],
    ]
    return seq


def fixture() -> None:
    """在内存里应用每一步，得到和库里格式一样的事件序列。"""
    state, events = core.empty(), []
    for ops in steps():
        state, event = core.apply(state, ops)
        if event is None:
            raise RuntimeError("模拟步骤没有带来变化")
        events.append({"flow": FLOW_ID, "seq": state["version"], "event": event})
    FIXTURE.write_text(json.dumps({"name": "电价预测（模拟）", "events": events},
                                  ensure_ascii=False, indent=1))  # fmt: skip
    print(f"{len(events)} 条事件 → {FIXTURE}")


def live(delay: float) -> None:
    """写进账本库（先清掉上一次的同名模拟树），网页订阅 #/flows/MOCK-power 实时看。"""
    from sqlalchemy import delete

    from presales.settings import load_settings
    from presales.storage import flow_store
    from presales.storage.ledger_db import FlowEvent, FlowState, make_engine, make_sessions

    engine = make_engine(load_settings().database_url)
    db = make_sessions(engine)
    with db.begin() as session:
        session.execute(delete(FlowEvent).where(FlowEvent.flow_id == FLOW_ID))
        session.execute(delete(FlowState).where(FlowState.flow_id == FLOW_ID))
    for i, ops in enumerate(steps()):
        flow_store.commit(db, FLOW_ID, lambda s, ops=ops: ops, key=f"step:{i}")
        time.sleep(delay)
    engine.dispose()
    print("完成")


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("mode", choices=("fixture", "live"))
    parser.add_argument("--delay", type=float, default=0.8)
    args = parser.parse_args()
    fixture() if args.mode == "fixture" else live(args.delay)
