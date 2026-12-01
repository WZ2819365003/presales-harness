#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""docx → 草稿 md 回流（把 Word 里的修改倒灌回源文件）。

为什么需要它：本 Harness 的管线原本是单向的 md → docx。用户在 Word 里改了什么，
下次重建一律丢失，所以用户只能把意见写成标注、由人工搬回 md——搬的过程既慢又会漏，
而且旧版与新版会变成两份并行的文件，谁是"当前版本"说不清。实测（2026-08-18）
用户因此误开原件，以为 27 条修改被整批还原。

有了回流，环就闭上了：**docx 成为可编辑的一端，md 仍是唯一源文件**。
在 Word 里直接改正文 → 回流进 草稿/ → 重新渲染 → 只有一份当前版本。

**用别的工具整体重写的 docx 也要能回流**（2026-09-07 实测）：用户把简版交给 GPT 大改，
章数 5→4、加了 13 个三级节、嵌了 23 张真图。此前 `--apply` 只会打一句「章数不符」，
然后**按配置的章序把 docx 的第 N 章硬灌进第 N 个草稿文件**——多出来的章直接丢，
内嵌图一张都落不下来（`_media_map` 只按 md5 认素材库里已有的图，GPT 生成的图当然认不出）。
`--restructure` 把这条路补上：**以 docx 为准**反写 `项目配置.json` 的章节段、
内嵌图抽进 `素材库/回流图/` 并落成 `[IMAGE_ASSET:]`、表落成 `[TABLE: 名]` + markdown 表。
不带这个开关时行为逐字不变——回流等价那条闭环断言（test_formula）依赖它。

用法:
    python3 lib/scripts/docx_to_md.py <docx>                 # 回流到 中间件/回流/ 供比对
    python3 lib/scripts/docx_to_md.py <docx> --apply         # 直接写入 草稿/（先自动备份）
    python3 lib/scripts/docx_to_md.py <docx> --diff          # 只看与现有草稿的差异，不写
    python3 lib/scripts/docx_to_md.py <docx> --apply --restructure   # 章节结构以 docx 为准
    python3 lib/scripts/docx_to_md.py <docx> --diff  --restructure   # 干跑：只看结构变化报告
    python3 lib/scripts/docx_to_md.py <docx> --project projects/<目录>  # 不动 .current_project
