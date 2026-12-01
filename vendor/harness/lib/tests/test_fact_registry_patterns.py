#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""事实登记去实现耦合回归（C4）。

**为什么建**（问题清单 2.3）：老版的登记键是**闸切出来的那个字面串**——
候选串归一化后拿去和 `规范文本` 精确比对。后果有二：

  ① 登记表被迫照抄闸的实现细节。实测要登记 `已超 250 万千瓦`、`约 30 个`
    （原文是「约 30 个月」，「月」被 `QUOTED` 的单位枚举切掉了）这种残串——
    **闸的正则一改，全部登记失效**。
  ② 同一个事实在完整版与简版各登记一遍，因为登记表是项目级的。

本文件验四件事：模式匹配 / 别名匹配（含词边界）/ 老登记向后兼容 /
单位截断已修且没有误伤。外加共享事实库的并入与几条登记表体检。

所有用例都用 `mini_project` 现造项目并经 `--project` 传给闸，
**不碰 `.current_project`**——那是全套测试的公共状态。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_fact_safety as S  # noqa: E402


# ── 夹具：往最小项目里塞一句含候选串的正文 + 一张自定义登记表 ────────────────
def _write(proj: Path, 正文: str, 登记: list, **顶层) -> Path:
    """把 `正文` 追加到第一份草稿，用 `登记` 覆写登记表。返回项目根。"""
    draft = sorted((proj / "草稿").glob("*.md"))[0]
    draft.write_text(draft.read_text(encoding="utf-8") + "\n" + 正文 + "\n",
                     encoding="utf-8")
    f = proj / "配置" / "数据来源.json"
    d = json.loads(f.read_text(encoding="utf-8"))
    d["登记"] = 登记
    d.update(顶层)
    f.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    return proj


def _run(proj: Path) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(SCRIPTS / "check_fact_safety.py"), "--project", str(proj)],
        capture_output=True, text=True)


def _外部(id_: str, 文本: str, 匹配: dict | None = None) -> dict:
    item = {"id": id_, "规范文本": 文本, "类别": "外部事实",
            "证据": {"出处": "回归夹具用出处，仅验登记通路不验内容"}}
    if 匹配 is not None:
        item["匹配"] = 匹配
    return item


# ── ① 模式匹配 ──────────────────────────────────────────────────────────────
def test_pattern_matches_two_cut_forms(mini_project):
    """一条正则收全同一事实的两个切分形态——这正是老版要登记两条的那对。"""
    proj = _write(
        mini_project,
        "本段引用两处同源数据：深圳虚拟电厂接入容量已超 250 万千瓦，"
        "该口径与另一处表述的 250 万千瓦一致。",
        [_外部("F-P1", "深圳虚拟电厂接入容量已超 250 万千瓦（2024 年 2 月）",
               {"模式": r"(?<!\d)(?:已\s*)?超?\s*250\s*万千瓦"})])
    r = _run(proj)
    assert r.returncode == 0, r.stdout + r.stderr


def test_pattern_frees_canonical_text_from_the_gate_cut(mini_project):
    """`规范文本` 退为人读标识：它与候选串一个字都不一样，靠模式照样放行。"""
    proj = _write(
        mini_project, "据公开报道，该港区已投运 120 台电动重卡。",
        [_外部("F-P2", "港区电动重卡投运规模（人读标识，与闸的切分无关）",
               {"模式": r"已投运\s*120\s*台"})])
    assert _run(proj).returncode == 0


def test_pattern_matching_empty_string_is_rejected(mini_project):
    """`.*` 这类模式一次放行整张候选表，等于关掉本闸——登记时就拦。"""
    proj = _write(mini_project, "该中心已投运约 100 座变电站。",
                  [_外部("F-P3", "过宽模式", {"模式": ".*"})])
    r = _run(proj)
    assert r.returncode == 2
    assert "过宽" in r.stdout


def test_bad_pattern_syntax_is_an_execution_error(mini_project):
    proj = _write(mini_project, "该中心已投运约 100 座变电站。",
                  [_外部("F-P4", "坏正则", {"模式": "([0-9"})])
    assert _run(proj).returncode == 2


def test_malformed_match_spec_is_rejected(mini_project):
    proj = _write(mini_project, "该中心已投运约 100 座变电站。",
                  [_外部("F-P5", "形态不对", {"随便": "x"})])
    assert _run(proj).returncode == 2


