#!/usr/bin/env python3
"""统一路径解析：区分"框架层"与"活动项目层"。

- HARNESS_ROOT：harness 根目录（框架层：presets/roles/scripts/templates/方法论.md，所有项目共享）。
- DATA_ROOT   ：当前活动项目根目录（项目层：config/草稿/输出/inputs/输入/备份）。
                由 harness 根的 .current_project 指定（内容为相对 harness 根的项目目录，
                如 projects/<时间戳>_<项目名>）。
                .current_project 不存在或失效时回退到 HARNESS_ROOT（兼容旧的单项目布局）。

所有需要读写项目数据（config/输入/inputs/草稿/输出）的脚本都应：
    from _paths import DATA_ROOT, HARNESS_ROOT
数据目录挂 DATA_ROOT，框架资源（presets 等）挂 HARNESS_ROOT。
"""
from __future__ import annotations
from pathlib import Path

HARNESS_ROOT = Path(__file__).resolve().parents[2]


def data_root() -> Path:
    cp = HARNESS_ROOT / ".current_project"
    if cp.exists():
        rel = cp.read_text(encoding="utf-8").strip()
        if rel:
            p = (HARNESS_ROOT / rel).resolve()
            if p.exists():
                return p
    return HARNESS_ROOT


DATA_ROOT = data_root()


# ─── 目录名兼容层 ────────────────────────────────────────────────────────────
# 项目内目录名正在由中英混用（config/inputs/tools）统一为全中文（配置/输入/工具）。
# 迁移分三步：① 加本兼容层，脚本一律经此取路径 ② 改目录名与配置字段 ③ 删旧名分支。
# 兼容期内两种命名都能解析，避免改名当天出件全线中断。
_DIR_ALIASES: dict[str, tuple[str, ...]] = {
    "配置": ("配置", "config"),
    "输入": ("输入", "inputs"),
    "工具": ("工具", "tools"),
    "草稿": ("草稿",),
    "输出": ("输出",),
    "预处理": ("预处理",),
    "素材库": ("素材库",),
    "备份": ("备份",),
    "中间件": ("中间件",),
}


def project_dir(kind: str, *, create: bool = False) -> Path:
    """按逻辑名取项目子目录，自动兼容新旧命名。

    kind 取 _DIR_ALIASES 的键（如 "配置"）。返回首个实际存在的候选；
    都不存在时返回规范名（第一个候选），create=True 时一并建出来。
    """
    names = _DIR_ALIASES.get(kind)
    if names is None:
        raise KeyError(f"未登记的目录逻辑名: {kind}（可选：{'、'.join(_DIR_ALIASES)}）")
    for n in names:
        p = DATA_ROOT / n
        if p.is_dir():
            return p
    p = DATA_ROOT / names[0]
    if create:
        p.mkdir(parents=True, exist_ok=True)
    return p


def project_file(kind: str, name: str) -> Path:
    """取项目子目录下的具体文件，如 project_file("配置", "测算模型.json")。"""
    return project_dir(kind) / name
