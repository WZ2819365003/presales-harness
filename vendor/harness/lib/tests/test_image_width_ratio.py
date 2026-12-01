#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图宽缩放档位（C9）：全局 `格式.图宽比例` 与单图 `[IMAGE_ASSET: ... | 宽=x]` 覆盖。

背景见 docs/harness问题清单_2026-09-07.md 5.3——`imageEmbed` 曾把图宽写死为版心宽，
想压页数只能删图。本轮给 `generate_docx.js` 加了一个 [0.3, 1.0] 的全局缩放比例
（默认 1.0，行为与改动前完全一致）和单图覆盖语法。

**不依赖 `.current_project` 指向真实项目**：`dataRoot()`（generate_docx.js）目前只认
harness 根的 `.current_project` 文件，没有环境变量或命令行覆盖入口，且新增这类入口
不在 C9 范围内。这里在 `tmp_path` 建最小项目骨架，测试期间把 `.current_project`
临时指向它，`finally` 里逐字节还原——这是本测试组唯一允许触碰它的地方。
"""
from __future__ import annotations

import json
import os
import re
import subprocess
import zipfile
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
CURRENT_PROJECT = ROOT / ".current_project"

_HAS_PIL = True
try:
    from PIL import Image  # noqa: F401
except ImportError:
    _HAS_PIL = False

pytestmark = pytest.mark.skipif(not _HAS_PIL, reason="需要 Pillow 现场造测试用 png")


def _make_png(path: Path, w: int = 1920, h: int = 1080) -> None:
    """造一张真 16:9 png，像素宽远大于版心像素宽上限，确保缩放由 maxW 决定而非原图尺寸。"""
    Image.new("RGB", (w, h), color=(200, 200, 200)).save(path)


def _build_project(root: Path, ratio: float | None, image_line: str | None = None,
                   floor: float | None = 0.3) -> Path:
    """在 root 下建最小项目骨架：配置/项目配置.json + 草稿/1_测试章.md + 素材库/测试图.png。"""
    (root / "配置").mkdir(parents=True, exist_ok=True)
    (root / "草稿").mkdir(parents=True, exist_ok=True)
    asset_dir = root / "素材库"
    asset_dir.mkdir(parents=True, exist_ok=True)
    _make_png(asset_dir / "测试图.png")

    cfg: dict = {
        "章节": {"1": {"章号": 1, "标题": "测试章", "draft": "1_测试章.md"}},
        "单文件输出名": "测试.docx",
    }
    fmt: dict = {}
    if ratio is not None:
        fmt["图宽比例"] = ratio
    # 图宽下限缺省 1.0（不许缩图）；测缩放档位本身时把下限放到 0.3，测默认行为时传 floor=None
    if floor is not None:
        fmt["图宽下限"] = floor
    if fmt:
        cfg["格式"] = fmt
    (root / "配置" / "项目配置.json").write_text(
        json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")

    line = image_line or "[IMAGE_ASSET: 素材库/测试图.png | 测试图]"
    draft = f"本章用于测试图宽缩放档位。\n\n{line}\n\n图片说明到此结束。\n"
    (root / "草稿" / "1_测试章.md").write_text(draft, encoding="utf-8")
    return root


def _run_generate(project_dir: Path, stage_dir: Path) -> subprocess.CompletedProcess:
    """临时把 .current_project 指向 project_dir 跑一次生成，finally 里逐字节还原。"""
    stage_dir.mkdir(parents=True, exist_ok=True)
    backup = CURRENT_PROJECT.read_bytes() if CURRENT_PROJECT.exists() else None
    CURRENT_PROJECT.write_text(str(project_dir), encoding="utf-8")
    try:
        env = dict(os.environ, HARNESS_STAGE_DIR=str(stage_dir))
        return subprocess.run(
            ["node", str(SCRIPTS / "generate_docx.js"), "all"],
            capture_output=True, text=True, cwd=ROOT, env=env,
        )
    finally:
        if backup is None:
            CURRENT_PROJECT.unlink(missing_ok=True)
        else:
            CURRENT_PROJECT.write_bytes(backup)


def _extent_cx(docx_path: Path) -> int:
    """读 docx 里第一个 wp:extent 的 cx（图片宽度，EMU）。"""
    xml = zipfile.ZipFile(docx_path).read("word/document.xml").decode("utf-8")
    m = re.search(r'<wp:extent cx="(\d+)" cy="(\d+)"', xml)
    assert m, f"{docx_path} 里没找到图片的 wp:extent，图片可能没嵌入成功"
    return int(m.group(1))


def test_global_ratio_halves_image_width(tmp_path):
    proj_full = _build_project(tmp_path / "full", ratio=1.0)
    r_full = _run_generate(proj_full, tmp_path / "stage_full")
    assert r_full.returncode == 0, r_full.stderr
    cx_full = _extent_cx(tmp_path / "stage_full" / "测试.docx")

    proj_half = _build_project(tmp_path / "half", ratio=0.5)
    r_half = _run_generate(proj_half, tmp_path / "stage_half")
    assert r_half.returncode == 0, r_half.stderr
    cx_half = _extent_cx(tmp_path / "stage_half" / "测试.docx")

    ratio = cx_half / cx_full
    assert 0.45 <= ratio <= 0.55, f"图宽比例=0.5 应让宽度≈全局默认的一半，实测比例 {ratio:.3f}"


def test_per_image_override_beats_global_ratio(tmp_path):
    proj_full = _build_project(tmp_path / "full2", ratio=1.0)
    r_full = _run_generate(proj_full, tmp_path / "stage_full2")
    assert r_full.returncode == 0, r_full.stderr
    cx_full = _extent_cx(tmp_path / "stage_full2" / "测试.docx")

    proj_override = _build_project(
        tmp_path / "override", ratio=1.0,
        image_line="[IMAGE_ASSET: 素材库/测试图.png | 测试图 | 宽=0.6]",
    )
    r_override = _run_generate(proj_override, tmp_path / "stage_override")
    assert r_override.returncode == 0, r_override.stderr
    cx_override = _extent_cx(tmp_path / "stage_override" / "测试.docx")

    ratio = cx_override / cx_full
    assert 0.55 <= ratio <= 0.65, (
        f"单图 宽=0.6 应覆盖全局 1.0，让宽度≈全局的 0.6 倍，实测比例 {ratio:.3f}")


def test_legacy_image_asset_without_third_segment_still_works(tmp_path):
    """向后兼容：旧写法（无第三段）行为不变——回归防线，防止分段解析改坏旧语法。"""
    proj = _build_project(tmp_path / "legacy", ratio=None,
                           image_line="[IMAGE_ASSET: 素材库/测试图.png | 老式图名]")
    r = _run_generate(proj, tmp_path / "stage_legacy")
    assert r.returncode == 0, r.stderr
    xml = zipfile.ZipFile(tmp_path / "stage_legacy" / "测试.docx").read(
        "word/document.xml").decode("utf-8")
    assert "老式图名" in xml


def test_out_of_range_global_ratio_is_rejected(tmp_path):
    proj = _build_project(tmp_path / "bad", ratio=1.5)
    r = _run_generate(proj, tmp_path / "stage_bad")
    assert r.returncode == 2, f"越界的 格式.图宽比例 应返回码 2，实际 {r.returncode}：{r.stderr}"
    assert "图宽比例" in r.stderr


def test_current_project_is_restored_byte_for_byte(tmp_path):
    """本测试组唯一允许改 .current_project 的地方——必须逐字节还原，不能泄漏到其他测试。"""
    before = CURRENT_PROJECT.read_bytes() if CURRENT_PROJECT.exists() else None
    proj = _build_project(tmp_path / "restore_check", ratio=1.0)
    _run_generate(proj, tmp_path / "stage_restore")
    after = CURRENT_PROJECT.read_bytes() if CURRENT_PROJECT.exists() else None
    assert before == after, ".current_project 未被逐字节还原"


def test_default_floor_keeps_images_full_width(tmp_path):
    """图宽下限缺省 1.0：单图写了 宽=0.6 也照样满版宽——不许为压页数缩图（2026-10-21 用户要求）。"""
    proj_full = _build_project(tmp_path / "full3", ratio=None, floor=None)
    r_full = _run_generate(proj_full, tmp_path / "stage_full3")
    assert r_full.returncode == 0, r_full.stderr
    cx_full = _extent_cx(tmp_path / "stage_full3" / "测试.docx")

    proj_small = _build_project(
        tmp_path / "small3", ratio=None, floor=None,
        image_line="[IMAGE_ASSET: 素材库/测试图.png | 测试图 | 宽=0.6]")
    r_small = _run_generate(proj_small, tmp_path / "stage_small3")
    assert r_small.returncode == 0, r_small.stderr
    assert _extent_cx(tmp_path / "stage_small3" / "测试.docx") == cx_full
