#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""共用公式模块（formula_kit）在售前 harness 里的接线回归。

判据本身在 `harness_project/公式模块/` 里有自己的 88 条测试，本文件**不重测判据**，
只钉住"接进来这件事"——三个薄包装的退出码协议、钩子调得动、副本漂移报得出来。
这正是"机制建了没入口等于没建"那条教训的落点：判据再对，包装的退出码映射错一位，
或钩子过滤出空集合，闸就静默返 0，而没有任何测试会发现。

四条各自钉一个曾经出过事的失效面：

  ① 退出码协议 0/1/2：闸自己崩了必须是 2，不能借 Python 默认的 1 混成"提示"；
  ② 语法残骸 `\\x08egin{cases}` → 2、`--fix` 后 → 0：修复要跑到不动点——
     还原 `\\begin{cases}` 之后"环境未闭合"才第一次看得见，单趟修完就报绿是假绿；
  ③ 无台账返 0：把"没登记"判成"没通过"，结果是所有人第一时间去关这道闸；
  ④ 副本漂移由开工预检报出来：不报的话，"共用"会在三个月内退化成三份各自演化的抄件。
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))

from conftest import add_formula_section, point_current_project  # noqa: E402

SANITY = "check_formula_sanity.py"
SYNTAX = "check_formula_syntax.py"
NUMERIC = "check_numeric_consistency.py"

# 控制字符残骸：`"\begin{cases}"` 写在非 raw 字符串里，`\b` 被 Python 吃成退格（\x08）。
# 这一类残骸不可见，一路带到 Word 被吞掉就成了肉眼可见的 `begincases`。
WRECK = "\x08egin{cases}"