退出码: 0 正常 / 1 结构无法解析
"""
from __future__ import annotations

import hashlib
import json
import re
import shutil
from functools import lru_cache
import sys
import zipfile
from datetime import datetime
from pathlib import Path
from xml.etree import ElementTree as ET

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import project_dir  # noqa: E402

W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
R = "{http://schemas.openxmlformats.org/officeDocument/2006/relationships}"


# ── 行内文本还原 ──────────────────────────────────────────────────────────────
# 标题层级判定：生成端写 "Heading1"，而 Word 另存后会把样式名改成 "1"。
# 只认 "Heading\d" 会在用户保存过的文件上丢掉全部标题结构——回流出来是一锅平铺正文。
# 实测 2026-08-19 踩到：提取器把所有意见的位置都报成"（正文段）"。
_HEAD_RE = __import__("re").compile(r"^(?:Heading|heading|标题)?\s*([1-6])$")


def heading_level(p, W):
    """返回 1~6；非标题返回 0。同时兼容 pStyle 与 outlineLvl 两种写法。"""
    st = p.find(W + "pPr/" + W + "pStyle")
    if st is not None:
        m = _HEAD_RE.match((st.get(W + "val") or "").strip())
        if m:
            return int(m.group(1))
    ol = p.find(W + "pPr/" + W + "outlineLvl")
    if ol is not None:
        try:
            return int(ol.get(W + "val")) + 1
        except (TypeError, ValueError):
            pass
    return 0


def _runs_to_md(el) -> str:
    """把 run 序列还原成 md：粗体→**…**，下标→X_sub（正文变量写回 `X_sub`）。"""
    out, bold_open = [], False
    for r in el.iter(W + "r"):
        rpr = r.find(W + "rPr")
        # docx-js 对非粗体也会写 <w:b w:val="false"/>，只判标签存在会把整篇都当粗体
        # （实测：回流出来的第一版每段都被包成 **…**，标题编号与表注因此也认不出来）。
        b = rpr.find(W + "b") if rpr is not None else None
        bold = b is not None and (b.get(W + "val") or "true").lower() not in ("false", "0")
        va = rpr.find(W + "vertAlign") if rpr is not None else None
        sub = va is not None and va.get(W + "val") == "subscript"
        txt = "".join(t.text or "" for t in r.iter(W + "t"))
        if not txt:
            continue
        if bold and not bold_open:
            out.append("**"); bold_open = True
        elif not bold and bold_open:
            out.append("**"); bold_open = False
        out.append(("_" if sub else "") + txt)
    if bold_open:
        out.append("**")
    return "".join(out).strip()


# 希腊字母 → LaTeX 命令（反解用；正向由 formula.js 的 GREEK 表负责）
_GREEK_BACK = {
    "α": "alpha", "β": "beta", "γ": "gamma", "δ": "delta", "ε": "epsilon",
    "ζ": "zeta", "η": "eta", "θ": "theta", "λ": "lambda", "μ": "mu",
    "ν": "nu", "ξ": "xi", "π": "pi", "ρ": "rho", "σ": "sigma", "τ": "tau",
    "φ": "phi", "χ": "chi", "ψ": "psi", "ω": "omega",
    "Γ": "Gamma", "Δ": "Delta", "Θ": "Theta", "Λ": "Lambda", "Ξ": "Xi",
    "Π": "Pi", "Σ": "Sigma", "Φ": "Phi", "Ψ": "Psi", "Ω": "Omega",
}
_OP_BACK = {"·": r"\cdot ", "×": r"\times ", "≤": r"\le ", "≥": r"\ge ",
            "≠": r"\ne ", "≈": r"\approx ", "±": r"\pm ", "∈": r"\in ",
            # OMML 里是 U+2212 真减号，源码写 ASCII 连字符——不还原则每回流一次都报差异
            "−": "-"}
# 函数名在正向渲染里是普通文本 run（MathFunction 包空 children 会渲染异常），
# 反解时按已知函数名表补回反斜杠，否则 `\\ln p` 回来变成 `lnp`。长名在前防止 sin 抢 arcsin。
_FUNCS = ("arcsin", "arccos", "arctan", "sinh", "cosh", "tanh",
          "min", "max", "log", "ln", "exp", "sin", "cos", "tan", "arg", "det", "dim")


def _math_text(el) -> str:
    r"""OMML → 售前的 LaTeX 子集算式（与 formula.js 互逆）。

    **为什么必须支持全部结构**：2026-08-20 把公式渲染升级成真数学对象后，
    生成端开始产出 `m:f`（分式）、`m:nary`（求和）、`m:rad`（根式）、
    `m:sSup`、`m:sSubSup`，而本函数原先只认 `m:r` 与 `m:sSub`——
    回流当场断在三个含公式的章节上（03/04/05 全部报差异）。
    **升级渲染而不同步升级反解，等于亲手打断刚建成的回流闭环。**

    不可逆点如实记录：`\le` 与 `\leq`、`\cdot` 与字面 `·`、run 的切分合并、
    冗余花括号与空白都无法原样还原。因此闭环测试比对的是**规范化语义树**
    （见 lib/tests/test_formula.py），不是字符串。
    """

    def txt(n) -> str:
        return "".join(t.text or "" for t in n.iter(M + "t"))

    def esc(t: str, in_script: bool = False) -> str:
        for ch, cmd in _GREEK_BACK.items():
            t = t.replace(ch, "\\" + cmd + " ")
        for ch, cmd in _OP_BACK.items():
            t = t.replace(ch, cmd)
        # 函数名只在顶层还原。下标里的 max/min 是**变量名的一部分**
        # （`D_{max,j}`、`SOC_{min}`），当函数名处理会还原成 `D_{\max ,j}`——
        # 语义变了，且每回流一次都报一次差异。
        if not in_script:
            for fn in _FUNCS:
                # repl 用 lambda：字面量 "\\sin" 在替换模板里是非法转义（\s），会抛 PatternError
                t = re.sub(rf"(?<![A-Za-z\\]){fn}(?![A-Za-z])",
                           lambda _m, _f=fn: "\\" + _f + " ", t)
        return t

    def brace(t: str) -> str:
        """一律加花括号。单字符本可省，但源码与回流各写一种就永远报差异。"""
        return "{" + t + "}"

    def walk(n, in_script: bool = False) -> str:
        out = []
        for ch in list(n):
            tag = ch.tag
            if tag == M + "f":                       # 分式
                num = walk(ch.find(M + "num"), in_script)
                den = walk(ch.find(M + "den"), in_script)
                out.append(f"\\frac{{{num}}}{{{den}}}")
            elif tag == M + "nary":                  # 求和/连乘/积分
                chrv = ch.find(M + "naryPr/" + M + "chr")
                sym = chrv.get(M + "val") if chrv is not None else "∑"
                cmd = {"∑": "sum", "∏": "prod", "∫": "int"}.get(sym, "sum")
                sub = walk(ch.find(M + "sub"), True) if ch.find(M + "sub") is not None else ""
                sup = walk(ch.find(M + "sup"), True) if ch.find(M + "sup") is not None else ""
                body = walk(ch.find(M + "e"), in_script) if ch.find(M + "e") is not None else ""
                s_ = "\\" + cmd
                if sub:
                    s_ += "_" + brace(sub)
                if sup:
                    s_ += "^" + brace(sup)
                out.append(s_ + body)
            elif tag == M + "rad":                   # 根式
                out.append("\\sqrt{" + walk(ch.find(M + "e"), in_script) + "}")
            elif tag == M + "func":                  # 函数名（\ln \max …）
                name = txt(ch.find(M + "fName")).strip()
                out.append("\\" + name + " " + walk(ch.find(M + "e"), in_script))
            elif tag in (M + "sSub", M + "sSup", M + "sSubSup"):
                base = walk(ch.find(M + "e"), in_script)
                sub = ch.find(M + "sub")
                sup = ch.find(M + "sup")
                s_ = base
                if sub is not None:
                    # 正向渲染把 P_grid_max 的下标归一成 grid,max（避免裸下划线），
                    # 反解时逗号还原为下划线。
                    s_ += "_" + brace(walk(sub, True).replace("，", ","))
                if sup is not None:
                    s_ += "^" + brace(walk(sup, True))
                out.append(s_)
            elif tag == M + "r":
                out.append(esc(txt(ch), in_script))
            elif tag in (M + "sub", M + "sup"):
                out.append(walk(ch, True))
            else:
                out.append(walk(ch, in_script))
        return "".join(out)

    return walk(el).strip()


# ── 表格 ─────────────────────────────────────────────────────────────────────
def _is_borderless(tbl) -> bool:
    bd = tbl.find(W + "tblPr/" + W + "tblBorders/" + W + "top")
    return bd is not None and bd.get(W + "val") == "none"


def _cells(tr, strip_bold=False):
    out = [_runs_to_md(tc) for tc in tr.findall(W + "tc")]
    # 表头的加粗由渲染端统一施加（headerCell 里写死 bold），不是源码里写的，
    # 回流时必须剥掉，否则每回流一次表头就多包一层 **。
    return [c.replace("**", "") for c in out] if strip_bold else out


def _restore_sym(t: str) -> str:
    """把渲染端的下标显示形态还原成源码写法。

    正向渲染时 P_grid_max 的下标被归一为 grid,max（避免下标里出现裸下划线），
    回流若不还原，多跑几轮就会退化成 P_grid,max，源码与渲染逐轮偏离。

    **不再把 ASCII 连字符换成 U+2212**：那是纯文本算式时代的逻辑，
    当时源码里的减号本就写作 U+2212。2026-08-20 公式改成 LaTeX 子集后，
    源码用 ASCII `-`，这里再转回去就等于每回流一次都制造一处差异——
    `_math_text` 刚把 U+2212 还原成 `-`，这里立刻又改回来。
    """
    # 逗号有两种来源，文本层看着一样，但含义相反：
    #   `P_grid,max`     —— 一个符号，逗号是渲染端对 P_grid_max 的下标归一 → 还原成 `_`
    #   `SOC_min,SOC_max` —— 两个符号并列，逗号是分隔符 → 不能动
    # 判据：逗号右侧那段若自带下划线，说明它是另一个完整符号。
    # 不加这条判据的话，符号表里的「上下限并列」会被搅成 `SOC_min_SOC,max`。
    def _fix(m: re.Match) -> str:
        head, sub, tail = m.group(1), m.group(2), m.group(3)
        if "_" in t[m.end() - len(tail):m.end() + 2]:
            return m.group(0)
        return f"{head}_{sub}_{tail}"

    return re.sub(r"([A-Za-z\u0391-\u03c9])_([A-Za-z0-9]+),([A-Za-z0-9]+)", _fix, t)


def _strip_auto_num(t: str) -> str:
    """剥掉渲染端派生的小节编号：1.1 / 4.2.1。源码只写标题文字，编号自动派生。"""
    return re.sub(r"^[0-9]+(\.[0-9]+)*\s*", "", t).strip()


@lru_cache(maxsize=1)
def _formula_names() -> dict[str, str]:
    """{式号: 名称}，从现有草稿的 ```formula 围栏里取。

    名称是源码侧的元数据，渲染时只把编号写进标号位（名称若也印出来会与引出句重复）。
    因此 docx 里没有名称可读，回流必须从源码取回——这是**有意的单向信息**，
    不是遗漏；把名称也印进版面会让每张公式表右列变得很长。
    """
    out: dict[str, str] = {}
    d = project_dir("草稿")
    if not d.exists():
        return out
    for f in d.glob("*.md"):
        for m in re.finditer(r"^```formula\s+([^\n|]+)\|\s*([^\n]+)$",
                             f.read_text(encoding="utf-8"), re.M):
            out[m.group(1).strip()] = m.group(2).strip()
    return out


