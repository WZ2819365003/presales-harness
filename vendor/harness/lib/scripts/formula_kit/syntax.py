#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公式语法层审查：挂在「公式/算法生成」与「图表生成」之间的钩子。

## 为什么要在这个位置

各 harness 的闸里已经有一道 `sanity`（本包 sanity.py），它查的是**内容层**的错——
量纲不可乘、符号未定义、一符两定义。那道闸假定 LaTeX 本身是完整的。

本模块查的是**语法层**：LaTeX 命令还完不完整、分段函数闭没闭合、分支覆不覆盖。
这一类错在阶段出口查太晚——生图与装配都会拿着坏公式先跑一轮，等终审发现，
九张图与一份 docx 已经白出。所以挂成阶段之间的钩子，不放行就不进下一阶段。

## 语法残骸的根因（这是本模块存在的直接原因）

用户在交付的十份稿里逐一手改过 `begincases`、`mathopargmin`、`lvertE(\\pi)rvert`、
`varnothing` 这类残骸。它们不是生成模型写错的，是**写入路径**吃掉了反斜杠：

    Python 非 raw 字符串   "\\begin{cases}"  →  '\\x08egin{cases}'   （\\b = 退格）
                          "\\varnothing"    →  '\\x0barnothing'     （\\v = 垂直制表）
                          "\\arg\\min"      →  '\\x07rg\\min'       （\\a = 响铃）

控制字符不可见，一路带到 Word 被吞掉，就成了肉眼可见的 `begincases`。
因为 `\\b \\v \\a \\f \\n \\r \\t` 到控制字符的映射是**双射**，这一类残骸的
修复是可证明唯一的，因而允许自动修复；其余各类一律只报告。

## 五类检查

  latex_syntax        环境配对、\\left/\\right 配对、\\lvert/\\rvert 配对、花括号平衡、
                      控制字符残骸、裸命令残骸、\\operatorname 格式        （阻断）
  piecewise_logic     \\begin{cases} 分支是否覆盖全部情况、条件是否重复、有无兜底分支（提示）
  unknown_command     公式里出现渲染器不认的 \\命令                          （提示，本次新增）
  symbol_consistency  委托给 sanity（不重复实现）
  dimension           委托给 sanity（不重复实现）

## 本次移植改了什么（README 第一节 ①②③；判据本身一条没动）

1. **去掉对 hooks 插件包的依赖**：Finding 在本包内定义（继承 sanity.Finding，
   多带 原公式/修正建议/是否自动修复 三个字段），不再 import 各 harness 私有的
   `hooks/__init__.py`。钩子注册信息改由 `HOOK_SPEC` 暴露，谁要挂就自己登记。
2. **委托 sanity 改成直接 import 调用**，不再 `subprocess` 跑脚本再解析 stdout。
   旧做法的病：sanity 的打印格式一变，这里就静默失联——一条都转不出来，
   而钩子看起来照常"通过"。
3. **三种源码形态**：输入换成 corpus，围栏与行内公式一并查；围栏内的自动修复
   按**行**替换回围栏原位，不整块重写。
4. **新增 unknown_command**：渲染器支持的命令清单（supported_commands.json，
   由 formula.js 导出）不含的 `\\命令` 报提示。清单缺失则整条判据跳过——
   宁可不判，也不要因为清单没同步而批量误报。

## 自动修复的边界

**只修语法残骸，一律不碰技术含义。** 具体地：

  可自动修复：控制字符残骸、裸命令残骸、缺失的 \\end{...}
  只报告不改：\\left/\\right 不配对（补在哪端有歧义）、分段函数缺分支
              （补「否则」会改变数学含义）、符号与量纲的一切问题、未知命令

用户已经人工改过的内容不会被动到——自动修复按**具体残骸模式**定位替换，
不是整式重写；模式不命中就什么都不做。

用法（CLI）:
    python3 -m formula_kit.syntax --files 草稿/05.md [--fix] [--protocol three]