# ── ② 别名 ──────────────────────────────────────────────────────────────────
def test_alias_hits_regardless_of_quoting_prefix(mini_project):
    """别名只写事实本身，前面的引用语气词（约/已超/近）由候选串带着，不必枚举。"""
    proj = _write(mini_project, "该港区年吞吐量已达 1600 万标箱，本季完成约 370.8 万标箱。"
                                "站内电池容量 342kWh，能源成本降低约 20%。",
                  [_外部("F-A1", "港区吞吐与换电站参数",
                         {"别名": ["1600万标箱", "370.8万标箱", "342kWh", "约20%"]})])
    assert _run(proj).returncode == 0


def test_alias_does_not_cut_into_a_number(mini_project):
    """词边界：别名「20%」不许被「约 120%」蹭中——中文没有词边界，这是本 harness
    反复踩的坑（问题清单 2.4：「成本节约」被判成「本节」）。"""
    matchers = S.build_matchers({"登记": [_外部("F-A2", "两成", {"别名": ["20%"]})]})
    assert S.is_registered("约 20%", matchers) is not None
    assert S.is_registered("约 120%", matchers) is None
    assert S.is_registered("已达 4,320%", matchers) is None


def test_alias_boundary_on_the_right_side(mini_project):
    matchers = S.build_matchers({"登记": [_外部("F-A3", "两千万", {"别名": ["200万元"]})]})
    assert S.is_registered("约 200 万元", matchers) is not None
    assert S.is_registered("约 1,200 万元", matchers) is None


# ── ③ 向后兼容：没有「匹配」的老登记按规范文本逐字 ──────────────────────────
def test_legacy_entry_without_match_still_works(mini_project):
    proj = _write(mini_project, "依据《某某实施方案》的部署，枢纽节点分批建设。",
                  [_外部("F-L1", "《某某实施方案》")])
    assert _run(proj).returncode == 0


def test_legacy_entry_still_requires_verbatim_equality(mini_project):
    """老登记的语义一个字不改：不写「匹配」就还是逐字相同才放行。"""
    matchers = S.build_matchers({"登记": [_外部("F-L2", "已超 250 万千瓦")]})
    assert S.is_registered("已超 250 万千瓦", matchers) is not None
    assert S.is_registered("250 万千瓦", matchers) is None


def test_canonical_text_is_still_mandatory(mini_project):
    """有了「匹配」也必须写「规范文本」——它是这条事实的人读标识。"""
    proj = _write(mini_project, "该中心已投运约 100 座变电站。",
                  [{"id": "F-L3", "类别": "外部事实",
                    "证据": {"出处": "夹具"}, "匹配": {"别名": ["100座"]}}])
    r = _run(proj)
    assert r.returncode == 2
    assert "规范文本" in r.stdout


# ── ④ 单位截断已修 + 放行例（防误伤） ───────────────────────────────────────
def test_truncated_unit_is_absorbed(mini_project):
    """老版把「约 30 个月」切成「约 30 个」，登记表只好照抄残串。"""
    assert S.quoted_candidates("三期建设总工期约 30 个月。") == ["约 30 个月"]


@pytest.mark.parametrize("句, 期望", [
    ("已投运 120 台电动重卡。", "已投运 120 台"),      # 「电」不是单位字，不吸
    ("已建成 240 个日前市场出清断面。", "已建成 240 个"),
    ("已配置 5 座变电站。", "已配置 5 座"),
    ("已达 0.5366 吨每标箱。", "已达 0.5366 吨"),
    ("规划 12 个块状功能区。", "规划 12 个"),
])
def test_absorption_does_not_over_reach(句, 期望):
    """放行例：只吸**一个**汉字单位字，且集合刻意收得窄。

    实测两个某港区项目与案例库里紧跟数值的汉字有「个月/台纯/个日/枪大/台重/个时/
    吨每/个块/个乘」，只有「个月」是被截断的单位，其余下一字都不在吸收集合内。
    这组用例就是钉住这条线——判据放宽一格，登记表又要跟着改一轮。
    """
    assert S.quoted_candidates(句) == [期望]


def test_absorption_does_not_change_design_parameter_verdict(tmp_path):
    """吸收单位不得把设计参数拽进候选表：判据仍是引用语气，不是数值。"""
    p = tmp_path / "t.md"
    p.write_text("## 节\n\n本方案取 30 个月工期，设为 15 分钟粒度，共 15 项。\n",
                 encoding="utf-8")
    assert S.candidates([p]) == []


