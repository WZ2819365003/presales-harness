"""从已提交的业务事件追平看板。多个读者共享数据库里的消费位置。"""

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from presales import flow_projection
from presales.storage.ledger_db import Event, FlowSource, Run


def catch_up(db: sessionmaker, run_id: str) -> None:
    """按原始运行顺序投影。每个来源键与树一同提交，中断后从上次提交处继续。"""
    with db() as session:
        version = session.scalar(select(Run.journal_version).where(Run.id == run_id))
        last_key = session.scalar(
            select(FlowSource.event_id)
            .where(FlowSource.flow_id == run_id)
            .order_by(FlowSource.src_seq.desc())
            .limit(1)
        )
        if version != 1 and last_key is None:
            return  # 原来的无树任务依然可从归档回放
        after = int(last_key[6:]) if last_key and last_key.startswith("entry:") else -1
        rows = session.execute(
            select(Event.run_seq, Event.writer, Event.data, Event.at)
            .where(Event.run_id == run_id, Event.run_seq > after, Event.kind.is_not(None))
            .order_by(Event.run_seq)
        ).all()
    if last_key is None:
        flow_projection.declare_baseline(db, run_id, strict=True)
    for seq, writer, data, at in rows:
        # 记录时间随来源一起存下：卡片用时只按已读到的记录算，重建时结果不变
        stamped = {**data, "timestamp": at.isoformat()} if at else data
        flow_projection.observe(
            db, run_id, stamped, strict=True, event_id=f"entry:{seq}", writer=writer
        )
