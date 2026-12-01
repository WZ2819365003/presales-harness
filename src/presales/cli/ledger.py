"""账本与存储命令：db upgrade、db import、compare、store setup、fetch。都不花钱。"""

from __future__ import annotations

import argparse
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select

from presales.config import AppConfig, token_prices
from presales.figures.images import REMOTE_PREFIX
from presales.settings import PROJECT_ROOT, Settings
from presales.storage.context_store import context_report
from presales.storage.ledger_db import FactRow, make_engine, make_sessions
from presales.storage.object_store import S3ObjectStore, open_store
from presales.storage.run_queries import (
    SCORE_DIMENSIONS,
    CompareRow,
    compare,
    fetch_artifacts,
    find_run,
)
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
    store = sub.add_parser("store", help="对象存储：建桶、写保留期规则")
    store.add_subparsers(dest="store_command", required=True).add_parser(
        "setup", help="建桶并按 config/default.yaml 的 retention 写生命周期规则"
    )
    ctx = sub.add_parser("context", help="查看一轮每节拿到的事实，以及没被任何一节用到的事实和原文")
    ctx.add_argument("target", help="运行编号（新、旧或末尾片段）")
    ctx.add_argument("--section", help="只看这一节的事实原文，如 31")
    fetch = sub.add_parser("fetch", help="按编号从对象存储取齐一轮的全部产物")
    fetch.add_argument("target", help="运行编号（新、旧或末尾片段）")
    fetch.add_argument("--to", help="存放目录，默认 .runtime/fetched/<编号>")


def upgrade(settings: Settings) -> int:
    """执行 Alembic 迁移到最新版本。"""
    config = Config(str(PROJECT_ROOT / "alembic.ini"))
    config.set_main_option("sqlalchemy.url", settings.database_url)
    config.attributes["configure_logger"] = False
    command.upgrade(config, "head")
    print("数据库表结构已是最新。")
    return 0


def import_runs(args: argparse.Namespace, settings: Settings, config: AppConfig) -> int:
    """把运行目录同步进账本。"""
    engine = make_engine(settings.database_url)
    store = open_store(settings)
    try:
        with make_sessions(engine).begin() as session:
            if args.targets:
                results = [
                    sync_run(session, settings.projects_dir / t, store, token_prices(config))
                    for t in args.targets
                ]
            else:
                results = sync_all(session, settings.projects_dir, store, token_prices(config))
    finally:
        engine.dispose()
    if not results:
        print(f"{settings.projects_dir} 下还没有运行目录，先经队列跑一轮（presales run --replay）")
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
        ("费用（元，估）", [r.cost_yuan for r in rows]),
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


def store_setup(settings: Settings, config: AppConfig) -> int:
    """建桶、写保留期规则（读回来给人看），并把本机已有的图片缓存补传上去（可重复执行）。"""
    if settings.storage.value != "s3":
        print("当前用本地目录存储（storage=local），本地目录没有生命周期规则。")
        return 0
    store = S3ObjectStore.from_settings(settings)
    store.ensure_bucket()
    store.set_expiry(
        {
            "logs/": config.retention.log_days,
            REMOTE_PREFIX: config.retention.image_cache_days,
        }
    )
    uploaded = 0
    for path in sorted(settings.image_cache_dir.glob("*")):
        key = REMOTE_PREFIX + path.name
        if path.is_file() and path.suffix in (".png", ".jpg", ".json") and not store.exists(key):
            store.put(key, path.read_bytes())
            uploaded += 1
    print(f"本机图片缓存补传 {uploaded} 个文件到 {REMOTE_PREFIX}")
    for prefix, days in store.expiry().items():
        print(f"{prefix:<16} 保留 {days} 天")
    print("runs/            长期保留（Word、图、草稿、报告）")
    return 0


def fetch(args: argparse.Namespace, settings: Settings) -> int:
    """一个编号取齐全部产物。"""
    engine = make_engine(settings.database_url)
    store = open_store(settings)
    try:
        with make_sessions(engine)() as session:
            run_id = find_run(session, args.target).id
            dest = Path(args.to) if args.to else settings.projects_dir.parent / "fetched" / run_id
            result = fetch_artifacts(session, store, run_id, dest)
    finally:
        engine.dispose()
    print(f"{result.run_id}：取回 {len(result.saved)} 个文件 → {dest}")
    for key in result.missing:
        print(f"  缺失（可能已过保留期）：{key}")
    return 0 if result.saved else 1


def show_context(args: argparse.Namespace, settings: Settings) -> int:
    """打印一轮的上下文清单。"""
    engine = make_engine(settings.database_url)
    try:
        with make_sessions(engine)() as session:
            run_id = find_run(session, args.target).id
            report = context_report(session, run_id)
            facts = {
                f.fact_id: f
                for f in session.scalars(select(FactRow).where(FactRow.run_id == run_id))
            }
    finally:
        engine.dispose()
    if not facts:
        print(f"{run_id}：没有事实记录（这一轮没走附件确认流程，或还没同步）。")
        return 0
    if args.section:
        for fact_id in report.sections.get(args.section, []):
            f = facts[fact_id]
            value = f"  {f.value:,.10g} {f.unit}" if f.value is not None else ""
            print(f"[{fact_id}] {f.kind}  {f.text}{value}  出处 {'、'.join(f.sources)}")
        return 0
    print(f"{run_id}：{len(facts)} 条事实")
    for section, ids in report.sections.items():
        print(f"  {section}  {len(ids):>3} 条  {report.chars[section]:>5} 字")
    print(f"没有哪节主述的事实（多为各节共用的边界）：{'、'.join(report.unrouted_facts) or '无'}")
    print(f"没有被任何事实引用的原文：{len(report.unused_sources)} 段")
    return 0


def run(args: argparse.Namespace, settings: Settings, config: AppConfig) -> int:
    """分派 db / compare / store / fetch / context 命令。"""
    if args.command == "context":
        return show_context(args, settings)
    if args.command == "compare":
        return compare_runs(args, settings)
    if args.command == "store":
        return store_setup(settings, config)
    if args.command == "fetch":
        return fetch(args, settings)
    if args.db_command == "upgrade":
        return upgrade(settings)
    return import_runs(args, settings, config)