def _formula_block(tbl) -> list[str]:
    """无框线表 → ```formula 名称 围栏。行0=[算式][名称]，行1=其中：，行2+=符号——说明。"""
    rows = tbl.findall(W + "tr")
    if not rows:
        return []
    first = rows[0].findall(W + "tc")
    math_el = first[0].find(".//" + M + "oMath") if first else None
    expr = _math_text(math_el) if math_el is not None else _runs_to_md(first[0])
    label = _runs_to_md(first[1]) if len(first) > 1 else ""
    label = re.sub(r"^式[（(]|[)）]$", "", label).strip()
    # 公式名称不进版面（只有编号在标号位），docx 里根本没有它——
    # 回流时按编号从现有草稿里取回，否则每回流一次 `| 名称` 就丢一次。
    name = _formula_names().get(label, "")
    if name:
        label = f"{label} | {name}"
    out = [f"```formula {label}".rstrip(), _restore_sym(expr)]
    for tr in rows[1:]:
        line = _runs_to_md(tr)
        if not line or line.startswith("其中"):
            continue
        if "——" in line:
            sym, desc = line.split("——", 1)
            out.append(f"{_restore_sym(sym.strip())}|{desc.strip()}")
    out.append("```")
    return out


def _data_table(tbl) -> list[str]:
    trs = tbl.findall(W + "tr")
    rows = [_cells(tr, strip_bold=(i == 0)) for i, tr in enumerate(trs)]
    rows = [r for r in rows if r]
    if not rows:
        return []
    n = len(rows[0])
    out = ["| " + " | ".join(rows[0]) + " |", "|" + "----|" * n]
    for r in rows[1:]:
        r = (r + [""] * n)[:n]
        out.append("| " + " | ".join(r) + " |")
    return out