"""
from __future__ import annotations

import argparse
import json
import re
import shutil
import sys
from dataclasses import dataclass, asdict, field
from pathlib import Path

# 直接跑（`python3 .../syntax.py`）时没有包上下文，相对 import 会炸。见 sanity.py 同处注释。
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "formula_kit"

from . import corpus, protocol, sanity                       # noqa: E402

from .protocol import BLOCK, HINT                            # noqa: E402
from .sanity import Finding                                  # noqa: E402

STAGE = "after_formula"

# ── 控制字符 → 它原本所属的转义字母。Python 的 str 转义表，双射。
CTRL_TO_LETTER = {
    "\x07": "a", "\x08": "b", "\x0c": "f",
    "\n": "n", "\r": "r", "\t": "t", "\x0b": "v",
}

# ── 反斜杠被吃掉之后、控制字符也已被剥掉时剩下的裸残骸。
#    键是残骸正则，值是 (正确写法, 人读的说明)。
#    只收**在 LaTeX 里几乎不可能作为普通标识符出现**的串，避免误伤：
#    `begin{`、`operatorname`、`varnothing` 这些不会是变量名。
BARE_WRECKS = [
    (r"(?<![\\A-Za-z])begincases", r"\\begin{cases}", "`\\begin{cases}` 丢了反斜杠且花括号一并塌陷"),
    (r"(?<![\\A-Za-z])endcases", r"\\end{cases}", "`\\end{cases}` 丢了反斜杠且花括号一并塌陷"),
    (r"(?<![\\A-Za-z])begin\{", r"\\begin{", "`\\begin{` 丢了反斜杠"),
    (r"(?<![\\A-Za-z])end\{", r"\\end{", "`\\end{` 丢了反斜杠"),
    (r"(?<![\\A-Za-z])operatorname\{", r"\\operatorname{", "`\\operatorname{` 丢了反斜杠"),
    (r"(?<![\\A-Za-z])varnothing", r"\\varnothing", "`\\varnothing` 丢了反斜杠"),
    (r"(?<![\\A-Za-z])arnothing", r"\\varnothing", "`\\varnothing` 被 `\\v` 吃成 `arnothing`"),
    (r"(?<![\\A-Za-z])lvert", r"\\lvert", "`\\lvert` 丢了反斜杠"),
    (r"(?<![\\A-Za-z])rvert", r"\\rvert", "`\\rvert` 丢了反斜杠"),
    (r"(?<![\\A-Za-z])mathopargmin", r"\\operatorname*{arg\\,min}", "`\\mathop{\\arg\\min}` 整体塌陷"),
    (r"(?<![\\A-Za-z])mathopargmax", r"\\operatorname*{arg\\,max}", "`\\mathop{\\arg\\max}` 整体塌陷"),
    (r"(?<![\\A-Za-z])argmin(?![a-z])", r"\\arg\\min", "`\\arg\\min` 丢了反斜杠并粘连"),
    (r"(?<![\\A-Za-z])argmax(?![a-z])", r"\\arg\\max", "`\\arg\\max` 丢了反斜杠并粘连"),
]

# 成对的定界命令
PAIRED = [(r"\\left(?![a-zA-Z])", r"\\right(?![a-zA-Z])", r"\left", r"\right"),
          (r"\\lvert", r"\\rvert", r"\lvert", r"\rvert"),
          (r"\\lVert", r"\\rVert", r"\lVert", r"\rVert")]

# 兜底分支的写法。词表按**实测误报**扩过一轮：最早只收「其它/其他/否则」，
# 结果把两份已交付稿里写「其余」的正确分段函数判成缺覆盖——误报会让钩子被绕过去，
# 比漏报更伤。凡是中文里表达「剩下的情形」的常用写法都要收。
FALLBACK_RE = re.compile(
    r"其[它他余]|余下|剩余情形|以上均不|均不满足|否则|otherwise|else|default")

# 互补关系的成对算符：两个**单一条件**的分支分别用这两个算符、且操作数相同时，
# 二者恰好穷尽全部情形，不必再要兜底分支。
COMPLEMENT_PAIRS = [(r"\\in(?![a-zA-Z])", r"\\notin(?![a-zA-Z])"),
                    (r"∈", r"∉"),
                    (r"(?<![<>!\\])=(?!=)", r"\\neq(?![a-zA-Z])|≠|\\ne(?![a-zA-Z])")]

# 条件里出现这些即为复合条件——复合条件不能与另一条单一条件构成互补对。
CONJ_RE = re.compile(r"\\wedge|\\land|∧|且|\\cap|,|，|\;")

LEVEL = {"latex_syntax": BLOCK, "piecewise_logic": HINT, "unknown_command": HINT}


@dataclass
class SyntaxFinding(Finding):
    """语法层的一条问题。

    继承 sanity.Finding 的 code/level/file/line/msg（protocol 只认 level），
    另带交付要求的 Formula Check Report 三个字段。`kind` 是报告里的「问题类型」——
    委托来的条目 code 仍是 sanity 的判据名（dim_*/symbol_*），kind 归成
    dimension / symbol_consistency。
    """
    kind: str = ""
    expr: str = ""
    suggestion: str = ""
    auto_fixable: bool = False
    fixed: str = None

    # 报告字段名沿用交付要求里的中文（Formula Check Report 六项）
    @property
    def 位置(self) -> str:
        return self.loc

    @property
    def 原公式(self) -> str:
        return self.expr

    @property
    def 问题类型(self) -> str:
        return self.kind or self.code

    @property
    def 问题描述(self) -> str:
        return self.msg

    @property
    def 修正建议(self) -> str:
        return self.suggestion

    @property
    def 是否自动修复(self) -> bool:
        return self.auto_fixable

    def as_report(self) -> dict:
        return {"位置": self.位置, "原公式": self.原公式, "问题类型": self.问题类型,
                "问题描述": self.问题描述, "修正建议": self.修正建议,
                "是否自动修复": self.是否自动修复}


def _f(fm, kind, msg, suggestion, auto=False, fixed=None, code=None) -> SyntaxFinding:
    code = code or kind
    return SyntaxFinding(code, LEVEL.get(code, HINT), fm.file, fm.line, msg,
                         [], kind, fm.latex, suggestion, auto, fixed)


# ────────────────────────────────────────────── (1) LaTeX 语法完整性
def _ctrl_wrecks(src: str) -> list:
    """控制字符残骸 → [(原样, 修好, 说明)]。这一类修复可证明唯一。"""
    out = []
    for ch, letter in CTRL_TO_LETTER.items():
        if ch in ("\n",):          # 行间公式里换行是正常的，不算残骸
            continue
        for m in re.finditer(re.escape(ch) + r"([A-Za-z]*)", src):
            tail = m.group(1)
            out.append((m.group(0), "\\" + letter + tail,
                        "控制字符 %r 是 `\\%s` 被 Python 非 raw 字符串吃掉留下的" % (ch, letter)))
    return out


def check_latex_syntax(fm) -> list:
    src = fm.latex
    out = []

    # a) 控制字符残骸——可自动修复
    for raw, fixed, why in _ctrl_wrecks(src):
        out.append(_f(fm, "latex_syntax", why,
                      "把 %r 还原为 %r；并把产生它的写入代码改成 raw 字符串（r\"...\"）"
                      % (raw, fixed), True, src.replace(raw, fixed)))

    # b) 裸残骸——可自动修复
    for rx, right, why in BARE_WRECKS:
        if re.search(rx, src):
            out.append(_f(fm, "latex_syntax", why,
                          "改写为 `%s`" % right.replace("\\\\", "\\"),
                          True, re.sub(rx, right, src)))

    # c) \begin / \end 环境配对
    begins = re.findall(r"\\begin\s*\{([a-zA-Z*]+)\}", src)
    ends = re.findall(r"\\end\s*\{([a-zA-Z*]+)\}", src)
    for env in set(begins) | set(ends):
        nb, ne = begins.count(env), ends.count(env)
        if nb > ne:
            out.append(_f(fm, "latex_syntax",
                          "`\\begin{%s}` 出现 %d 次而 `\\end{%s}` 只有 %d 次，环境未闭合"
                          % (env, nb, env, ne),
                          "在公式末尾补 `\\end{%s}`" % env,
                          True, src.rstrip() + " \\end{%s}" % env))
        elif ne > nb:
            out.append(_f(fm, "latex_syntax",
                          "`\\end{%s}` 出现 %d 次而 `\\begin{%s}` 只有 %d 次，缺开始标记"
                          % (env, ne, env, nb),
                          "补 `\\begin{%s}`；补在哪一段有歧义，请人工确认" % env))

    # d) 成对定界命令
    for lrx, rrx, lname, rname in PAIRED:
        nl, nr = len(re.findall(lrx, src)), len(re.findall(rrx, src))
        if nl != nr:
            out.append(_f(fm, "latex_syntax",
                          "`%s` %d 个与 `%s` %d 个不配对" % (lname, nl, rname, nr),
                          "补齐缺失的一侧；补在哪个位置有歧义，请人工确认"))

    # e) 花括号平衡（不计被转义的 \{ \}）
    bare = re.sub(r"\\[{}]", "", src)
    if bare.count("{") != bare.count("}"):
        out.append(_f(fm, "latex_syntax",
                      "花括号不平衡：`{` %d 个、`}` %d 个" % (bare.count("{"), bare.count("}")),
                      "补齐缺失的花括号；补在哪一层有歧义，请人工确认"))

    # f) \operatorname 后必须跟花括号
    for m in re.finditer(r"\\operatorname\*?(?!\s*\{)", src):
        out.append(_f(fm, "latex_syntax",
                      "`\\operatorname` 后未接 `{`，该命令必须带花括号参数",
                      "写成 `\\operatorname{名称}`（取极值算符用 `\\operatorname*{arg\\,min}`）"))
    return out


# ─────────────────────────────────────────────── (2) 分段函数逻辑
def _cases_bodies(src: str) -> list:
    return re.findall(r"\\begin\s*\{cases\}(.*?)\\end\s*\{cases\}", src, re.S)


def check_piecewise(fm) -> list:
    src = fm.latex
    out = []
    for body in _cases_bodies(src):
        rows = [r.strip() for r in re.split(r"\\\\", body) if r.strip()]
        if len(rows) < 2:
            out.append(_f(fm, "piecewise_logic",
                          "分段函数只有 %d 个分支，分段没有意义" % len(rows),
                          "补足分支，或改写成非分段的表达式"))
            continue

        conds = []
        for r in rows:
            parts = r.split("&", 1)
            conds.append(parts[1].strip() if len(parts) == 2 else "")

        # 缺条件的行：分段函数每一行都要有条件，除非它是兜底行
        for k, cd in enumerate(conds):
            if not cd:
                out.append(_f(fm, "piecewise_logic",
                              "第 %d 个分支没有写条件（`&` 右侧为空）" % (k + 1),
                              "补上该分支的成立条件；若它是兜底分支请写明「其它」"))

        # 条件重复 → 不互斥
        seen = {}
        for k, cd in enumerate(conds):
            key = re.sub(r"\s|\\[,;!]|\\quad|\\qquad", "", cd)
            if key and key in seen:
                out.append(_f(fm, "piecewise_logic",
                              "第 %d 与第 %d 个分支的条件相同，分支不互斥" % (seen[key] + 1, k + 1),
                              "改写其中一个分支的条件，或合并这两个分支"))
            elif key:
                seen[key] = k

        # 覆盖性：有兜底分支即认为覆盖；否则看比较符能否拼出全序
        has_fallback = any(FALLBACK_RE.search(cd) for cd in conds)
        if not has_fallback and not _looks_exhaustive(conds):
            out.append(_f(fm, "piecewise_logic",
                          "分支条件未覆盖全部情况，且没有兜底分支——落在缝隙里的取值无定义",
                          "补一个兜底分支，形如 `& \\text{其它}`；"
                          "补什么值属于技术含义，须人工确认后再写"))
    return out


def _norm(c: str) -> str:
    return re.sub(r"\s|\\[,;!]|\\quad|\\qquad|\\left|\\right|\\,", "", c)


def _complementary_pair(conds: list) -> bool:
    """是否存在一对**单一条件**的分支恰好互补（∈/∉、=/≠）。

    必须两边都是单一条件：`F_1 = F(\\pi)` 与 `F_1 \\neq F(\\pi) \\wedge F_2 \\neq \\varnothing`
    看着像一对，但后者多带一个合取项、把范围收窄了，二者并不穷尽——这正是实测中
    真实存在的缺口（`F_1 \\neq F(\\pi)` 且 `F_2 = \\varnothing` 无定义），不能当成覆盖。
    """
    simple = [(_norm(c), c) for c in conds if c and not CONJ_RE.search(c)]
    for pos_rx, neg_rx in COMPLEMENT_PAIRS:
        for na, ca in simple:
            if not re.search(pos_rx, ca):
                continue
            operands = _norm(re.sub(pos_rx, "\x00", ca))
            for nb, cb in simple:
                if cb is ca or not re.search(neg_rx, cb):
                    continue
                if _norm(re.sub(neg_rx, "\x00", cb)) == operands:
                    return True
    return False


def _looks_exhaustive(conds: list) -> bool:
    """启发式：互补的比较符或互补的集合关系即认为覆盖。

    刻意保守——判不准时返回 False 只多提示一条。但**误报比漏报更伤**：
    钩子一旦经常误报就会被绕过去，因而每发现一类真实误报都要把它收进来。
    已按实测扩过两次：加了「其余」类兜底词、加了 ∈/∉ 与 =/≠ 的互补判定。
    真正的覆盖性证明需要符号计算，不在本模块的射程内。
    """
    if _complementary_pair(conds):
        return True
    ge = any(re.search(r"\\ge(?![a-z])|\\geq|≥|>=", c) for c in conds)
    le = any(re.search(r"\\le(?![a-z])|\\leq|≤|<=", c) for c in conds)
    gt = any(re.search(r"(?<![<>=\\])>", c) for c in conds)
    lt = any(re.search(r"(?<![<>=\\])<", c) for c in conds)
    eq = any(re.search(r"(?<![<>!\\])=(?!=)", c) for c in conds)
    # ≥ 配 <，或 ≤ 配 >，边界不落空；> 配 < 缺等号那一点，不算覆盖
    return (ge and lt) or (le and gt) or (gt and lt and eq)


# ─────────────────────────────────── (3) 渲染器不认的命令（本次新增）
DEFAULT_COMMANDS_JSON = "supported_commands.json"


def load_commands(path=None):
    """读渲染器支持的命令清单。

    找不到就返回 None → **整条判据跳过**。清单是 formula.js 导出的，
    渲染器升级而清单没同步时，宁可不判也不要批量误报把人逼得绕过闸。
    接受三种 JSON：`["frac", ...]`、`{"commands": [...]}`、`{"frac": {...}}`。
    """
    cands = []
    if path:
        cands = [Path(path)]
    else:
        here = Path(__file__).resolve().parent
        cands = [here / DEFAULT_COMMANDS_JSON, here.parent / DEFAULT_COMMANDS_JSON]
    for p in cands:
        if not p.exists():
            continue
        data = json.loads(p.read_text(encoding="utf-8"))
        if isinstance(data, dict):
            names = data.get("commands") or data.get("supported") or list(data.keys())
        else:
            names = data
        return {str(n).lstrip("\\") for n in names}
    return None


_CMD_RE = re.compile(r"\\([A-Za-z]+)")


def check_unknown_command(fm, commands) -> list:
    if not commands:
        return []
    out, seen = [], set()
    for m in _CMD_RE.finditer(fm.latex):
        name = m.group(1)
        if name in commands or name in seen:
            continue
        seen.add(name)
        out.append(_f(fm, "unknown_command",
                      "`\\%s` 不在渲染器支持的命令清单里——渲染时会漏成英文单词或空框" % name,
                      "换成清单里的等价命令；确属渲染器该支持的，去 formula.js 补齐并重新导出清单"))
    return out


# ──────────────────────── (4)(5) 符号一致性与量纲：委托 sanity，不重复实现
def delegate_sanity(c, strictness=sanity.LOOSE, units=None) -> list:
    """不重复实现——sanity 已覆盖这两类，**直接 import 调用**并转成 SyntaxFinding。

    旧实现是 subprocess 跑脚本再按正则解析 stdout：sanity 的打印格式一变就静默
    失联，一条都转不出来，而钩子看起来照常"通过"。函数调用没有这个失效面。
    """
    out = []
    for s in sanity.check(c, strictness, units):
        kind = "dimension" if s.code.startswith("dim_") else "symbol_consistency"
        fd = SyntaxFinding(s.code, s.level, s.file, s.line,
                           "[%s] %s" % (s.code, s.msg), list(s.sites), kind,
                           "（见该行公式）",
                           "按提示修正；符号与量纲涉及技术含义，本模块不自动修改", False, None)
        out.append(fd)
    return out


# ────────────────────────────────────────────────────────────── 入口
def check(c, commands=None, delegate=True, strictness=sanity.LOOSE, units=None) -> list:
    """库 API：Corpus → SyntaxFinding 列表。"""
    out = []
    for fm in c.formulas:
        out += check_latex_syntax(fm)
        out += check_piecewise(fm)
        out += check_unknown_command(fm, commands)
    if delegate:
        out += delegate_sanity(c, strictness, units)
    return out


def run(paths, commands=None, delegate=True, strictness=sanity.LOOSE, units=None) -> list:
    """便捷入口：路径列表 → Finding 列表（钩子调用方用）。"""
    return check(corpus.build(paths, units), commands, delegate, strictness, units)


def fix(path, findings) -> int:
    """只改 `auto_fixable=True` 的那些，且**按行**定位替换。

    不整式重写——模式不命中就什么都不做，因而不会覆盖人工已改好的内容。
    按行替换是为了围栏：围栏里的算式是独立一行，整块替换会把符号说明行一起卷进来。
    """
    p = Path(path)
    text = p.read_text(encoding="utf-8")
    # 🔥 与 corpus 一致：只按 \n 切。splitlines 会在残骸字符处断行，改完写回就错位
    lines = text.split("\n")
    n = 0
    for f in findings:
        if not f.auto_fixable or f.fixed is None:
            continue
        if f.file and f.file != p.name:
            continue
        i = f.line - 1
        if 0 <= i < len(lines) and f.expr in lines[i]:
            lines[i] = lines[i].replace(f.expr, f.fixed, 1)
            n += 1
            continue
        # 行号对不上（同一行已被前一条修复改过、或调用方给的 findings 来自旧版本）
        # 时退回"全文第一处命中的行"。始终改 lines、不碰原始 text——两套缓冲各改各的，
        # 后写的那份会把前一条修复整个覆盖掉。
        for j, ln in enumerate(lines):
            if f.expr in ln:
                lines[j] = ln.replace(f.expr, f.fixed, 1)
                n += 1
                break
    if n:
        p.write_text("\n".join(lines), encoding="utf-8")
    return n


HOOK_SPEC = {
    "name": "formula_checker",
    "stage": STAGE,
    "run": run,
    "fix": fix,
    "desc": "公式语法完整性、分段逻辑覆盖、未知命令、符号一致性与量纲（后两类委托 sanity）",
}


def report(findings, fixed_total: int, did_fix: bool) -> None:
    print("=" * 60)
    print("Formula Check Report · 阶段 %s" % STAGE)
    print("=" * 60)
    if not findings:
        print("✅ 未发现问题")
        return
    auto = sum(1 for f in findings if f.是否自动修复)
    print("共 %d 项：可自动修复 %d 项，需人工确认 %d 项%s\n"
          % (len(findings), auto, len(findings) - auto,
             ("；本次已自动修复 %d 处" % fixed_total) if did_fix else ""))
    by_kind = {}
    for f in findings:
        by_kind.setdefault(f.问题类型, []).append(f)
    for kind, fs in by_kind.items():
        print("── %s（%d 项）" % (kind, len(fs)))
        for f in fs:
            print("  公式位置  : %s" % f.位置)
            print("  原公式    : %s" % (f.原公式[:110] + ("…" if len(f.原公式) > 110 else "")))
            print("  问题类型  : %s" % f.问题类型)
            print("  问题描述  : %s" % f.问题描述)
            print("  修正建议  : %s" % f.修正建议)
            print("  是否自动修复: %s" % ("是" if f.是否自动修复 else "否（涉及技术含义，须人工确认）"))
            print()
    if auto and not did_fix:
        print("提示：加 --fix 可自动修复上述 %d 项语法残骸（改盘前自动留 .bak）。" % auto)


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="公式语法层审查（可自动修复语法残骸）")
    protocol.add_protocol_args(ap)
    ap.add_argument("--fix", action="store_true", help="顺带自动修复可确定修复的问题")
    ap.add_argument("--no-delegate", action="store_true", help="不跑委托给 sanity 的两类")
    ap.add_argument("--strictness", choices=[sanity.LOOSE, sanity.STRICT],
                    default=sanity.LOOSE)
    ap.add_argument("--units-json", default=None)
    ap.add_argument("--commands-json", default=None, help="渲染器命令清单；缺省找同目录的")
    ap.add_argument("--json", action="store_true")
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)

    try:
        paths = protocol.require_files(a, ap)
        units = sanity.load_units(a.units_json) if a.units_json else None
        commands = load_commands(a.commands_json)
        c = corpus.build(paths, units)
        findings = check(c, commands, not a.no_delegate, a.strictness, units)
        fixed_total = 0
        if a.fix:
            # 🔥 修完必须重扫，退出码按重扫结果算。两个原因（投标接线时实测）：
            #   · 控制字符残骸会派生出「\end{cases} 有 1 个而 \begin{cases} 有 0 个」这类伴生项，
            #     按修复前的清单算会让"修好了"的那一趟照样返 2；
            #   · fix() 同一行只落第一条残骸（按残骸串定位替换，不整式重写），一行两处要修两轮。
            # 所以循环：修 → 重扫 → 还有可修项再修，最多 5 轮（每轮至少消掉一条，不会死循环）。
            backed_up = set()
            for _round in range(5):
                fixed_round = 0
                for p in paths:
                    todo = [f for f in findings if f.auto_fixable and f.file == Path(p).name]
                    if todo:
                        if p not in backed_up:
                            shutil.copy2(str(p), str(p) + ".bak")
                            backed_up.add(p)
                        fixed_round += fix(p, todo)
                if not fixed_round:
                    break
                fixed_total += fixed_round
                c = corpus.build(paths, units)
                findings = check(c, commands, not a.no_delegate, a.strictness, units)
    except Exception as e:                                   # noqa: BLE001
        print("❌ check_formula_syntax 执行错误：%s: %s" % (type(e).__name__, e))
        return protocol.error_code(a.protocol)

    if a.json:
        print(json.dumps({"stage": STAGE, "已自动修复": fixed_total,
                          "Formula Check Report": [f.as_report() for f in findings]},
                         ensure_ascii=False, indent=2))
    else:
        report(findings, fixed_total, a.fix)
    # 没开 --fix 时可修项仍是命中（改盘要人点头）；开了 --fix 则 findings 已是重扫结果
    return protocol.exit_code(findings, a.protocol)


if __name__ == "__main__":
    raise SystemExit(main())
