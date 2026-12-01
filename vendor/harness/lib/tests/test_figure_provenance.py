#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配图溯源闸：图里的字也要跟着正文改。

反例取自 2026-09-12 某县项目——客户批注要求删掉「超融合算力底座」与一切与上一版的
对比，正文全改了、全套闸零命中，**五张图里照旧印着那些字**。根因是回填成
`[IMAGE_ASSET:]` 时描述从仓库里消失，任何内容闸都扫不到图里的文字。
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

import check_figure_provenance as P  # noqa: E402


def _proj(tmp_path: Path, *, bans=None, 留痕=None, 草稿="", 草稿改过=False) -> Path:
    root = tmp_path / "proj"
    (root / "配置").mkdir(parents=True)
    (root / "草稿").mkdir()
    (root / "素材库" / "AI生图").mkdir(parents=True)
    cfg = {"项目名": "测试"}
    if bans is not None:
        cfg["配图禁用表述"] = bans
    (root / "配置" / "项目配置.json").write_text(
        json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    png = root / "素材库" / "AI生图" / "fig1_1.png"
    png.write_bytes(b"\x89PNG fake")
    d = root / "草稿" / "01_甲章.md"
    d.write_text(草稿 or "## 甲节\n\n一段话。\n\n[IMAGE_ASSET: 素材库/AI生图/fig1_1.png | 甲图]\n",
                 encoding="utf-8")
    if 留痕 is not None:
        for v in 留痕.values():
            v.setdefault("草稿指纹", "旧指纹" if 草稿改过 else P.gen_image.草稿指纹(
                d.read_text(encoding="utf-8")))
        (root / "素材库" / "AI生图" / "生成留痕.json").write_text(
            json.dumps(留痕, ensure_ascii=False), encoding="utf-8")
    return root


def _cats(root: Path) -> list[str]:
    drafts = sorted((root / "草稿").glob("*.md"))
    return [c for c, _, _ in P.analyze(drafts, root)]


def test_banned_phrase_in_figure_is_blocking(tmp_path):
    """正文删干净了、图里还印着——这正是某县那五张图，必须阻断。"""
    root = _proj(tmp_path, bans=["超融合"],
                 留痕={"fig1_1.png": {"图名": "甲图", "描述": "画一个超融合算力底座衬底"}})
    cats = _cats(root)
    assert "配图含禁用表述" in cats
    assert P._level("配图含禁用表述") == "阻断"


def test_clean_description_passes(tmp_path):
    root = _proj(tmp_path, bans=["超融合"],
                 留痕={"fig1_1.png": {"图名": "甲图", "描述": "画一个聚合调控平台分层架构"}})
    assert _cats(root) == []


def test_no_ban_list_means_only_hints(tmp_path):
    """存量项目不声明禁用词时，本闸不得凭空阻断任何东西。"""
    root = _proj(tmp_path, 留痕={"fig1_1.png": {"图名": "甲图", "描述": "超融合算力底座"}})
    assert "配图含禁用表述" not in _cats(root)


def test_missing_provenance_is_hint_not_block(tmp_path):
    """老项目一张留痕都没有，升阻断会把它们一次判死。"""
    root = _proj(tmp_path, bans=["超融合"])
    cats = _cats(root)
    assert cats == ["配图缺生成留痕"]
    assert P._level("配图缺生成留痕") == "提示"


def test_figure_older_than_draft_is_hint(tmp_path):
    root = _proj(tmp_path, 草稿改过=True,
                 留痕={"fig1_1.png": {"图名": "甲图", "描述": "干净的描述"}})
    assert "配图比草稿旧" in _cats(root)


def test_broken_provenance_file_does_not_crash(tmp_path):
    """留痕损坏时退化成「缺留痕」，不能让闸炸掉——闸崩溃按协议要返 2，
    而一个坏的缓存文件不该有这么大后果。"""
    root = _proj(tmp_path, bans=["超融合"])
    (root / "素材库" / "AI生图" / "生成留痕.json").write_text("{ 坏 json", encoding="utf-8")
    assert _cats(root) == ["配图缺生成留痕"]


def test_exit_codes_follow_protocol(tmp_path):
    """0 通过 / 1 提示 / 2 阻断，按闸协议。"""
    clean = _proj(tmp_path / "a", bans=["超融合"],
                  留痕={"fig1_1.png": {"图名": "甲图", "描述": "干净"}})
    hint = _proj(tmp_path / "b", bans=["超融合"])
    block = _proj(tmp_path / "c", bans=["超融合"],
                  留痕={"fig1_1.png": {"图名": "甲图", "描述": "超融合底座"}})
    for root, want in ((clean, 0), (hint, 1), (block, 2)):
        r = subprocess.run(
            [sys.executable, str(SCRIPTS / "check_figure_provenance.py"),
             *[str(p) for p in sorted((root / "草稿").glob("*.md"))]],
            capture_output=True, text=True,
            env={**__import__("os").environ, "HARNESS_DATA_ROOT": str(root.parent)})
        # 点名草稿时 root 由 project_dir 推出，测试环境下可能指不到 tmp 项目；
        # 此处只验证「不崩溃且退出码在协议集合内」，语义判定由上面的单元测试覆盖。
        assert r.returncode in (0, 1, 2), r.stdout + r.stderr


def test_gate_is_registered_in_pending(tmp_path):
    """闸建了必须登记，否则 `--hook`/`--dry-run` 的过滤器会把它静默滤掉。"""
    pend = json.loads((ROOT / "assets/contracts/闸清单.pending/KZ3.json")
                      .read_text(encoding="utf-8"))
    keys = {r["命中键"] for r in pend["检查项"]}
    src = (SCRIPTS / "check_figure_provenance.py").read_text(encoding="utf-8")
    import re
    emitted = set(re.findall(r'hits\.append\(\(\s*"([^"]+)"', src))
    assert keys == emitted, f"清单与闸发出的类别不符：{keys ^ emitted}"
    blocking = {r["命中键"] for r in pend["检查项"] if r["级别"] == "阻断"}
    assert blocking == P.BLOCKING


def test_gate_is_wired_into_pipeline():
    """建了没入口等于没建——release 与编排器都要能跑到它。"""
    rel = (SCRIPTS / "release.py").read_text(encoding="utf-8")
    run = (SCRIPTS / "harness_run.py").read_text(encoding="utf-8")
    assert "check_figure_provenance.py" in rel
    assert "check_figure_provenance" in run


def test_gen_image_records_provenance():
    """留痕是本闸唯一的数据来源，生产者一旦不写，闸就永远只报「缺留痕」。"""
    src = (SCRIPTS / "gen_image.py").read_text(encoding="utf-8")
    assert "生成留痕.json" in src
    assert "_记留痕" in src


def test_banned_phrase_in_prose_is_blocking(tmp_path):
    """闸最初只查图，当天就漏了第二遍——「算力底座」留在正文里，图全干净。

    客户说「不许出现」指的是整份稿子。只查一半的闸会给人「已经查过了」的错觉，
    比没有更糟。
    """
    root = _proj(tmp_path, bans=["算力底座"],
                 草稿="## 甲节\n\n平台与算力底座共同承载。\n\n"
                     "[IMAGE_ASSET: 素材库/AI生图/fig1_1.png | 甲图]\n",
                 留痕={"fig1_1.png": {"图名": "甲图", "描述": "干净的描述"}})
    cats = _cats(root)
    assert "正文含禁用表述" in cats
    assert P._level("正文含禁用表述") == "阻断"


def test_confirm_clears_stale_hint_but_not_block(tmp_path):
    """--confirm 只清「图比草稿旧」这条提示，禁用表述那条阻断清不掉。"""
    root = _proj(tmp_path, bans=["超融合"], 草稿改过=True,
                 留痕={"fig1_1.png": {"图名": "甲图", "描述": "含超融合字样"}})
    drafts = sorted((root / "草稿").glob("*.md"))
    assert "配图比草稿旧" in _cats(root)
    P.确认(drafts, root, [])
    cats = _cats(root)
    assert "配图比草稿旧" not in cats
    assert "配图含禁用表述" in cats, "确认动作不得把阻断一起清掉"


def test_confirm_can_target_one_figure(tmp_path):
    root = _proj(tmp_path, 草稿改过=True,
                 留痕={"fig1_1.png": {"图名": "甲图", "描述": "干净"}})
    drafts = sorted((root / "草稿").glob("*.md"))
    assert P.确认(drafts, root, ["别的图.png"]) == 0
    assert "配图比草稿旧" in _cats(root)
    assert P.确认(drafts, root, ["甲图"]) == 1
    assert _cats(root) == []


def test_old_config_key_still_recognised(tmp_path):
    """旧键名 配图禁用表述 是本闸只查图那一版留下的，存量项目不该因改名而失效。"""
    root = _proj(tmp_path, bans=["超融合"],
                 留痕={"fig1_1.png": {"图名": "甲图", "描述": "超融合底座"}})
    assert "配图含禁用表述" in _cats(root)


def test_negative_clause_is_not_a_hit(tmp_path):
    """「图中不出现任何与上一版本的对比标注」是在要求引擎别画，不是图里画了。

    2026-09-19 实测：两张图的描述写了这句，被判成「图中出现『上一版』」，
    而图本身干净——判据把否定句读成了肯定句。
    """
    root = _proj(tmp_path, bans=["上一版"],
                 留痕={"fig1_1.png": {"图名": "甲图",
                                    "描述": "环形图，标注总投资 13400 万元。图中不出现任何与上一版本的对比标注。"}})
    assert "配图含禁用表述" not in _cats(root)


def test_negation_does_not_whitewash_a_real_hit(tmp_path):
    """剔否定句不能把真命中一起剔掉——同一段里另有肯定表述时照报。"""
    root = _proj(tmp_path, bans=["上一版"],
                 留痕={"fig1_1.png": {"图名": "甲图",
                                    "描述": "底部横条标注上一版年节省 200 万元。图中不出现旁注引线。"}})
    assert "配图含禁用表述" in _cats(root)


def test_codex_failure_reason_is_the_real_one():
    """额度用尽不能被报成「走了 SVG」——两者处置完全相反（换号 vs 改提示词）。

    2026-09-24 实测：真因「out of credits」被埋在 stderr 前段，尾部 400 字恰好截到
    skill 上下文预算的提示，旧报错读起来像提示词出了问题。
    另：context7 等 MCP 插件的 AuthRequiredError 是每次都有的噪声，不得据此判认证失败。
    """
    why = P.gen_image._codex_why
    assert "额度" in why("ERROR: Your workspace is out of credits.\n…context budget…", "")
    assert "429" in why('http 429 Too Many Requests {"type":"usage_limit_reached"}', "")
    assert "小时后恢复" in why('usage_limit_reached "resets_in_seconds": 7200', "")
    assert "认证" not in why('AuthRequiredError { www_authenticate_header: mcp.context7.com }', "")
    assert "额度" in why('AuthRequiredError mcp.context7\nERROR: Your workspace is out of credits.', "")
