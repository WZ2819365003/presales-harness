#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配图图谱：P2 大纲阶段的**配图预声明**，兼作全仓唯一的"草稿里有几图几表"读取零件。

**为什么在大纲阶段就要声明（B5·某港区简版复盘）**：我出的 12 页稿 13 张占位图、
用户用 GPT 重写的版本 23 张真图，两版在所有闸下都全绿——因为"图够不够"从来没有
任何一处被写下来过。等到写完再问"这节该不该配图"，答案只能是事后补。
预声明把这个问题挪到**大纲确认那一刻**：每个二级/三级节先写清"要几张图、什么图型、
几张表、图排在段的什么位置"，用户在确认大纲时就一并确认了图文密度；
写完之后 `--check` 拿草稿实况与声明对账，差异列出来。

**两形兼容**（沿用投标 Harness `figure_plan.py` 的做法，不另起炉灶）：
`配置/配图图谱.json` 既是预声明表、也是将来生图登记表的挂载点——

  · 旧形（bare list）  → 纯生成登记表；planned 视为空。
  · 新形（object）    → {"planned": [<声明>...], "images": [<登记>...]}

所有读图谱的脚本都应经本模块，避免各自 `json.loads` 后按 list 迭代而在对象形上炸。

声明条目 planned[i]：
  { "unit": 节名(必填), "module": 章名, "level": 2|3,
    "min_figures": int, "types": [图型...], "min_tables": int, "position": "段→图→段",
    "来源": "大纲手写|缺省路由|大纲留空", "拟定图名": [...] }

**缺省值从哪来**：
  · 图型 → `assets/presets/生图范式.md` 末节「各报告类型的默认配图型」表的机器可读镜像
    （见 `DEFAULT_TYPES`；改图型 doctrine 先改那张表，再同步这里）。
  · 图数/表数 → `assets/图表密度基准.json` 的 `图每二级节_中位` / `表每二级节_中位`
    （由 `build_figure_baseline.py` 从认可稿抽）。基准缺失时回落 1 图 0 表。
    简报型按用户改稿复盘定死 **每叶 1 图 0 表**（图唯一、表该改图）。
  ⚠️ 缺省值是**中位数（健康目标）**，不是下限——它只是给大纲作者一个起点，
    作者应当逐节改；真正判"到没到位"的是 `check_figure_coverage.py`
    （无图无表缺口 + 全文视觉密度提示线），不是这张表的缺省值。

大纲里**已手写**配图的以手写为准：既支持某港区那种表格式大纲（`| 节 | 写什么 | 图表 |`
的图表列），也支持 `配图：…` / `图表：…` 行。留空的格子视为"作者声明本节不配图"，
记 `来源=大纲留空` 并在汇总里点名——**留空是一个决定，不是一次遗漏**，
但它挡不住缺口盘点：`check_figure_coverage` 仍会把无图无表的节列进缺口清单。

用法：
    python3 lib/scripts/figure_plan.py                      # 从 预处理/大纲.md 生成 配置/配图图谱.json
    python3 lib/scripts/figure_plan.py --outline <f> --out <f> --type 简报型
    python3 lib/scripts/figure_plan.py --print-only         # 只打印不落盘
    python3 lib/scripts/figure_plan.py --check [草稿.md ...]  # 与草稿实况对账
退出码：0 通过 / 1 对账有差异（提示级；无图谱时恒 0） / 2 执行错误
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mdblocks  # noqa: E402
from _paths import HARNESS_ROOT, project_dir  # noqa: E402

BASELINE = HARNESS_ROOT / "assets" / "图表密度基准.json"

# ── 图型缺省路由 ────────────────────────────────────────────────────────────
# `assets/presets/生图范式.md` 末节「各报告类型的默认配图型」表的机器可读镜像。
# 那张表是 doctrine 真源（人读），这里是它的执行副本（机器读）——改图型先改那张表。
范式一 = "范式一 架构与分层图"
范式二 = "范式二 流程与关系图"
范式三 = "范式三 数据分析图"
范式四 = "范式四 平台实况图"
范式五 = "范式五 场景鸟瞰图"
范式六 = "范式六 过程结果图"

