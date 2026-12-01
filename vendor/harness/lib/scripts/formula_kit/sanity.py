#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公式与变量健全性闸：查"排得漂亮但数学上错"的那一类。

**为什么必须单列一道闸**：渲染类问题（空占位框、漏成字面单词、字符割裂）
已由 formula.js 与写后闸覆盖；但**内容类错误一条都挡不住**——LaTeX 引擎
会把它们排得漂漂亮亮地错，而这恰恰是让材料站不住的那类。

判据来自实测错误的**失效模式抽象**，不是针对某条公式打补丁：

  dim_conversion_missing  功率量纲 × 时间量纲相乘，式中却无 60/3600 换算系数
                          （实测 5 处：多资源 4 条 + 可行域 1 条。根因是
                           "表里标 min、公式按 h 推导"的习惯性割裂）
  dim_mismatch_mul        相乘两项的量纲不可乘（实测：晴空模型 kW × W/m²）
  dim_mismatch_addsub     加减两侧量纲不同（实测：MW 分位数 + 无量纲覆盖率差）
  symbol_undefined        符号在公式里出现，却没有交代它是什么量
                          （实测：L_net_pv 只出现一次、无定义）
  symbol_two_notations    同一个量两种记号（实测：P_pv^meas 与 P_{pv,meas}）
  symbol_two_definitions  同一符号被两条公式各自定义为不同表达式
                          （实测：区间上下界 L(t)/U(t) 有两套互不相同的生成式）
  symbol_two_units        同一符号被标了两种单位（kW 与 MW 差 1000 倍）

**刻意不做的**：领域知识错误（DFT 核用连续频率）判不了；加权和分项是否
同尺度、范数内分量量纲是否一致，需人判，留在验收报告的判断项清单里。

## 本次移植改了什么（README 第一节 ①②③④；判据本身一条没动）

1. **输入换成 Corpus**：不再自己按行找 `[FORMULA:]`，三种源码形态由
   `corpus.build` 统一抽。围栏稿从此不再静默假绿。
2. **UNIT_KIND 可外扩**：`--units-json` 传 `{单位: 量纲}`，机制层与行业解耦。
3. **级别与退出码**：每条 Finding 带级别，退出码由 protocol 决定（0/1 或 0/1/2）。
4. **symbol_undefined 加 strictness**：
     loose  = 专利口径——语义核在正文任意处出现过即算已交代（默认）
     strict = 售前口径——必须有符号说明行，或正文里有带定义提示词的定义句。
   两个口径都要留：专利的正文是连续叙述，收紧会批量误报；售前的正文是围栏
   加说明行，放松会静默放行（"正文顺手提一句"不等于"其中 X 为……"）。

用法（库）:
    from formula_kit import corpus, sanity
    findings = sanity.check(corpus.build(paths), strictness="strict")

用法（CLI）:
    python3 -m formula_kit.sanity --files 草稿/05.md --protocol three
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

# 三个 harness 里这些文件既被 `python3 -m formula_kit.sanity` 调，也被薄包装
# `import formula_kit.sanity` 调，还可能被人直接 `python3 .../sanity.py` 跑。
# 直接跑时没有包上下文，相对 import 会当场炸——补上 sys.path 与 __package__，
# 三种跑法就都走同一条 import 路径（不然"能不能跑"取决于谁怎么调，最难查）。
if __package__ in (None, ""):
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    __package__ = "formula_kit"

from . import corpus, protocol                               # noqa: E402

from .corpus import UNIT_KIND, _flat, CorpusError            # noqa: E402,F401
from .protocol import BLOCK, HINT                            # noqa: E402

# 功率 × 时间 = 电量，但**仅当单位不配套时**才需要换算系数。
# kW×h 就是 kWh、MW×h 就是 MWh，写个 /1 反而是错的；kW×min 才必须带 60。
# 原先这里只按「功率·时间」这对量纲判，不看具体单位，于是把完全正确的
# MW×h 一并报了出来（实测在一份储能稿里连报 3 处，全是误报）。
# 判据因此下沉到单位串本身：时间单位为小时时配套，为分/秒时才要系数。
NEEDS_60 = {("功率", "时间")}
_HOUR_UNITS = {"h", "小时"}
CONV_RE = re.compile(r"\b(60|3600|1000|24)\b")
# 运算符命令不是符号，混进乘法项会把 \Delta P 之类拆错
_OPS = {"cdot", "times", "frac", "left", "right", "sum", "prod", "min", "max",
        "exp", "log", "ln", "sqrt", "quad", "mathrm", "mathbf", "mathbb", "text",
        "big", "Big", "bigcup", "bigcap", "cup", "cap", "int", "lim", "arg",
        "hat", "bar", "tilde", "operatorname", "mathcal", "in", "forall", "exists"}