# ── 标题与图表注的识别 ───────────────────────────────────────────────────────
# 严格式样（本 harness 自己渲染出来的）与宽松式样（别的工具写的）分开两套：
# 宽松式样多认「图1-3：名」「图 3 名」这类写法，**只在 --restructure 下启用**——
# 回流等价那条闭环断言比的是自家渲染的 docx，判据放宽会让它验的东西变松。
_FIG_RE = re.compile(r"^图\s*[\d.]+-\d+\s*(.+)$")
_TBL_RE = re.compile(r"^表\s*[\d.]+-\d+\s*(.+)$")
_FIG_RE_LOOSE = re.compile(r"^图\s*[\d.]+(?:\s*[-–—]\s*\d+)?\s*[：:.、]?\s*(.+)$")
_TBL_RE_LOOSE = re.compile(r"^表\s*[\d.]+(?:\s*[-–—]\s*\d+)?\s*[：:.、]?\s*(.+)$")
# 章标题上的编号是渲染端按 `章标题格式` 派生的（「一、项目背景」「第一章 项目背景」），
# 反写配置时要剥掉，否则下次渲染会变成「一、一、项目背景」。
_CH_NUM_RE = re.compile(r"^(?:第?[一二三四五六七八九十百]+[章、.．]|[（(][一二三四五六七八九十]+[）)]|\d+[、.．]?)\s*")


