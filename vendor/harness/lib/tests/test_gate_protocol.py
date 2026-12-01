#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""闸协议回归：0 通过 / 1 提示 / 2 阻断或执行错误。

为什么单列这道测试：2026-08-19 之前，`verify_all` 给每个闸带了 `fatal` 参数却从不参与
判定，聚合只按 `rc >= 2` 判失败；而报告体闸与颗粒度闸无论阻断还是提示都返 1。
**两头都错**——真阻断漏过去了，改成"非零即失败"又会让提示级拦下出件。
协议要成立，必须两个方向都验：有阻断 → 未通过；只有提示 → 可出件。

本批只覆盖**当批已存在**的闸，且**只测其 manifest 声明存在的级别**
（`check_fact_safety` 首轮只有提示级，按字面要求测阻断场景就永远激活不了）。
全量断言排批四。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
MANIFEST = ROOT / "assets" / "contracts" / "闸清单.json"


def _run(script: str, *args: str) -> int:
    return subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                          capture_output=True, text=True).returncode


def _manifest() -> list[dict]:
    return json.loads(MANIFEST.read_text(encoding="utf-8"))["检查项"]


# ── 清单本身 ────────────────────────────────────────────────────────────────
def test_manifest_fields_complete():
    """七个字段一个都不能少——只有四列的表不是"机器可读唯一清单"。"""
    need = {"程序", "检查项ID", "命中键", "级别",
            "进dry_run", "进release", "进hook", "状态"}
    for row in _manifest():
        assert need <= set(row), f"{row.get('检查项ID')} 缺字段 {need - set(row)}"
        assert row["级别"] in ("阻断", "提示")
        assert row["状态"] in ("planned", "active")


def test_manifest_active_programs_exist():
    """active 项的程序必须真的存在——批一登记未来才创建的程序会让清单说谎。"""
    for row in _manifest():
        if row["状态"] != "active":
            continue
        prog = row["程序"].split()[0]
        assert (SCRIPTS / f"{prog}.py").exists(), f"{prog} 标 active 但文件不存在"


def test_manifest_planned_not_yet_built():
    """反过来：标 planned 的程序此刻不该已经建好（建好了就该切 active）。"""
    planned = {r["程序"] for r in _manifest() if r["状态"] == "planned"}
    for prog in planned:
        if (SCRIPTS / f"{prog}.py").exists():
            pytest.fail(f"{prog} 已创建但清单仍标 planned——建好就要切 active")


def test_gate_count_is_thirteen():
    """闸数写错过两次（"九个闸"、"12 项"）。总数 13 固定；active 随批次推进。

    批一：11 个 active（formula_sanity 与 fact_safety 为 planned）
    批二·五：formula_sanity 切 active → 12 个
    批三：fact_safety 切 active → 13 个
    """
    progs = {r["程序"] for r in _manifest()}
    active = {r["程序"] for r in _manifest() if r["状态"] == "active"}
    assert len(progs) >= 13, f"闸清单共 {len(progs)} 个程序，不应少于 13（2026-09-07 起新闸只增不减，硬等号每加一闸红一次）"
    assert len(active) >= 11, f"active {len(active)} 个，不应少于 11"
    # active 的必须真的建好了（test_manifest_active_programs_exist 已单独断言）
    assert "check_fact_safety" not in active or (SCRIPTS / "check_fact_safety.py").exists()


# ── 退出码：两个方向都验 ────────────────────────────────────────────────────
def test_blocking_returns_2(tmp_path):
    """阻断级 → 2。用隔离 fixture，不依赖当前草稿状态。"""
    d = tmp_path / "草稿"
    d.mkdir()
    # 「按第三章式（4-3）约束」= 交叉引用带章号，阻断级
    (d / "x.md").write_text(
        "## 测试节\n\n这一节用于协议回归。按第三章式（4-3）约束，"
        "取值须落在可行域内，否则不进入寻优过程，此处刻意制造一处阻断级命中。\n",
        encoding="utf-8")
    assert _run("check_report_style.py", str(d / "x.md")) == 2


def test_warning_only_returns_1(tmp_path):
    """只有提示级 → 1（不是 2，也不是 0）。这是 fatal 那条链最容易搞反的一头。"""
    d = tmp_path / "草稿"
    d.mkdir()
    # 60 字上下：过 MIN_PARA_ZH(40) 被认作正文，但不足 LEAD_MIN_ZH(110) → 提示级"引子段偏薄"。
    # 注意不能写得更短——不足 40 字会被归成"短句"直接跳过，那是 mdblocks 要修的 bug，
    # 不是本测试要验的东西（批二落地后本 fixture 可改短）。
    (d / "y.md").write_text(
        "## 测试节\n\n测试节用于协议回归，此处的引子段刻意写到六十字上下，"
        "目的是让它被认作正文而不是短句，同时不足厚度线。\n", encoding="utf-8")
    assert _run("check_report_style.py", str(d / "y.md")) == 1