# 节名关键词 → 路由列。**顺序即优先级**，命中即止。
ROUTES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("投资收益", ("投资", "收益", "效益", "测算", "匡算", "成本", "回收", "财务", "经济")),
    ("实施", ("实施", "进度", "分期", "计划", "路线", "组织", "运维", "保障")),
    ("预测算法", ("预测", "算法", "模型", "AI", "人工智能", "寻优", "优化", "辨识", "学习")),
    ("监视运营", ("监视", "监控", "运营", "驾驶舱", "看板", "大屏", "展示", "预警", "告警")),
    ("布局场景", ("布局", "园区", "场景", "现场", "分布", "选址", "网络", "总览", "全景")),
    ("流程闭环", ("流程", "闭环", "机制", "交互", "协同", "调度", "响应", "链路", "路径")),
    ("架构方案", ("架构", "分层", "平台", "体系", "总体", "方案", "系统", "技术", "功能")),
)

# 报告类型 → 路由列 → 图型。缺列时回落 `其他`。
DEFAULT_TYPES: dict[str, dict[str, list[str]]] = {
    "决策型": {"第一章": [范式二], "架构方案": [范式一], "布局场景": [范式一],
               "流程闭环": [范式二], "预测算法": [范式六], "监视运营": [范式四],
               "投资收益": [范式三], "实施": [范式二], "其他": [范式二]},
    "实施型": {"第一章": [范式二], "架构方案": [范式一], "布局场景": [范式一, 范式五],
               "流程闭环": [范式二], "预测算法": [范式六], "监视运营": [范式四],
               "投资收益": [范式三], "实施": [范式二], "其他": [范式一]},
    "简报型": {"第一章": [范式五], "架构方案": [范式一], "布局场景": [范式五],
               "流程闭环": [范式二], "预测算法": [范式六], "监视运营": [范式四],
               "投资收益": [范式三], "实施": [范式二], "其他": [范式二]},
}

# 段·段·图是简报型的节奏（块级要素契约 简报型专节）；其余类型按报告体闸的
# 「图表前须有引出句、图表不连排」定 段→图→段(→表)。
POSITIONS = {"简报型": "段→段→图", "含表": "段→图→段→表", "无表": "段→图→段"}


class PlanError(Exception):
    """图谱/大纲的输入错误。按闸协议属执行错误级，调用方须返 2。"""


# ── 图谱文件读写（两形兼容）────────────────────────────────────────────────
def figure_plan_path(project_root: Path | None = None) -> Path:
    if project_root is None:
        return project_dir("配置") / "配图图谱.json"
    for name in ("配置", "config"):
        p = project_root / name
        if p.is_dir():
            return p / "配图图谱.json"
    return project_root / "配置" / "配图图谱.json"


def _parse(raw) -> dict:
    """把任意已解析 JSON 归一成 {"planned": list, "images": list}。"""
    if isinstance(raw, list):
        return {"planned": [], "images": raw}
    if isinstance(raw, dict):
        planned = raw.get("planned") or []
        images = raw.get("images") or []
        return {"planned": planned if isinstance(planned, list) else [],
                "images": images if isinstance(images, list) else []}
    return {"planned": [], "images": []}


def load(path: Path) -> dict:
    """读图谱 → {"planned":[...], "images":[...]}。不存在/损坏 → 空双列（读侧不抛）。"""
    if not path.exists():
        return {"planned": [], "images": []}
    try:
        return _parse(json.loads(path.read_text(encoding="utf-8")))
    except (OSError, json.JSONDecodeError):
        return {"planned": [], "images": []}


def planned(path: Path) -> list:
    return load(path)["planned"]


def images(path: Path) -> list:
    return load(path)["images"]


def dump(path: Path, plan: dict) -> None:
    """写回图谱。planned 为空时回落写扁平 list（保旧形）；有 planned 时写对象形。"""
    p_list = plan.get("planned") or []
    i_list = plan.get("images") or []
    if p_list:
        payload = {**{k: v for k, v in plan.items() if k not in ("planned", "images")},
                   "planned": p_list, "images": i_list}
    else:
        payload = i_list
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")


# ── 归一 ────────────────────────────────────────────────────────────────────
def norm_unit(s: str) -> str:
    """节名归一：剥 #、剥编号、去空白标点。声明与草稿标题靠它对上。"""
    s = re.sub(r"^#+\s*", "", (s or "").strip())
    s = re.sub(r"^[（(]?[一二三四五六七八九十]+[）)、.]\s*", "", s)
    s = re.sub(r"^\d+(?:[.．-]\d+)*[、.．。)）\s]*", "", s)
    return re.sub(r"[\s、，,。.：:；;（）()\[\]【】\-—·/]+", "", s)


