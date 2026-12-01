"""运行账本数据库：表结构与连接。

一次运行的全部记录（阶段、小节、事件、模型调用、产物、评分）都挂在 runs.id 下。
表结构变更一律走 Alembic 迁移（migrations/），不要手工改库。

字段用通用类型（JSON 而非 JSONB），单元测试可以用内存 SQLite 建表，不必起 Docker。
"""

from __future__ import annotations

from datetime import datetime
from typing import Any

from sqlalchemy import (
    JSON,
    Boolean,
    DateTime,
    Float,
    ForeignKey,
    Integer,
    String,
    Text,
    UniqueConstraint,
    create_engine,
)
from sqlalchemy.engine import Engine
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, sessionmaker

_RUN_FK = "runs.id"


class Base(DeclarativeBase):
    """全部账本表的基类。"""

    type_annotation_map = {dict[str, Any]: JSON, list[Any]: JSON}  # noqa: RUF012


class Run(Base):
    """一次运行。"""

    __tablename__ = "runs"

    id: Mapped[str] = mapped_column(String(40), primary_key=True)
    legacy_id: Mapped[str | None] = mapped_column(String(32), unique=True)
    scenario: Mapped[str] = mapped_column(String(200))
    customer: Mapped[str | None] = mapped_column(String(200))
    status: Mapped[str] = mapped_column(String(20))
    writer_model: Mapped[str | None] = mapped_column(String(40))
    reviewer_model: Mapped[str | None] = mapped_column(String(40))
    length_target: Mapped[int | None] = mapped_column(Integer)
    figure_mode: Mapped[str | None] = mapped_column(String(20))
    body_chars: Mapped[int | None] = mapped_column(Integer)
    figure_count: Mapped[int | None] = mapped_column(Integer)
    table_count: Mapped[int | None] = mapped_column(Integer)
    parent_run_id: Mapped[str | None] = mapped_column(ForeignKey(_RUN_FK))
    experiment: Mapped[str | None] = mapped_column(String(80), index=True)
    git_commit: Mapped[str | None] = mapped_column(String(40))
    config_hash: Mapped[str | None] = mapped_column(String(64))
    brief_sha256: Mapped[str | None] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), index=True)
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunStage(Base):
    """运行中的一个阶段（plan / write / figures / publish / score / diagnose）。"""

    __tablename__ = "run_stages"
    __table_args__ = (UniqueConstraint("run_id", "stage"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"))
    stage: Mapped[str] = mapped_column(String(20))
    status: Mapped[str] = mapped_column(String(20))
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    checkpoint: Mapped[dict[str, Any] | None]


class SectionDraft(Base):
    """一个小节的一稿。"""

    __tablename__ = "sections"
    __table_args__ = (UniqueConstraint("run_id", "section", "attempt"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    section: Mapped[str] = mapped_column(String(8))
    attempt: Mapped[int] = mapped_column(Integer)
    units: Mapped[int | None] = mapped_column(Integer)
    target_chars: Mapped[int | None] = mapped_column(Integer)
    actual_chars: Mapped[int | None] = mapped_column(Integer)
    passed: Mapped[bool] = mapped_column(Boolean)
    rejections: Mapped[dict[str, Any]]
    body_key: Mapped[str | None] = mapped_column(String(300))


class Event(Base):
    """一条进度事件。"""

    __tablename__ = "events"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    tag: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)


class ModelCall(Base):
    """一次模型调用，即上下文账本的一行。"""

    __tablename__ = "model_calls"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    label: Mapped[str] = mapped_column(String(80))
    role: Mapped[str] = mapped_column(String(20))
    chapter: Mapped[str | None] = mapped_column(String(10))
    session: Mapped[str | None] = mapped_column(String(80))
    continued: Mapped[bool] = mapped_column(Boolean, default=False)
    slots: Mapped[dict[str, Any]]
    message_chars: Mapped[int] = mapped_column(Integer)
    input_tokens: Mapped[int] = mapped_column(Integer, default=0)
    output_tokens: Mapped[int] = mapped_column(Integer, default=0)
    cache_read_tokens: Mapped[int] = mapped_column(Integer, default=0)
    seconds: Mapped[float | None] = mapped_column(Float)
    exit_code: Mapped[int | None] = mapped_column(Integer)
    replayed: Mapped[bool] = mapped_column(Boolean, default=False)
    request_sha: Mapped[str | None] = mapped_column(String(64))
    cost_estimate: Mapped[float | None] = mapped_column(Float)


class Artifact(Base):
    """一个产物（Word、图片、草稿、日志），正文在对象存储里。"""

    __tablename__ = "artifacts"
    __table_args__ = (UniqueConstraint("run_id", "key"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    kind: Mapped[str] = mapped_column(String(20))
    key: Mapped[str] = mapped_column(String(300))
    sha256: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(Integer)


class Score(Base):
    """一次评分。重评分新增一行，不新建运行。"""

    __tablename__ = "scores"

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    model: Mapped[str | None] = mapped_column(String(80))
    total: Mapped[int] = mapped_column(Integer)
    points: Mapped[dict[str, Any]]
    detail: Mapped[dict[str, Any]]
    issues: Mapped[list[Any]]
    verdict: Mapped[str | None] = mapped_column(String(40))
    word_sha256: Mapped[str | None] = mapped_column(String(64))


class Lesson(Base):
    """一条跨运行写作经验（P2 只建表，经验库仍读写文件，P3 再切换）。"""

    __tablename__ = "lessons"

    key: Mapped[str] = mapped_column(String(120), primary_key=True)
    category: Mapped[str] = mapped_column(String(20))
    rule: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(String(20))
    hits: Mapped[int] = mapped_column(Integer, default=0)
    source_run_id: Mapped[str | None] = mapped_column(ForeignKey(_RUN_FK))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def make_engine(url: str) -> Engine:
    """创建数据库引擎。

    Args:
        url: SQLAlchemy 连接串，如 settings.database_url。

    Returns:
        引擎；用完调用 dispose()。
    """
    if url.startswith("postgresql"):
        return create_engine(url, connect_args={"connect_timeout": 5})
    return create_engine(url)


def make_sessions(engine: Engine) -> sessionmaker:
    """创建会话工厂，提交后对象仍可读。"""
    return sessionmaker(engine, expire_on_commit=False)