def test_clean_returns_0(tmp_path):
    d = tmp_path / "草稿"
    d.mkdir()
    # 标题词「测试节」必须出现在引子里，否则会触发提示级"引子段未引入标题"。
    lead = "测试节用于协议回归，其作用是给出一段足够厚的引子文字，" \
           "使厚度判据与相关性判据都能通过，从而验证在无任何命中的情况下，" \
           "闸确实返回零，而不是因为别的原因恰好返回零。此处的文字内容本身" \
           "不承载任何业务含义，只用来把汉字数堆过一百一十字的厚度线。"
    # 两个并列小节：只有一个小节会触发提示级「独子小节」（2026-09-20 新增规则）。
    # 第二节文字须与第一节不同，否则触发提示级「段落重复」。
    lead2 = "对照节给出另一组完全不同的叙述，用来配合前一节组成两个并列小节。" \
            "这里描述的是一个假想的数据采集过程：站端装置按分钟周期上送功率与电量，" \
            "平台按统一时标对齐后写入时序库，再由校核规则剔除跳变与缺测，" \
            "最终形成可供基线计算使用的连续曲线，整段只为凑足厚度线所需的汉字数量。"
    (d / "z.md").write_text(f"## 测试节\n\n{lead}\n\n## 对照节\n\n{lead2}\n", encoding="utf-8")
    assert _run("check_report_style.py", str(d / "z.md")) == 0


# ── 执行错误归一为 2 ────────────────────────────────────────────────────────
def test_corrupt_threshold_source_returns_2(tmp_path, monkeypatch):
    """阈值真源损坏 → 2。

    模块级常量在 import 期求值，异常会绕开 __main__ 的 try/except，
    Python 直接返 1——于是"真源损坏"被读成"提示"。故单列一测。
    """
    src = ROOT / "assets" / "contracts" / "颗粒度基准.json"
    backup = src.read_text(encoding="utf-8")
    try:
        src.write_text("{ 坏掉的 json", encoding="utf-8")
        assert _run("check_report_style.py") == 2
        assert _run("check_granularity.py") == 2
    finally:
        src.write_text(backup, encoding="utf-8")


def test_corrupt_terms_returns_2(as_current_project):
    """术语表损坏 → 2。旧实现静默 return {}，术语闸整个不跑而闸报绿。

    原先改的是 `projects/*/配置/术语表.json` 的**第一个 glob 命中**，而闸读的是
    `.current_project` 指向的项目——两者不是同一份时，这条断言验的是别人的术语表。
    现在改最小项目自己的那份。
    """
    cfg = as_current_project / "配置" / "术语表.json"
    cfg.write_text("{ 坏", encoding="utf-8")
    assert _run("check_report_style.py") == 2


# ── 钩子层 ─────────────────────────────────────────────────────────────────
# 钩子分两类，约束不同：
#
# - **内容钩子**（hook_colloquial / hook_granularity / hook_report_style / hook_formula /
#   hook_stop_dryrun）判"写出来的东西合不合格"。这类判据的真源必须在闸里，钩子只许
#   「调闸 → 映射退出码」，否则契约、清单、钩子三处各写一份阈值，迟早各说各话。
# - **流程钩子**（hook_skill_match）判"这次写的是哪个文件、流程走到哪一步"——
#   它不看内容，没有对应的闸可调，判据（路径模式 → skill）的真源本来就在钩子自己身上。
#   对它硬套"必须 subprocess.run 调闸"只会逼人写一个空壳闸来应付断言。
#
# 名单**显式列举**，不做前缀推断：否则新建一个 `hook_xxx.py` 就自动免检，
# 这道元测试也就白设了。免检不是白免——见 `test_flow_hooks_are_declared_and_fail_open`。
# hook_flow_guard（A4 后半）同属流程钩子：判"上游产物齐了没有"，判据真源在 harness_run 的
# DRAFT_DEPENDS / draft_missing_depends，钩子只 import 不另抄；它不看草稿内容。
FLOW_HOOKS = {"hook_skill_match.py", "hook_flow_guard.py"}


def _content_hooks() -> list[Path]:
    return sorted(f for f in SCRIPTS.glob("hook_*.py") if f.name not in FLOW_HOOKS)


def test_flow_hooks_are_declared_and_fail_open():
    """流程钩子免"必须调闸"的三个前提，逐条钉住。

    ① 真的存在且真的挂上了——免检名单里躺一个没挂载的脚本，等于给孤儿开了后门；
    ② 异常一律放行——流程钩子挂在**所有**写操作上，误伤一次就会被整个关掉；
    ③ 不许把内容判据的真源抄一份进来——那正是本节要防的"两处各写一份"。
    """
    settings = json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
    mounted = " ".join(h["command"] for grp_list in settings["hooks"].values()
                       for grp in grp_list for h in grp["hooks"])
    for name in sorted(FLOW_HOOKS):
        f = SCRIPTS / name
        assert f.exists(), f"免检名单里的 {name} 不存在"
        assert name in mounted, f"{name} 在免检名单里却没挂在 settings.json 上"
        src = f.read_text(encoding="utf-8")
        assert "except Exception:" in src, f"{name} 没有兜底 except，异常会误伤"
        for 真源 in ("口语词表.json", "颗粒度基准.json", "闸清单.json", "报告体契约.md"):
            assert 真源 not in src, f"{name} 抄了内容判据真源 {真源}——那该由闸判"


