#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配图引擎回归：单一真源、provider 抽象、回填幂等。

本文件**不读也不写 `.current_project`**——`gen_image` 的项目根由草稿路径反推，
测试因此可以在 tmp_path 里自建项目，与当前活动项目互不干扰（问题清单 3.1）。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import gen_image as G  # noqa: E402

# 合格描述：≥60 汉字，含元素/布局/突出项（图像资产契约 第一节）
DESC_OK = ("企业商务风格四层架构图，自下而上排列，每层左侧深蓝实心色块写层名，"
           "层内横排等宽浅蓝渐变卡片并各配单色线性图标，依次为设备层、采集层、"
           "平台层与应用层，其中平台层两张卡片用暖橙描边突出")
DESC_OK2 = ("企业商务风格三期时间轴路线图，中部一条中蓝粗横轴上等距三个节点，"
            "各节点上方深蓝色块写期次与时间，下方浅蓝卡片分行写该期建设内容，"
            "轴线最左端一个暖橙菱形标注关键路径")
DESC_THIN = "架构图，画一下总体架构"          # 11 汉字，远低于 60


def make_project(tmp_path: Path, drafts: dict[str, str], ai: dict | None = None,
                 chapters: dict | None = None) -> Path:
    root = tmp_path / "20260907_测试项目"
    (root / "配置").mkdir(parents=True)
    (root / "草稿").mkdir()
    (root / "素材库" / "AI生图").mkdir(parents=True)
    cfg: dict = {"报告标题": "测试方案"}
    if ai is not None:
        cfg["AI生图"] = ai
    if chapters is not None:
        cfg["章节"] = chapters
    (root / "配置" / "项目配置.json").write_text(
        json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    for name, text in drafts.items():
        (root / "草稿" / name).write_text(text, encoding="utf-8")
    return root


def run(root: Path, *args: str) -> int:
    return G.main([*args, "--draft", str(root / "草稿")])


def png(root: Path, name: str) -> Path:
    p = root / "素材库" / "AI生图" / name
    p.write_bytes(b"\x89PNG\r\n\x1a\n fake")
    return p


# ── provider=none：只列清单、退出 0，占位是合法终态 ─────────────────────────
def test_provider_none_lists_and_exits_zero(tmp_path, capsys):
    root = make_project(tmp_path, {"01_概述.md": f"正文一段。\n\n[IMAGE: {DESC_OK} | 总体架构]\n"})
    assert run(root) == 0
    out = capsys.readouterr().out
    assert "provider=none" in out
    assert "总体架构" in out and "fig1_1.png" in out


def test_provider_none_with_go_still_exits_zero(tmp_path, capsys):
    """两个真后端都不可用是常态，`--go` 在 none 下必须是无害的说明，不是报错。"""
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_OK} | 总体架构]\n"},
                        ai={"provider": "none", "启用": True})
    assert run(root, "--go") == 0
    assert "占位框是合法终态" in capsys.readouterr().out


def test_switch_off_blocks_go_on_real_provider(tmp_path):
    """provider 是真后端但开关没开 → 返 2，且一次引擎都不调（花额度操作要显式开闸）。"""
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_OK} | 总体架构]\n"},
                        ai={"provider": "codex", "启用": False})
    assert run(root, "--go") == 2
    assert not list((root / "素材库" / "AI生图").iterdir())


def test_provider_read_from_config(tmp_path):
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_OK} | 总体架构]\n"},
                        ai={"provider": "minirouter", "启用": True})
    assert G.ai_settings(G.load_config(root))["provider"] == "minirouter"
    # 未配置 AI生图 段时缺省 none——不配置就等于没引擎，不该猜一个后端出来
    root2 = make_project(tmp_path / "b", {"01_概述.md": "x\n"})
    assert G.ai_settings(G.load_config(root2))["provider"] == "none"


def test_real_provider_failure_returns_2(tmp_path, monkeypatch, capsys):
    """引擎失败要返 2 并说明是哪张——不能静默当成"没图"混过去。"""
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_OK} | 总体架构]\n"},
                        ai={"provider": "codex", "启用": True})

    def boom(prompt, out, st):
        raise RuntimeError("找不到 codex 二进制")

    monkeypatch.setitem(G.PROVIDERS, "codex", boom)
    assert run(root, "--go") == 2
    assert "fig1_1.png" in capsys.readouterr().out


# ── 编号：章序号_图序，与 generate_docx 的图注编号同源 ──────────────────────
def test_chapter_from_config_then_filename(tmp_path):
    root = make_project(
        tmp_path,
        {"a_概述.md": f"[IMAGE: {DESC_OK} | 甲]\n", "07_安排.md": f"[IMAGE: {DESC_OK2} | 乙]\n"},
        chapters={"01": {"章号": 3, "draft": "a_概述.md"}})
    cfg = G.load_config(root)
    figs = G.scan(root / "草稿" / "a_概述.md", cfg)
    assert figs[0].文件名 == "fig3_1.png"          # 配置里的章号优先
    figs = G.scan(root / "草稿" / "07_安排.md", cfg)
    assert figs[0].文件名 == "fig7_1.png"          # 无登记时取文件名前导数字


