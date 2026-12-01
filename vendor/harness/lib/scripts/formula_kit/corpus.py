#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""统一输入层：三种源码形态进同一个 Corpus。

## 为什么要有这一层（README 第一节 ①）

判据本身（七类失效模式）是好的，问题出在**输入层各写各的**：

  专利/投标：单行 `[FORMULA: …]`，单位从 `$P$（kW）`、「单位为」、参数表里抽
  售前：多行 ```formula 围栏，单位写在 `P_bound|说明（kW）` 的符号行里

专利那份的输入层只认单行标记，拿去查售前的围栏稿会**一条都抽不到**——
量纲判据没有单位就整条失效，闸看着绿，其实什么都没查（静默假绿）。
售前于是重写了一份输入层，两边的判据从此开始分叉。本模块把输入层统一到这里：
**判据只有一份，源码形态有三种**，抽取结果（公式 + 符号 + 单位）是同一种记录。

## 三种形态

  ① 单行标记  `[FORMULA: E = P \\cdot T / 60]`            kind=display, origin=marker
  ② 围栏      ```formula 4-1 | 供电保障边界                  kind=display, origin=fence
              第一行是算式，其后每行 `符号|说明（单位）`
  ③ 行内      正文里的 `$P_{bound}$`                        kind=inline,  origin=inline

## 两条不能动的实现约束（都是踩出来的）

* **只按 `\\n` 切行，不用 `str.splitlines()`**。splitlines 会在 `\\x0b`（垂直制表）、
  `\\x0c`（换页）处也断行，而这几个控制字符恰恰是语法闸要找的残骸本身
  （`\\varnothing` 被 Python 非 raw 字符串吃成 `\\x0barnothing`）——用它切行
  等于在检查之前先把证据切碎，整条公式匹配不上正则，残骸静默漏检。
* **围栏未闭合直接报执行错误**，不静默吞掉。承自售前 mdblocks 的教训：
  未闭合的围栏会把后面的正文整段吃掉而无人知晓。

## 行号

跨章节判据（符号在 05 定义、06 使用）要拼起来看，但报出来的行号若是拼接后的
全局行号，人拿着定位不到任何一个文件。每条记录直接带 `file` + 文件内 `line`；
`Corpus.lineno_map` 另留一张「全局行号 → (文件, 行)」的地图供按位置定位用。
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path


class CorpusError(Exception):
    """源码语法错误（围栏未闭合等）。按闸协议属执行错误级，调用方按协议返 2 / 1。"""


FORMULA_RE = re.compile(r"^\[FORMULA\s*[:：]\s*(.+)\]\s*$")
# 行内公式不跨行：`[^$\n]` 而不是 `[^$]`，否则两行各有一个 `$` 会被粘成一条假公式
INLINE_RE = re.compile(r"\$([^$\n]+)\$")
FENCE_RE = re.compile(r"^\s*```(.*)$")

# ── 量纲分类（原样承自专利版 check_formula_sanity.UNIT_KIND）──────────────
# 只登记真正用到的单位。分类是为了判"能不能相乘/相加"，不做完整量纲代数。
# 放在输入层是因为**抽取正则由它派生**（UNIT_ALT）：外扩单位表必须同时扩抽取，
# 否则新单位登记了却抽不到，又是一次静默假绿。跨行业外扩走 `--units-json`。
UNIT_KIND = {
    "kW": "功率", "MW": "功率", "W": "功率",
    "kWh": "电量", "MWh": "电量", "Wh": "电量",
    "min": "时间", "s": "时间", "h": "时间", "秒": "时间", "分钟": "时间", "小时": "时间",
    "℃": "温度", "K": "温度",
    "元": "金额", "元/kWh": "电价", "元/MWh": "电价", "元/t": "燃料价", "元/m³": "燃料价",
    "W/m²": "辐照", "Wh/m²": "辐照量",
    "%": "无量纲", "无量纲": "无量纲", "档": "无量纲", "个": "无量纲", "台": "无量纲",
    "m/s": "速度", "kV": "电压", "g/kWh": "耗率", "m³/kWh": "耗率",
}

# 单位归一（承自售前版 _UNIT_ALIAS）：同一物理量的不同写法要认成一类，
# 否则 kW 与 千瓦 会被 symbol_two_units 判成"两种单位"。
# 归一目标一律取 UNIT_KIND 里已有的键——否则归一完反而查不到量纲。
UNIT_ALIAS = {
    "千瓦": "kW", "兆瓦": "MW", "瓦": "W",
    "千瓦时": "kWh", "兆瓦时": "MWh", "瓦时": "Wh",
    "摄氏度": "℃", "百分比": "%", "百分数": "%",
}