# 相乘不可组合的量纲对（结果无物理意义）
BAD_MUL = {("功率", "辐照"), ("电量", "辐照"), ("功率", "温度"), ("电量", "温度")}

# 级别缺省表。阻断的三条都是"读者会当场读错"的错；量纲三项与记号统一是
# 启发式分析（存在代数等价、归一化比值等判不了的情况），只给提示。
LEVEL = {
    "symbol_undefined": BLOCK,
    "symbol_two_definitions": BLOCK,
    "symbol_two_units": BLOCK,
    "dim_conversion_missing": HINT,
    "dim_mismatch_mul": HINT,
    "dim_mismatch_addsub": HINT,
    "symbol_two_notations": HINT,
}

LOOSE = "loose"
STRICT = "strict"


@dataclass
class Finding:
    """一条判据命中。`sites` 是可选的多处定位（一符两定义要点出全部出处）。"""
    code: str
    level: str
    file: str
    line: int
    msg: str
    sites: list = field(default_factory=list)      # [(文件, 行号)]

    @property
    def loc(self) -> str:
        if not self.file:
            return "（跨文件）"
        return "%s:%d" % (self.file, self.line) if self.line else self.file

    def as_dict(self) -> dict:
        return {"code": self.code, "level": self.level, "file": self.file,
                "line": self.line, "msg": self.msg,
                "sites": ["%s:%d" % s for s in self.sites]}

    def __str__(self) -> str:
        return "[%s·%s] %s: %s" % (self.level, self.code, self.loc, self.msg)


def _mk(code, file, line, msg, sites=None) -> Finding:
    return Finding(code, LEVEL.get(code, HINT), file, line, msg, list(sites or []))


# ── 量纲 ───────────────────────────────────────────────────────────────────
def _mul_terms(src: str) -> list:
    """粗切乘法项组：按 + − = 拆成加法项，再按 · × 与相邻并列拆乘法因子。

    不做真正的表达式解析——目标是发现"功率符号和时间符号出现在同一个乘积里"，
    过度精确反而会因括号嵌套而漏判。
    """
    # 先把运算符命令抹成空格再切词。两处都栽过跟头：
    #   不抹 → `\Delta P` 被拆成 \Delta 和 P 两个 token，对不上单位表里的
    #          `DeltaP`，功率项找不到，dim_conversion_missing 整条失效；
    #   抹得晚 → 「命令+相邻标识符」的贪心规则会把 `\cdot T_{d}` 也粘成一个
    #          token，时间项又丢了。抹在切词之前，两个问题一起解决。
    src = re.sub(r"\\(?:" + "|".join(sorted(_OPS, key=len, reverse=True)) + r")\b",
                 " ", src)
    groups = []
    for part in re.split(r"[+=]|(?<![\^_{])-(?![\d])", src):
        toks = re.findall(
            r"\\?[A-Za-zα-ωΑ-Ω][A-Za-z0-9]*\s*(?:[A-Za-z][A-Za-z0-9]*)?"
            r"(?:_\{?[^}\s]*\}?)?(?:\^\{?[^}\s]*\}?)?", part)
        if len(toks) >= 2:
            groups.append(toks)
    return groups


def _units_matched(kinds: dict, units: dict) -> bool:
    """功率×时间这一对，其具体单位是否已经配套（不需要换算系数）。

    配套 = 时间单位是小时。kW×h→kWh、MW×h→MWh 都是恒等的，
    此时再要求写 /60 或 /3600 反而把式子写错。
    """
    for tok in kinds.get("时间", []):
        if units.get(_flat(tok)) not in _HOUR_UNITS:
            return False
    return bool(kinds.get("时间"))