def test_index_counts_already_applied_assets(tmp_path):
    """序号要把已回填的 [IMAGE_ASSET:] 一起数——否则回填一半，剩下的号就会漂移。"""
    root = make_project(tmp_path, {"02_现状.md":
                                   "[IMAGE_ASSET: 素材库/AI生图/fig2_1.png | 甲]\n\n"
                                   f"[IMAGE: {DESC_OK} | 乙]\n"})
    figs = G.scan(root / "草稿" / "02_现状.md", G.load_config(root))
    assert [f.序 for f in figs] == [1, 2]
    assert figs[1].文件名 == "fig2_2.png"


# ── --apply：有 png 才改，无 png 不动，重复跑不重复改 ───────────────────────
def test_apply_rewrites_only_when_png_exists(tmp_path):
    root = make_project(tmp_path, {"04_方案.md":
                                   f"[IMAGE: {DESC_OK} | 甲]\n\n段落。\n\n[IMAGE: {DESC_OK2} | 乙]\n"})
    png(root, "fig4_1.png")                       # 只给第一张出图
    assert run(root, "--apply") == 0
    text = (root / "草稿" / "04_方案.md").read_text(encoding="utf-8")
    assert "[IMAGE_ASSET: 素材库/AI生图/fig4_1.png | 甲]" in text
    assert "[IMAGE: " in text and "| 乙]" in text  # 缺图的占位原样保留
    assert "fig4_2.png" not in text


def test_apply_is_idempotent(tmp_path):
    root = make_project(tmp_path, {"04_方案.md":
                                   f"[IMAGE: {DESC_OK} | 甲]\n\n段落。\n\n[IMAGE: {DESC_OK2} | 乙]\n"})
    png(root, "fig4_1.png")
    draft = root / "草稿" / "04_方案.md"
    run(root, "--apply")
    once = draft.read_text(encoding="utf-8")
    run(root, "--apply")
    run(root, "--apply")
    assert draft.read_text(encoding="utf-8") == once
    assert once.count("[IMAGE_ASSET:") == 1


def test_apply_second_png_keeps_first_number(tmp_path):
    """先回填第一张、后补第二张：第二张仍是 fig4_2，不因前一张已变形而重排。"""
    root = make_project(tmp_path, {"04_方案.md":
                                   f"[IMAGE: {DESC_OK} | 甲]\n\n[IMAGE: {DESC_OK2} | 乙]\n"})
    png(root, "fig4_1.png")
    run(root, "--apply")
    png(root, "fig4_2.png")
    run(root, "--apply")
    text = (root / "草稿" / "04_方案.md").read_text(encoding="utf-8")
    assert "fig4_1.png | 甲" in text and "fig4_2.png | 乙" in text
    assert "[IMAGE: " not in text


def test_apply_without_png_does_not_touch_file(tmp_path):
    root = make_project(tmp_path, {"04_方案.md": f"[IMAGE: {DESC_OK} | 甲]\n"})
    draft = root / "草稿" / "04_方案.md"
    before = draft.read_text(encoding="utf-8")
    assert run(root, "--apply") == 0
    assert draft.read_text(encoding="utf-8") == before


# ── 描述过短：清单里标出；--strict-desc 才返 1 ──────────────────────────────
def test_thin_description_flagged_in_listing(tmp_path, capsys):
    root = make_project(tmp_path, {"01_概述.md":
                                   f"[IMAGE: {DESC_THIN} | 甲]\n\n[IMAGE: {DESC_OK} | 乙]\n"})
    assert run(root) == 0                          # 清单本身不阻断
    out = capsys.readouterr().out
    assert "描述过短" in out
    assert out.count("描述过短") >= 1 and "待生成" in out


def test_thin_description_strict_returns_1(tmp_path):
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_THIN} | 甲]\n"})
    assert run(root, "--strict-desc") == 1


def test_long_description_strict_passes(tmp_path):
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_OK} | 甲]\n"})
    assert run(root, "--strict-desc") == 0


def test_json_listing_shape(tmp_path, capsys):
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_OK} | 甲]\n"})
    assert run(root, "--json") == 0
    data = json.loads(capsys.readouterr().out)
    assert data["provider"] == "none"
    row = data["图"][0]
    assert row["文件名"] == "fig1_1.png" and row["图名"] == "甲"
    assert row["描述汉字数"] >= G.MIN_DESC_ZH and row["已回填"] is False