def unit_alt(units) -> str:
    """把单位名拼成正则选择支，长的在前（否则 kW 会先吃掉 kWh 的前两字）。"""
    return "|".join(sorted((re.escape(u) for u in units), key=len, reverse=True))


def norm_unit(u: str) -> str:
    u = u.strip()
    return UNIT_ALIAS.get(u, u)


def _flat(sym: str) -> str:
    """符号归一：`P_{pv,meas}`、`P_pv^{meas}`、`P_{pv}^{meas}` → `Ppvmeas`。

    用于判"同一个量是不是写了两种记号"——归一后相同、原样不同即是。
    （原样承自专利版）
    """
    s = re.sub(r"\\[A-Za-z]+", lambda m: m.group(0)[1:], sym)
    return re.sub(r"[\s{}\\^_,()'′·]", "", s)


_UNIT_TAIL_RE = re.compile(r"[（(]\s*([^（）()]{1,8}?)\s*[)）]\s*$")


def unit_of_desc(desc: str) -> str:
    """从围栏符号说明里抽单位：`当前时刻供电保障边界（kW）` → kW。（承自售前版）"""
    m = _UNIT_TAIL_RE.search(desc.strip())
    return norm_unit(m.group(1)) if m else ""


@dataclass
class Formula:
    """一条公式记录。三种源码形态抽出来的都是它。"""
    file: str
    line: int                       # **文件内**行号（1-based），不是拼接后的全局行号
    kind: str                       # display / inline
    latex: str
    label: str = ""                 # 围栏的编号，如 4-1；单行标记与行内为空
    name: str = ""                  # 围栏的名称
    symbol_rows: list = field(default_factory=list)   # [(符号, 说明, 单位)]，仅围栏有
    origin: str = "marker"          # marker / fence / inline —— 自动修复要按形态回写

    @property
    def loc(self) -> str:
        return "%s:%d" % (self.file, self.line)

    @property
    def ref(self) -> str:
        """人读的公式指代：有编号用「式（4-1）」，没有就用位置。"""
        return "式（%s）" % self.label if self.label else self.loc


@dataclass
class Corpus:
    formulas: list = field(default_factory=list)
    units: dict = field(default_factory=dict)        # 归一符号 → 单位（首次登记）
    unit_sites: dict = field(default_factory=dict)   # 归一符号 → {单位: (文件, 行)}
    prose: str = ""                                  # 全部非公式正文（判符号定义用）
    text: str = ""                                   # 全文拼接（判据要跨章节看）
    lineno_map: dict = field(default_factory=dict)   # 全局行号 → (文件, 文件内行号)
    files: list = field(default_factory=list)

    def display(self) -> list:
        return [f for f in self.formulas if f.kind == "display"]

    def where(self, gline: int) -> str:
        """全局行号 → `文件:行`。0 表示"跨文件、无单一位置"。"""
        if not gline:
            return ""
        f, k = self.lineno_map.get(gline, ("?", gline))
        return "%s:%d" % (f, k)


def _fence_label(info: str):
    """```formula 4-1 | 供电保障边界 → ("4-1", "供电保障边界")"""
    raw = re.sub(r"^formula\s*", "", info.strip(), flags=re.I)
    num, name = (raw.split("|", 1) + [""])[:2]
    return num.strip(), name.strip()


