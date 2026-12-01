"""账本数据库相关命令：db upgrade、db import、compare。都不花钱。"""

from __future__ import annotations

import argparse

from alembic import command
from alembic.config import Config

from presales.settings import PROJECT_ROOT, Settings
from presales.storage.ledger_db import make_engine, make_sessions
from presales.storage.object_store import open_store
from presales.storage.run_queries import SCORE_DIMENSIONS, CompareRow, compare
from presales.storage.run_sync import sync_all, sync_run

_DIM_SHORT = {"facts": "事实", "decision": "决策", "delivery": "交付",
              "finance": "财务", "visuals": "视觉", "writing": "文字"}  # fmt: skip


def add_parsers(sub: argparse._SubParsersAction) -> None:
    """注册 db 与 compare 两个命令。"""
    db = sub.add_parser("db", help="账本数据库：建表/升级、导入旧运行")
    db_sub = db.add_subparsers(dest="db_command", required=True)
    db_sub.add_parser("upgrade", help="把数据库表结构升级到最新迁移")
    imp = db_sub.add_parser("import", help="把运行目录同步进账本（新的导入，已有的刷新）")
    imp.add_argument("targets", nargs="*", help="运行目录名（新编号或 24 位旧编号）；不写则全部")
    cmp = sub.add_parser("compare", help="对比多轮运行的得分、篇幅、图表数、调用量")
    cmp.add_argument("targets", nargs="*", help="运行编号（新、旧或末尾片段）；不写则最近 10 轮")
    cmp.add_argument("--experiment", help="把同一实验标签的运行一并纳入")


def upgrade(settings: Settings) -> int:
    """执行 Alembic 迁移到最新版本。"""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    print("数据库表结构已是最新。")
    return 0


def import_runs(args: argparse.Namespace, settings: Settings) -> int:
    """把运行目录同步进账本。"""
    engine = make_engine(settings.database_url)
    store = open_store(settings)
    try:
        with make_sessions(engine).begin() as session:
            if args.targets:
                results = [
                    sync_run(session, settings.projects_dir / t, store) for t in args.targets
                ]
            else:
                results = sync_all(session, settings.projects_dir, store)
    finally:
        engine.dispose()
    for result in results:
        detail = "，".join(f"{k} {v}" for k, v in result.counts.items())
        verb = "导入" if result.created else "刷新"
        print(f"{verb} {result.dir_name} → {result.run_id}（{detail}）")
    return 0


def _cell(value: object) -> str:
    return "-" if value is None else f"{value:,}" if isinstance(value, int) else str(value)


def format_compare(rows: list[CompareRow]) -> str:
    """把对比行排成文字表格（每轮一列，便于横向看差异）。"""
    if not rows:
        return "没有可对比的运行。"
    fields: list[tuple[str, list[object]]] = [
        ("运行", [r.run_id[-8:] for r in rows]),
        ("旧编号", [(r.legacy_id or "")[:8] or None for r in rows]),
        ("情景", [r.scenario[:10] for r in rows]),
        ("写作模型", [r.writer_model for r in rows]),
        ("目标字数", [r.length_target for r in rows]),
        ("实写汉字", [r.body_chars for r in rows]),
        ("图", [r.figure_count for r in rows]),
        ("表", [r.table_count for r in rows]),
        ("总分", [r.total for r in rows]),
        *((f"  {_DIM_SHORT[d]}", [r.points.get(d) for r in rows]) for d in SCORE_DIMENSIONS),
        ("模型调用", [r.calls for r in rows]),
        ("输入 token", [r.input_tokens for r in rows]),
        ("缓存命中 token", [r.cache_read_tokens for r in rows]),
        ("输出 token", [r.output_tokens for r in rows]),
    ]
    lines = []
    for name, values in fields:
        cells = "".join(f"{_cell(v):>14}" for v in values)
        lines.append(f"{name:<12}{cells}")
    return "\n".join(lines)


def compare_runs(args: argparse.Namespace, settings: Settings) -> int:
    """打印多轮运行对比表。"""
    engine = make_engine(settings.database_url)
    try:
        with make_sessions(engine)() as session:
            rows = compare(session, args.targets, args.experiment)
    finally:
        engine.dispose()
    print(format_compare(rows))
    return 0


def run(args: argparse.Namespace, settings: Settings) -> int:
    """分派 db / compare 命令。"""
    if args.command == "compare":
        return compare_runs(args, settings)
    if args.db_command == "upgrade":
        return upgrade(settings)
    return import_runs(args, settings)