# ── 提示词：尾缀由脚本拼，描述里不必重复写 ─────────────────────────────────
def test_prompt_appends_common_tail_from_paradigm():
    p = G.build_prompt("企业商务风格四层架构图", None)
    assert "16:9" in p and "版式必须饱满" in p and "#1F4E79" in p
    assert p.startswith("企业商务风格四层架构图。")


def test_data_chart_gets_axis_clause_not_layout_clause():
    """范式三（数据分析图）的硬要求是刻度与单位，不是色块几何。"""
    p = G.build_prompt("横向条形图，六项按金额降序", "数据图")
    assert "坐标轴" in p and "版式必须饱满" not in p


def test_paradigm_file_is_the_source_of_the_tail():
    law, layout, warn = G.suffix_parts()
    assert not warn, f"通用尾缀已从 生图范式.md 掉线，回落到脚本副本：{warn}"
    assert "图中不加标题" in law and "90%" in layout


def test_codex_instruction_leads_with_no_code_drawing_and_ends_with_abs_path(tmp_path):
    out = tmp_path / "素材库" / "AI生图" / "fig1_1.png"
    ins = G._codex_prompt("某张图的描述", out)
    assert ins.startswith("必须调用 image_gen 工具生成图片")
    assert "严禁编写任何" in ins.split("\n")[0]
    assert str(out) in ins and ins.rstrip().endswith("不要另存别处、不要改名。")


def test_type_prefix_is_optional(tmp_path):
    """现有草稿都不写类型前缀，写了也要能解析——两种都不能崩。"""
    root = make_project(tmp_path, {"01_概述.md":
                                   f"[IMAGE: 数据图。{DESC_OK} | 甲]\n\n[IMAGE: {DESC_OK2} | 乙]\n"})
    figs = G.scan(root / "草稿" / "01_概述.md", G.load_config(root))
    assert figs[0].类型 == "数据图" and figs[0].描述.startswith("企业商务风格")
    assert figs[1].类型 is None


def test_minirouter_requires_env_key(tmp_path, monkeypatch):
    """密钥只从环境读，不落盘；没有就报错，不去翻文件。"""
    monkeypatch.delenv("MINIROUTER_API_KEY", raising=False)
    with pytest.raises(RuntimeError, match="MINIROUTER_API_KEY"):
        G.gen_minirouter("p", tmp_path / "x.png", G.ai_settings({}))


# ── 范式五·实物拓扑效果图：自动识别、专用尾缀、落 JPG ─────────────────────
DESC_SCENE = ("等距约30度俯视的三维实景风格城市级系统拓扑效果图。画面下部为三个地铁站地下设备区剖面，"
              "每站一排白色机柜式储变算一体机；中上部为悬浮的半透明云平台，各站汇入青色数据流，"
              "云平台向各站发出橙色指令流；右上部为电网与电力交易中心")


def test_scene_description_resolves_to_effect_type_without_prefix():
    assert G.resolve_type(None, DESC_SCENE) == "效果图"
    assert G.resolve_type(None, DESC_OK) is None
    assert G.resolve_type("数据图", DESC_SCENE) == "数据图"     # 显式前缀优先


def test_scene_prompt_uses_scene_clause_not_flat_layout_or_palette():
    p = G.build_prompt(DESC_SCENE, None)
    assert "三维效果图" in p and "数据流青色" in p
    assert "版式必须饱满" not in p and "#1F4E79" not in p


def test_scene_clause_comes_from_paradigm_file():
    """尾缀真源在 生图范式.md 范式五「效果图尾缀：」一行；抽不到才回落脚本副本。"""
    import re
    assert re.search(r"^效果图尾缀：.+三维效果图", G._paradigm_text(), re.M), "范式五缺「效果图尾缀：」行"
    assert "三维效果图" in G.scene_clause()


def test_scene_figure_file_is_jpg_and_backfills(tmp_path):
    root = make_project(tmp_path, {"01_概述.md": f"[IMAGE: {DESC_SCENE} | 全网效果图]\n"})
    figs = G.scan(root / "草稿" / "01_概述.md", G.load_config(root))
    assert figs[0].文件名 == "fig1_1.jpg"
    (root / "素材库" / "AI生图" / "fig1_1.jpg").write_bytes(b"fake")
    assert run(root, "--apply") == 0
    assert "[IMAGE_ASSET: 素材库/AI生图/fig1_1.jpg | 全网效果图]" in (root / "草稿" / "01_概述.md").read_text(encoding="utf-8")


def test_compress_scene_reencodes_png_bytes_to_jpeg(tmp_path):
    Image = pytest.importorskip("PIL.Image")
    out = tmp_path / "fig1_1.jpg"
    Image.new("RGB", (2400, 1350), (90, 140, 200)).save(out, format="PNG")   # 后端写的是 PNG 字节
    G.compress_scene(out)
    im = Image.open(out)
    assert im.format == "JPEG" and im.width == 1600