_NOTE = re.compile(r"[（(][^（()）]*\d[^（()）]*[字图表页][^（()）]*[)）]")


def _strip_note(s: str) -> str:
    """剥掉章/节名里的「（约 3,000 字，6 图 2 表）」这类批注与「★重点章」这类标记。

    只剥**同时含数字与 字/图/表/页** 的括注——「集装箱堆场（光伏顶棚）」这种
    是节名的一部分，剥掉就对不上草稿标题了。
    """
    s = _NOTE.sub("", (s or "").strip())
    return re.sub(r"[★☆*]+\s*\S*$", "", s).strip() if "★" in s or "☆" in s else s.strip()


# ── 大纲解析 ────────────────────────────────────────────────────────────────
_ROW_NUM = re.compile(r"^\s*\**\s*(\d+(?:[.．]\d+)+)\s*[、.．]?\s*(.+?)\**\s*$")
_DECL_LINE = re.compile(r"^\s*[-*]?\s*\**\s*(配图|图表|配图要求)\s*[:：]\s*(.+?)\s*\**$")
_MULT = re.compile(r"[×xX*]\s*(\d+)")
_PARADIGM = re.compile(r"范式[一二三四五六]")
_PARADIGM_NAME = {"范式一": 范式一, "范式二": 范式二, "范式三": 范式三,
                  "范式四": 范式四, "范式五": 范式五, "范式六": 范式六}


def parse_declaration(text: str) -> tuple[int, int, list[str], list[str]]:
    """把一段手写配图说明解析成 (图数, 表数, 图型, 拟定图名)。

    认三种写法，都实测存在于既有大纲里：
      「图4-4 虚拟电厂聚合流程图；图4-5 平台功能架构图；表4-2 软件功能清单表」
      「配图：范式五 场景鸟瞰图 ×1」
      「1 图 1 表」
    """
    text = (text or "").strip()
    if not text or text in ("—", "-", "无", "／", "/"):
        return 0, 0, [], []
    figs = tbls = 0
    names: list[str] = []
    types: list[str] = []

    # 带编号的写法（「图4-4 …；表4-2 …」）是大纲的主形式，直接数编号最准。
    # 不能沿用下面那套按分隔符切片的启发式：图表**名称里本来就有顿号**，
    # 「表10-1 政府协助事项、责任部门与时限表」会被切成两片、数成两张表
    # （2026-09-12 某县第十章实测，声明 2 表而草稿只有 1 张，凭空一条差异）。
    # 纯数量写法「1 图 1 表」：下面那套按分隔符切片的启发式不拆空格，整串算一件，
    # 于是只数出 1 图 0 表——docstring 明说支持这种写法，实际一直数错（存量缺陷，顺手补）。
    if re.fullmatch(r"(?:\d+\s*[图表]\s*)+", text):
        return (sum(int(n) for n, k in re.findall(r"(\d+)\s*([图表])", text) if k == "图"),
                sum(int(n) for n, k in re.findall(r"(\d+)\s*([图表])", text) if k == "表"),
                [], [])

    numbered = re.findall(r"([图表])\s*\d+\s*[-–—]\s*\d+", text)
    if numbered:
        figs = sum(1 for x in numbered if x == "图")
        tbls = len(numbered) - figs
        for seg in re.split(r"[；;]", text):
            seg = seg.strip()
            for m in _PARADIGM.findall(seg):
                if _PARADIGM_NAME[m] not in types:
                    types.append(_PARADIGM_NAME[m])
            if re.match(r"图\s*\d+\s*[-–—]\s*\d+", seg):
                names.append(seg)
        return figs, tbls, types, names

    for item in re.split(r"[；;、，,]|(?<=图)\s{2,}", text):
        item = item.strip()
        if not item:
            continue
        for m in _PARADIGM.findall(item):
            if _PARADIGM_NAME[m] not in types:
                types.append(_PARADIGM_NAME[m])
        mult = int(_MULT.search(item).group(1)) if _MULT.search(item) else None
        i_fig, i_tbl = item.find("图"), item.find("表")
        if i_fig < 0 and i_tbl < 0:
            continue
        is_fig = i_fig >= 0 and (i_tbl < 0 or i_fig < i_tbl)
        n = mult
        if n is None:
            # 「2 图」「1 表」这类前置数量词；否则按一条一件算。
            m = re.search(r"(\d+)\s*(?=[图表])", item)
            n = int(m.group(1)) if m else 1
        if is_fig:
            figs += n
            names.append(item)
        else:
            tbls += n
    return figs, tbls, types, names


