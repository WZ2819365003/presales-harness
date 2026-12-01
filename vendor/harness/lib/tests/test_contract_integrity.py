#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""契约完整性机制自身的回归。

这些断言全部来自实测踩过的坑，不是想象出来的边界：

- **SENTINELS 重复键**：2026-08-19 新增两个条目时与既有键撞了，Python 只留后者，
  槽4 / 清单型 / 事实防火墙 / 层级编号 / 列表只剥不跳 / 认可稿下限 六条哨兵
  一声不吭地不再检查，而完整性闸照样报绿。加上自查后，当天又撞了一次并被当场拦下。
- **阈值漂移**：契约写 ≥3 段/450 字，代码按 2 段/250 字判，两边都以为自己对。
- **口径冲突**：块级契约还写着「公式不编号」，而最新口径是「写编号」，
  且该文件会被全文注入写作子代理。
"""
from __future__ import annotations

import ast
import collections
import json
import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
CONTRACTS = ROOT / "assets" / "contracts"


def test_sentinels_no_duplicate_keys():
    """字面量重复靠读代码发现不了——运行期的 dict 已经把重复吃掉了，只能解析源码。"""
    src = (SCRIPTS / "check_contract_integrity.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "SENTINELS":
            keys = [k.value for k in node.value.keys]
            dup = [k for k, c in collections.Counter(keys).items() if c > 1]
            assert not dup, f"SENTINELS 重复键：{dup}——前一组哨兵会被静默丢弃"
            return
    raise AssertionError("未找到 SENTINELS")


def test_tracked_files_all_exist():
    src = (SCRIPTS / "check_contract_integrity.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "TRACKED":
            for el in node.value.elts:
                assert (ROOT / el.value).exists(), f"TRACKED 登记了不存在的文件：{el.value}"
            return
    raise AssertionError("未找到 TRACKED")


def test_tracked_no_duplicates():
    """TRACKED 是列表，重复不会像字典那样静默丢弃，但同样是维护事故的前兆——
    加一条的人没看到已经有一条，说明清单已经长到没人通读了。"""
    src = (SCRIPTS / "check_contract_integrity.py").read_text(encoding="utf-8")
    for node in ast.walk(ast.parse(src)):
        if isinstance(node, ast.Assign) and getattr(node.targets[0], "id", "") == "TRACKED":
            v = [e.value for e in node.value.elts]
            dup = [k for k, c in collections.Counter(v).items() if c > 1]
            assert not dup, f"TRACKED 重复登记：{dup}"
            return
    raise AssertionError("未找到 TRACKED")


def test_threshold_table_matches_source():
    """契约里的阈值表必须与 颗粒度基准.json 一致——两份手写数字一定漂移。"""
    rc = subprocess.run([sys.executable, str(SCRIPTS / "build_threshold_table.py"), "--check"],
                        capture_output=True, text=True).returncode
    assert rc == 0, "契约阈值表与真源不一致，跑 build_threshold_table.py 重新生成"


def test_no_hardcoded_thresholds_in_gates():
    """两个闸不得再有硬编码阈值——它们必须从 颗粒度基准.json 读。"""
    import re
    # 只拦"带数字的赋值"。异常兜底里的 `FLOORS = HEALTH = {}`、`= 0` 不算硬编码阈值——
    # 那是真源读不动时的占位，main() 会立刻按 _THR_ERROR 返 2。
    pat = re.compile(
        r"^(FLOORS|HEALTH|CEILING|MIN_PARA_ZH|BIG_TABLE_ROWS|LEAD_MIN_ZH|TITLE_MAX_ZH)\s*="
        r"(?!.*_thr\()(?=.*[1-9]\d)", re.M)
    for name in ("check_granularity.py", "check_report_style.py"):
        code = (SCRIPTS / name).read_text(encoding="utf-8")
        hit = pat.findall(code)
        assert not hit, f"{name} 仍硬编码阈值：{hit}"


def test_formula_convention_is_consistent():
    """两份契约对公式编号的口径必须一致——块级契约会被全文注入写作子代理。"""
    block = (CONTRACTS / "块级要素契约.md").read_text(encoding="utf-8")
    assert "不编号、不写「式（N-M）」" not in block, \
        "块级契约仍是被推翻的旧口径（不编号），与报告体契约冲突"
    assert "formula 4-1 | 供电保障边界" in block or "```formula <编号> | <名称>" in block, \
        "块级契约未写明「编号 | 名称」的围栏语法"


def test_feedback_ledger_matches_data():
    """总账计数表必须由 意见台账.json 生成——手工汇总算错过一整轮。"""
    rc = subprocess.run([sys.executable, str(SCRIPTS / "build_feedback_ledger.py"), "--check"],
                        capture_output=True, text=True).returncode
    assert rc == 0, "总账计数表与台账数据不一致，跑 build_feedback_ledger.py 重新生成"


def test_feedback_ledger_covers_all_rounds():
    """某综合能源四轮（R1–R4）92 条齐全；之后各项目追加的意见（KZ/HG/SB… 前缀）允许增补；
    全部条目都有标签、ID 唯一。"""
    d = json.loads((CONTRACTS / "意见台账.json").read_text(encoding="utf-8"))
    items = d["意见"]
    core = [i for i in items if re.match(r"R[1-4]-", i["id"])]
    assert len(core) == 92, f"四轮核心台账 {len(core)} 条，应为 92（28+25+18+21）"
    assert {i["轮次"] for i in core} == {1, 2, 3, 4}
    ids = [i["id"] for i in items]
    assert len(set(ids)) == len(ids), "台账存在重复 ID"
    unlabeled = [i["id"] for i in items if not i.get("标签") or i["标签"] == ["其他"]]
    assert not unlabeled, f"未定标签：{unlabeled}"


def test_feedback_counts_meet_audit_baseline():
    """Codex 审计给出的类别下限——手工汇总当时全部低于这些数。

    配图一类按「配图不足 + 图表应删除」合计计，因为审计把删图另立了一类。
    """
    d = json.loads((CONTRACTS / "意见台账.json").read_text(encoding="utf-8"))
    c = collections.Counter(t for i in d["意见"] for t in i["标签"])
    assert c["口语化或非报告体"] >= 18
    assert c["深度不足或没讲明白"] >= 21
    assert c["详略失配（该薄写胖）"] >= 13
    assert c["总分结构缺失"] >= 11
    assert c["配图不足或图位不当"] + c["图表应删除"] >= 20
