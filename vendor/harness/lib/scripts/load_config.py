#!/usr/bin/env python3
"""配置加载器：行业测算预设 + 项目配置 + 项目测算模型 三层合并。

与投标 Harness 的同名脚本形似而神不同——那边合并的是「电网预设(南网/国网)」，
写死了 `grid or "南网"`；这里合并的是「行业测算预设」，且**引擎必须行业无关**，
预设名一律从 config 读，脚本内不出现任何行业词。

加载顺序（后者覆盖前者）：
  assets/presets/测算预设/<预设名>.json  →  config/测算模型.json

`config/项目配置.json` 单独读，不与测算模型合并——两者职责不同：
项目配置管「写什么」（痛点/技术/现状/方案/成效链），测算模型管「怎么算」。
"""
from __future__ import annotations

import json
import sys
from copy import deepcopy
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT, DATA_ROOT, data_root, project_dir  # noqa: F401

ROOT = HARNESS_ROOT
PRESETS_DIR = ROOT / "assets" / "presets"
COSTMODEL_PRESETS_DIR = PRESETS_DIR / "测算预设"
CONFIG_DIR = project_dir("配置")   # 经兼容层解析，配置/ 与 config/ 均可

# 合并时按 id 对齐的列表段（而非整段覆盖）——预设给缺省、项目给取值。
_MERGE_BY_ID = ("分层定义", "派生量", "收益品种", "成本项", "参数", "期次", "集合")


def _deep_merge(base: dict, override: dict) -> dict:
    out = deepcopy(base)
    for k, v in override.items():
        if k in out and isinstance(out[k], dict) and isinstance(v, dict):
            out[k] = _deep_merge(out[k], v)
        elif k in _MERGE_BY_ID and isinstance(out.get(k), list) and isinstance(v, list):
            out[k] = _merge_list_by_id(out[k], v)
        else:
            out[k] = deepcopy(v)
    return out


def _merge_list_by_id(base: list, override: list) -> list:
    """按 id 对齐合并两个对象列表：同 id 逐字段覆盖，新 id 追加，顺序以 base 为准。"""
    by_id = {}
    order = []
    for item in base:
        if isinstance(item, dict) and "id" in item:
            by_id[item["id"]] = deepcopy(item)
            order.append(item["id"])
    # 参数段用 参数ID 而非 id
    for item in base:
        if isinstance(item, dict) and "id" not in item and "参数ID" in item:
            by_id[item["参数ID"]] = deepcopy(item)
            order.append(item["参数ID"])

    for item in override:
        if not isinstance(item, dict):
            continue
        key = item.get("id") or item.get("参数ID")
        if key is None:
            continue
        if key in by_id:
            by_id[key] = _deep_merge(by_id[key], item)
        else:
            by_id[key] = deepcopy(item)
            order.append(key)
    return [by_id[k] for k in order]


def list_presets() -> list[str]:
    """列出可用的行业测算预设名（不含扩展名）。"""
    if not COSTMODEL_PRESETS_DIR.exists():
        return []
    return sorted(p.stem for p in COSTMODEL_PRESETS_DIR.glob("*.json"))


def load_costmodel_preset(name: str) -> dict:
    """按名加载行业测算预设。预设名必须显式给出——引擎不设行业缺省值。"""
    if not name:
        raise ValueError(
            "未指定测算预设名。请在 config/测算模型.json 的「预设引用」字段声明，"
            f"可选：{list_presets() or '（assets/presets/测算预设/ 为空）'}"
        )
    path = COSTMODEL_PRESETS_DIR / f"{name}.json"
    if not path.exists():
        raise FileNotFoundError(
            f"测算预设不存在: {path}\n可选：{list_presets() or '（目录为空）'}"
        )
    return json.loads(path.read_text(encoding="utf-8"))


def load_project_config() -> dict:
    path = CONFIG_DIR / "项目配置.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def load_costmodel(preset_name: str | None = None) -> dict:
    """返回合并后的完整测算模型（预设缺省 ← 项目取值覆盖）。"""
    path = CONFIG_DIR / "测算模型.json"
    project_model: dict = {}
    if path.exists():
        project_model = json.loads(path.read_text(encoding="utf-8"))

    name = preset_name or project_model.get("预设引用")
    preset = load_costmodel_preset(name)
    merged = _deep_merge(preset, project_model)
    merged["预设引用"] = name
    return merged


def load_param_labels() -> dict[str, str]:
    """参数ID → 中文标签映射。预设自带的 参数.标签 优先，此表兜底。"""
    path = PRESETS_DIR / "参数标签表.json"
    if not path.exists():
        return {}
    return json.loads(path.read_text(encoding="utf-8"))


def write_runtime_config(preset_name: str | None = None) -> Path:
    """写出 config/运行时配置.json，供 Node 渲染脚本读取。"""
    merged = {
        "项目配置": load_project_config(),
        "测算模型": load_costmodel(preset_name),
    }
    CONFIG_DIR.mkdir(parents=True, exist_ok=True)
    out = CONFIG_DIR / "运行时配置.json"
    out.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    return out


if __name__ == "__main__":
    print("可用测算预设：", list_presets() or "（无）")
    try:
        model = load_costmodel()
        print(f"已加载测算模型：预设={model.get('预设引用')} "
              f"收益品种={len(model.get('收益品种', []))} "
              f"参数={len(model.get('参数', []))}")
    except (ValueError, FileNotFoundError) as e:
        print(f"（未加载测算模型）{e}")