def _outline_table_units(lines: list[str], start: int, module: str) -> tuple[list[dict], int]:
    """解析一张大纲表格，返回 (单元列表, 结束行号)。表头里含「图」或「表」的列即配图列。"""
    rows: list[list[str]] = []
    i = start
    while i < len(lines) and lines[i].strip().startswith("|"):
        cells = [c.strip() for c in lines[i].strip().strip("|").split("|")]
        rows.append(cells)
        i += 1
    if len(rows) < 2:
        return [], i
    header = rows[0]
    fig_col = next((k for k, h in enumerate(header[1:], 1) if "图" in h or "表" in h),
                   len(header) - 1)
    out = []
    for cells in rows[1:]:
        if not cells or re.match(r"^[\s:|-]*$", "".join(cells)):
            continue                      # |---|---| 分隔行
        m = _ROW_NUM.match(cells[0])
        if not m:
            continue
        num, title = m.group(1), _strip_note(m.group(2))
        decl = cells[fig_col] if fig_col < len(cells) else ""
        out.append({"module": module, "unit": title, "number": num,
                    "level": min(num.count(".") + num.count("．") + 1, 3),
                    "raw_decl": decl, "declared": True})
    return out, i


def parse_outline(path: Path) -> list[dict]:
    """从 `预处理/大纲.md` 抽出全部节单元（表格式与标题式两种大纲都认）。"""
    if not path.exists():
        raise PlanError(f"大纲不存在：{path}——配图预声明是 P2 产物，先出大纲再生成图谱")
    lines = path.read_text(encoding="utf-8").splitlines()
    units: list[dict] = []
    module = ""
    cur: dict | None = None
    i = 0
    while i < len(lines):
        s = lines[i].strip()
        m = re.match(r"^(#{2,4})\s+(.*)$", s)
        if m:
            depth, text = len(m.group(1)), _strip_note(m.group(2))
            if depth == 2:
                # 章名去掉「一、」这类中文编号：草稿侧的章名来自文件名（无编号），
                # 两边不去编号就会在对账信息里显示成两个不同的章。
                module = re.sub(r"^[（(]?[一二三四五六七八九十]+[）)、.]\s*", "", text)
                module, cur = module or text, None
            else:
                mm = _ROW_NUM.match(text)
                num = mm.group(1) if mm else ""
                cur = {"module": module, "unit": _strip_note(mm.group(2)) if mm else text,
                       "number": num, "level": 3 if depth == 4 else 2,
                       "raw_decl": "", "declared": False}
                units.append(cur)
            i += 1
            continue
        if s.startswith("|"):
            rows, i = _outline_table_units(lines, i, module)
            units.extend(rows)
            cur = None
            continue
        d = _DECL_LINE.match(s)
        if d and cur is not None:
            cur["raw_decl"] = d.group(2)
            cur["declared"] = True
        i += 1
    return units


# ── 缺省值 ──────────────────────────────────────────────────────────────────
def _baseline(path: Path = BASELINE) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8")).get("类型基准") or {}
    except (OSError, json.JSONDecodeError):
        return {}


def route_of(unit: str, module: str, *, first_chapter: bool) -> str:
    """节名 → 路由列。第一章里判不出关键词的节走「第一章」列。"""
    probe = f"{module} {unit}"
    for col, kws in ROUTES:
        if any(k in probe for k in kws):
            return col
    return "第一章" if first_chapter else "其他"


def default_counts(rtype: str, base: dict) -> tuple[int, int]:
    """(缺省图数, 缺省表数)。简报型定死 1 图 0 表；其余取密度基准的每节中位。"""
    if rtype == "简报型":
        return 1, 0
    b = base.get(rtype) or {}
    figs = b.get("图每二级节_中位")
    tbls = b.get("表每二级节_中位")
    return (max(1, int(round(figs))) if figs is not None else 1,
            max(0, int(tbls)) if tbls is not None else 0)


