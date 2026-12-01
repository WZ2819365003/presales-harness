#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""回流 `--restructure`（工作包 C2 扩）：吃下"用别的工具整体重写的 docx"。

实测背景（2026-09-07 某港区汇报简版）：用户把简版交给 GPT 大改，章数 5→4、
加了 13 个三级节、嵌了 23 张真图。此前 `docx_to_md.py --apply` 只会打一句
「章数不符」，然后按配置的章序把 docx 的第 N 章硬灌进第 N 个草稿——多出来的章直接丢，
内嵌图一张也落不下来（`_media_map` 只认素材库里已有的图，GPT 生成的当然认不出）。

本测试验两件事：
1. `--apply --restructure`：章节结构以 docx 为准反写配置、三级标题落 `###`、
   内嵌图抽进 `素材库/回流图/` 并落成 `[IMAGE_ASSET:]`、表落成 `[TABLE: 名]` + md 表；
2. **不带 `--restructure` 时行为逐字不变**——回流等价那条闭环断言（test_formula）
   依赖老行为，开关必须是"加了才变"。

用例一律走 `--project`，不碰 `.current_project`（并行改同一棵树时那是最容易互相踩的一格）。
"""
from __future__ import annotations

import base64
import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))

from conftest import build_mini_project  # noqa: E402

docx_mod = pytest.importorskip("docx")

# 1×1 的合法 PNG：python-docx 要能解出尺寸，随手造的字节串不行。
_PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==")

DOCX_TITLES = ["项目背景", "项目必要性", "项目方案", "投资与收益"]


def _make_docx(path: Path, tmp: Path) -> Path:
    """四章、含三级标题、2 张内嵌图、1 张带表注的表——用户版 docx 的最小同形。"""
    from docx import Document
    from docx.shared import Inches

    png = tmp / "图.png"
    png.write_bytes(_PNG)

    doc = Document()
    for i, t in enumerate(DOCX_TITLES, 1):
        doc.add_heading(f"{'一二三四'[i - 1]}、{t}", level=1)
        doc.add_heading(f"{i}.1 {t}总述", level=2)
        doc.add_paragraph(f"这是第{i}章的第一段正文，用于验证正文能原样回流。")
        if i == 3:
            # 三级节 + 图（一张有图注、一张没有——用户版 23 张里只有 8 张带图注）
            doc.add_heading("3.1.1 资源聚合", level=3)
            doc.add_paragraph("三级节的正文，验证 `###` 能落到草稿里。")
            doc.add_picture(str(png), width=Inches(1))
            doc.add_paragraph("图 3-1 资源聚合示意")
            doc.add_heading("3.1.2 精准响应", level=3)
            doc.add_paragraph("第二个三级节的正文。")
            doc.add_picture(str(png), width=Inches(1))
        if i == 4:
            doc.add_paragraph("表 4-1 投资构成")
            t_ = doc.add_table(rows=2, cols=2)
            t_.cell(0, 0).text = "项目"
            t_.cell(0, 1).text = "金额"
            t_.cell(1, 0).text = "光伏"
            t_.cell(1, 1).text = "7000 万元"
    doc.save(path)
    return path


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "docx_to_md.py"), *args],
                          capture_output=True, text=True)


def _cfg(project: Path) -> dict:
    return json.loads((project / "配置" / "项目配置.json").read_text(encoding="utf-8"))


@pytest.fixture
def 五章项目(tmp_path) -> Path:
    return build_mini_project(tmp_path / "projects",
                              章节标题=("章甲", "章乙", "章丙", "章丁", "章戊"))


@pytest.fixture
def 重写件(tmp_path) -> Path:
    return _make_docx(tmp_path / "用别的工具重写.docx", tmp_path)


# ── 一、--apply --restructure ───────────────────────────────────────────────
def test_restructure_rewrites_config_and_lands_assets(五章项目, 重写件):
    r = _run(str(重写件), "--apply", "--restructure", "--project", str(五章项目))
    assert r.returncode == 0, r.stdout + r.stderr

    # ① 配置以 docx 为准：5 章 → 4 章，标题、章号、中文编号、draft/out 全部派生
    cfg = _cfg(五章项目)
    chaps = sorted(cfg["章节"].values(), key=lambda c: c["章号"])
    assert [c["标题"] for c in chaps] == DOCX_TITLES
    assert [c["中文编号"] for c in chaps] == ["一", "二", "三", "四"]
    assert chaps[0]["draft"] == "01_项目背景.md" and chaps[0]["out"] == "01_项目背景.docx"
    # 章节段之外的配置原样保留——反写的是结构，不是整份配置
    assert cfg["单文件输出名"] == "最小项目.docx"

    # ② 旧配置有备份，旧草稿不再留孤儿
    baks = list((五章项目 / "备份").glob("*-回流前配置"))
    assert baks and (baks[0] / "项目配置.json").exists()
    旧配置 = json.loads((baks[0] / "项目配置.json").read_text(encoding="utf-8"))
    assert len(旧配置["章节"]) == 5, "备份里存的应是反写前的五章配置"
    assert not (五章项目 / "草稿" / "05_章戊.md").exists()
    assert {f.name for f in (五章项目 / "草稿").glob("*.md")} == \
        {c["draft"] for c in chaps}

    # ③ 三级标题 / 图位 / 表
    第三章 = (五章项目 / "草稿" / "03_项目方案.md").read_text(encoding="utf-8")
    assert "### 资源聚合" in 第三章 and "### 精准响应" in 第三章
    assert "[IMAGE_ASSET: 素材库/回流图/3_1.png | 资源聚合示意]" in 第三章
    # 没有图注的那张也要落下来，图名兜底派生（留 @@CAP@@ 会原样进草稿）
    assert "[IMAGE_ASSET: 素材库/回流图/3_2.png | 回流图3-2]" in 第三章
    for name in ("3_1.png", "3_2.png"):
        p = 五章项目 / "素材库" / "回流图" / name
        assert p.exists() and p.read_bytes() == _PNG, f"{name} 没落盘或不是原图"
    # 图注行本身不重复落进正文
    assert "图 3-1 资源聚合示意" not in 第三章

    第四章 = (五章项目 / "草稿" / "04_投资与收益.md").read_text(encoding="utf-8")
    assert "[TABLE: 投资构成]" in 第四章
    assert "| 项目 | 金额 |" in 第四章 and "| 光伏 | 7000 万元 |" in 第四章
    assert "表 4-1 投资构成" not in 第四章

    # ④ 结构变化报告
    assert "结构变化报告" in r.stdout
    for 行 in ("章", "三级节", "图", "表"):
        assert 行 in r.stdout
    assert "-1" in r.stdout and "+2" in r.stdout      # 章 5→4、三级节 0→2


def test_diff_restructure_writes_nothing(五章项目, 重写件):
    """干跑：只出结构变化报告，配置、草稿、素材一个都不动。"""
    before = {p: p.read_bytes() for p in 五章项目.rglob("*") if p.is_file()}
    r = _run(str(重写件), "--diff", "--restructure", "--project", str(五章项目))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "结构变化报告" in r.stdout and "（--diff 模式，未写入）" in r.stdout
    after = {p: p.read_bytes() for p in 五章项目.rglob("*") if p.is_file()}
    assert after == before, "干跑写了东西"
    assert not (五章项目 / "素材库" / "回流图").exists()


# ── 二、不带 --restructure：行为不变 ───────────────────────────────────────
def test_without_flag_behaviour_is_unchanged(五章项目, 重写件):
    r = _run(str(重写件), "--diff", "--project", str(五章项目))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "章数不符：配置 5 章、docx 解析出 4 章" in r.stdout
    assert "结构变化报告" not in r.stdout
    # 配置纹丝不动
    assert [c["标题"] for c in sorted(_cfg(五章项目)["章节"].values(),
                                     key=lambda c: c["章号"])] == \
        ["章甲", "章乙", "章丙", "章丁", "章戊"]


def test_without_flag_keeps_old_image_and_table_behaviour(五章项目, 重写件):
    """老行为：认不出来源的图写「未匹配.png」，无表注的表不落 `[TABLE:]` 标记。"""
    import _paths
    import docx_to_md as D
    orig = _paths.DATA_ROOT
    try:
        _paths.DATA_ROOT = 五章项目
        D._formula_names.cache_clear()
        chapters, meta = D.convert(重写件)
        本文 = "\n".join(chapters[3])
        assert "[IMAGE_ASSET: 素材库/AI生图/未匹配.png |" in 本文
        assert "回流图" not in 本文
        assert meta["章标题"] == DOCX_TITLES     # 元数据照样收集，不写盘就没有副作用
    finally:
        _paths.DATA_ROOT = orig
        D._formula_names.cache_clear()
