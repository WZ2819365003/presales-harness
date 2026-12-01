"""命令行入口：presales <命令>。

目前只有 doctor（环境自检）；旧 CLI 的 submit / logs / retry / score / diagnose / lessons
在迁移阶段 P1 搬进来。
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass

import redis
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from presales.settings import Settings, StorageKind, load_settings
from presales.storage.object_store import S3ObjectStore


@dataclass(frozen=True, kw_only=True)
class CheckResult:
    """一项自检的结果。"""

    name: str
    is_ok: bool
    detail: str
    hint: str = ""
    is_required: bool = True


def check_python(_: Settings) -> CheckResult:
    """检查 Python 版本是否为 3.12。"""
    version = ".".join(map(str, sys.version_info[:3]))
    is_ok = sys.version_info[:2] == (3, 12)
    return CheckResult(
        name="Python", is_ok=is_ok, detail=version, hint="用 uv run 运行，不要用系统 python3"
    )


def check_postgres(settings: Settings) -> CheckResult:
    """检查 PostgreSQL 能否连接。"""
    try:
        engine = create_engine(settings.database_url, connect_args={"connect_timeout": 3})
        with engine.connect() as connection:
            version = connection.execute(text("SHOW server_version")).scalar_one()
        engine.dispose()
    except SQLAlchemyError as error:
        return CheckResult(
            name="PostgreSQL",
            is_ok=False,
            detail=str(error).splitlines()[0],
            hint="docker compose up -d",
        )
    return CheckResult(name="PostgreSQL", is_ok=True, detail=f"已连接，版本 {version}")


def check_redis(settings: Settings) -> CheckResult:
    """检查 Redis 能否连接。"""
    try:
        client = redis.Redis.from_url(settings.redis_url, socket_timeout=3)
        client.ping()
        version = client.info("server")["redis_version"]
    except redis.RedisError as error:
        return CheckResult(
            name="Redis", is_ok=False, detail=str(error), hint="docker compose up -d"
        )
    return CheckResult(name="Redis", is_ok=True, detail=f"已连接，版本 {version}")


def check_object_store(settings: Settings) -> CheckResult:
    """检查 S3 对象存储能否读写（写入、读回、删除一个探针对象）。"""
    if settings.storage is not StorageKind.S3:
        return CheckResult(
            name="对象存储", is_ok=True, detail=f"使用本地目录 {settings.local_storage_dir}"
        )
    probe_key = "_doctor/probe.txt"
    try:
        store = S3ObjectStore.from_settings(settings)
        store.ensure_bucket()
        store.put(probe_key, b"ok", "text/plain")
        is_ok = store.get(probe_key) == b"ok"
        store.delete(probe_key)
    except (BotoCoreError, ClientError) as error:
        return CheckResult(
            name="对象存储",
            is_ok=False,
            detail=str(error),
            hint="docker compose up -d，并核对 .env 的 S3 配置",
        )
    detail = f"桶 {settings.s3_bucket} 读写正常（{settings.s3_endpoint}）"
    return CheckResult(name="对象存储", is_ok=is_ok, detail=detail)


def check_vendor(settings: Settings) -> CheckResult:
    """检查原 Harness 快照是否就位。"""
    scripts = settings.vendor_harness_dir / "lib" / "scripts"
    is_ok = scripts.is_dir()
    hint = "vendor/harness 不在仓库里，需从原工作区拷入（见 docs/工程化方案.md 5.5）"
    return CheckResult(
        name="Harness 快照", is_ok=is_ok, detail=str(settings.vendor_harness_dir), hint=hint
    )


def check_opencode(settings: Settings) -> CheckResult:
    """检查 OpenCode 可执行文件（写作运行时需要，自检时只看版本）。"""
    binary = settings.opencode_binary
    if not binary.is_file():
        return CheckResult(
            name="OpenCode",
            is_ok=False,
            detail=f"未找到 {binary}",
            hint="放入 2.4.3 版本",
            is_required=False,
        )
    output = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=10)
    return CheckResult(
        name="OpenCode",
        is_ok=output.returncode == 0,
        detail=output.stdout.strip(),
        is_required=False,
    )


def check_tool(name: str, command: str, hint: str) -> Callable[[Settings], CheckResult]:
    """生成“某个命令行工具是否已安装”的检查函数。

    Args:
        name: 显示名。
        command: 可执行文件名。
        hint: 缺失时的处理提示。

    Returns:
        检查函数。
    """

    def check(_: Settings) -> CheckResult:
        path = shutil.which(command)
        return CheckResult(
            name=name, is_ok=path is not None, detail=path or "未安装", hint=hint, is_required=False
        )

    return check


CHECKS: list[Callable[[Settings], CheckResult]] = [
    check_python,
    check_postgres,
    check_redis,
    check_object_store,
    check_vendor,
    check_opencode,
    check_tool("Node", "node", "Word 生成需要 Node"),
    check_tool("LibreOffice", "soffice", "评分时检查分页需要，可选"),
]


def _pad(text: str, width: int) -> str:
    """按显示宽度补空格：中文字符占两格。"""
    shown = sum(2 if unicodedata.east_asian_width(ch) in "WF" else 1 for ch in text)
    return text + " " * max(0, width - shown)


def run_doctor(settings: Settings) -> int:
    """逐项自检并打印结果。

    Args:
        settings: 运行配置。

    Returns:
        进程退出码：必需项全部通过为 0，否则为 1。
    """
    results = [check(settings) for check in CHECKS]
    for result in results:
        mark = "✓" if result.is_ok else ("✗" if result.is_required else "!")
        print(f"{mark} {_pad(result.name, 14)}{result.detail}")
        if not result.is_ok and result.hint:
            print(f"  → {result.hint}")
    failed = [r.name for r in results if r.is_required and not r.is_ok]
    print("\n环境就绪。" if not failed else f"\n必需项未通过：{'、'.join(failed)}")
    return 1 if failed else 0


def main(argv: list[str] | None = None) -> int:
    """命令行入口。

    Args:
        argv: 命令行参数，默认取 sys.argv。

    Returns:
        进程退出码。
    """
    parser = argparse.ArgumentParser(prog="presales", description="售前方案平台命令行")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("doctor", help="检查开发环境是否就绪")
    args = parser.parse_args(argv)
    if args.command == "doctor":
        return run_doctor(load_settings())
    return 2


if __name__ == "__main__":
    sys.exit(main())