def check_dimensions(c, units: dict, unit_kind: dict) -> list:
    out = []
    for f in c.display():
        src = f.latex
        has_conv = bool(CONV_RE.search(src))
        for grp in _mul_terms(src):
            # 主符重复 = 归一化比值。`S_{rated}·G_{cs}/G_{STC}` 里两个 G 相除得
            # 无量纲比，整式量纲是对的；只按单位表看会判成"功率×辐照"而误报。
            # 靠单位表识别不了，因为 G_{STC} 这类基准值往往根本没标单位。
            stems = [re.match(r"\\?([A-Za-z\u03b1-\u03c9\u0391-\u03a9]+)", x) for x in grp]
            dup = {m.group(1) for m in stems
                   if m and sum(1 for n in stems if n and n.group(1) == m.group(1)) > 1}
            kinds = {}
            for tok, sm in zip(grp, stems):
                if sm and sm.group(1) in dup:
                    continue
                k = units.get(_flat(tok))
                if k:
                    kinds.setdefault(unit_kind.get(k, k), []).append(tok)
            # 同一量纲在同一乘积里出现两次，多半是归一化比值（`G_{cs}/G_{STC}`
            # 是无量纲的辐照比），拿它去判"不可相乘"必然误报。剔掉再判。
            ks = {k for k, v in kinds.items() if len(v) == 1}
            for a, b in NEEDS_60:
                if {a, b} <= ks and not has_conv and not _units_matched(kinds, units):
                    out.append(_mk(
                        "dim_conversion_missing", f.file, f.line,
                        "%s（%s）与 %s（%s）相乘却无换算系数——kW×min 是 kW·min 不是 kWh，"
                        "须显式写出 /60（或 3600）。式：%s"
                        % ("·".join(kinds[a]), a, "·".join(kinds[b]), b, src[:60])))
            for pair in BAD_MUL:
                if set(pair) <= ks:
                    out.append(_mk(
                        "dim_mismatch_mul", f.file, f.line,
                        "%s（%s）与 %s（%s）相乘，量纲不可组合。式：%s"
                        % ("·".join(kinds[pair[0]]), pair[0],
                           "·".join(kinds[pair[1]]), pair[1], src[:60])))
    return out


DEF_CUE = r"(?:为|是|表示|指|记为|定义为|取值|取|即|遍历|构成)"


def _split_top(src: str) -> list:
    """按顶层 + − 切加法项，括号与花括号内的不算。"""
    out, buf, depth = [], [], 0
    for ch in src:
        if ch in "({[":
            depth += 1
        elif ch in ")}]":
            depth -= 1
        if depth == 0 and ch in "+-" and buf and not buf[-1].strip().endswith(("^", "_", "\\")):
            out.append("".join(buf))
            buf = []
            continue
        buf.append(ch)
    out.append("".join(buf))
    return [s for s in (x.strip() for x in out) if s]


def check_addsub(c, units: dict, unit_kind: dict) -> list:
    """加减两侧量纲必须相同（实测：MW 量 + 无量纲覆盖率差）。

    只在「加法项本身就是一个已知单位的单符号」时判——一旦加法项是乘积或
    带函数，量纲要靠推导，推错了就是误报，宁可漏判。
    """
    out = []
    for f in c.display():
        src = f.latex
        rhs = src.split("=", 1)[1] if "=" in src else src
        kinds = {}
        for term in _split_top(rhs):
            k = units.get(_flat(term))
            if k:
                kinds.setdefault(unit_kind.get(k, k), []).append(term)
        if len(kinds) > 1:
            desc = "、".join("%s（%s）" % ("·".join(v), k) for k, v in kinds.items())
            out.append(_mk("dim_mismatch_addsub", f.file, f.line,
                           "加减两侧量纲不同：%s——不同量纲的量不能相加减。式：%s"
                           % (desc, src[:60])))
    return out


def check_unit_conflict(c) -> list:
    """同一符号在不同处标了不同单位。

    公式内的记号统一由 symbol_two_notations 管；这条管的是**公式之外**——
    正文括注、参数表、围栏符号说明行里同一个量的单位对不上。实测这类最难靠肉眼
    发现：表里写 min、正文括注写 h，公式照 h 推导，三处各说各话都"看着对"。
    """
    out = []
    for sym, us in sorted(c.unit_sites.items()):
        # 同量纲的不同量级（kW/MW）也算冲突：数值会差 1000 倍
        if len(us) > 1:
            sites = sorted(us.values(), key=lambda x: (x[0], x[1]))
            where = "、".join("%s:%d 标 %s" % (f, ln, u)
                             for u, (f, ln) in sorted(us.items(), key=lambda x: x[1]))
            out.append(_mk("symbol_two_units", sites[0][0], sites[0][1],
                           "符号「%s」被标了 %d 种单位（%s）——"
                           "同一个量全文只能有一个单位，kW 与 MW 差 1000 倍"
                           % (sym, len(us), where), sites))
    return out


