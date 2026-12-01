#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""页数预算闸（C7）回归。

三条硬性场景，全部来自任务书本身给的实测锚点（2026-09-07 某港区完整版：
15 图 7 表 11,900 字 = 34 页，10 页目标）：

- 项目配置未设 `篇幅口径.目标页数`：闸不判，恒 0（页数是模糊偏好，不强制填）。
- 15 图 7 表 11,900 字、目标 10 页：预计页数远超目标 1.3 倍，exit 1，且措辞
  必须命中"加页"（doctrine：默认建议加页、不建议删图，见
  `docs/用户改稿复盘_2026-09-07_某港区简版.md` 4.4 节 / `报告框架与颗粒度.md` 五）。
- 同一份草稿、目标改成 40 页：不超支，exit 0。

另补两条不在任务书硬性要求内、但覆盖了脚本另一半职责的用例：
`--outline` 大纲期估算、以及"配图冲突"（可用正文字数 < 颗粒度下限）分支——
没有这两条，"目标页数与配图要求冲突"这句提示语永远不会被真正跑到过。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"


def _run(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "check_page_budget.py"), *args],
        capture_output=True, text=True, cwd=ROOT)


def _set_target_pages(project: Path, pages) -> None:
    cfg_file = project / "配置" / "项目配置.json"
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    cfg["篇幅口径"] = {"目标页数": pages}
    cfg_file.write_text(json.dumps(cfg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _write_measured_draft(project: Path, *, figs: int, tbls: int, zh: int) -> None:
    """清空默认草稿，换成一份图/表/字数都精确可控的草稿——不依赖夹具自带的两章正文。

    不写任何标题（`##`），刻意让 `_leaf_depths_from_draft` 找不到任何叶子节：
    这样只会触发"预计超支"这一条判据，不会被"配图冲突"那条一起触发，
    与任务书给的两个用例（只断言超支分支）解耦。
    """
    draft = project / "草稿"
    for f in draft.glob("*.md"):
        f.unlink()
    lines = [f"[IMAGE: 占位图{i}]" for i in range(figs)]
    lines += [f"[TABLE: 占位表{i}]" for i in range(tbls)]
    lines.append("")
    lines.append("测" * zh)
    (draft / "预算测试.md").write_text("\n".join(lines) + "\n", encoding="utf-8")


# ── 无目标页数：不判 ─────────────────────────────────────────────────────────
def test_no_target_pages_returns_0(as_current_project):
    """夹具自带的 项目配置.json 本就没有 篇幅口径 键（该字段是「可选」）。"""
    cfg = json.loads((as_current_project / "配置" / "项目配置.json").read_text(encoding="utf-8"))
    assert "篇幅口径" not in cfg, "夹具不该自带 篇幅口径，否则本用例验的不是缺省行为"
    r = _run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "未设" in r.stdout and "目标页数" in r.stdout


# ── 任务书给定的两个锚点用例 ──────────────────────────────────────────────────
def test_overrun_at_10_pages_suggests_more_pages(as_current_project):
    """15 图 7 表 11,900 字、目标 10 页 → exit 1，输出含"加页"。"""
    _set_target_pages(as_current_project, 10)
    _write_measured_draft(as_current_project, figs=15, tbls=7, zh=11900)
    r = _run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "加页" in r.stdout
    assert "不建议删图" in r.stdout


def test_same_draft_at_40_pages_returns_0(as_current_project):
    """同一份草稿，目标放宽到 40 页 → 不超支，exit 0。"""
    _set_target_pages(as_current_project, 40)
    _write_measured_draft(as_current_project, figs=15, tbls=7, zh=11900)
    r = _run()
    assert r.returncode == 0, r.stdout + r.stderr


# ── 无草稿 md：不判 ──────────────────────────────────────────────────────────
def test_no_draft_files_returns_0(as_current_project):
    _set_target_pages(as_current_project, 10)
    for f in (as_current_project / "草稿").glob("*.md"):
        f.unlink()
    r = _run()
    assert r.returncode == 0, r.stdout + r.stderr
    assert "无 md 文件" in r.stdout


# ── 目标页数写成带说明的字符串（真实项目的实际写法）也要能解析 ────────────────
def test_target_pages_as_annotated_string(as_current_project):
    cfg_file = as_current_project / "配置" / "项目配置.json"
    cfg = json.loads(cfg_file.read_text(encoding="utf-8"))
    cfg["篇幅口径"] = {"目标页数": "10 页左右（用户 2026-09-07 明确）"}
    cfg_file.write_text(json.dumps(cfg, ensure_ascii=False, indent=1), encoding="utf-8")
    _write_measured_draft(as_current_project, figs=15, tbls=7, zh=11900)
    r = _run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "目标 10 页" in r.stdout


# ── 大纲期估算（--outline）──────────────────────────────────────────────────
def test_outline_mode_estimates_from_declared_figures(as_current_project):
    """大纲用「节｜写什么｜图表」三列表格声明图表；正文按颗粒度下限估。"""
    _set_target_pages(as_current_project, 30)
    prep = as_current_project / "预处理"
    prep.mkdir(exist_ok=True)
    outline = (
        "# 测试大纲\n\n"
        "**类型**：决策型报告\n\n"
        "## 一、测试章\n\n"
        "| 节 | 写什么 | 图表 |\n"
        "|---|---|---|\n"
        "| 1.1 甲小节 | 占位 | 图1-1 占位图 |\n"
        "| 1.2 乙小节 | 占位 | 图1-2 占位图；表1-1 占位表 |\n"
    )
    (prep / "大纲.md").write_text(outline, encoding="utf-8")
    r = _run("--outline", str(prep / "大纲.md"))
    assert r.returncode == 0, r.stdout + r.stderr
    assert "图 2 张 / 表 1 个" in r.stdout
    # 决策型二级叶子字数下限来自 颗粒度基准.json（知识库按认可稿实测投影，会随认可稿变），两节按下限估算
    floor_zh = json.loads((ROOT / "assets/contracts/颗粒度基准.json").read_text(encoding="utf-8"))["颗粒度"]["FLOORS"]["决策型"]["2"][1]
    assert f"正文 {2 * floor_zh} 汉字" in r.stdout


def test_outline_without_leaf_rows_is_execution_error(as_current_project):
    """大纲文件存在但解析不出任何节行——这是格式错误，按闸协议归 2，不是「恰好 0 节」。"""
    _set_target_pages(as_current_project, 10)
    prep = as_current_project / "预处理"
    prep.mkdir(exist_ok=True)
    (prep / "大纲.md").write_text("# 空大纲\n\n没有表格。\n", encoding="utf-8")
    r = _run("--outline", str(prep / "大纲.md"))
    assert r.returncode == 2, r.stdout + r.stderr


# ── 配图冲突分支：可用正文字数 < 颗粒度下限 ─────────────────────────────────
def test_conflict_between_target_pages_and_figure_requirement(as_current_project):
    """草稿有真实标题结构（叶子节），图表把可用正文压到低于颗粒度下限——
    这条判据任务书里的两个硬用例都刻意避开了（用无标题草稿解耦），
    这里单独覆盖，否则"目标页数与配图要求冲突"这句提示永远不会被跑到。
    """
    _set_target_pages(as_current_project, 10)
    draft = as_current_project / "草稿"
    for f in draft.glob("*.md"):
        f.unlink()
    # 两个二级叶子节，每节只给刚好过颗粒度下限的正文（决策型 2 段/350 字），
    # 但塞进大量图表——40 张图占版 14 页，已超过 10 页目标本身，
    # 可用正文页被压到 0（max(0, …) 兜底），必然低于 2×350=700 字的颗粒度下限。
    para = "本节用于测试页数预算闸的配图冲突判据，" * 20   # 每段远超 40 字门槛
    section = f"## 一、测试节\n\n{para}\n\n{para}\n\n"
    text = section.replace("一、测试节", "一、测试节甲") + \
        section.replace("一、测试节", "二、测试节乙")
    figs = "\n".join(f"[IMAGE: 占位图{i}]" for i in range(40))
    (draft / "预算冲突测试.md").write_text(text + figs + "\n", encoding="utf-8")
    r = _run()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "目标页数与配图要求冲突" in r.stdout


# ── 项目配置损坏 → 2 ─────────────────────────────────────────────────────────
def test_corrupt_config_returns_2(as_current_project):
    (as_current_project / "配置" / "项目配置.json").write_text("{ 坏 json", encoding="utf-8")
    r = _run()
    assert r.returncode == 2, r.stdout + r.stderr


# ── 常量单一真源：不得硬编码 ─────────────────────────────────────────────────
def test_page_budget_constants_come_from_threshold_source():
    """页数预算的三个换算常量必须从 颗粒度基准.json 读，不是脚本里的字面量。"""
    import sys as _s
    _s.path.insert(0, str(SCRIPTS))
    import check_page_budget as PB  # noqa: E402
    base = json.loads((ROOT / "assets/contracts/颗粒度基准.json").read_text(encoding="utf-8"))
    fig, tbl, zh = PB._consts()
    assert fig == base["页数预算"]["图占页"]["值"]
    assert tbl == base["页数预算"]["表占页"]["值"]
    assert zh == base["页数预算"]["汉字每页"]["值"]
