#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公式：LaTeX 渲染、七类健全性判据、md↔docx 回流等价。

**回流那组是本批最要紧的**：把公式渲染升级成真数学对象后，生成端开始产出
`m:f`/`m:nary`/`m:rad`/`m:sSup`，而 `docx_to_md._math_text()` 原先只认 `m:r` 与
`m:sSub`——升级渲染而不同步升级反解，等于亲手打断刚建成的回流闭环。
2026-08-20 实测：三个含公式的章节当场全部报差异。
"""
from __future__ import annotations

import re
import subprocess
import sys
import zipfile
from pathlib import Path
from xml.etree import ElementTree as ET

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
sys.path.insert(0, str(SCRIPTS))
import check_formula_sanity as F  # noqa: E402
import docx_to_md as D  # noqa: E402

from conftest import FORMULA_NAMES  # noqa: E402


def _corpus(tmp_path, text: str):
    p = tmp_path / "t.md"
    p.write_text(text, encoding="utf-8")
    return F.build_corpus([p])


def _kinds(tmp_path, text: str) -> set[str]:
    return {k for k, _, _, _ in F.check(_corpus(tmp_path, text))}


HEAD = "## 节\n\n" + "节的正文" * 30 + "，某量如下式（1-1）所示。\n\n"


# ── LaTeX 子集渲染 ─────────────────────────────────────────────────────────
@pytest.mark.parametrize("expr,cls", [
    (r"\frac{a}{b}", "MathFraction"),
    (r"\sum_{i=1}^{n}x_{i}", "MathSum"),
    (r"\sqrt{x}", "MathRadical"),
    (r"x^{2}", "MathSuperScript"),
    (r"x_{i}^{2}", "MathSubSuperScript"),
    (r"x_{i}", "MathSubScript"),
])
def test_latex_builds_expected_node(expr, cls):
    """每种语法都要构造出对应的 docx 类，不能退化成一行 MathRun 文字。"""
    js = (f"const {{parseFormula}}=require({str(SCRIPTS / 'formula.js')!r});"
          f"const r=parseFormula({expr!r});"
          "const seen=new Set();(function w(n){if(!n||typeof n!=='object')return;"
          "seen.add(n.constructor&&n.constructor.name);"
          "for(const k of Object.keys(n))w(n[k]);})(r.math);"
          "console.log([...seen].join(','));")
    r = subprocess.run(["node", "-e", js], capture_output=True, text=True, cwd=ROOT)
    assert r.returncode == 0, r.stderr[:200]
    assert cls in r.stdout, f"{expr} 未构造 {cls}，实际：{r.stdout.strip()[:120]}"


def test_delivered_docx_has_real_math_structures():
    """交付件里必须真有分式与求和——否则等于公式仍是一行文字。"""
    docx = next(ROOT.glob("projects/20260806_*/输出/新能源*.docx"), None)
    if docx is None:
        pytest.skip("无交付件")
    xml = zipfile.ZipFile(docx).read("word/document.xml").decode("utf-8")
    assert xml.count("<m:f>") >= 4, "分式数不足——公式可能退回了纯文本渲染"
    assert xml.count("<m:nary>") >= 5, "求和数不足"
    assert xml.count("<m:sSub>") >= 40, "下标数不足"


# ── 七类失效模式：各一正一反 ───────────────────────────────────────────────
def test_symbol_undefined_hits(tmp_path):
    t = HEAD + "```formula 1-1 | 某式\nP_{bound}=P_{grid}+P_{re}\nP_bound|边界（kW）\n```\n"
    assert "symbol_undefined" in _kinds(tmp_path, t)


def test_symbol_undefined_passes_when_declared(tmp_path):
    t = (HEAD + "```formula 1-1 | 某式\nP_{bound}=P_{grid}+P_{re}\n"
         "P_bound|边界（kW）\nP_grid|市电（kW）\nP_re|新能源（kW）\n```\n")
    assert "symbol_undefined" not in _kinds(tmp_path, t)


def test_index_subscript_not_required_to_be_declared(tmp_path):
    """`w_{ahp,j}` 与符号表的 `w_ahp` 是同一个量——索引不是新符号。

    不剥索引的话，每个带 i/j/k/t 的符号都要单列一行，闸变成噪声源。
    """
    t = (HEAD + "```formula 1-1 | 某式\nS=\\sum_{j=1}^{n}w_{ahp,j}x_{j}\n"
         "S|评分\nw_ahp|主观权重\nx|标准化值\n```\n")
    assert "symbol_undefined" not in _kinds(tmp_path, t)


def test_symbol_two_units_hits(tmp_path):
    t = (HEAD + "```formula 1-1 | 甲式\nA=P_{x}\nP_x|功率（kW）\nA|甲（kW）\n```\n\n"
         "## 乙节\n\n" + "乙节正文" * 30 + "，某量如下式（1-2）所示。\n\n"
         "```formula 1-2 | 乙式\nB=P_{x}\nP_x|功率（MW）\nB|乙（MW）\n```\n")
    assert "symbol_two_units" in _kinds(tmp_path, t)


def test_symbol_two_definitions_hits(tmp_path):
    t = (HEAD + "```formula 1-1 | 甲式\nY=a+b\nY|某量\na|甲\nb|乙\n```\n\n"
         "## 乙节\n\n" + "乙节正文" * 30 + "，某量如下式（1-2）所示。\n\n"
         "```formula 1-2 | 乙式\nY=c-d\nY|某量\nc|丙\nd|丁\n```\n")
    assert "symbol_two_definitions" in _kinds(tmp_path, t)


def test_dim_mismatch_addsub_hits(tmp_path):
    t = (HEAD + "```formula 1-1 | 某式\nY=P_{a}+T_{b}\n"
         "Y|某量（kW）\nP_a|功率（kW）\nT_b|时长（h）\n```\n")
    assert "dim_mismatch_addsub" in _kinds(tmp_path, t)


def test_energy_over_time_is_not_conversion_error(tmp_path):
    """`E/T` 得到的就是功率，不需要 /60——旧规则会误报。"""
    t = (HEAD + "```formula 1-1 | 某式\nP_{max}=\\frac{E_{t}-E_{a}}{T_{r}}\n"
         "P_max|功率上限（kW）\nE_t|电量上限（kWh）\nE_a|已发生电量（kWh）\nT_r|剩余时长（h）\n```\n")
    assert "dim_conversion_missing" not in _kinds(tmp_path, t)


def test_case_is_significant_in_notation(tmp_path):
    """`T` 是时段总数、`t` 是时段序号，是标准约定，不该判成"两种记号"。"""
    t = (HEAD + "```formula 1-1 | 某式\nY=\\sum_{t=1}^{T}x_{t}\n"
         "Y|某量\nT|时段总数\nt|时段序号\nx|某项\n```\n")
    assert "symbol_two_notations" not in _kinds(tmp_path, t)


# ── 公式引出句 ─────────────────────────────────────────────────────────────
def _style(tmp_path, text: str) -> set[str]:
    import check_report_style as R
    p = tmp_path / "t.md"
    p.write_text(text, encoding="utf-8")
    return {c for c, _, _ in R.analyze(p, {}, [])}


def test_formula_without_lead_in_is_blocking(tmp_path):
    t = "## 节\n\n```formula 1-1 | 某式\nY=a\nY|某量\na|甲\n```\n"
    assert "公式无引出句" in _style(tmp_path, t)


def test_formula_lead_in_must_name_and_number(tmp_path):
    bad = "## 节\n\n" + "节的正文" * 30 + "，具体如下：\n\n" \
          "```formula 1-1 | 供电保障边界\nY=a\nY|某量\na|甲\n```\n"
    cats = _style(tmp_path, bad)
    assert "公式引出句不合体例" in cats
    assert "公式引出句以冒号收尾" in cats
    assert "公式引出句未出现名称" in cats


def test_compliant_formula_lead_in_passes(tmp_path):
    ok = ("## 节\n\n" + "节的正文" * 30 + "。供电保障边界如下式（1-1）所示。\n\n"
          "```formula 1-1 | 供电保障边界\nY=a\nY|某量\na|甲\n```\n")
    cats = _style(tmp_path, ok)
    assert not {c for c in cats if c.startswith("公式")}


# ── 回流等价：结构而非字符串 ───────────────────────────────────────────────
def _omath_of(docx: Path):
    root = ET.fromstring(zipfile.ZipFile(docx).read("word/document.xml"))
    return [e for e in root.iter(D.M + "oMath")]


def test_roundtrip_preserves_formula_structure():
    """md → docx → md 的公式必须结构等价。

    比对的是**规范化后的 LaTeX 串**，不是原始字符串：`\\le` 与 `\\leq`、
    run 的切分合并、冗余空白都不可逆，比字符串会永久红。
    """
    docx = next(ROOT.glob("projects/20260806_*/输出/新能源*.docx"), None)
    draft = ROOT / "projects/20260806_新能源云计算中心算电协同/草稿"
    if docx is None or not draft.exists():
        pytest.skip("无交付件")

    src = []
    for f in sorted(draft.glob("0*.md")):
        for m in re.finditer(r"^```formula[^\n]*\n([^\n]+)\n", f.read_text(encoding="utf-8"), re.M):
            src.append(m.group(1).strip())
    back = [D._math_text(e) for e in _omath_of(docx)]

    def norm(s: str) -> str:
        s = re.sub(r"\\leq\b", r"\\le", s)
        s = re.sub(r"\\geq\b", r"\\ge", s)
        return re.sub(r"\s+", "", s)

    assert len(src) == len(back), f"源码 {len(src)} 个公式、docx 里 {len(back)} 个"
    for a, b in zip(src, back):
        assert norm(a) == norm(b), f"结构不等价：\n  源码 {a}\n  回流 {b}"


def test_roundtrip_recovers_formula_name(as_current_formula_project):
    """名称只在源码里（版面上只有编号），回流须按编号取回，否则每回流一次丢一次。

    原先写死断言 `names["4-1"] == "供电保障边界"`——那是算电协同第四章的公式名，
    可 `_formula_names()` 读的是 `.current_project` 指向项目的草稿：
    换个当前项目就永远读不到那一条。现在从夹具项目自己的草稿里读自己的名字。
    """
    names = D._formula_names()
    assert names, "未能从草稿读出公式名称"
    for 编号, 名称 in FORMULA_NAMES.items():
        assert names.get(编号) == 名称, f"式（{编号}）的名称未取回：{names}"


def test_full_roundtrip_is_lossless(as_current_formula_project):
    """md → docx → md 逐字节等价——这是回流闭环的收口断言。

    原先拿的是算电协同 `输出/` 里那份**已经躺在盘上的**交付件，跟当前项目的草稿比：
    两者不同源时必红，同源也只是碰巧。现在在夹具项目里现渲染一份再比，
    验的是"这一版渲染端与这一版反解端等价"，与任何真实项目无关。

    收口用 `--fail-on-diff` 的退出码，不看 stdout 里有没有 `≠`——
    钩子层早就定过规矩：判据归闸，调用方只读退出码。
    """
    gen = subprocess.run(["node", str(SCRIPTS / "generate_docx.js"), "all"],
                         capture_output=True, text=True, cwd=ROOT)
    assert gen.returncode == 0, f"夹具项目渲染失败：{gen.stdout[-400:]}{gen.stderr[-300:]}"
    docx = as_current_formula_project / "中间件" / "待发布" / "最小项目.docx"
    assert docx.exists(), "生成器未把交付件落在 中间件/待发布/"

    r = subprocess.run([sys.executable, str(SCRIPTS / "docx_to_md.py"), str(docx),
                        "--diff", "--fail-on-diff"], capture_output=True, text=True)
    assert r.returncode == 0, f"回流有差异：\n{r.stdout}"
