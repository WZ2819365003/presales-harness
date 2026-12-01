#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_draft_sync 差异归因回归（工作包 C8）。

实测背景（2026-09-07 某临港园区物流园区能源项目）：草稿写了 `# 章标题`（一级标题，
非 `##`）。章标题本应只由 `项目配置.json` 的 章节.标题 派生，但 generate_docx.js
的标题解析把 `hashes <= 2` 一并当二级标题处理，`# 项目概述` 被渲染成一个多余的
Heading2 节，与章标题重复。draft_titles() 只收 `##` 起的行，于是这类多余节只出现
在「仅交付件有」一侧，旧版闸文案把它误判成「用户手工新增，须回写草稿」。

本测试覆盖两条修复：
1. 静态预检——草稿含 `# ` 一级标题时直接阻断（不必等到与交付件比对）。
2. 差异归因——「仅交付件有」的标题若命中 项目配置.json 的章标题集合，
   归因改为「即各章标题」，而不是「用户手工新增」。

两个用例都通过 sys.argv 显式传目录/文件，不依赖 `.current_project`。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "lib" / "scripts" / "check_draft_sync.py"

docx = pytest.importorskip("docx")


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPT), *args],
        capture_output=True, text=True,
    )


def _write_config(project: Path, chapters: dict) -> None:
    cfg_dir = project / "配置"
    cfg_dir.mkdir(parents=True, exist_ok=True)
    (cfg_dir / "项目配置.json").write_text(
        json.dumps({"章节": chapters}, ensure_ascii=False, indent=2), encoding="utf-8",
    )


# ── 场景一：草稿含一级标题 → 静态预检直接阻断 ──────────────────────────────
def test_h1_title_in_draft_blocks_before_comparison(tmp_path: Path):
    project = tmp_path / "proj"
    draft = project / "草稿"
    draft.mkdir(parents=True)
    (draft / "01_项目概述.md").write_text(
        "# 项目概述\n\n本节介绍项目背景与建设意义。\n", encoding="utf-8",
    )
    # 配置与交付件都不需要真实存在——预检先于一切比对触发。
    result = _run(str(draft), str(tmp_path / "不存在.docx"))

    assert result.returncode == 2, result.stdout + result.stderr
    assert "草稿含一级标题·章标题由配置派生" in result.stdout
    assert "01_项目概述.md:1" in result.stdout


# ── 场景二：交付件多出的节命中章标题集合 → 归因为"各章标题"而非"用户手工新增" ──
def test_docx_extra_matching_chapter_titles_not_blamed_on_user(tmp_path: Path):
    project = tmp_path / "proj"
    draft = project / "草稿"
    draft.mkdir(parents=True)
    # 草稿只有一个二级节「背景」，不含任何一级标题（不触发静态预检）。
    (draft / "01_项目概述.md").write_text(
        "## 背景\n\n本节介绍项目背景。这是一段用于逐章抽样比对的正文，"
        "字数需要达到闸的采样门槛，包含足够多的汉字用于抽样校验通过同步闸的判断标准。\n",
        encoding="utf-8",
    )
    _write_config(project, {"01": {"章号": 1, "中文编号": "一", "标题": "项目概述"}})

    # docx：Heading1「一、项目概述」（章标题，配置派生，lv=1 不进 docx_titles 比对）+
    # Heading2「1.1 项目概述」（模拟 generate_docx.js 把草稿里 `# 项目概述` 的
    # hashes<=2 当二级标题重复渲染出来的多余节）+ Heading2「1.2 背景」（与草稿对应的真实节），
    # 并附上与草稿一致的长正文，避免触发逐章抽样闸的"正文缺失"分支。
    from docx import Document

    doc = Document()
    doc.add_heading("一、项目概述", level=1)
    doc.add_heading("1.1 项目概述", level=2)
    doc.add_heading("1.2 背景", level=2)
    doc.add_paragraph(
        "本节介绍项目背景。这是一段用于逐章抽样比对的正文，"
        "字数需要达到闸的采样门槛，包含足够多的汉字用于抽样校验通过同步闸的判断标准。"
    )
    dx = tmp_path / "交付件.docx"
    doc.save(dx)

    result = _run(str(draft), str(dx))

    assert "各章标题" in result.stdout, result.stdout
    # 归因文案里允许出现"不是用户手工新增"（这正是修复要的措辞），
    # 但不能出现旧版"仅交付件有、草稿无……用户手工新增，须回写草稿"那一整块指控。
    assert "仅交付件有、草稿无" not in result.stdout, result.stdout
    assert "用户手工新增，须回写草稿" not in result.stdout, result.stdout