# 带上下标的符号。三处曾各写各的正则，各自漏一半，统一到这一个：
#   - 开头的 `\` 必须吃进来。不吃 → `\theta_t` 里又匹配出一个 `theta_t`，
#     同一处文字自己跟自己"两种记号"，误报成灾。
#   - 花括号必须配平地吃到 `}`。用 `[A-Za-z0-9,]+\}?` → `\sum_{t \in T}`
#     在空格处断成 `sum_{t`，与别处的 `sum_{t}` 又是一对假冲突。
#   - 下标里允许 `\`：`L_{net\_pv}` 的转义下划线不放进来会把符号截断。
SYM_RE = re.compile(
    r"\\?[A-Za-zα-ωΑ-Ω][A-Za-z0-9]*"
    r"(?:[_^](?:\{[^{}]*\}|[A-Za-z0-9]))*")
SUBBED_RE = re.compile(
    r"\\?[A-Za-zα-ωΑ-Ω][A-Za-z0-9]*"
    r"(?:[_^](?:\{[^{}]*\}|[A-Za-z0-9]))+")


def _core(sym: str) -> str:
    """符号的**语义核**：主符 + 语义下标，剥掉纯索引下标与幂次。

    为什么不能拿整个符号去正文里找：正文写「$P_{max}$ 为额定功率」，公式写
    `P_i^{max}`；正文写「SOC 为荷电状态」，公式写 `SOC_{i,t}`、`SOC_i^{min}`。
    要求逐字符相同，五个项目里判出 100 多条"未定义"，全是索引下标写不写的差别，
    噪声盖过信号。真正必须交代的是语义部分——`max`、`rated`、`net_pv` 这种词，
    `i`、`t`、`k` 这种纯索引换个写法不影响读者读懂。
    """
    m = re.match(r"\\?([A-Za-zα-ωΑ-Ω][A-Za-z0-9]*)", sym)
    if not m:
        return _flat(sym)
    core = m.group(1)
    for grp in re.findall(r"[_^](?:\{([^{}]*)\}|([A-Za-z0-9]))", sym):
        for piece in re.split(r"[,\s]+", grp[0] or grp[1]):
            piece = re.sub(r"\\[A-Za-z]+|[{}()\\]", "", piece)
            # 语义下标是词（max/rated/net_pv），索引是单字母或数字
            if re.fullmatch(r"[A-Za-z][A-Za-z_]+", piece):
                core += piece.replace("_", "")
    return core


_UNBRACED_SUB = re.compile(r"([_^])([A-Za-z][A-Za-z0-9]*)")


def _row_core(sym: str) -> str:
    """围栏符号说明行的写法先拉平，再取语义核。

    说明行写 `P_bound`、算式写 `P_{bound}`：`_core` 对不带花括号的下标只吃一个字符
    （`P_bound` → 核 `P`），两边对不上，每条围栏公式的符号都会被判成"没有说明行"。
    承自售前 `_strip_index` 的同一件事——两种写法源码里都会出现，比对前要拉平。
    """
    return _core(_UNBRACED_SUB.sub(lambda m: m.group(1) + "{" + m.group(2) + "}", sym))


def _is_op(tok: str) -> bool:
    """`\\sum_{i}`、`\\max_t` 是算符不是量，不该要求它有定义、有单位。"""
    head = re.match(r"\\?([A-Za-z]+)", tok)
    if head and head.group(1) in _OPS:
        return True
    # `e^{-t/(RC)}` 里的 e 是自然常数，不是待定义的物理量
    return bool(re.fullmatch(r"e\^.*", tok))


_SENT_RE = re.compile(r"[。；;\n]")


def _defined_by_cue(core: str, prose: str) -> bool:
    """strict 口径的第二条出路：正文里有一句**带定义提示词**的定义句。

    只认句子里同时出现该符号与 `为/是/表示/定义为/…`——「其中 X 为……」算，
    正文别处顺手提一句 X 不算。这正是售前收紧口径的理由。
    """
    for sent in _SENT_RE.split(prose):
        if not re.search(DEF_CUE, sent):
            continue
        if core in {_core(t) for t in SYM_RE.findall(sent)} or core in _flat(sent):
            return True
    return False


