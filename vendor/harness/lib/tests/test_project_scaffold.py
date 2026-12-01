#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""A2 脚手架与开工预检回归。

本文件**不读也不写 `.current_project`**：项目一律建在 `tmp_path`，
doctor 一律带 `--project` 调用。测试与活动项目绑死正是 C1 要修的病，
新加的测试不能再添一例。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import project_schema as S  # noqa: E402


def _new(tmp: Path, name="某港区测试项目", type_="决策型", chapters=None) -> Path:
    args = [sys.executable, str(SCRIPTS / "new_project.py"), name,
            "--type", type_, "--projects-dir", str(tmp), "--no-date"]
    if chapters:
        args += ["--chapters", chapters]
    p = subprocess.run(args, capture_output=True, text=True)
    assert p.returncode == 0, p.stdout + p.stderr
    return tmp / name


def _doctor(project: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "harness_doctor.py"), "--project", str(project)],
        capture_output=True, text=True)


def _cfg_path(project: Path) -> Path:
    return project / "配置" / "项目配置.json"


def _edit(project: Path, fn):
    p = _cfg_path(project)
    d = json.loads(p.read_text(encoding="utf-8"))
    fn(d)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")


# ── 脚手架 ──────────────────────────────────────────────────────────────────
def test_new_project_builds_eight_dirs_and_four_configs(tmp_path):
    proj = _new(tmp_path)
    for d in S.DIRS:
        assert (proj / d).is_dir(), f"缺目录 {d}"
    for f in S.CONFIG_FILES:
        assert (proj / "配置" / f).exists(), f"缺配置 {f}"


def test_new_project_refuses_overwrite(tmp_path):
    _new(tmp_path)
    p = subprocess.run(
        [sys.executable, str(SCRIPTS / "new_project.py"), "某港区测试项目",
         "--type", "决策型", "--projects-dir", str(tmp_path), "--no-date"],
        capture_output=True, text=True)
    assert p.returncode == 2
    assert "拒绝覆盖" in p.stdout


def test_new_project_does_not_touch_current_project(tmp_path):
    """默认不写 `.current_project`——建项目不该悄悄换掉别人正在写的项目。"""
    cp = ROOT / ".current_project"
    before = cp.read_text(encoding="utf-8") if cp.exists() else None
    _new(tmp_path)
    after = cp.read_text(encoding="utf-8") if cp.exists() else None
    assert before == after


def test_required_fields_written_by_scaffold(tmp_path):
    cfg = json.loads(_cfg_path(_new(tmp_path)).read_text(encoding="utf-8"))
    for f in S.必填字段:
        assert f in cfg, f"骨架漏了必填字段 {f}"
    assert isinstance(cfg["测算章"]["启用"], bool)
    assert set(S.章节键) <= set(cfg["章节"]["01"])


def test_scaffold_notes_cover_required_fields(tmp_path):
    """必填字段都要带取值口径——「照着旧项目抄」正是因为没有口径可查。"""
    cfg = json.loads(_cfg_path(_new(tmp_path)).read_text(encoding="utf-8"))
    for f in S.必填字段:
        assert cfg["_说明"].get(f), f"{f} 缺 _说明 口径"


def test_data_source_skeleton_has_declared_lists(tmp_path):
    d = json.loads((_new(tmp_path) / "配置" / "数据来源.json").read_text(encoding="utf-8"))
    assert d["事实型章节"] == []
    assert d["登记"] == []


def test_implementation_type_requires_explicit_chapters(tmp_path):
    """实施型按系统分层组织，没有通用骨架——脚手架不许猜。"""
    p = subprocess.run(
        [sys.executable, str(SCRIPTS / "new_project.py"), "实施型项目",
         "--type", "实施型", "--projects-dir", str(tmp_path), "--no-date"],
        capture_output=True, text=True)
    assert p.returncode == 2
    assert "--chapters" in p.stdout


def test_implementation_type_with_chapters(tmp_path):
    proj = _new(tmp_path, name="实施型项目", type_="实施型",
                chapters="概述,现状分析,总体设计,试点验证")
    cfg = json.loads(_cfg_path(proj).read_text(encoding="utf-8"))
    assert len(cfg["章节"]) == 4
    assert cfg["章节"]["03"]["中文编号"] == "三"
    assert cfg["章节"]["03"]["draft"] == "03_总体设计.md"
    # 实施型可无测算章（某市终稿即无）
    assert cfg["测算章"]["启用"] is False
    assert _doctor(proj).returncode == 0