# ── ⑤ 共享事实库 ────────────────────────────────────────────────────────────
def test_shared_library_is_merged_in(mini_project):
    """项目登记表写一行「引用」，整库并入——同一批外部事实不必在两份件各登一遍。"""
    lib = mini_project / "事实库" / "测试库.json"
    lib.parent.mkdir(parents=True, exist_ok=True)
    lib.write_text(json.dumps(
        {"说明": "回归夹具共享库",
         "登记": [_外部("LIB-1", "深圳虚拟电厂接入容量已超 250 万千瓦",
                        {"模式": r"(?<!\d)(?:已\s*)?超?\s*250\s*万千瓦"})]},
        ensure_ascii=False), encoding="utf-8")
    proj = _write(mini_project, "深圳虚拟电厂接入容量已超 250 万千瓦。",
                  [], 引用=["事实库/测试库.json"])
    r = _run(proj)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "引用事实库 1 个" in r.stdout


def test_missing_shared_library_is_an_execution_error(mini_project):
    """库找不到必须返 2：静默当成「没有继承」，症状是登记整个不见而闸照样报绿。"""
    proj = _write(mini_project, "深圳虚拟电厂接入容量已超 250 万千瓦。",
                  [], 引用=["assets/事实库/并不存在.json"])
    r = _run(proj)
    assert r.returncode == 2
    assert "共享事实库不存在" in r.stdout


def test_library_entries_are_validated_like_project_entries(mini_project):
    lib = mini_project / "事实库" / "坏库.json"
    lib.parent.mkdir(parents=True, exist_ok=True)
    lib.write_text(json.dumps(
        {"登记": [{"id": "LIB-X", "规范文本": "某中心", "类别": "外部事实", "证据": {}}]},
        ensure_ascii=False), encoding="utf-8")
    proj = _write(mini_project, "正文。", [], 引用=["事实库/坏库.json"])
    r = _run(proj)
    assert r.returncode == 2
    assert "坏库.json" in r.stdout


# ── ⑥ 仓库自带的共享库本身可用 ──────────────────────────────────────────────
def test_bundled_libraries_compile():
    """`assets/事实库/*.json` 每条都要过登记表体检——库坏了两个项目一起红。"""
    libs = sorted((ROOT / "assets" / "事实库").glob("*.json"))
    assert libs, "assets/事实库/ 下应至少有一个共享库"
    for f in libs:
        d = json.loads(f.read_text(encoding="utf-8"))
        ms = S.build_matchers(d)
        assert ms, f"{f.name} 没有登记项"
        for m in ms:
            for p in m.模式:
                assert not p.search(""), f"{f.name} {m.id} 的模式过宽"
            assert isinstance(m.规范, str) and m.规范


def test_bundled_library_patterns_do_not_whitelist_neighbours():
    """库里的正则不许从数字中间蹭中：「已超 250 万千瓦」放行，「1250 万千瓦」不放行。"""
    d = json.loads((ROOT / "assets" / "事实库"
                    / "某港区_能源政策与港区事实.json").read_text(encoding="utf-8"))
    ms = S.build_matchers(d)
    assert S.is_registered("已超 250 万千瓦", ms) is not None
    assert S.is_registered("已超 1250 万千瓦", ms) is None
    assert S.is_registered("约 20%", ms) is not None
    assert S.is_registered("约 120%", ms) is None


# ── ⑦ 两个真实项目：精简后仍须「全部有来源登记」 ────────────────────────────
@pytest.mark.parametrize("proj", ["20260907_某临港园区物流园区能源项目",
                                  "20260907_某港区能源项目汇报简版"])
def test_real_yantian_projects_stay_fully_registered(proj):
    p = ROOT / "projects" / proj
    if not p.is_dir():
        pytest.skip(f"{proj} 不在本机")
    r = _run(p)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "全部有来源登记" in r.stdout


# ── ⑧ 给别的闸用的入口（C5 的豁免集合应改用它，见 闸协议.md 责任矩阵） ──────
def test_load_matchers_filters_by_category(mini_project):
    """`load_matchers` 让别的闸复用同一套匹配，而不是各读一份登记表比字面串。"""
    proj = _write(
        mini_project, "深圳虚拟电厂接入容量已超 250 万千瓦，本项目投资约 3 亿元。",
        [_外部("F-M1", "深圳虚拟电厂接入容量已超 250 万千瓦",
               {"模式": r"(?<!\d)(?:已\s*)?超?\s*250\s*万千瓦"}),
         {"id": "S-M1", "规范文本": "投资示意值", "类别": "示意值",
          "匹配": {"别名": ["3亿元"]},
          "证据": {"标注句式": "示意值，实际以尽调核定为准"}}])
    外部 = S.load_matchers(proj, ("外部事实", "客户输入"))
    assert [m.id for m in 外部] == ["F-M1"]
    assert S.is_registered("已超 250 万千瓦", 外部) is not None
    assert S.is_registered("约 3 亿元", 外部) is None          # 示意值已被类别筛掉
    assert S.is_registered("约 3 亿元", S.load_matchers(proj)) is not None