def check_symbol_defined(c, strictness: str = LOOSE) -> list:
    """公式里的符号，是否交代过它是什么量。两个口径见模块头 4。"""
    prose = c.prose
    flat_prose = _flat(prose)
    # 🔥 两侧必须用同一套归一化。公式侧按语义核比对（剥索引下标），正文侧若只做
    # `_flat`（保留索引），`$P_i^{op}$` 归一成 `Piop` 而公式侧的核是 `Pop`，
    # 子串匹配不上——正文明明写了定义句，闸照样报"符号未定义"。实测一次误报 5 条。
    prose_cores = {_core(tok) for tok in SUBBED_RE.findall(prose)}
    out, seen = [], set()
    for f in c.display():
        # loose：全文按语义核去重（专利口径，正文是连续叙述，重复报没意义）
        # strict：逐条公式判（售前口径，"每个语义符号都要有说明行"是按公式要求的）
        if strictness == STRICT:
            seen = set()
        declared = {_row_core(s) for s, _, _ in f.symbol_rows}
        for tok in SUBBED_RE.findall(f.latex):
            k = _core(tok)
            if len(k) < 3 or k in seen or _is_op(tok):
                continue
            seen.add(k)
            if strictness == STRICT:
                if k in declared or _defined_by_cue(k, prose):
                    continue
                out.append(_mk("symbol_undefined", f.file, f.line,
                               "%s的符号「%s」没有符号说明行，正文里也没有定义句——"
                               "读者无从知道它是什么量" % (f.ref, tok)))
            else:
                # 正文里出现过即算已交代：核集合命中，或裸词直接出现在正文里（如 SOC）
                if k in prose_cores or k in flat_prose or k in declared:
                    continue
                out.append(_mk("symbol_undefined", f.file, f.line,
                               "符号「%s」只出现在公式里，正文与表格中找不到它——"
                               "读者无从知道它是什么量" % tok))
    return out


def check_two_notations(c) -> list:
    """同一个量写了两种记号（上标 vs 下标 vs 逗号分隔）。

    只看公式（行间 + 行内）里的写法。**不把围栏符号说明行的写法也收进来**：
    说明行写 `P_bound`、算式写 `P_{bound}`，归一后同名而原样不同，两者一起收
    会给每一条围栏公式都报一次假冲突。
    """
    forms = defaultdict(set)
    sites = {}
    for f in c.formulas:
        for tok in SUBBED_RE.findall(f.latex):
            k = _flat(tok)
            if len(k) >= 3 and not _is_op(tok):
                forms[k].add(tok.strip())
                sites.setdefault(k, (f.file, f.line))
    out = []
    for k, raws in sorted(forms.items()):
        if len(raws) > 1:
            fl, ln = sites.get(k, ("", 0))
            out.append(_mk("symbol_two_notations", fl, ln,
                           "同一个量出现两种记号：%s——"
                           "记号必须全文统一，否则读者会当成两个不同的量"
                           % "、".join(sorted(raws))))
    return out


def check_two_definitions(c) -> list:
    """同一符号被两条行间公式各自定义为不同的右端表达式。"""
    lhs = defaultdict(list)
    for f in c.display():
        src = f.latex
        # 只看第一个等号，且左端须是单个符号（含上下标）
        parts = src.split("=", 1)
        if len(parts) != 2:
            continue
        left = parts[0].strip()
        if not re.fullmatch(r"\\?[A-Za-zα-ωΑ-Ω][A-Za-z0-9]*"
                            r"(?:[_^]\{?[^}\s]*\}?){0,2}(?:\([^)]*\))?", left):
            continue
        right = parts[1].strip()
        # 🔥 代入式不是第二个定义。工程文件的惯例是「符号式 + 紧跟一条把数字代进去的
        # 展开式」（标定自某综合能源认可稿第六章：R₁=C×λ×n×… 之后紧跟
        # R₁=19296×0.95×1.5×…≈383.28）。右端不含任何字母符号时即为数值代入，
        # 它与符号式描述的是同一个定义，计入 two_definitions 会把规范写法判成违规。
        # 实测 2026-09-12：某县项目按认可稿范式补代入式后被本判据阻断；某能源之所以
        # 没被拦，只是因为它的 R₁ 带 Unicode 下标、左端正则匹配不上，属侥幸放行。
        if not re.search(r"[A-Za-zα-ωΑ-Ω]", re.sub(r"\\[A-Za-z]+", "", right)):
            continue
        lhs[_flat(left)].append((f, left, right))
    out = []
    for k, defs in lhs.items():
        rights = {re.sub(r"\s", "", d[2]) for d in defs}
        if len(defs) > 1 and len(rights) > 1:
            sites = [(d[0].file, d[0].line) for d in defs]
            where = "、".join("%s:%d" % s for s in sites)
            out.append(_mk("symbol_two_definitions", sites[0][0], sites[0][1],
                           "符号「%s」被 %d 条公式各自定义（%s），"
                           "右端表达式互不相同——同一个量只能有一个定义式"
                           % (defs[0][1], len(defs), where), sites))
    return out