def build_plan(outline: Path, rtype: str, *, base: dict | None = None) -> list[dict]:
    """大纲 → planned 声明列表。手写在先，缺省在后。"""
    base = _baseline() if base is None else base
    units = parse_outline(outline)
    if not units:
        raise PlanError(f"{outline} 里没解析出任何节——"
                        "大纲要么用「### 1.1 节名」标题式，要么用「| 节 | 写什么 | 图表 |」表格式")
    d_fig, d_tbl = default_counts(rtype, base)
    first_module = units[0]["module"]
    out = []
    for u in units:
        first_chapter = bool(u["module"]) and u["module"] == first_module
        col = route_of(u["unit"], u["module"], first_chapter=first_chapter)
        types = list(DEFAULT_TYPES.get(rtype, DEFAULT_TYPES["决策型"]).get(col, [范式二]))
        n_fig, n_tbl, m_types, names = parse_declaration(u["raw_decl"])
        if u["declared"]:
            源 = "大纲手写" if (n_fig or n_tbl) else "大纲留空"
            if m_types:
                types = m_types
        else:
            源, n_fig, n_tbl = "缺省路由", d_fig, d_tbl
        if rtype == "简报型" and 源 == "缺省路由":
            n_fig, n_tbl = 1, 0
        pos = (POSITIONS["简报型"] if rtype == "简报型"
               else POSITIONS["含表"] if n_tbl else POSITIONS["无表"])
        out.append({
            "unit": u["unit"], "module": u["module"], "number": u["number"],
            "level": u["level"], "min_figures": n_fig, "types": types if n_fig else [],
            "min_tables": n_tbl, "position": pos, "来源": 源, "路由": col,
            "拟定图名": names,
        })
    return out


# ── 草稿实况（全仓唯一的"这一节有几图几表"读取口径）──────────────────────
def _chapter_name(md: Path) -> str:
    stem = md.stem
    return stem.split("_", 1)[1] if "_" in stem and stem.split("_", 1)[0].isdigit() else stem


def count_visuals(blocks: list) -> tuple[int, int, int]:
    """(图数, 表数, 正文汉字)。`[TABLE:` 标记与紧随的表体算一张表，不重复计。"""
    figs = tbls = han = 0
    prev_marker = False
    for b in blocks:
        if b.kind == "图表":
            t = b.text.upper()
            if t.startswith("[IMAGE"):
                figs += 1
                prev_marker = False
            elif t.startswith("[TABLE"):
                tbls += 1
                prev_marker = True
        elif b.kind == "表格":
            if not prev_marker:
                tbls += 1
            prev_marker = False
        else:
            if b.kind in ("正文", "列表"):
                han += b.zh
            prev_marker = False
    return figs, tbls, han


EXEMPT = re.compile(r"<!--\s*配图豁免\s*[:：]\s*(.+?)\s*-->")


def _exemptions(md: Path) -> dict[int, str]:
    """行号 → 豁免理由。`<!-- 配图豁免：理由 -->` 写在节标题前一行或节内均可。"""
    out = {}
    for n, line in enumerate(md.read_text(encoding="utf-8").splitlines(), 1):
        m = EXEMPT.search(line)
        if m:
            out[n] = m.group(1)
    return out


def draft_units(md: Path, *, leaf_depth: int = 2) -> list[dict]:
    """一份草稿 → 单元列表。

    草稿从 `##` 起（报告体契约 DS-002），故 `##` 是二级节、`###` 是三级节。
    `leaf_depth=3`（简报型）时：带三级子节的二级节由其子节顶替，本身不单独盘；
    `leaf_depth=2` 时：二级节整体为一格，三级子节的图表并入父节计数。
    """
    blocks = mdblocks.parse(md)
    chapter = _chapter_name(md)
    heads = [(i, b) for i, b in enumerate(blocks) if b.kind == "标题"]
    # 豁免注释归属：紧挨在某个标题前三行内 → 归那个标题（节前写法）；
    # 否则归它所在的那一节（节内写法）。两种写法都合法，但**归属只有一个**，
    # 不能因为注释同时落在"上一节的范围里"和"下一节的前面"而两节都被豁免掉。
    exempt: dict[int, str] = {}
    for ln, why in sorted(_exemptions(md).items()):
        nxt = next((b.line for _, b in heads if 0 <= b.line - ln <= 3), None)
        owner = nxt if nxt is not None else next(
            (b.line for _, b in reversed(heads) if b.line < ln), None)
        if owner is not None:
            exempt.setdefault(owner, why)
    out = []
    for i, b in heads:
        if b.depth != 2 and not (leaf_depth >= 3 and b.depth == 3):
            continue
        body = mdblocks.section_body(blocks, i)
        if leaf_depth >= 3 and b.depth == 2 and any(x.kind == "标题" and x.depth == 3 for x in body):
            continue                       # 有三级子节的二级节：由子节顶替
        figs, tbls, han = count_visuals(body)
        why = exempt.get(b.line)
        if why is None and leaf_depth == 2:
            # 二级节整体为一格时，落在其三级子节里的豁免归父节。
            why = next((exempt[x.line] for x in body
                        if x.kind == "标题" and x.line in exempt), None)
        out.append({"module": chapter, "unit": b.text, "level": b.depth, "line": b.line,
                    "figures": figs, "tables": tbls, "han": han, "豁免": why,
                    "file": md.name})
    return out


