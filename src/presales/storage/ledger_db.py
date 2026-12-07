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
    Index,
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
    journal_version: Mapped[int | None] = mapped_column(Integer)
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
    owner: Mapped[str | None] = mapped_column(String(120), index=True)
    """谁发起的（账号名）；空 = 命令行或老任务，按管理员的算（所有人可见）。"""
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
    __table_args__ = (Index("ix_events_run_seq", "run_id", "run_seq", unique=True),)

    run_seq: Mapped[int | None] = mapped_column(Integer)
    writer: Mapped[str | None] = mapped_column(String(64))

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    tag: Mapped[str] = mapped_column(String(40))
    message: Mapped[str] = mapped_column(Text)
    kind: Mapped[str | None] = mapped_column(String(20), nullable=True)
    """结构化事件的 AG-UI 类型（STEP_STARTED 等）；只有文字的旧事件为空。"""
    data: Mapped[dict[str, Any] | None] = mapped_column(JSON, nullable=True)
    """结构化事件本体（见 presales.domain.run_events）。"""


class FlowState(Base):
    """一棵容器树的当前状态（权威来源）。

    flow_id 对售前运行就是运行编号；模拟工作流也可以用，所以不挂 runs 外键。
    """

    __tablename__ = "flow_states"

    flow_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    version: Mapped[int] = mapped_column(Integer)
    """已提交的事件数；等于最后一条事件的 seq。"""
    state: Mapped[dict[str, Any]] = mapped_column(JSON)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source_seq: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    """已收下的来源事件数（flow_sources 的最大序号）。"""