# ── 预检 ────────────────────────────────────────────────────────────────────
def test_fresh_project_is_all_green(tmp_path):
    r = _doctor(_new(tmp_path))
    assert r.returncode == 0, r.stdout
    assert "全绿" in r.stdout


@pytest.mark.parametrize("field", S.必填字段)
def test_missing_required_field_blocks_and_names_it(tmp_path, field):
    proj = _new(tmp_path)
    _edit(proj, lambda d: d.pop(field))
    r = _doctor(proj)
    assert r.returncode == 2, f"删掉必填字段 {field} 后 doctor 仍未返 2\n{r.stdout}"
    assert field in r.stdout, f"输出里没点名字段 {field}\n{r.stdout}"


def test_unknown_framework_tier_blocks(tmp_path):
    """`框架类型` 写成不存在的档 → check_granularity 会静默回落决策型下限。"""
    proj = _new(tmp_path)
    _edit(proj, lambda d: d.__setitem__("框架类型", "随手型报告"))
    r = _doctor(proj)
    assert r.returncode == 2
    assert "框架类型" in r.stdout
    assert all(t in r.stdout for t in S.框架档位())


def test_costing_flag_must_be_bool(tmp_path):
    proj = _new(tmp_path)
    _edit(proj, lambda d: d["测算章"].__setitem__("启用", "true"))
    r = _doctor(proj)
    assert r.returncode == 2
    assert "测算章.启用" in r.stdout


def test_missing_dir_blocks(tmp_path):
    proj = _new(tmp_path)
    (proj / "素材库").rmdir()
    r = _doctor(proj)
    assert r.returncode == 2
    assert "素材库" in r.stdout


def test_chapter_entry_missing_draft_blocks(tmp_path):
    proj = _new(tmp_path)
    _edit(proj, lambda d: d["章节"]["02"].pop("draft"))
    r = _doctor(proj)
    assert r.returncode == 2
    assert "draft" in r.stdout


def test_broken_json_is_execution_error(tmp_path):
    """配置写坏一个逗号必须是 2（执行错误），不能降级成提示——闸协议第一节。"""
    proj = _new(tmp_path)
    _cfg_path(proj).write_text("{ 坏的", encoding="utf-8")
    r = _doctor(proj)
    assert r.returncode == 2
    assert "解析失败" in r.stdout


def test_fact_registry_without_evidence_blocks(tmp_path):
    """判据与 check_fact_safety._registry 同源：缺证据字段那边直接返 2。"""
    proj = _new(tmp_path)
    p = proj / "配置" / "数据来源.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["登记"] = [{"id": "F-001", "规范文本": "1600万标箱", "类别": "外部事实", "证据": {}}]
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    r = _doctor(proj)
    assert r.returncode == 2
    assert "出处" in r.stdout


def test_weight_table_light_tier_needs_source_id(tmp_path):
    """从简档缺 来源意见ID：check_granularity 会返 2，预检要提前报。"""
    proj = _new(tmp_path)
    p = proj / "配置" / "分量表.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["从简"] = ["某小节"]
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    r = _doctor(proj)
    assert r.returncode == 2
    assert "来源意见ID" in r.stdout


def test_glossary_wrong_shape_warns(tmp_path):
    """{规范词: [别名]} 的扁平表会让阻断级术语闸静默不跑（某港区项目实测）。"""
    proj = _new(tmp_path)
    p = proj / "配置" / "术语表.json"
    p.write_text(json.dumps({"虚拟电厂": ["VPP"]}, ensure_ascii=False), encoding="utf-8")
    r = _doctor(proj)
    assert r.returncode == 1
    assert "统一术语" in r.stdout


def test_json_output_is_machine_readable(tmp_path):
    proj = _new(tmp_path)
    r = subprocess.run([sys.executable, str(SCRIPTS / "harness_doctor.py"),
                        "--project", str(proj), "--json"], capture_output=True, text=True)
    rows = json.loads(r.stdout)
    assert all({"level", "code", "message"} == set(x) for x in rows)
    assert not [x for x in rows if x["level"] in ("ERROR", "WARN")]