def check(c, strictness: str = LOOSE, units: dict = None) -> list:
    """库 API：Corpus → Finding 列表。

    strictness：loose（专利口径，缺省）/ strict（售前口径）
    units：外扩的 `{单位: 量纲}`。注意 corpus 也要用同一份外扩来建，
           否则新单位登记了却抽不到（`load_units` + `corpus.build` 成对用）。
    """
    if strictness not in (LOOSE, STRICT):
        raise ValueError("strictness 只认 %r / %r" % (LOOSE, STRICT))
    unit_kind = dict(UNIT_KIND)
    unit_kind.update(units or {})
    u = c.units
    return (check_dimensions(c, u, unit_kind)
            + check_addsub(c, u, unit_kind)
            + check_unit_conflict(c)
            + check_symbol_defined(c, strictness)
            + check_two_notations(c)
            + check_two_definitions(c))


def load_units(path) -> dict:
    """`--units-json`：`{"MJ": "热量", ...}`。跨行业外扩单位表用。"""
    p = Path(path)
    if not p.exists():
        raise CorpusError("单位表不存在：%s" % p)
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except Exception as e:                                   # noqa: BLE001
        raise CorpusError("单位表解析失败：%s: %s" % (type(e).__name__, e)) from e
    if not isinstance(data, dict):
        raise CorpusError("单位表须是 {单位: 量纲} 的对象：%s" % p)
    return {str(k): str(v) for k, v in data.items()}


def report(findings, n_formula: int, n_file: int) -> None:
    print("\n🧮 公式健全性闸（%d 个公式 / %d 个文件）" % (n_formula, n_file))
    print("─" * 62)
    if not findings:
        print("✅ 七类失效模式均未命中：量纲可乘可加、符号均有定义、记号统一、无一符两定义")
        return
    by = {}
    for f in findings:
        by.setdefault(f.code, []).append(f)
    n_block = sum(1 for f in findings if f.level == BLOCK)
    for code, arr in by.items():
        print("\n  [%s·%s] %d 处" % (arr[0].level, code, len(arr)))
        for f in arr[:5]:
            print("     · %s %s" % (f.loc, f.msg))
        if len(arr) > 5:
            print("     · …另 %d 处" % (len(arr) - 5))
    print("\n" + "─" * 62)
    print("%s 合计 %d 处（阻断 %d、提示 %d）"
          % ("❌" if n_block else "⚠️ ", len(findings), n_block, len(findings) - n_block))


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="公式与变量健全性闸（七类失效模式）")
    protocol.add_protocol_args(ap)
    ap.add_argument("--strictness", choices=[LOOSE, STRICT], default=LOOSE,
                    help="symbol_undefined 口径：loose=专利、strict=售前")
    ap.add_argument("--units-json", default=None, help="外扩单位表 {单位: 量纲}")
    ap.add_argument("--verbose", action="store_true", help="打印抽到的符号单位表")
    ap.add_argument("--json", action="store_true", help="机器可读输出")
    a = ap.parse_args(sys.argv[1:] if argv is None else argv)

    try:
        paths = protocol.require_files(a, ap)
        units = load_units(a.units_json) if a.units_json else None
        c = corpus.build(paths, units)
        findings = check(c, a.strictness, units)
    except Exception as e:                                   # noqa: BLE001
        print("❌ check_formula_sanity 执行错误：%s: %s" % (type(e).__name__, e))
        return protocol.error_code(a.protocol)

    if a.verbose:
        print("抽到符号单位 %d 项：" % len(c.units))
        for k, v in sorted(c.units.items()):
            print("    %-16s %s" % (k, v))
    if a.json:
        print(json.dumps({"findings": [f.as_dict() for f in findings]},
                         ensure_ascii=False, indent=2))
    else:
        report(findings, len(c.display()), len(c.files))
    return protocol.exit_code(findings, a.protocol)


if __name__ == "__main__":
    raise SystemExit(main())
