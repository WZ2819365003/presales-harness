"""presales doctor：逐项检查开发环境是否就绪。"""

from __future__ import annotations

import ast
import hashlib
import json
import shutil
import subprocess
import sys
import unicodedata
from collections.abc import Callable
from dataclasses import dataclass
from pathlib import Path

import redis
from botocore.exceptions import BotoCoreError, ClientError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import SQLAlchemyError

from presales.settings import Settings, StorageKind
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


OPENCODE_VERSION = "2.4.3"
OPENCODE_SHA256 = (
    "2e6df47d81d3e5783a4d559ae9d502efe6f62c0a29a9497daa931106366c10f8"  # pragma: allowlist secret
)
"""经过验收的 OpenCode 二进制（macOS arm64）。npm 上没有这个版本，需从现有环境拷贝，用哈希核对。"""


def _contract_files(root: Path) -> list[str]:
    """Harness 契约完整性闸要求存在的文件清单（直接读它脚本里的 TRACKED，两边永远一致）。"""
    script = root / "lib" / "scripts" / "check_contract_integrity.py"
    if not script.is_file():
        return []
    for node in ast.parse(script.read_text()).body:
        if isinstance(node, ast.Assign) and any(
            isinstance(t, ast.Name) and t.id == "TRACKED" for t in node.targets
        ):
            return list(ast.literal_eval(node.value))
    return []


def check_vendor(settings: Settings) -> CheckResult:
    """检查 Harness 快照：脚本在、知识库与导出戳记逐文件一致。"""
    root = settings.vendor_harness_dir
    if not (root / "lib" / "scripts").is_dir():
        return CheckResult(
            name="Harness 快照",
            is_ok=False,
            detail=f"缺少 {root / 'lib' / 'scripts'}",
            hint="vendor/harness 随仓库提交；git status 看是否误删，git checkout -- vendor 恢复",
        )
    missing = [name for name in _contract_files(root) if not (root / name).exists()]
    if missing:
        return CheckResult(
            name="Harness 快照",
            is_ok=False,
            detail=f"缺少 {len(missing)} 个契约文件，如 {missing[0]}",
            hint="出件闸会因此中止；git status vendor/harness 查看，git checkout -- vendor 恢复",
        )
    stamp_path = root / "assets" / "KB_EXPORT_STAMP.json"
    files = json.loads(stamp_path.read_text())["files"] if stamp_path.is_file() else {}
    changed = [
        name
        for name, digest in files.items()
        if not (root / name).is_file()
        or hashlib.sha256((root / name).read_bytes()).hexdigest() != digest
    ]
    detail = (
        f"{len(files)} 个知识库文件与导出戳记一致"
        if not changed
        else f"{len(changed)} 个文件与戳记不一致，如 {changed[0]}"
    )
    return CheckResult(
        name="Harness 快照",
        is_ok=not changed,
        detail=detail,
        hint="知识库被改动或不完整：git diff vendor/harness 查看，git checkout -- vendor 恢复",
    )


def check_harness_node(settings: Settings) -> CheckResult:
    """检查 Harness 出 Word 用的 Node 依赖（docx）是否已安装。"""
    module = settings.vendor_harness_dir / "node_modules" / "docx" / "package.json"
    detail = f"docx {json.loads(module.read_text())['version']}" if module.is_file() else "未安装"
    return CheckResult(
        name="Harness Node 依赖",
        is_ok=module.is_file(),
        detail=detail,
        hint="npm --prefix vendor/harness ci",
    )


def check_opencode(settings: Settings) -> CheckResult:
    """检查 OpenCode：版本与哈希要和验收过的一致。只有真实运行需要它，回放、测试不需要。"""
    binary = settings.opencode_binary
    hint = (
        f"真实运行才需要。npm 上没有 {OPENCODE_VERSION}，从现有环境拷贝验收过的二进制到 {binary}"
        f"（SHA-256 {OPENCODE_SHA256[:16]}…），或用 PRESALES_OPENCODE_BINARY 指向它"
    )
    if not binary.is_file():
        return CheckResult(
            name="OpenCode", is_ok=False, detail=f"未找到 {binary}", hint=hint, is_required=False
        )
    output = subprocess.run([str(binary), "--version"], capture_output=True, text=True, timeout=10)
    version = output.stdout.strip()
    digest = hashlib.sha256(binary.read_bytes()).hexdigest()
    is_ok = output.returncode == 0 and OPENCODE_VERSION in version and digest == OPENCODE_SHA256
    detail = version if is_ok else f"{version or '无法运行'}，哈希 {digest[:16]}… 与验收版不同"
    return CheckResult(name="OpenCode", is_ok=is_ok, detail=detail, hint=hint, is_required=False)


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
    check_harness_node,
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
        print(f"{mark} {_pad(result.name, 18)}{result.detail}")
        if not result.is_ok and result.hint:
            print(f"  → {result.hint}")
    failed = [r.name for r in results if r.is_required and not r.is_ok]
    print("\n环境就绪。" if not failed else f"\n必需项未通过：{'、'.join(failed)}")
    return 1 if failed else 0
