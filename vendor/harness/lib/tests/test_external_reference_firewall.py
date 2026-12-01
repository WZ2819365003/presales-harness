#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""外部参考件防火墙回归（C5）。

`check_case_reference` 原本只认 `assets/案例资源库/index.json` 里入库的案例。
实战里作者常拿一份没入库的外部文件（客户给的同类项目建议书）当格式参照物，
写进 `项目配置.json` 的自定义字段 `外部参考件`——但闸看不见它，它的客户名称、
投资额、政策事实有没有漏进本项目草稿，完全没有机器检查。

本测试验三件事：
  1. 登记齐 `文件`/`参照`/`说明` 且草稿未泄漏 → 通过。
  2. 参考件里的候选串（政策文件名 / 引用语气数值）逐字漏进草稿 → 提示级命中。
  3. 把该候选串登记进 `数据来源.json`（类别「外部事实」）→ 放行（豁免）。
  4. `外部参考件` 缺 `文件` 字段 → 阻断。

不依赖 `.current_project`：每个用例在 `tmp_path` 下现建一个独立项目，
通过 `check_case_reference.py --project <路径>` 传入，不改全局活动项目指针。
参考件用 python-docx 现场生成的小文件，不加载真实的 9MB 龙华建议书。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from docx import Document

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_case_reference as C  # noqa: E402


# ─── 小型 docx 参考件：一个政策文件名 + 一句引用语气的投资数值 ────────────────
def _build_reference_docx(path: Path) -> None:
    doc = Document()
    doc.add_paragraph("本项目组织形式参照《数据中心建设管理办法》执行。")
    doc.add_paragraph("该参考项目投资约12.5亿元，分三期建设完成。")
    doc.save(path)


def _make_project(tmp_path: Path, *, leak_in_draft: bool = True,
                  register_exempt: bool = False, drop_file_field: bool = False,
                  bad_file_path: bool = False) -> Path:
    proj = tmp_path / "proj"
    (proj / "配置").mkdir(parents=True)
    (proj / "草稿").mkdir(parents=True)
    (proj / "输入").mkdir(parents=True)

    ref_docx = proj / "输入" / "参考件.docx"
    _build_reference_docx(ref_docx)

    ext_ref: dict = {"参照": ["章节骨架"], "说明": "测试外部参考件，格式参照用"}
    if bad_file_path:
        ext_ref["文件"] = "输入/不存在的文件.docx"
    elif not drop_file_field:
        ext_ref["文件"] = "输入/参考件.docx"

    cfg = {"外部参考件": [ext_ref]}
    (proj / "配置" / "项目配置.json").write_text(
        json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")

    draft = "## 一、投资概算\n\n"
    if leak_in_draft:
        draft += "本项目预计总投资约12.5亿元，分三期实施完成。\n"
    else:
        draft += "本项目投资规模以最终测算为准，暂不给出示意数字。\n"
    (proj / "草稿" / "01_test.md").write_text(draft, encoding="utf-8")

    if register_exempt:
        src = {"登记": [
            {"id": "F-T1", "规范文本": "约12.5亿元", "类别": "外部事实",
             "证据": {"出处": "测试来源，视同已核实的同一公开事实"}},
        ]}
        (proj / "配置" / "数据来源.json").write_text(
            json.dumps(src, ensure_ascii=False, indent=1), encoding="utf-8")

    return proj


def _run(proj: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "check_case_reference.py"), "--project", str(proj)],
        capture_output=True, text=True)


# ── 单元级：候选抽取直接复用 check_fact_safety 的三个正则 ───────────────────
def test_docx_candidates_reuses_fact_safety_regexes(tmp_path):
    ref = tmp_path / "参考件.docx"
    _build_reference_docx(ref)
    cands = C._docx_candidates(ref)
    kinds_txt = {(k, t) for k, t in cands}
    assert ("政策文件", "《数据中心建设管理办法》") in kinds_txt
    assert any(k == "引用数据" and "12.5" in t for k, t in kinds_txt)


# ── CLI 级：登记完整性 + 事实防火墙 ──────────────────────────────────────────
def test_registered_and_no_leak_passes(tmp_path):
    proj = _make_project(tmp_path, leak_in_draft=False)
    r = _run(proj)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "外部参考件" in r.stdout


def test_leak_into_draft_is_flagged(tmp_path):
    proj = _make_project(tmp_path, leak_in_draft=True, register_exempt=False)
    r = _run(proj)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "外部参考件事实疑似泄入" in r.stdout
    assert "参考件.docx" in r.stdout
    assert "01_test.md" in r.stdout


def test_leak_exempted_when_registered_as_external_fact(tmp_path):
    proj = _make_project(tmp_path, leak_in_draft=True, register_exempt=True)
    r = _run(proj)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "外部参考件事实疑似泄入" not in r.stdout


def test_missing_file_field_blocks(tmp_path):
    proj = _make_project(tmp_path, drop_file_field=True)
    r = _run(proj)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "外部参考件登记不全" in r.stdout


def test_nonexistent_file_blocks(tmp_path):
    proj = _make_project(tmp_path, bad_file_path=True)
    r = _run(proj)
    assert r.returncode == 2, r.stdout + r.stderr
    assert "外部参考件登记不全" in r.stdout


def test_no_external_references_is_a_noop(tmp_path):
    proj = tmp_path / "proj2"
    (proj / "配置").mkdir(parents=True)
    (proj / "草稿").mkdir(parents=True)
    (proj / "配置" / "项目配置.json").write_text(
        json.dumps({"报告标题": "无外部参考件测试项目"}, ensure_ascii=False), encoding="utf-8")
    (proj / "草稿" / "01_test.md").write_text("## 节\n\n正文。\n", encoding="utf-8")
    r = _run(proj)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "未登记外部参考件" in r.stdout