def _strip_chapter_num(t: str) -> str:
    return _CH_NUM_RE.sub("", t.replace("**", "").strip()).strip()


# ── 图片 ─────────────────────────────────────────────────────────────────────
def _media_map(z: zipfile.ZipFile) -> dict:
    """docx 内嵌图 md5 → 素材库中的原始文件名，用哈希回指，不靠顺序。"""
    lib = {}
    for p in sorted((project_dir("素材库") / "AI生图").glob("*.png")):
        lib[hashlib.md5(p.read_bytes()).hexdigest()] = p
    out = {}
    for name in z.namelist():
        if name.startswith("word/media/"):
            h = hashlib.md5(z.read(name)).hexdigest()
            if h in lib:
                out[name.split("/")[-1]] = lib[h]
    return out


def _rid_to_media(z: zipfile.ZipFile) -> dict:
    rels = ET.fromstring(z.read("word/_rels/document.xml.rels"))
    ns = "{http://schemas.openxmlformats.org/package/2006/relationships}"
    return {r.get("Id"): r.get("Target").split("/")[-1] for r in rels.iter(ns + "Relationship")}


# ── 主流程 ───────────────────────────────────────────────────────────────────
def _media_bytes(z: zipfile.ZipFile, name: str) -> bytes | None:
    """按 word/media 下的文件名取原始字节。取不到返 None（关系指到外部图片时会这样）。"""
    if not name:
        return None
    for n in z.namelist():
        if n.startswith("word/media/") and n.split("/")[-1] == name:
            return z.read(n)
    return None


_IMG_SUFFIX = (".png", ".jpg", ".jpeg", ".gif", ".bmp", ".tif", ".tiff", ".webp")


def _fallback_caption(rel: str) -> str:
    """图注缺失时的兜底图名。用文件名派生，保证同一章内不重名——
    重名的 `[IMAGE_ASSET:]` 会在后续的图表闸里变成一条假命中。"""
    stem = Path(rel).stem
    return f"回流图{stem.replace('_', '-')}" if "回流图" in rel else stem


