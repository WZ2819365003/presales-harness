"""可复现记录：这一轮是哪个代码版本、哪份配置跑出来的（工程化方案 6.4）。"""

from __future__ import annotations

import hashlib
import shutil
import subprocess  # noqa: S404 - 只调用本机 git，参数固定
from typing import Any

from presales.config import AppConfig
from presales.settings import PROJECT_ROOT


def code_version() -> str | None:
    """当前代码的 git 提交号；有未提交改动时加 -dirty。不在 git 仓库里返回 None。"""
    git = shutil.which("git")
    if git is None:
        return None
    try:
        head = subprocess.run(  # noqa: S603
            [git, "rev-parse", "--short=12", "HEAD"],
            cwd=PROJECT_ROOT, capture_output=True, text=True, check=True, timeout=5,
        ).stdout.strip()  # fmt: skip
        dirty = subprocess.run(  # noqa: S603
            [git, "status", "--porcelain", "--untracked-files=no"],
            cwd=PROJECT_ROOT, capture_output=True, text=True, check=True, timeout=5,
        ).stdout.strip()  # fmt: skip
    except (OSError, subprocess.SubprocessError):
        return None
    return f"{head}-dirty" if dirty else head


def config_hash(config: AppConfig) -> str:
    """生效配置的指纹：任何一个参数不同，指纹就不同。"""
    return hashlib.sha256(config.model_dump_json().encode()).hexdigest()


def stamp(config: AppConfig) -> dict[str, Any]:
    """写进 status.json 的可复现字段。"""
    return {"git_commit": code_version(), "config_hash": config_hash(config)}