def test_hooks_only_consume_exit_codes():
    """钩子只做「调闸 → 映射退出码」，不解析人类可读输出。

    实测反例：`hook_formula` 原先按 stdout 是否含 "symbol_undefined" 判断，
    两头都错——围栏未闭合这类**执行错误返 2 但不含该串，钩子静默放行**；
    反过来文件名恰好含该串又会误阻断。过滤该由闸的 `--hook` 按清单的命中键做。
    """
    import re as _re
    for f in _content_hooks():
        src = f.read_text(encoding="utf-8")
        assert "returncode" in src, f"{f.name} 没读退出码"
    # 「不许拿 stdout 内容当判据」对两类钩子一样成立
    for f in SCRIPTS.glob("hook_*.py"):
        src = f.read_text(encoding="utf-8")
        bad = _re.findall(r'^\s*if\s+"[^"]+"\s+(?:not\s+)?in\s+out\b', src, _re.M)
        assert not bad, f"{f.name} 在解析输出内容做判据：{bad}"


def test_hooks_carry_no_criteria_of_their_own():
    """钩子必须调闸，不能自己判——两处各写一份判据，迟早各说各话。

    这是这几轮一直在修的那类病：契约与代码各写一份阈值、清单与闸内各写一份级别。
    钩子同理。判据只有一份，闸清单是唯一真源。
    """
    import re as _re
    for f in _content_hooks():
        src = f.read_text(encoding="utf-8")
        assert "subprocess.run" in src, f"{f.name} 没有调闸，可能自带判据"
        # 钩子里不该出现正则判据或阈值常量
        bad = _re.findall(r"^[A-Z_]+ = (?:re\.compile|\d+)", src, _re.M)
        assert not bad, f"{f.name} 自带判据常量：{bad}"


def test_hook_coverage_grew():
    """60 个检查项曾只有 10 个进钩子——其余全在出件时才报，等于写完两万字才知道。"""
    rows = _manifest()
    hooked = [r for r in rows if r.get("进hook")]
    assert len(hooked) >= 24, f"进钩子的检查项只有 {len(hooked)} 个，覆盖率退化了"


def test_every_hooked_item_has_a_hook_script():
    """标了 进hook 的检查项，其程序必须真有对应钩子挂在 settings.json 上。"""
    import json as _json
    settings = _json.loads((ROOT / ".claude/settings.json").read_text(encoding="utf-8"))
    mounted = " ".join(h["command"] for grp in settings["hooks"]["PostToolUse"]
                       for h in grp["hooks"])
    progs = {r["程序"] for r in _manifest() if r.get("进hook")}
    alias = {"check_report_style": "hook_report_style",
             "check_colloquial": "hook_colloquial",
             "check_granularity": "hook_granularity",
             "check_formula_sanity": "hook_formula",
             # 一个钩子可以调多道闸：hook_formula 同时调健全性（内容层）与语法（语法层），
             # 两者各按闸清单的 进hook 过滤自己的命中键。别名表是"程序→钩子"的多对一映射，
             # 不是一一对应；漏登记的症状是 FX-001 并进正表那天本条断言当场红。
             "check_formula_syntax": "hook_formula"}
    for p in progs:
        h = alias.get(p)
        assert h and h in mounted, f"{p} 有检查项标 进hook，但 {h} 未挂载"


# ── 流水线不得使用 --strict ──────────────────────────────────────────────────
# 2026-09-07：独立的 verify_all.py 已删除，闸链并入 release.py（--dry-run 即
# 原 verify_all 的审计用法）。这两条测试原先读 verify_all.py 源码，现改读
# release.py——断言的语义不变：流水线永不 --strict、不留 fatal 维。
def test_pipeline_has_no_strict():
    """--strict 把提示升成失败，流水线用了它就会拦下本可出件的稿子。"""
    # 只看代码，不看注释——注释里正要解释"为什么不用 --strict"。
    code = [ln for ln in (SCRIPTS / "release.py").read_text(encoding="utf-8").splitlines()
            if not ln.strip().startswith("#")]
    assert not [ln for ln in code if "--strict" in ln], \
        "release.py 不得使用 --strict（见 闸协议.md 第二节）"


def test_release_has_no_fatal_dimension():
    """fatal 参数从不参与判定却存在了很久，是"硬闸不阻断"那条链的根。"""
    code = [ln for ln in (SCRIPTS / "release.py").read_text(encoding="utf-8").splitlines()
            if not ln.strip().startswith("#")]
    assert not [ln for ln in code if "fatal" in ln], "release.py 仍残留 fatal 维"