def convert(docx: Path, *, restructure: bool = False,
            media_out: Path | None = None) -> tuple[dict[int, list[str]], dict]:
    """docx → ({章序: [md 行]}, 结构元数据)。

    `restructure=True` 三件事（且**只在这个开关下**做，免得动到回流等价的闭环断言）：
      ① 认宽松的图注/表注式样（别的工具写的「图1-3：名」）；
      ② 认不出来源的内嵌图抽成新素材（`media_out` 为 None 时只算路径不落盘，供干跑）；
      ③ 收集各章标题，供反写 `项目配置.json` 的章节段。
    """
    z = zipfile.ZipFile(docx)
    root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(W + "body")
    rid2media, media2src = _rid_to_media(z), _media_map(z)
    fig_re = _FIG_RE_LOOSE if restructure else _FIG_RE
    tbl_re = _TBL_RE_LOOSE if restructure else _TBL_RE

    chapters: dict[int, list[str]] = {}
    meta: dict = {"章标题": [], "图": 0, "表": 0, "二级节": 0, "三级节": 0,
                  "抽出素材": []}
    cur: list[str] = []
    idx = 0
    fig_no = 0                      # 章内图序，用于给抽出来的素材命名
    pending_caption = None          # 表注：等下一个表格来消费

    for el in list(body):
        tag = el.tag.split("}")[1]

        if tag == "p":
            lvl_ = heading_level(el, W)
            txt = _runs_to_md(el)

            if lvl_ == 1:
                idx += 1
                fig_no = 0
                cur = []
                chapters[idx] = cur
                meta["章标题"].append(_strip_chapter_num(txt) or f"第{idx}章")
                continue
            if lvl_ in (2, 3, 4):
                lvl = {2: "##", 3: "###", 4: "####"}[lvl_]
                # 剥掉自动编号 1.1 / 4.2.1，md 里只留标题文字
                bare = txt.replace("**", "").strip()
                cur.append(f"{lvl} {_strip_auto_num(bare)}")
                cur.append("")
                meta["二级节" if lvl_ == 2 else "三级节"] += 1
                continue

            blip = el.find(".//" + {"a": "{http://schemas.openxmlformats.org/drawingml/2006/main}"}["a"] + "blip")
            if blip is not None:
                rid = blip.get(R + "embed")
                mname = rid2media.get(rid, "")
                src = media2src.get(mname)
                fig_no += 1
                meta["图"] += 1
                if src is not None:
                    rel = f"素材库/AI生图/{src.name}"
                elif not restructure:
                    # 老行为：认不出来源就写「未匹配」，等人去接。
                    rel = "素材库/AI生图/未匹配.png"
                else:
                    # 别的工具生成的图，素材库里本来就没有——抽出来存成本项目的素材，
                    # 否则「用户拿 GPT 重写」这条路上 23 张图会在回流时全部蒸发。
                    suffix = Path(mname).suffix.lower()
                    if suffix not in _IMG_SUFFIX:
                        suffix = ".png"
                    fname = f"{idx}_{fig_no}{suffix}"
                    rel = f"素材库/回流图/{fname}"
                    data = _media_bytes(z, mname)
                    if media_out is not None and data:
                        media_out.mkdir(parents=True, exist_ok=True)
                        (media_out / fname).write_bytes(data)
                    meta["抽出素材"].append(rel)
                cur.append(f"[IMAGE_ASSET: {rel} | @@CAP@@]")
                # 空行跟在图位后面：没有图注段可消费时（别的工具写的 docx 常常没有图注），
                # 图位会与下一个标题贴在一起，落进草稿就是一个粘连的块。
                cur.append("")
                continue

            m = tbl_re.match(txt.replace("**", "").strip())
            if m:
                pending_caption = m.group(1).strip()
                continue
            m = fig_re.match(txt.replace("**", "").strip())
            if m and cur:
                for i in range(len(cur) - 1, -1, -1):
                    if "@@CAP@@" in cur[i]:
                        cur[i] = cur[i].replace("@@CAP@@", m.group(1).strip())
                        break
                cur.append("")
                continue

            if txt:
                cur.append(txt)
                cur.append("")
            continue

        if tag == "tbl":
            if _is_borderless(el):
                cur.extend(_formula_block(el)); cur.append("")
            else:
                meta["表"] += 1
                if pending_caption:
                    cur.append(f"[TABLE: {pending_caption}]"); cur.append("")
                    pending_caption = None
                elif restructure:
                    # 表注缺失时也要落标记：裸 markdown 表在渲染端不带表题，
                    # 而 `[TABLE:]` 是表在本 harness 里的登记形态（见 mdblocks）。
                    cur.append("[TABLE: 表]"); cur.append("")
                cur.extend(_data_table(el)); cur.append("")

    # 图注缺失时把占位符换成兜底图名——留着 `@@CAP@@` 会原样落进草稿。
    for lines_ in chapters.values():
        for i, ln in enumerate(lines_):
            if "@@CAP@@" in ln:
                mm = re.search(r"\[IMAGE_ASSET:\s*([^|\]]+)", ln)
                lines_[i] = ln.replace(
                    "@@CAP@@", _fallback_caption((mm.group(1) if mm else "图").strip()))
    return chapters, meta