class FlowEvent(Base):
    """容器树的一条事件（快照或增量），按 seq 连续编号。和 flow_states 在同一事务里写。"""

    __tablename__ = "flow_events"
    __table_args__ = (
        UniqueConstraint("flow_id", "seq", name="uq_flow_events_seq"),
        UniqueConstraint("flow_id", "source_key", name="uq_flow_events_source"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    flow_id: Mapped[str] = mapped_column(String(80), index=True)
    seq: Mapped[int] = mapped_column(Integer)
    kind: Mapped[str] = mapped_column(String(20))
    """STATE_SNAPSHOT 或 STATE_DELTA。"""
    body: Mapped[dict[str, Any]] = mapped_column(JSON)
    source_key: Mapped[str | None] = mapped_column(String(120), nullable=True)
    """来源事件的幂等键（同一来源事件重复投递只记一次）。"""
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


class FlowSource(Base):
    """投影的来源事件（发件箱）：业务每发一条结构化事件就按序记一行，树由这些行推导。

    和树的更新同一事务写入；投影失败也照样记下（outcome=failed），之后可以从头重建整棵树。
    """

    __tablename__ = "flow_sources"
    __table_args__ = (
        UniqueConstraint("flow_id", "src_seq", name="uq_flow_sources_seq"),
        UniqueConstraint("flow_id", "event_id", name="uq_flow_sources_event"),
    )

    id: Mapped[int] = mapped_column(primary_key=True)
    flow_id: Mapped[str] = mapped_column(String(80), index=True)
    src_seq: Mapped[int] = mapped_column(Integer)
    event_id: Mapped[str] = mapped_column(String(64))
    """来源事件的唯一编号（发事件时生成）；同一条重复投递只记一次。"""
    writer: Mapped[str | None] = mapped_column(String(64), nullable=True)
    """发出事件的执行者（尝试标识，如 write#2）；与运行无关的事件为空。"""
    body: Mapped[dict[str, Any]] = mapped_column(JSON)
    outcome: Mapped[str] = mapped_column(String(12))
    """applied（改了树）、unchanged、rejected（过期执行者）、failed（投影出错）、pending（等重建）。"""
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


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
    slot_sha: Mapped[dict[str, Any] | None]
    """各槽位内容的哈希。与 context_manifests.text_sha256 对上，就知道调用看到的是哪份上下文。"""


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


class NodeOutput(Base):
    """工作台节点树的一个节点及其最终产物原文（见 storage.node_outputs）。"""

    __tablename__ = "node_outputs"
    __table_args__ = (UniqueConstraint("run_id", "node"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    node: Mapped[str] = mapped_column(String(10))
    """层级编号：1、1.1、3.2 …"""
    parent: Mapped[str | None] = mapped_column(String(10))
    position: Mapped[int] = mapped_column(Integer)
    title: Mapped[str] = mapped_column(String(200))
    text: Mapped[str | None] = mapped_column(Text)
    source: Mapped[str | None] = mapped_column(String(300))
    """原文取自运行目录的哪个文件。"""
    sha256: Mapped[str | None] = mapped_column(String(64))
    card: Mapped[str | None] = mapped_column(String(40))
    """看板上对应的卡片 id（sec:11、gate:02 …），卡片"详情"按它跳过来。"""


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


class Document(Base):
    """一轮运行的一个输入来源（文本栏或一个附件），即资料的 L0 层。"""

    __tablename__ = "documents"
    __table_args__ = (UniqueConstraint("run_id", "file"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    file: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(20))
    layer: Mapped[str | None] = mapped_column(String(4))
    """整理时给到模型的层（L0 / L1 / L2）。"""
    blocks: Mapped[int] = mapped_column(Integer)
    chars: Mapped[int] = mapped_column(Integer)


class SourceBlock(Base):
    """一段提取出的原文（L2 层），编号 S001 起，整理和溯源都靠它。"""

    __tablename__ = "source_blocks"
    __table_args__ = (UniqueConstraint("run_id", "block_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    block_id: Mapped[str] = mapped_column(String(10))
    file: Mapped[str] = mapped_column(String(200))
    locator: Mapped[str] = mapped_column(String(200))
    kind: Mapped[str] = mapped_column(String(10))
    text: Mapped[str] = mapped_column(Text)


class FactRow(Base):
    """确认时冻结的一条事实，编号 F001 起。"""

    __tablename__ = "facts"
    __table_args__ = (UniqueConstraint("run_id", "fact_id"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    fact_id: Mapped[str] = mapped_column(String(10))
    kind: Mapped[str] = mapped_column(String(20))
    text: Mapped[str] = mapped_column(Text)
    value: Mapped[float | None] = mapped_column(Float)
    unit: Mapped[str | None] = mapped_column(String(20))
    quote: Mapped[str | None] = mapped_column(Text)
    sources: Mapped[list[Any]]
    confirmed_by_user: Mapped[bool] = mapped_column(Boolean, default=False)
    evidence_sha256: Mapped[str] = mapped_column(String(64))
    """整份事实集的哈希：同一轮的事实只要变了，这个值就变。"""


class ContextManifest(Base):
    """某一节写作时实际注入的事实清单（上下文清单）。"""

    __tablename__ = "context_manifests"
    __table_args__ = (UniqueConstraint("run_id", "section"),)

    id: Mapped[int] = mapped_column(primary_key=True)
    run_id: Mapped[str] = mapped_column(ForeignKey(_RUN_FK, ondelete="CASCADE"), index=True)
    section: Mapped[str] = mapped_column(String(8))
    fact_ids: Mapped[list[Any]]
    source_ids: Mapped[list[Any]]
    text_sha256: Mapped[str] = mapped_column(String(64), index=True)
    """本节主述事实（小节事实槽）的哈希。"""
    chars: Mapped[int] = mapped_column(Integer)
    shared_sha256: Mapped[str | None] = mapped_column(String(64), index=True)
    """本章全部事实（交底槽）的哈希。"""
    shared_chars: Mapped[int] = mapped_column(Integer, default=0)


class Account(Base):
    """登录账号。role：admin（管理员，能配 API Key、加账号）或 user。"""

    __tablename__ = "accounts"

    id: Mapped[int] = mapped_column(primary_key=True)
    username: Mapped[str] = mapped_column(String(120), unique=True)
    password_hash: Mapped[str] = mapped_column(String(200))
    role: Mapped[str] = mapped_column(String(10))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    llm_conf: Mapped[str | None] = mapped_column(String(16), nullable=True)
    """在用的个人 LLM 配置编号；空 = 用默认配置。"""


class AuthToken(Base):
    """登录令牌：只存哈希。kind：web（网页登录，会过期）或 cli（命令行，手动吊销）。"""

    __tablename__ = "auth_tokens"

    token_sha256: Mapped[str] = mapped_column(String(64), primary_key=True)
    account_id: Mapped[int] = mapped_column(
        ForeignKey("accounts.id", ondelete="CASCADE"), index=True
    )
    kind: Mapped[str] = mapped_column(String(10))
    label: Mapped[str | None] = mapped_column(String(80))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AppSecret(Base):
    """管理员在网页上配的密钥（写作、画图），优先于本机 .env。"""

    __tablename__ = "app_secrets"

    name: Mapped[str] = mapped_column(String(40), primary_key=True)
    value: Mapped[str] = mapped_column(Text)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    updated_by: Mapped[str | None] = mapped_column(String(120))


class LlmConf(Base):
    """用户自己建的一套 LLM 配置（文字、图片两组）。每人最多 3 套；密钥加密后存在 keys 里。"""

    __tablename__ = "llm_confs"

    id: Mapped[str] = mapped_column(String(16), primary_key=True)
    owner: Mapped[str] = mapped_column(String(120), index=True)
    name: Mapped[str] = mapped_column(String(60))
    writer_base_url: Mapped[str] = mapped_column(String(300))
    writer_model: Mapped[str] = mapped_column(String(120))
    image_base_url: Mapped[str | None] = mapped_column(String(300), nullable=True)
    image_model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    keys: Mapped[str] = mapped_column(Text)
    """加密后的 {"writer": 密钥, "image": 密钥或空}；明文从不出库、不回网页。"""
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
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
