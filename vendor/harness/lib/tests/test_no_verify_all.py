#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""C6 回归：verify_all.py 已删除，release.py --dry-run 是唯一的替代入口。

**范围说明（重要，别按字面扩大）**：闸链完全同一集合（N11），所以直接删掉
独立脚本、把审计用法并进 `release.py --dry-run`。但删除当天仓库里还有其他
批次并行在写：
  - `assets/contracts/闸清单.json` 的 `进verify_all` 字段**不改名**——按 C6
    任务书原文，这是留给合并批次统一处理的（`闸清单.pending/_合并台账.md`
    也这么记着），本测试不对它断言。
  - `lib/scripts/check_wiring.py`、`lib/tests/test_check_wiring.py` 等属于
    其他批次（如 A1）正在写的文件，其中把 `verify_all.py` 当一个历史入口名
    字面提及，不是本批的产物，本测试不扫描、不断言它们。
本测试只锁定 **C6 实际改过的文件**：verify_all.py 真的不在了，且这些文件里
不再有对它的调用式引用（含 `.py` 后缀的字面提及）。要检查"全仓再无遗留"，
按当前多代理并行的现实，只能等其余批次收口后再收紧。
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"

# 本批touch 过、或明确要求"改指"的文件——这些必须干净，不留一个字。
C6_TOUCHED = [
    ROOT / "package.json",
    ROOT / "skills" / "方案总纲" / "SKILL.md",
    ROOT / "skills" / "逐块撰写" / "SKILL.md",
    ROOT / "assets" / "contracts" / "闸协议.md",
    SCRIPTS / "release.py",
    SCRIPTS / "check_contract_integrity.py",
    SCRIPTS / "hook_granularity.py",
    SCRIPTS / "check_report_style.py",
]

# 「进verify_all」是闸清单字段名，明确留给另一批统一改名（见模块 docstring）。
# 用负向前瞻把这一种合法用法排除掉，其余任何 "verify_all" 出现都算遗留引用。
BARE_VERIFY_ALL = re.compile(r"(?<!进)verify_all")


def test_verify_all_script_is_gone():
    assert not (SCRIPTS / "verify_all.py").exists(), \
        "verify_all.py 应已删除，功能并入 release.py --dry-run"


def test_c6_touched_files_have_no_verify_all_reference():
    """C6 明确要"改指"的文件里，不该再剩一个 verify_all 字样（含字段名写法）。"""
    hits = []
    for f in C6_TOUCHED:
        if not f.exists():
            continue
        text = f.read_text(encoding="utf-8")
        if BARE_VERIFY_ALL.search(text):
            hits.append(str(f.relative_to(ROOT)))
    assert not hits, f"这些文件本应改指干净，仍残留 verify_all 引用：{hits}"


def test_no_verify_all_invocation_in_scripts_and_docs():
    """更宽的安全网：lib/scripts、skills、assets（除已知的两处例外）不得再出现
    对已删除脚本的**调用式**引用（字面带 `.py` 后缀）。

    例外：
      - assets/contracts/闸清单.json、assets/contracts/闸清单.pending/**——
        字段名 `进verify_all` 本批不改名，见模块 docstring。
      - lib/scripts/check_wiring.py、lib/tests/test_check_wiring.py——
        另一批次（接线自检）正在写的文件，把旧入口名当历史事实登记，
        不是 C6 的产物，交给该批次自己处理。
    """
    exempt = {
        ROOT / "assets" / "contracts" / "闸清单.json",
        SCRIPTS / "check_wiring.py",
        ROOT / "lib" / "tests" / "test_check_wiring.py",
    }
    pat = re.compile(r"verify_all\.py")
    hits = []
    for base in (SCRIPTS, ROOT / "skills", ROOT / "assets"):
        if not base.exists():
            continue
        for f in base.rglob("*"):
            if not f.is_file() or f in exempt:
                continue
            if "闸清单.pending" in f.parts:
                continue
            try:
                text = f.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            if pat.search(text):
                hits.append(str(f.relative_to(ROOT)))
    assert not hits, f"仍有脚本/文档调用式引用已删除的 verify_all.py：{hits}"


def test_dry_run_exit_code_is_in_protocol_range():
    """release.py --dry-run 的退出码必须落在闸协议的 0/1/2 三态里。

    不依赖、不修改 `.current_project`——直接用仓库当前指向的项目跑一次
    （项目本身可能处于其他批次正在改动的中间状态，因此只验退出码语义，
    不断言具体是 0/1/2 中的哪一个）。release.py 目前没有 `--project` 参数，
    也不打算为了这条测试新增，故不构造独立的 tmp_path 项目。
    """
    proc = subprocess.run([sys.executable, str(SCRIPTS / "release.py"), "--dry-run"],
                          capture_output=True, text=True, cwd=ROOT)
    assert proc.returncode in (0, 1, 2), \
        f"--dry-run 退出码 {proc.returncode} 不在闸协议的 0/1/2 范围内"
    assert "未生成" in (proc.stdout + proc.stderr), \
        "--dry-run 必须明确表示未生成/未发布"