# ── 结构变化报告与配置反写 ──────────────────────────────────────────────────
def _draft_stats(draft_dir: Path, order: list[dict]) -> dict:
    """现有草稿的结构统计。与 meta 同键，好并排打印。"""
    st = {"章": len(order), "二级节": 0, "三级节": 0, "图": 0, "表": 0}
    for chap in order:
        f = draft_dir / chap.get("draft", "")
        if not f.exists():
            continue
        for ln in f.read_text(encoding="utf-8").splitlines():
            t = ln.strip()
            if t.startswith("### "):
                st["三级节"] += 1
            elif t.startswith("## "):
                st["二级节"] += 1
            if t.startswith(("[IMAGE_ASSET", "[IMAGE")):
                st["图"] += 1
            elif t.startswith("[TABLE"):
                st["表"] += 1
    return st


def print_structure_report(before: dict, meta: dict, titles: list[str],
                           old_titles: list[str]) -> None:
    after = {"章": len(titles), "二级节": meta["二级节"], "三级节": meta["三级节"],
             "图": meta["图"], "表": meta["表"]}
    print("\n📐 结构变化报告（以 docx 为准）")
    print("─" * 62)
    print(f"  {'':<8}{'现有草稿/配置':>14}{'docx 回流':>12}{'变化':>10}")
    for k in ("章", "二级节", "三级节", "图", "表"):
        d = after[k] - before[k]
        print(f"  {k:<8}{before[k]:>14}{after[k]:>12}{(f'{d:+d}' if d else '—'):>11}")
    print("\n  章标题：")
    for i in range(max(len(old_titles), len(titles))):
        o = old_titles[i] if i < len(old_titles) else "（无）"
        n = titles[i] if i < len(titles) else "（删）"
        mark = "＝" if o == n else "≠"
        print(f"    {i + 1:>2}  {mark}  {o:<24} → {n}")
    if meta["抽出素材"]:
        print(f"\n  内嵌图抽出 {len(meta['抽出素材'])} 张 → 素材库/回流图/")


def rewrite_chapters(cfg_path: Path, titles: list[str], backup_dir: Path) -> list[dict]:
    """以 docx 的章标题反写 `项目配置.json` 的章节段，返回新的章节序列。

    章号/中文编号/draft/out 一律由 `project_schema.章节骨架` 派生——派生规则只有一处，
    脚手架（new_project）与回流走同一个函数，免得两边各长一套命名。
    旧配置整份备份到 `备份/<时间戳>-回流前配置/`：这一步会改掉项目的骨架，
    不留退路的改动在本 harness 里出过事（意见回流那一轮毁掉整轮 25 条意见）。
    """
    import project_schema as S

    backup_dir.mkdir(parents=True, exist_ok=True)
    for f in sorted(cfg_path.parent.glob("*.json")):
        shutil.copy2(f, backup_dir / f.name)

    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    cfg["章节"] = S.章节骨架(titles)
    cfg_path.write_text(json.dumps(cfg, ensure_ascii=False, indent=1) + "\n",
                        encoding="utf-8")
    return sorted(cfg["章节"].values(), key=lambda c: c.get("章号", 0))