def _run(script: str, *args: str) -> tuple[int, str]:
    p = subprocess.run([sys.executable, str(SCRIPTS / script), *args],
                       capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def _md(tmp_path: Path, name: str, formula: str, rows: str) -> Path:
    """一份含单条围栏公式的最小草稿（引子段够厚，免得别的闸的判据掺进来）。"""
    d = tmp_path / "草稿"
    d.mkdir(exist_ok=True)
    f = d / name
    f.write_text("## 测试节\n\n" + "测试节的正文" * 25
                 + "，测试量如下式（1-1）所示。\n\n"
                 f"```formula 1-1 | 测试量\n{formula}\n{rows}```\n", encoding="utf-8")
    return f


# ── ① 三个包装的退出码协议 ─────────────────────────────────────────────────
def test_三个包装对合规公式都返0(mini_project):
    f = add_formula_section(mini_project)
    for script in (SANITY, SYNTAX):
        rc, out = _run(script, str(f))
        assert rc == 0, f"{script} 对合规草稿返 {rc}：\n{out}"


def test_健全性闸阻断返2(tmp_path):
    """符号没有说明行 = 读者读不懂这条公式，阻断级。"""
    f = _md(tmp_path, "a.md", "P_{bound}=P_{grid}+P_{re}\n", "P_bound|边界（kW）\n")
    rc, out = _run(SANITY, str(f))
    assert rc == 2, out
    assert "symbol_undefined" in out, "命中键必须逐字出现在输出里（闸清单据此对账）"


def test_语法闸提示级返1(tmp_path):
    """渲染器不认的命令只是提示——清单可能没跟上渲染器，不该拦下出件。"""
    f = _md(tmp_path, "b.md", "Y_{a}=\\zzzz{P_{x}}\n", "Y_a|测试量\nP_x|测试功率（kW）\n")
    rc, out = _run(SYNTAX, str(f))
    assert rc == 1, out
    assert "unknown_command" in out


def test_三个包装的执行错误都归一为2(tmp_path, as_current_project):
    """围栏未闭合是**执行错误**：闸对这份稿子什么都没查完，绝不能返 0 或 1。

    Python 未捕获异常本身返 1，在本协议下会被聚合器读成「提示」——
    故每个入口都要包一层 try/except → 2（闸协议第一节）。
    """
    d = as_current_project / "草稿"
    bad = d / "坏围栏.md"
    bad.write_text("## 节\n\n" + "正文" * 60 + "。\n\n```formula 1-1 | 未闭合\nY=a\n",
                   encoding="utf-8")
    for script in (SANITY, SYNTAX):
        rc, out = _run(script, str(bad))
        assert rc == 2, f"{script} 对未闭合围栏返 {rc}（应为 2）：\n{out}"

    led = as_current_project / "配置" / "数值台账.json"
    led.write_text("{ 这不是 json", encoding="utf-8")
    rc, out = _run(NUMERIC)
    assert rc == 2, out
    assert "表达式无法求值/台账损坏" in out, "命中键必须逐字出现（NC-004）"


# ── ② 语法残骸：→2，--fix 之后 →0 ──────────────────────────────────────────
def test_语法残骸阻断且可自动修复(tmp_path):
    f = _md(tmp_path, "c.md",
            f"Z_{{c}}={WRECK} 1 & P_{{d}} \\ge Q_{{d}} \\\\ 0 & \\text{{otherwise}} \\end{{cases}}\n",
            "Z_c|分段判据\nP_d|判据功率（kW）\nQ_d|判据阈值（kW）\n")
    rc, out = _run(SYNTAX, str(f))
    assert rc == 2, out
    assert "latex_syntax" in out, "命中键必须逐字出现（FX-001）"

    rc, out = _run(SYNTAX, str(f), "--fix")
    assert rc == 0, f"--fix 之后仍未清零（修复要跑到不动点）：\n{out}"
    fixed = f.read_text(encoding="utf-8")
    assert "\\begin{cases}" in fixed and WRECK not in fixed
    assert Path(str(f) + ".bak").exists(), "改盘前必须留 .bak"


def test_自动修复不碰技术含义(tmp_path):
    """`\\left` 缺 `\\right` 补在哪端有歧义——只报告，不许自动改。"""
    f = _md(tmp_path, "d.md", "Y_{a}=\\left( P_{x}+P_{y}\n",
            "Y_a|测试量\nP_x|测试功率甲（kW）\nP_y|测试功率乙（kW）\n")
    before = f.read_text(encoding="utf-8")
    rc, out = _run(SYNTAX, str(f), "--fix")
    assert rc == 2, out
    assert f.read_text(encoding="utf-8") == before, "涉及技术含义的问题被自动改了"


# ── ③ 数值复算：无台账不阻断，数字对不上阻断 ───────────────────────────────
def test_无台账返0(as_current_project):
    assert not (as_current_project / "配置" / "数值台账.json").exists()
    rc, out = _run(NUMERIC)
    assert rc == 0, out
    assert "没有数值台账" in out


def test_数字与公式对不上返2(as_current_project):
    (as_current_project / "配置" / "数值台账.json").write_text(json.dumps({
        "常量": {"a": 10},
        "校验项": [{"名称": "测试量", "表达式": "a * b", "容差": 0.5,
                    "样本": [{"入": {"b": 3}, "值": 99, "出处": "测试表"}]}],
    }, ensure_ascii=False), encoding="utf-8")
    rc, out = _run(NUMERIC)
    assert rc == 2, out
    assert "数字与公式对不上" in out, "命中键必须逐字出现（NC-001）"


def test_台账与正文脱节只提示(as_current_project):
    """复算对得上、但这个数在草稿里根本找不到——台账与正文各说各话，提示级。"""
    (as_current_project / "配置" / "数值台账.json").write_text(json.dumps({
        "常量": {"a": 10},
        "校验项": [{"名称": "测试量", "表达式": "a * b", "容差": 0.5,
                    "样本": [{"入": {"b": 3}, "值": 30, "出处": "测试表"}]}],
    }, ensure_ascii=False), encoding="utf-8")
    rc, out = _run(NUMERIC)
    assert rc == 1, out
    assert "台账与正文脱节" in out, "命中键必须逐字出现（NC-002）"


# ── ④ 钩子：含残骸的草稿落盘即阻断 ─────────────────────────────────────────
def _hook(path: Path) -> tuple[int, str]:
    payload = json.dumps({"tool_name": "Write", "tool_input": {"file_path": str(path)}})
    p = subprocess.run([sys.executable, str(SCRIPTS / "hook_formula.py")],
                       input=payload, capture_output=True, text=True)
    return p.returncode, p.stdout + p.stderr


def test_钩子对含残骸草稿返2(as_current_project):
    f = add_formula_section(as_current_project)
    rc, _ = _hook(f)
    assert rc == 0, "合规草稿不该被钩子拦下"

    f.write_text(f.read_text(encoding="utf-8").replace(
        "Y_{b}=\\sum_{i=1}^{n}x_{i}",
        f"Y_{{b}}={WRECK} 1 & x_{{i}} \\ge 0 \\\\ 0 & \\text{{otherwise}} \\end{{cases}}"),
        encoding="utf-8")
    rc, out = _hook(f)
    assert rc == 2, f"含语法残骸的草稿落盘，钩子应返 2：\n{out}"
    assert "公式语法闸" in out, "应指明是语法层的问题（残骸可 --fix 自动修）"


def test_钩子对不含公式的文件不跑(as_current_project):
    cfg = json.loads((as_current_project / "配置" / "项目配置.json").read_text(encoding="utf-8"))
    first = min(cfg["章节"].values(), key=lambda c: c["章号"])
    rc, out = _hook(as_current_project / "草稿" / first["draft"])
    assert rc == 0 and not out.strip()


# ── ⑤ 副本与源漂移 → 开工预检报提示 ────────────────────────────────────────
def _fake_harness(tmp_path: Path) -> tuple[Path, Path]:
    """造一棵"假 harness + 兄弟公式模块"，不碰真副本。

    真副本躺在本仓的 `lib/scripts/formula_kit/`，改它来测漂移会在测试崩掉时
    留下一份被改坏的副本；而 doctor 的判据只认 `HARNESS_ROOT` 与它的兄弟目录，
    换个根就能整套测完。源目录做软链——只读，不会被写。
    """
    src = ROOT.parent / "公式模块"
    if not src.is_dir():
        pytest.skip("共用公式模块源不在，漂移比对无从测起")
    base = tmp_path / "假树"
    (base).mkdir()
    os.symlink(src, base / "公式模块")
    fake = base / "假harness"
    (fake / "lib" / "scripts").mkdir(parents=True)
    shutil.copytree(SCRIPTS / "formula_kit", fake / "lib" / "scripts" / "formula_kit")
    return fake, base


def _doctor_formula_kit(root: Path):
    import harness_doctor as HD
    old = HD.HARNESS_ROOT
    try:
        HD.HARNESS_ROOT = root
        return HD.check_formula_kit()
    finally:
        HD.HARNESS_ROOT = old


def test_副本与源一致时预检不报(tmp_path):
    fake, _ = _fake_harness(tmp_path)
    checks = _doctor_formula_kit(fake)
    assert [c.code for c in checks] == ["formula_kit_ok"], [c.__dict__ for c in checks]


def test_副本漂移时预检报提示不阻断(tmp_path):
    fake, _ = _fake_harness(tmp_path)
    cp = fake / "lib" / "scripts" / "formula_kit" / "sanity.py"
    cp.write_text(cp.read_text(encoding="utf-8") + "\n# 有人直接改了副本\n", encoding="utf-8")
    checks = _doctor_formula_kit(fake)
    assert [c.code for c in checks] == ["formula_kit_drift"], [c.__dict__ for c in checks]
    assert checks[0].level == "WARN", "副本漂移只提示不阻断——源在 harness 外面"
    assert "sanity.py" in checks[0].message


def test_源目录不在时跳过而不阻断(tmp_path):
    lone = tmp_path / "孤零零的harness"
    (lone / "lib" / "scripts").mkdir(parents=True)
    checks = _doctor_formula_kit(lone)
    assert [c.code for c in checks] == ["formula_kit_source_absent"]
    assert checks[0].level == "INFO", "单独拷走一份 harness 不该开不了工"


# ── ⑥ 接线本身 ─────────────────────────────────────────────────────────────
def test_两道新闸都进了出件链与阶段表():
    """闸建了没入口等于没建——两处入口逐个钉住。"""
    rel = (SCRIPTS / "release.py").read_text(encoding="utf-8")
    run = (SCRIPTS / "harness_run.py").read_text(encoding="utf-8")
    guard = (SCRIPTS / "hook_bash_draft_guard.py").read_text(encoding="utf-8")
    hook = (SCRIPTS / "hook_formula.py").read_text(encoding="utf-8")
    for prog in (SYNTAX, NUMERIC):
        assert prog in rel, f"release 闸链漏了 {prog}"
    assert '"check_formula_syntax"' in run and '"check_numeric_consistency"' in run
    assert SYNTAX in guard, "Bash 落盘绕得过语法闸"
    assert SYNTAX in hook, "Write 落盘绕得过语法闸"


def test_命中键与清单逐字一致():
    """清单（含未合并的 pending）里登记的命中键，闸必须真的发得出来。

    `命中键` 这一列的意义就是"与闸实际输出的字符串逐字相同"；对不上时
    `--hook` 过滤出空集合，钩子于是对一份有阻断级命中的稿子静默返 0。
    """
    import check_formula_sanity as F
    rows = [r for r in F._manifest_rows()
            if r.get("程序") in ("check_formula_syntax", "check_numeric_consistency")]
    assert rows, "FK 的清单条目不见了（闸清单.json 或 pending/FK.json）"
    syntax_src = (SCRIPTS / SYNTAX).read_text(encoding="utf-8")
    numeric_src = (SCRIPTS / NUMERIC).read_text(encoding="utf-8")
    import formula_kit.syntax as FKX
    for r in rows:
        key = r["命中键"]
        if r["程序"] == "check_formula_syntax":
            assert key in FKX.LEVEL, f"{key} 不是 formula_kit.syntax 的判据名"
            assert key in syntax_src
        else:
            import check_numeric_consistency as N
            assert key in {k for k, _ in N.KEYS.values()}, f"{key} 不在 KEYS 表里"
            assert key in numeric_src


def test_公式渲染器只转发不分叉():
    """真源在共用模块——本地改一行渲染逻辑，三个 harness 就此分叉。"""
    js = (SCRIPTS / "formula.js").read_text(encoding="utf-8")
    body = [ln for ln in js.splitlines()
            if ln.strip() and not ln.strip().startswith(("*", "/*", "//"))]
    assert body == ['module.exports = require("./formula_kit/formula.js");'], body