def collect_units(drafts: list[Path], *, leaf_depth: int = 2) -> list[dict]:
    out = []
    for md in drafts:
        out.extend(draft_units(md, leaf_depth=leaf_depth))
    return out


# ── 对账 ────────────────────────────────────────────────────────────────────
def reconcile(plan: list[dict], actual: list[dict]) -> tuple[list[str], list[str]]:
    """(逐节对账行, 差异行)。声明了却没写、写了却没声明，两个方向都报。"""
    by_unit = {norm_unit(d.get("unit", "")): d for d in plan if d.get("unit")}
    # 实配是按「叶层」切的（决策型叶层=2），大纲却可以写到三级。三级声明在二级叶层下
    # 永远匹配不到同名节，会一条不落地报「声明了配图但草稿里没有这一节」——
    # 2026-09-12 某县把 5.3 拆成五个三级节后，五条假差异当场全冒出来。
    # 处理：把三级声明并进它的二级父节（按节号前缀），父节的下限取两者之和。
    depths = {len(str(d.get("number", "")).split(".")) for d in plan if d.get("number")}
    leaf = min(depths) if depths else 2
    if max(depths or {2}) > leaf:
        merged: dict[str, dict] = {}
        for d in plan:
            num = str(d.get("number", ""))
            parts = num.split(".")
            if len(parts) > leaf:
                pk = ".".join(parts[:leaf])
                parent = next((x for x in plan
                               if str(x.get("number", "")) == pk), None)
                if parent is not None:
                    m = merged.setdefault(norm_unit(parent.get("unit", "")), dict(parent))
                    m["min_figures"] = int(m.get("min_figures", 0) or 0) + \
                        int(d.get("min_figures", 0) or 0)
                    m["min_tables"] = int(m.get("min_tables", 0) or 0) + \
                        int(d.get("min_tables", 0) or 0)
                    by_unit.pop(norm_unit(d.get("unit", "")), None)
                    continue
            by_unit.setdefault(norm_unit(d.get("unit", "")), d)
        by_unit.update(merged)
    seen, lines, diffs = set(), [], []
    for a in actual:
        key = norm_unit(a["unit"])
        d = by_unit.get(key)
        if d is None:
            lines.append(f"  {a['module']} {a['unit'][:20]}：实配 {a['figures']} 图 "
                         f"{a['tables']} 表（图谱未声明）")
            diffs.append(f"{a['module']} {a['unit']}：图谱未声明本节")
            continue
        seen.add(key)
        nf, nt = int(d.get("min_figures", 0) or 0), int(d.get("min_tables", 0) or 0)
        mark = "✓" if a["figures"] >= nf and a["tables"] >= nt else "✗"
        lines.append(f"  {mark} {a['module']} {a['unit'][:20]}：声明 {nf} 图 {nt} 表，"
                     f"实配 {a['figures']} 图 {a['tables']} 表")
        if a["figures"] < nf:
            diffs.append(f"{a['module']} {a['unit']}：图 {a['figures']}<声明 {nf}")
        if a["tables"] < nt:
            diffs.append(f"{a['module']} {a['unit']}：表 {a['tables']}<声明 {nt}")
    for key, d in by_unit.items():
        if key not in seen:
            diffs.append(f"{d.get('module', '')} {d.get('unit')}：声明了配图但草稿里没有这一节")
    return lines, diffs