def _scan(name: str, text: str, unit_alt_re: str, out: Corpus, base: int) -> None:
    """扫一份文件。base = 该文件第一行在拼接文本里的全局行号 - 1。"""
    # 🔥 只按 \n 切：splitlines 会在 \x0b/\x0c 处断行，而那正是要找的残骸本身
    lines = text.split("\n")
    prose_lines = []
    i = 0
    while i < len(lines):
        raw = lines[i]
        out.lineno_map[base + i + 1] = (name, i + 1)

        m = FENCE_RE.match(raw)
        if m:
            info = m.group(1).strip()
            j = i + 1
            while j < len(lines) and not FENCE_RE.match(lines[j]):
                j += 1
            if j >= len(lines):
                raise CorpusError(
                    "%s:%d 围栏 ```%s 未闭合——后面的正文会被静默吞掉，必须补上闭合行"
                    % (name, i + 1, info))
            for k in range(i + 1, j + 1):
                out.lineno_map[base + k + 1] = (name, k + 1)
            if info.lower().startswith("formula"):
                _take_fence(name, lines, i, j, info, out)
            # 非 formula 围栏是代码块：既不是公式也不是正文，整块跳过
            i = j + 1
            continue

        s = raw.strip()
        fm = FORMULA_RE.match(s)
        if fm:
            out.formulas.append(Formula(name, i + 1, "display", fm.group(1).strip(),
                                        origin="marker"))
            i += 1
            continue

        # 正文行：既进 prose（判符号定义、抽单位），行内公式也各自成一条记录
        prose_lines.append(raw)
        for im in INLINE_RE.finditer(raw):
            out.formulas.append(Formula(name, i + 1, "inline", im.group(1).strip(),
                                        origin="inline"))
        _take_prose_units(name, i + 1, raw, unit_alt_re, out)
        i += 1

    out.prose += ("\n" if out.prose else "") + "\n".join(prose_lines)


def _take_fence(name: str, lines: list, i: int, j: int, info: str, out: Corpus) -> None:
    label, fname = _fence_label(info)
    expr, expr_line, rows = "", i + 2, []
    for k in range(i + 1, j):
        s = lines[k].strip()
        if not s:
            continue
        if not expr:
            expr, expr_line = s, k + 1
            continue
        if "|" not in s:
            continue
        sym, desc = s.split("|", 1)
        sym, desc = sym.strip(), desc.strip()
        if not sym:
            continue
        u = unit_of_desc(desc)
        rows.append((sym, desc, u))
        if u:
            out.unit_sites.setdefault(_flat(sym), {}).setdefault(u, (name, k + 1))
            out.units.setdefault(_flat(sym), u)
    if not expr:
        return
    out.formulas.append(Formula(name, expr_line, "display", expr, label, fname,
                                rows, origin="fence"))


def _prose_unit_patterns(unit_alt_re: str) -> list:
    """正文里三种单位声明形态（原样承自专利版 collect_units / check_unit_conflict）。"""
    return [
        r"\$([^$]{1,30})\$\s*[（(]\s*(" + unit_alt_re + r")\s*[)）]",            # $P_0$（kW）
        r"\$([^$]{1,30})\$[^。；\n]{0,30}?单位为\s*(" + unit_alt_re + r")",      # $C_r$ … 单位为 元
        r"\|\s*[^|\n]*\|\s*\$([^$]{1,30})\$\s*\|\s*(" + unit_alt_re + r")\s*\|",  # 表格 符号|单位
        r"\|\s*\$([^$]{1,30})\$\s*\|\s*(" + unit_alt_re + r")\s*\|",
    ]


def _take_prose_units(name: str, line: int, raw: str, unit_alt_re: str, out: Corpus) -> None:
    for p in _prose_unit_patterns(unit_alt_re):
        for sym, unit in re.findall(p, raw):
            u = norm_unit(unit)
            out.unit_sites.setdefault(_flat(sym), {}).setdefault(u, (name, line))
            out.units.setdefault(_flat(sym), u)


def build(sources, extra_units=None) -> Corpus:
    """sources：`Path`/`str` 路径列表，或 (文件名, 正文) 二元组列表。

    extra_units：`{单位: 量纲}`，外扩 UNIT_KIND——**抽取正则同时扩**，
    否则登记了新单位却抽不到（静默假绿的老毛病）。
    """
    names = dict(UNIT_KIND)
    names.update(extra_units or {})
    alt = unit_alt(names)

    c = Corpus()
    chunks, base = [], 0
    for src in sources:
        if isinstance(src, (tuple, list)):
            name, text = src[0], src[1]
        else:
            p = Path(src)
            name, text = p.name, p.read_text(encoding="utf-8")
        c.files.append(name)
        _scan(name, text, alt, c, base)
        # `"\n".join(chunks)` 的分隔符**接在上一份的最后一行末尾**，不另占一行：
        # 末尾带换行的文件 split 出来的那个空串就是它。多加 1 会让第二份起
        # 整体错一行，报出来的位置人跟着找不到。
        base += len(text.split("\n"))
        chunks.append(text)
    c.text = "\n".join(chunks)
    return c


def build_from_text(text: str, name: str = "<text>", extra_units=None) -> Corpus:
    """单份文本建 corpus——测试与库调用用，省得为一段文字先落盘。"""
    return build([(name, text)], extra_units)