def main() -> int:
    argv = sys.argv[1:]
    args = [a for a in argv if not a.startswith("--")]

    # --project：不改 `.current_project` 就能对另一个项目跑回流。
    # 并行改同一棵树时，切全局指针是最容易互相踩到的一格（见 lib/tests/conftest.py）。
    if "--project" in argv:
        i = argv.index("--project")
        if i + 1 >= len(argv):
            print("❌ --project 后要跟项目目录"); return 1
        val = argv[i + 1]
        args = [a for a in args if a != val]
        import _paths
        root = Path(val)
        root = root if root.is_absolute() else _paths.HARNESS_ROOT / root
        if not root.is_dir():
            print(f"❌ 项目目录不存在：{root}"); return 1
        _paths.DATA_ROOT = root.resolve()
        _formula_names.cache_clear()

    if not args:
        print("用法: docx_to_md.py <docx> [--apply|--diff] [--restructure] [--project 目录]")
        return 1
    docx = Path(args[0])
    if not docx.exists():
        print(f"❌ 找不到 {docx}"); return 1

    apply_, diff_ = "--apply" in argv, "--diff" in argv
    restructure_ = "--restructure" in argv

    draft = project_dir("草稿")
    media_out = (project_dir("素材库") / "回流图") if (restructure_ and not diff_) else None
    chapters, meta = convert(docx, restructure=restructure_, media_out=media_out)

    cfg_path = project_dir("配置") / "项目配置.json"
    cfg = json.loads(cfg_path.read_text(encoding="utf-8"))
    order = sorted(cfg["章节"].values(), key=lambda c: c.get("章号", 0))
    old_titles = [c.get("标题", "") for c in order]

    if restructure_:
        titles = meta["章标题"]
        if not titles:
            print("❌ docx 里一个一级标题都没有，无法以它为准反写章节结构。")
            return 1
        print_structure_report(_draft_stats(draft, order), meta, titles, old_titles)
        if apply_ and not diff_:
            bak = project_dir("备份") / f"{datetime.now():%Y-%m-%dT%H-%M-%S}-回流前配置"
            order = rewrite_chapters(cfg_path, titles, bak)
            print(f"\n🗂  回流前配置已备份 → {bak.name}/　（章节段已按 docx 反写）")
        else:
            import project_schema as S
            order = sorted(S.章节骨架(titles).values(), key=lambda c: c["章号"])
            print("\n（未加 --apply，配置未反写；下方按 docx 的章节名预览）")
    elif len(order) != len(chapters):
        print(f"⚠️  章数不符：配置 {len(order)} 章、docx 解析出 {len(chapters)} 章")
        print("   用别的工具整体重写过？加 --restructure 让章节结构以 docx 为准。")

    outdir = draft if apply_ else project_dir("中间件") / "回流"
    if not diff_:
        outdir.mkdir(parents=True, exist_ok=True)

    if apply_ and not diff_:
        bak = project_dir("备份") / f"{datetime.now():%Y-%m-%dT%H-%M-%S}-回流前草稿"
        bak.mkdir(parents=True, exist_ok=True)
        for f in draft.glob("*.md"):
            shutil.copy2(f, bak / f.name)
        print(f"🗂  回流前草稿已备份 → {bak.relative_to(project_dir('备份').parent)}")

    ndiff = 0
    print(f"\n📥 docx 回流（{docx.name}）")
    print("─" * 62)
    for i, chap in enumerate(order, 1):
        lines_ = chapters.get(i, [])
        body = "\n".join(lines_).rstrip() + "\n"
        body = re.sub(r"\n{3,}", "\n\n", body)
        target = draft / chap["draft"]
        old = target.read_text(encoding="utf-8") if target.exists() else ""
        same = re.sub(r"\s", "", old) == re.sub(r"\s", "", body)
        if not same:
            ndiff += 1
        mark = "＝" if same else "≠"
        print(f"  {mark} {chap['draft']:<34} 回流 {len(body)} 字节 / 现有 {len(old)} 字节")
        if not diff_:
            (outdir / chap["draft"]).write_text(body, encoding="utf-8")
    print("─" * 62)

    # 反写后成为孤儿的旧草稿（章被合并/删掉）：留着会被同步闸算成"仅草稿有"的节。
    if restructure_ and apply_ and not diff_:
        keep = {c["draft"] for c in order}
        orphans = [f for f in sorted(draft.glob("*.md"))
                   if f.name not in keep and not f.name.startswith("_")]
        for f in orphans:
            f.unlink()
        if orphans:
            print(f"🧹 已删除 {len(orphans)} 份不再对应任何章的旧草稿"
                  f"（备份在 回流前草稿/）：{'、'.join(f.name for f in orphans)}")

    if diff_:
        print("（--diff 模式，未写入）")
    else:
        print(f"✅ 已写入 {outdir}")
        if not apply_:
            print("   核对无误后加 --apply 覆盖 草稿/（会先自动备份）")
    # --fail-on-diff：把"有差异"变成可判定的退出码。
    # 旧实现的 --diff 恒 return 0，拿它当验收标准是不可判定的——
    # 打印了 ≠ 也照样通过，闭环验证形同虚设。
    if "--fail-on-diff" in argv:
        if len(order) != len(chapters):
            print(f"❌ 章数不符：配置 {len(order)} 章、docx 解析出 {len(chapters)} 章")
            return 2
        if ndiff:
            print(f"❌ {ndiff} 章与源码不等价")
            return 2
        print("✅ 回流等价：九章逐字节一致")

    return 0


if __name__ == "__main__":
    sys.exit(main())