# ── CLI ─────────────────────────────────────────────────────────────────────
def report_type(explicit: str | None) -> str:
    """报告类型：显式参数 > 项目配置 框架类型/报告类型 > 决策型。"""
    if explicit:
        for k in DEFAULT_TYPES:
            if k in explicit:
                return k
    try:
        cfg = json.loads((project_dir("配置") / "项目配置.json").read_text(encoding="utf-8"))
        t = f"{cfg.get('框架类型', '')}{cfg.get('报告类型', '')}"
        for k in DEFAULT_TYPES:
            if k in t:
                return k
    except Exception:
        pass
    return "决策型"


def main() -> int:
    ap = argparse.ArgumentParser(description="配图图谱：大纲期预声明 + 与草稿对账（B5）")
    ap.add_argument("drafts", nargs="*", help="--check 时要对账的草稿；缺省取 草稿/*.md")
    ap.add_argument("--outline", help="大纲路径（缺省 预处理/大纲.md）")
    ap.add_argument("--out", help="图谱输出路径（缺省 配置/配图图谱.json）")
    ap.add_argument("--type", dest="rtype", help="报告类型（缺省读项目配置）")
    ap.add_argument("--check", action="store_true", help="不生成，只与草稿实况对账")
    ap.add_argument("--print-only", action="store_true", help="只打印，不落盘")
    a = ap.parse_args()

    rtype = report_type(a.rtype)
    out_path = Path(a.out) if a.out else figure_plan_path()

    if a.check:
        plan = planned(out_path)
        if not plan:
            print(f"（{out_path} 无 planned 声明，跳过配图预声明对账）")
            return 0
        drafts = [Path(x) for x in a.drafts] or sorted(project_dir("草稿").glob("*.md"))
        drafts = [d for d in drafts if d.exists()]
        if not drafts:
            print("⚠️  没有找到草稿 md")
            return 0
        actual = collect_units(drafts, leaf_depth=3 if rtype == "简报型" else 2)
        lines, diffs = reconcile(plan, actual)
        print(f"\n🧭 配图预声明对账（{rtype} · 声明 {len(plan)} 节 / 草稿 {len(actual)} 节）")
        print("─" * 62)
        for ln in lines:
            print(ln)
        if diffs:
            print(f"\n配图预声明未达标（{len(diffs)} 项）：")
            for d in diffs:
                print(f"  · {d}")
            print("\n⚠️  预声明与草稿实况有差异（提示级）：补图表，或回大纲改声明。")
            return 1
        print("\n✅ 预声明与草稿实况一致。")
        return 0

    outline = Path(a.outline) if a.outline else project_dir("预处理") / "大纲.md"
    plan = build_plan(outline, rtype)
    existing = load(out_path)
    payload = {"说明": "配图预声明（P2 大纲期产出，用户确认大纲时一并确认）。"
                       "缺省图型取 assets/presets/生图范式.md「各报告类型的默认配图型」，"
                       "缺省图表数取 assets/图表密度基准.json 的每节中位；"
                       "大纲已手写的以手写为准。图表数量仍由内容决定——"
                       "本表是预声明与对账口径，不是硬性数量要求。",
               "报告类型": rtype, "大纲": str(outline),
               "planned": plan, "images": existing["images"]}

    print(f"\n🗺  配图图谱（{rtype} · {len(plan)} 节）")
    print("─" * 72)
    last = None
    for d in plan:
        if d["module"] != last:
            print(f"【{d['module']}】")
            last = d["module"]
        types = "、".join(d["types"]) or "—"
        print(f"  {d['number'] or '':<7}{d['unit'][:20]:<22}{d['min_figures']}图 "
              f"{d['min_tables']}表  {types}  [{d['来源']}]")
    blank = [d for d in plan if d["来源"] == "大纲留空"]
    if blank:
        print(f"\n⚠️  大纲里配图列留空的 {len(blank)} 节（按「作者声明不配图」处理，"
              f"但缺口盘点仍会看它们）：{'、'.join(d['unit'] for d in blank)}")
    print(f"\n合计预声明 {sum(d['min_figures'] for d in plan)} 图 "
          f"{sum(d['min_tables'] for d in plan)} 表")

    if a.print_only:
        print(json.dumps(payload, ensure_ascii=False, indent=2))
    else:
        dump(out_path, payload)
        print(f"📄 已写 {out_path}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (PlanError, mdblocks.MdError) as e:
        print(f"❌ {e}")
        sys.exit(2)
    except Exception as e:                       # noqa: BLE001
        # 闸协议：未捕获异常归一为 2（Python 默认返 1，会被聚合器读成"提示"）。
        print(f"❌ 配图图谱执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
