#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段编排器——把散在 SKILL.md 里的"端到端流程"变成机器可读、可强制的六阶段。

**为什么要有它**：此前流程只存在于 `skills/方案总纲/SKILL.md` 的散文里。
散文管不住三件事：① 上一阶段没做完就进下一阶段（大纲没确认就动笔，某综合能源
两整章返工的根因）；② 阶段"空过"——闸全绿但该产的东西压根没产（没有产物契约，
一个字都没写也能"通过"）；③ 上游改了、下游不知道（改一份草稿，装配与发布仍标 PASS）。

本入口给出三样东西，判据与命令全部引自既有件，不新造平行栈：

  1. **单一真源阶段表 `STAGES`**（规格：`docs/A3_阶段编排器_STAGES定义_2026-09-07.md`）——
     每阶段的上游输入、必产产物、该跑哪些闸写在一处。A4 的流程守卫钩子
     **import 本模块的 `STAGES` / `DRAFT_DEPENDS` / `UPSTREAM`**，不另抄一份。
     所以本模块 import 期**不做任何事**：不读项目、不碰 `.current_project`、
     不建目录——`_paths` 都是进函数才导的。
  2. **门禁清单** `配置/门禁清单.json`：每次 `run <阶段>` 写状态、时间、阶段指纹；
     进入阶段前核上游是否 PASS/SKIPPED，不满足就拒绝并印出正门命令。
     `--force` 可越过，但**必须留痕**（谁、何时、越过了什么、为什么）。
  3. **阶段指纹**（`depends` + `products` 的内容哈希）：上游变了、本阶段没重跑，
     `status` 标 STALE。只提示、不自动降级下游——降级会让人跑去关闸。

产物级依赖（售前独有，见规格第二节）：测算章草稿额外依赖 `配置/锁定载荷.json`。
`run p3` 与 A4 的钩子两处同判，判据只此一份。

用法:
    python3 lib/scripts/harness_run.py --map          # 阶段表 + 接线自检（并入 check_wiring）
    python3 lib/scripts/harness_run.py run p2         # 跑 P2 的闸、核产物、写门禁清单
    python3 lib/scripts/harness_run.py run p3 --force --reason "…"
    python3 lib/scripts/harness_run.py status         # 各阶段 PASS/FAIL/SKIPPED/STALE
    python3 lib/scripts/harness_run.py next           # 下一步该做什么
退出码: 0 通过 / 1 通过但有提示级命中 / 2 未通过或执行错误（闸协议）
"""
from __future__ import annotations

import argparse
import hashlib
import json
import re
import subprocess
import sys
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent

# ── 一、阶段表（单一真源）────────────────────────────────────────────────────
# 字段口径（与规格第一节的表逐列对应）：
#   name     阶段名
#   steps    该阶段该做的动作（由人/子代理执行，登记入表以证"组件都归位"，本入口不跑）
#   depends  上游输入（相对项目根；`*` 为 glob）——只进指纹，不做存在性硬判
#   products 必产产物（缺或空 = 该阶段未 PASS，治"空过"）
#   gates    本入口直接串的闸。每项：
#              程序   脚本名（不带 .py）
#              参数   argv；`@…` 是运行期占位（见 _expand_args）
#              级别   "提示" = 该闸登记的命中项全是提示级（规格：check_page_budget）。
#                     它只影响 --map 的展示：退出码语义仍照闸协议一刀切——
#                     1 计告警、2 是阻断或**执行错误**。把 2 也豁免掉，等于让
#                     "闸自己崩了"静默变绿，那正是闸协议单列执行错误的原因。
#              条件   给定相对路径存在才跑（规格：测算基准存在时才回归）
#              待落地 该脚本尚由别的工作包在建；文件不存在时跳过并在 status 标「未接线」
#              模式   非独立进程的调用方式（"静态预检" = in-process 复用既有函数）
STAGE_ORDER: tuple[str, ...] = ("p0", "p1", "p2", "p3a", "p3", "p4", "p5")

STAGES: dict[str, dict] = {
    "p0": {
        "name": "客户交底建档",
        "steps": ["new_project.py（若项目不存在）", "harness_doctor.py",
                  "人工填 配置/客户交底.json"],
        "depends": ["输入/*"],
        "products": ["配置/项目配置.json", "配置/客户交底.json"],
        "gates": [{"程序": "harness_doctor", "参数": []}],
    },
    "p1": {
        "name": "类型路由与案例参照",
        "steps": ["人工定 框架类型（决策型/实施型/简报型）",
                  "登记 参照案例 / 外部参考件", "check_case_reference.py"],
        "depends": ["配置/项目配置.json", "配置/客户交底.json"],
        # 产物是同一份 项目配置.json，但判的是它的**成色**：框架类型非空、
        # 参照案例已登记或写明不参照的理由。口径引自 project_schema 的字段表
        # （`参照案例` 为空且无说明 → ERROR），此处不另立判据。
        "products": ["配置/项目配置.json"],
        "gates": [{"程序": "check_case_reference", "参数": []}],
    },
    "p2": {
        "name": "大纲与预声明",
        "steps": ["出 预处理/大纲.md（每节：写什么、块型、分量档、配几图几表）",
                  "figure_plan.py 生成 配置/配图图谱.json",
                  "check_page_budget.py --outline"],
        "depends": ["配置/客户交底.json", "配置/项目配置.json", "配置/分量表.json"],
        # `配置/大纲已确认` 是大纲铁律的机器落点：用户确认后 touch，缺它 P3 进不去。
        "products": ["预处理/大纲.md", "配置/配图图谱.json", "配置/大纲已确认"],
        "gates": [{"程序": "check_page_budget",
                   "参数": ["--outline", "@预处理/大纲.md"],
                   "级别": "提示", "待落地": "C7"}],
    },
    "p3a": {
        "name": "测算建模与回填锁定",
        "steps": ["build_cost_model.py validate", "填 配置/测算模型.json",
                  "build_cost_model.py compute", "build_cost_model.py render <层>"],
        "depends": ["配置/项目配置.json", "预处理/大纲.md"],
        "products": ["配置/测算模型.json", "配置/锁定载荷.json"],
        "gates": [
            {"程序": "build_cost_model", "参数": ["validate"]},
            {"程序": "build_cost_model", "参数": ["verify", "@配置/测算基准.json"],
             "条件": "配置/测算基准.json"},
        ],
    },
    "p3": {
        "name": "撰写（两阶段）",
        "steps": ["逐块撰写 skill 五关流程", "gen_image.py（provider 可为 none）"],
        "depends": ["预处理/大纲.md", "配置/配图图谱.json", "配置/大纲已确认"],
        "products": ["草稿/*.md"],
        "gates": [
            {"程序": "check_colloquial", "参数": ["@草稿件"]},
            {"程序": "check_granularity", "参数": []},
            {"程序": "check_report_style", "参数": []},
            {"程序": "check_formula_sanity", "参数": []},
            {"程序": "check_formula_syntax", "参数": []},
            {"程序": "check_numeric_consistency", "参数": []},
            {"程序": "check_fact_safety", "参数": []},
            {"程序": "check_figure_coverage", "参数": [], "待落地": "B5"},
            {"程序": "check_figure_provenance", "参数": []},
            {"程序": "check_draft_sync", "参数": [], "模式": "静态预检"},
        ],
    },
    "p4": {
        "name": "装配",
        # 正门只有一条命令（A3b）。此前这里列的是 `generate_docx.js all`——它只写
        # release 传进去的暂存目录，单独跑落在 `中间件/待发布/` 根上，且没有任何
        # 命令会留下 `rel-*/…docx`：release 自己 mkdtemp 建、发布或失败后 rmtree 删。
        # 于是 P4 的产物没有生产者，P5 跑完还会顺手删掉，`status` 便把 P4 判成缺产物。
        "steps": ["release.py --stage-only"
                  "（源码闸 → 生成到暂存 → 回扫三闸 → 保留暂存件 → 写 最近装配.json）"],
        "depends": ["草稿/*.md", "配置/项目配置.json", "素材库/**"],
        # 产物是**清单**，不是 glob 到的某个 docx：glob 分不清"这次装配出来的"
        # 与"上次剩下的"。清单指名道姓，`missing_products` 再解引用一层查 docx
        # 在不在（只查存在——sha256 一致与否是 P5 决定复不复用的事，不是"有没有产物"）。
        "products": ["中间件/待发布/最近装配.json"],
        "gates": [
            {"程序": "check_colloquial_docx", "参数": ["@暂存目录"]},
            {"程序": "check_numbering", "参数": ["@暂存目录"]},
            {"程序": "check_draft_sync", "参数": ["@草稿目录", "@暂存件"]},
        ],
    },
    "p5": {
        "name": "验收与发布",
        "steps": ["release.py（优先 --reuse-staged 复用 P4 的装配件；"
                  "覆盖守卫、备份、原子移入、产物台账）",
                  "measure_against_anchor.py（发布后报告）"],
        "depends": ["中间件/待发布/rel-*/*.docx", "配置/.built_by_harness.json"],
        "products": ["输出/*.docx"],
        # P5 就是调 release.py，其退出码即本阶段结果；release 的闸链不在此重列。
        "gates": [{"程序": "release", "参数": []}],
    },
}

# ── 二、产物级依赖 ──────────────────────────────────────────────────────────
# 阶段级门控只管"进不进得去 P3"；售前多一层：**哪一份草稿**能不能写。
# `"*"` 对所有章草稿生效；`测算章草稿键` 只对大纲/配置标出的测算章草稿生效，
# 且 `项目配置.测算章.启用=false` 时第二条不生效（规格第二节）。
测算章草稿键 = "<测算章草稿>"

DRAFT_DEPENDS: dict[str, list[str]] = {
    "*": ["预处理/大纲.md", "配置/大纲已确认"],
    测算章草稿键: ["配置/锁定载荷.json"],
}

# ── 四、上游映射（门控用）──────────────────────────────────────────────────
# 进入某阶段前，其上游须为 PASS 或 SKIPPED。P3a 与 P3 互不依赖对方（并行）；
# P4 依赖 P3 PASS 且 P3a ∈ {PASS, SKIPPED}——SKIPPED 由统一的判据放行。
UPSTREAM: dict[str, tuple[str, ...]] = {
    "p0": (),
    "p1": ("p0",),
    "p2": ("p1",),
    "p3a": ("p2",),
    "p3": ("p2",),
    "p4": ("p3", "p3a"),
    "p5": ("p4",),
}

状态集 = ("PENDING", "PASS", "FAIL", "SKIPPED", "STALE")
放行状态 = ("PASS", "SKIPPED")

MANIFEST_NAME = "门禁清单.json"


# ── 路径与项目上下文（一律运行期解析，import 期什么都不做）──────────────────
def _paths_mod():
    """惰性拿 `_paths`。放进函数是硬要求：A4 的钩子 import 本模块只为取 STAGES，
    import 期读 `.current_project` 会让"哪个项目"在钩子加载那一刻就被钉死。"""
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import _paths
    return _paths


def _release_mod():
    """惰性拿 `release`——装配清单（路径、格式、sha256 算法、可复用判据）的**真源**
    在那边，本模块只调它的函数，不另写一份路径拼装或哈希。

    同样必须是惰性的：`release.py` 模块级 `from _paths import DATA_ROOT` 会在
    import 那一刻把项目钉死，而 A4 的钩子 import 本模块只为取 STAGES。
    """
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import release
    return release


def _harness_root() -> Path:
    return _paths_mod().HARNESS_ROOT


def _data_root() -> Path:
    return _paths_mod().DATA_ROOT


def _base_of(rel: str) -> tuple[Path, str]:
    """把规格里的项目相对路径拆成 (基准目录, 余下部分)，首段经 `_paths` 的
    目录别名兼容层解析（`配置` 与旧的 `config` 都认）。"""
    P = _paths_mod()
    head, _, tail = rel.partition("/")
    if head in P._DIR_ALIASES and tail:
        return P.project_dir(head), tail
    return P.DATA_ROOT, rel


def resolve(rel: str) -> Path:
    """项目相对路径 → 绝对路径（不含 glob 的那种）。"""
    base, tail = _base_of(rel)
    return base / tail


def _match(rel: str) -> list[Path]:
    """路径或 glob → 命中的文件列表（目录展开成其下所有文件）。"""
    base, tail = _base_of(rel)
    hits = sorted(base.glob(tail)) if any(c in tail for c in "*?[") else [base / tail]
    out: list[Path] = []
    for p in hits:
        if p.is_file():
            out.append(p)
        elif p.is_dir():
            out += [q for q in sorted(p.rglob("*")) if q.is_file()]
    return [p for p in out if p.name != MANIFEST_NAME]


def _load_json(rel: str) -> dict:
    p = resolve(rel)
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def 项目配置() -> dict:
    return _load_json("配置/项目配置.json")


def 测算章启用(cfg: dict | None = None) -> bool:
    """`项目配置.测算章.启用`。缺字段按**不启用**处理：没声明测算章的项目
    （实施型、简报型）不该被 P3a 卡住。"""
    cfg = 项目配置() if cfg is None else cfg
    calc = cfg.get("测算章")
    return bool(calc.get("启用")) if isinstance(calc, dict) else False


# ── 测算章草稿的两源判定 ────────────────────────────────────────────────────
# 规格第二节：`预处理/大纲.md` 的节属性（`块型: 11 测算块`）与
# `项目配置.章节[].测算章: true` **两处必须一致**，不一致 → P2 FAIL 并指出。
_OUTLINE_CALC_RE = re.compile(r"块型\s*[:：]?\s*11|测算块")
_TITLE_NOISE_RE = re.compile(r"^[（(【\[]?\s*(?:第?[一二三四五六七八九十百]+[章、.．]|\d+[、.．])\s*")


def _norm_title(t: str) -> str:
    """章标题归一：剥中文/阿拉伯编号前缀、剥括注、去空白。大纲里写
    「## 一、项目概述（约 900 字，1 图）」，配置里写「项目概述」。"""
    t = t.strip().lstrip("#").strip()
    t = _TITLE_NOISE_RE.sub("", t)
    t = re.split(r"[（(]", t, maxsplit=1)[0]
    return re.sub(r"\s+", "", t)


def _outline_calc_titles(text: str) -> set[str]:
    """大纲里被标成测算块的章标题（归一后）。"""
    out: set[str] = set()
    cur = ""
    buf: list[str] = []

    def flush() -> None:
        if cur and _OUTLINE_CALC_RE.search("\n".join(buf)):
            out.add(_norm_title(cur))

    for ln in text.split("\n"):
        if re.match(r"^##\s+\S", ln):
            flush()
            cur, buf = ln, []
        else:
            buf.append(ln)
    flush()
    return out


def 测算章草稿集(cfg: dict | None = None) -> tuple[set[str], list[str]]:
    """→ (测算章草稿文件名集合, 两源不一致的说明)。

    A4 的钩子与 `run p3` 共用本函数——"哪份草稿是测算章"只此一份判据。
    大纲里一处都没标、配置里也一处都没标时两边都空，视为一致（多数项目如此）。
    """
    cfg = 项目配置() if cfg is None else cfg
    章节 = cfg.get("章节") if isinstance(cfg.get("章节"), dict) else {}
    by_title: dict[str, str] = {}
    from_cfg: set[str] = set()
    for c in 章节.values():
        if not isinstance(c, dict) or not isinstance(c.get("draft"), str):
            continue
        by_title[_norm_title(str(c.get("标题", "")))] = c["draft"]
        if c.get("测算章") is True:
            from_cfg.add(c["draft"])

    outline = resolve("预处理/大纲.md")
    from_outline: set[str] = set()
    未知标题: list[str] = []
    if outline.exists():
        for t in _outline_calc_titles(outline.read_text(encoding="utf-8", errors="replace")):
            hit = by_title.get(t) or next(
                (d for k, d in by_title.items() if k and (k in t or t in k)), None)
            if hit:
                from_outline.add(hit)
            else:
                未知标题.append(t)

    冲突: list[str] = []
    # 两处都没标、而项目又声明了要有测算章：这不是"一致"，是**一致地漏了**。
    # 只判"两处不一致"会让它静默滑过——P3a 照跑、锁定载荷照产，但没有任何一份
    # 草稿被认成测算章，产物级依赖于是对谁都不生效，测算章可以在锁定之前就写。
    if 测算章启用(cfg) and not (from_outline or from_cfg):
        冲突.append(
            "项目配置.测算章.启用=true，但 预处理/大纲.md 没有任何标「块型: 11 测算块」的章，"
            "项目配置.章节 也没有一章标 测算章: true——哪份草稿是测算章无从判定")
    for d in sorted(from_outline - from_cfg):
        冲突.append(f"大纲把「{d}」标成测算块，项目配置.章节 里却没有 测算章: true")
    for d in sorted(from_cfg - from_outline):
        冲突.append(f"项目配置.章节 把「{d}」标成 测算章，预处理/大纲.md 里没有对应的「块型: 11 测算块」")
    for t in sorted(未知标题):
        冲突.append(f"大纲里标成测算块的「{t}」在 项目配置.章节 里找不到对应章")
    return from_outline | from_cfg, 冲突


def 草稿件() -> list[Path]:
    """参与闸扫描的草稿：`_` 前缀是工作稿/暂存，与 release.py 的口径一致。"""
    return [p for p in sorted(_paths_mod().project_dir("草稿").glob("*.md"))
            if not p.name.startswith("_")]


def draft_missing_depends(draft: str, cfg: dict | None = None) -> list[str]:
    """某份草稿尚未满足的产物级依赖（相对路径）。空 = 可以写。

    `run p3` 与 A4 的钩子共用：钩子拿到落盘文件名调本函数，非空即拦。
    """
    cfg = 项目配置() if cfg is None else cfg
    need = list(DRAFT_DEPENDS["*"])
    if 测算章启用(cfg):
        calc, _ = 测算章草稿集(cfg)
        if draft in calc:
            need += DRAFT_DEPENDS[测算章草稿键]
    return [r for r in need if not _match(r)]


# ── 三、指纹与产物 ──────────────────────────────────────────────────────────
def _stable_bytes(f: Path) -> bytes:
    """进指纹的字节。装配清单要**去掉 P5 回填的发布字段**再哈希。

    不这样做的话：P4 的产物是 `最近装配.json`，P5 发布成功后往里写 `已发布`，
    P4 的指纹当场就变——刚发布完 `status` 就报 P4 STALE，而什么都没退化。
    发布与否不是装配的成色，`docx`/`sha256`/`闸链` 才是。
    """
    try:
        raw = f.read_bytes()
    except OSError:
        return b"<unreadable>"
    if f.name != _release_mod().装配清单名:
        return raw
    try:
        d = json.loads(raw.decode("utf-8"))
        if not isinstance(d, dict):
            raise ValueError
    except (UnicodeDecodeError, json.JSONDecodeError, ValueError):
        return raw
    d = {k: v for k, v in d.items() if k not in ("已发布", "发布时间")}
    return json.dumps(d, ensure_ascii=False, sort_keys=True).encode("utf-8")


def _fingerprint(specs: list[str]) -> str:
    """给定路径/glob 列表 → 命中文件的**内容**哈希（不用 mtime，重排文件不算变）。"""
    h = hashlib.sha256()
    root = _data_root()
    for f in sorted(set(sum((_match(s) for s in specs), []))):
        try:
            rel = f.relative_to(root)
        except ValueError:
            rel = f
        h.update(str(rel).encode("utf-8"))
        h.update(_stable_bytes(f))
    return h.hexdigest()[:16]


def stage_fingerprint(stage: str) -> str:
    """阶段指纹 = 该阶段 depends（上游输入）+ products（自身产物）的内容哈希。
    分阶段作用域：改一份草稿只动 P3+ 的指纹，不误伤 P0–P2。"""
    st = STAGES[stage]
    return _fingerprint(list(st["depends"]) + list(st["products"]))


def missing_products(stage: str) -> list[str]:
    """缺失或为空的产物。空列表 = 产物齐。"""
    out: list[str] = []
    for spec in STAGES[stage]["products"]:
        hits = [p for p in _match(spec) if p.stat().st_size > 0]
        # `配置/大纲已确认` 是 touch 出来的标志文件，零字节是它的正常形态。
        if not hits and spec.endswith("大纲已确认"):
            hits = [p for p in _match(spec)]
        if not hits:
            out.append(spec)
    if stage == "p4" and not out:
        out += _p4_staged_defects()
    return out


def _p4_staged_defects() -> list[str]:
    """P4 的产物要**解引用**，两层：清单指的 docx 在不在、它比草稿新不新。

    不校 sha256——"暂存件被改过"是 P5 决定复不复用的判据
    （`release.staged_reusable`），不该让 P4 从 PASS 掉成"缺产物"。
    但**必须比 mtime**：编排器只核产物、不执行 steps，草稿改完不重装配就发布，
    交付件会静默停在上一版（2026-09-12 某县项目实测，见下方注释）。
    """
    R = _release_mod()
    d = R.read_staging_manifest()
    ref = d.get("docx") or "（清单里没有 docx 字段）"
    if R.staged_docx(d) is None:
        return [f"中间件/待发布/{R.装配清单名} 指向的暂存件 {ref} 不在盘上"
                f"——清单在而交付件不在，装配等于没做，重跑正门："
                f"python3 lib/scripts/release.py --stage-only"]
    # 🔥 还要比时间：编排器只核产物、不执行 steps，装配件比草稿旧时若仍判 PASS，
    # 交付件就停在上一版而没人报错。实测（2026-09-12 某县项目）：回填 21 张真图后
    # 重跑 run p4 照样 PASS，发布出去的 docx 内嵌图仍是 0 张。
    staged = R.staged_docx(d)
    newer = [f.name for f in 草稿件() if f.stat().st_mtime > staged.stat().st_mtime]
    if newer:
        return [f"暂存件比草稿旧——{('、'.join(newer[:4]))}"
                f"{' 等 %d 份' % len(newer) if len(newer) > 4 else ''}在装配之后又改过，"
                f"交付件会停在上一版。重跑正门：python3 lib/scripts/release.py --stage-only"]
    return []


def _p2_calc_defects(cfg: dict | None = None) -> list[str]:
    """P2 的测算章声明缺陷（规格第二节："两处必须一致，不一致 → P2 FAIL 并指出"）。

    与 `_p1_product_defects` 同一形态：判的是产物的**成色**而非存在性，
    所以跟 p1 一样挂在 `missing_products` 之外、由调用方拼进 `miss`。
    判据本身仍只有一份——`测算章草稿集` 的冲突列表，`run p3` 也读它。
    """
    return 测算章草稿集(cfg)[1]


def _p1_product_defects() -> list[str]:
    """P1 的产物判的是 项目配置.json 的成色，不只是"文件在不在"。
    口径引自 project_schema 的字段表（框架类型必填；参照案例为空且无说明 = ERROR）。"""
    cfg = 项目配置()
    bad: list[str] = []
    t = cfg.get("框架类型")
    if not (isinstance(t, str) and t.strip()):
        bad.append("配置/项目配置.json 的「框架类型」为空——P1 的类型路由没落地")
    refs = cfg.get("参照案例")
    note = cfg.get("参照案例说明")
    if not (isinstance(refs, list) and refs) and not (isinstance(note, str) and note.strip()):
        bad.append("配置/项目配置.json 的「参照案例」未登记，也没写明不参照的理由")
    return bad


# ── 门禁清单 ────────────────────────────────────────────────────────────────
def manifest_path() -> Path:
    return _paths_mod().project_dir("配置", create=True) / MANIFEST_NAME


def load_manifest() -> dict:
    p = manifest_path()
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            d.setdefault("阶段", {})
            d.setdefault("越过记录", [])
            return d
        except (OSError, json.JSONDecodeError):
            pass
    return {"阶段": {}, "越过记录": []}


def save_manifest(m: dict) -> None:
    p = manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(m, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def effective_status(m: dict, stage: str, _seen: set | None = None) -> str:
    """阶段相对**当前盘面**的状态。

    - `测算章.启用=false` → P3a 恒为 SKIPPED（不看清单，配置说了算）。
    - 记录里是 PASS，但阶段指纹已变 → STALE（上游/自身产物改过，要重跑）。
    - **传递失效**：任一上游不是 PASS/SKIPPED（含 STALE）→ 本阶段也 STALE。
      改一份草稿，P3 因指纹变 STALE，P4/P5 顺着传递也 STALE——它们的 depends
      里未必直接含草稿，但结论确实已经不作数了。
    """
    if stage == "p3a" and not 测算章启用():
        return "SKIPPED"
    rec = m["阶段"].get(stage)
    if not rec:
        return "PENDING"
    if rec.get("状态") != "PASS":
        return rec.get("状态", "PENDING")
    if rec.get("指纹") != stage_fingerprint(stage):
        return "STALE"
    _seen = _seen or set()
    if stage in _seen:
        return "PASS"
    _seen.add(stage)
    # `--force` 越过过的上游不再参与传递：越过已经留痕（谁、何时、为什么），
    # 若这里还照样把本阶段拖成 STALE，`--force` 就等于没有——下游永远进不去。
    越过 = set(rec.get("越过上游") or ())
    for up in UPSTREAM[stage]:
        if up in 越过:
            continue
        if effective_status(m, up, _seen) not in 放行状态:
            return "STALE"
    return "PASS"


def upstream_blockers(m: dict, stage: str) -> list[str]:
    """进入 stage 前挡路的上游（含各自的当前状态）。空 = 门控放行。"""
    out = []
    for up in UPSTREAM[stage]:
        st = effective_status(m, up)
        if st not in 放行状态:
            out.append(f"{up}（{STAGES[up]['name']}）={st}")
    return out


# ── 闸的执行 ────────────────────────────────────────────────────────────────
def _stage_dir() -> Path | None:
    """最近一次装配写出的暂存目录。

    先认 `最近装配.json` 指名的那一份——P4 的闸要扫的正是它登记的产物，
    按 mtime 猜会在多份暂存目录并存时扫错对象。清单不可用时才退回 mtime。
    """
    p = _release_mod().staged_docx()
    if p is not None:
        return p.parent
    base = _paths_mod().project_dir("中间件") / "待发布"
    dirs = [d for d in base.glob("rel-*") if d.is_dir()] if base.exists() else []
    return max(dirs, key=lambda d: d.stat().st_mtime) if dirs else None


def _staged_docx() -> Path | None:
    d = _stage_dir()
    if d is None:
        return None
    cands = [p for p in d.glob("*.docx") if not p.name.startswith("~$")]
    return max(cands, key=lambda p: p.stat().st_mtime) if cands else None


def _expand_args(args: list[str]) -> list[str] | None:
    """展开 `@` 占位。任一占位解析不出来 → 返回 None（该闸这轮跑不了）。"""
    out: list[str] = []
    for a in args:
        if not a.startswith("@"):
            out.append(a)
            continue
        key = a[1:]
        if key == "草稿件":
            files = 草稿件()
            if not files:
                return None
            out += [str(p) for p in files]
        elif key == "草稿目录":
            out.append(str(_paths_mod().project_dir("草稿")))
        elif key == "暂存目录":
            d = _stage_dir()
            if d is None:
                return None
            out.append(str(d))
        elif key == "暂存件":
            p = _staged_docx()
            if p is None:
                return None
            out.append(str(p))
        else:                                    # `@配置/测算基准.json` 这类项目相对路径
            p = resolve(key)
            if not p.exists():
                return None
            out.append(str(p))
    return out


def _static_draft_sync() -> tuple[int, str]:
    """P3 的 `check_draft_sync` 静态预检：草稿含 `#` 一级标题即阻断。

    直接复用该闸自己的 `find_h1_lines`——不在此处重写一份行首判据。
    整闸此刻还跑不了（要拿交付件比对），能跑的只有这一格。
    """
    if str(HERE) not in sys.path:
        sys.path.insert(0, str(HERE))
    import check_draft_sync as DS
    hits = DS.find_h1_lines(_paths_mod().project_dir("草稿"))
    if not hits:
        return 0, "草稿无一级标题"
    lines = "；".join(f"{n}:{i}" for n, i, _ in hits[:5])
    return 2, f"草稿含一级标题（章标题由 项目配置.章节.标题 派生）：{lines}"


def run_gate(g: dict) -> dict:
    """跑一道闸 → {程序, rc, 说明}。rc=None 表示这轮没跑（跳过/未接线）。"""
    prog = g["程序"]
    rec: dict = {"程序": prog, "rc": None, "说明": ""}

    cond = g.get("条件")
    if cond and not _match(cond):
        rec["说明"] = f"条件件 {cond} 不存在，跳过"
        return rec

    script = HERE / f"{prog}.py"
    if not script.exists():
        if g.get("待落地"):
            rec["未接线"] = g["待落地"]
            rec["说明"] = f"{prog}.py 尚未落地（{g['待落地']} 工作包），跳过"
            return rec
        rec["rc"] = 2
        rec["说明"] = f"{prog}.py 不存在——缺闸不得静默放行"
        return rec

    if g.get("模式") == "静态预检":
        rc, why = _static_draft_sync()
        rec["rc"], rec["说明"] = rc, why
        return rec

    argv = _expand_args(list(g["参数"]))
    if argv is None:
        rec["说明"] = "所需输入尚不存在，跳过（产物校验会指出缺什么）"
        return rec

    proc = subprocess.run([sys.executable, str(script), *argv],
                          cwd=str(_harness_root()), capture_output=True, text=True)
    rec["rc"] = proc.returncode
    tail = (proc.stdout or proc.stderr or "").strip().split("\n")
    rec["说明"] = "　".join(t.strip() for t in tail[-3:] if t.strip())[:300]
    return rec


# ── run ─────────────────────────────────────────────────────────────────────
def _who() -> str:
    import getpass
    try:
        return getpass.getuser()
    except Exception:                            # noqa: BLE001
        return "unknown"


def _now() -> str:
    return time.strftime("%Y-%m-%d %H:%M:%S")


def _skip_p3a(m: dict) -> int:
    """`测算章.启用=false` → 写 SKIPPED、退出 0，不阻断任何下游。"""
    m["阶段"]["p3a"] = {"状态": "SKIPPED", "时间": _now(),
                        "指纹": stage_fingerprint("p3a"), "越过": [],
                        "说明": "项目配置.测算章.启用=false——本项目无测算章"}
    save_manifest(m)
    print("⏭  P3a（测算建模与回填锁定）：SKIPPED —— 项目配置.测算章.启用=false，"
          "不阻断 P4。\n   要启用：把 配置/项目配置.json 的 测算章.启用 改 true 并写明理由。")
    return 0


def run_stage(stage: str, *, force: bool = False, reason: str = "") -> int:
    st = STAGES[stage]
    m = load_manifest()
    cfg = 项目配置()
    越过: list[str] = []
    越过上游: list[str] = []

    print("\n" + "═" * 60)
    print(f"  {stage.upper()}　{st['name']}")
    print("═" * 60)

    if stage == "p3a" and not 测算章启用(cfg):
        return _skip_p3a(m)

    # ① 阶段门控
    blockers = upstream_blockers(m, stage)
    if blockers:
        if not force:
            print(f"\n⛔ 阶段门控：上游未就绪 —— {'、'.join(blockers)}", file=sys.stderr)
            for up in UPSTREAM[stage]:
                if effective_status(m, up) not in 放行状态:
                    print(f"   先跑正门：python3 lib/scripts/harness_run.py run {up}",
                          file=sys.stderr)
                    for miss in missing_products(up):
                        print(f"     · 缺产物 {miss}", file=sys.stderr)
            if stage == "p3":
                print("   大纲铁律的机器落点：先出大纲并 touch 配置/大纲已确认，P3 才进得去。",
                      file=sys.stderr)
            print("   确要越过：加 --force --reason \"…\"（会留痕在 配置/门禁清单.json）",
                  file=sys.stderr)
            return 2
        越过 += blockers
        越过上游 += [up for up in UPSTREAM[stage]
                     if effective_status(m, up) not in 放行状态]

    # ② 产物级依赖（售前独有）：哪一份草稿现在还不许写
    if stage == "p3":
        calc, 冲突 = 测算章草稿集(cfg)
        if 冲突:
            print("\n❌ 测算章声明不成立（两源不一致，或启用了却两处都没标），"
                  "P2 的声明须先对齐：")
            for c in 冲突:
                print(f"   · {c}")
            return 2
        章节 = cfg.get("章节") if isinstance(cfg.get("章节"), dict) else {}
        declared = [c["draft"] for c in 章节.values()
                    if isinstance(c, dict) and isinstance(c.get("draft"), str)]
        挡下: list[str] = []
        for d in declared:
            miss = draft_missing_depends(d, cfg)
            if miss:
                挡下.append(f"{d} ← 缺 {'、'.join(miss)}")
        if 挡下:
            放行 = [d for d in declared if not draft_missing_depends(d, cfg)]
            if not force:
                print("\n⛔ 产物级依赖未满足，以下草稿此刻不许写：", file=sys.stderr)
                for x in 挡下:
                    print(f"   · {x}", file=sys.stderr)
                if calc & {x.split(" ←")[0] for x in 挡下}:
                    print("   测算章草稿的前置是 配置/锁定载荷.json —— 先跑 P3a："
                          "\n     python3 lib/scripts/harness_run.py run p3a", file=sys.stderr)
                if 放行:
                    print(f"   其余 {len(放行)} 份草稿不受影响：{'、'.join(放行)}", file=sys.stderr)
                return 2
            越过 += 挡下

    # ③ 闸
    print("\n① 闸")
    warns = 0
    fails: list[str] = []
    未接线: list[str] = []
    gate_recs: list[dict] = []
    for g in st["gates"]:
        rec = run_gate(g)
        gate_recs.append(rec)
        if rec.get("未接线"):
            未接线.append(rec["程序"])
            print(f"  ⏭  {rec['程序']}　{rec['说明']}")
            continue
        if rec["rc"] is None:
            print(f"  ⏭  {rec['程序']}　{rec['说明']}")
            continue
        mark = "✅" if rec["rc"] == 0 else ("⚠️ " if rec["rc"] == 1 else "❌")
        print(f"  {mark} {rec['程序']}　exit={rec['rc']}")
        if rec["说明"]:
            print(f"       {rec['说明']}")
        if rec["rc"] == 0:
            continue
        if rec["rc"] == 1:
            warns += 1
        else:
            fails.append(rec["程序"])
    if not st["gates"]:
        print("  —（本阶段无闸）")

    # ④ 产物契约
    miss = missing_products(stage)
    if stage == "p1":
        miss += _p1_product_defects()
    if stage == "p2":
        miss += _p2_calc_defects(cfg)
    print("\n② 产物")
    if miss:
        for x in miss:
            print(f"  ❌ 缺 {x}")
        # 产物是 steps 产出来的，本入口只核不跑（规格第一节）。缺产物时把该阶段
        # 的动作原样印出来——否则"缺 中间件/待发布/最近装配.json"这类提示只说了
        # 少什么，没说该敲哪条命令，正门就等于藏着。
        if st["steps"]:
            print("  ↳ 产物由本阶段的动作产出：")
            for x in st["steps"]:
                print(f"     · {x}")
    else:
        print(f"  ✅ {len(st['products'])} 项产物齐（存在且非空）")

    ok = not miss and not fails
    result = "PASS" if ok else "FAIL"
    rec = {"状态": result, "时间": _now(), "指纹": stage_fingerprint(stage),
           "越过": 越过, "越过上游": 越过上游, "闸": gate_recs,
           "缺产物": miss, "未接线": 未接线}
    m["阶段"][stage] = rec
    if 越过:
        m["越过记录"].append({"谁": _who(), "何时": _now(), "阶段": stage,
                              "越过": 越过, "原因": reason or "（未填原因）"})
    save_manifest(m)

    print("\n" + "─" * 60)
    if 未接线:
        print(f"  ⏭  未接线的闸：{'、'.join(未接线)}（脚本落地后自动生效）")
    if force and 越过:
        print(f"  ⚠️  --force 越过 {len(越过)} 项，已留痕 → 配置/{MANIFEST_NAME}")
    print(f"  {'✅' if ok else '❌'} {stage.upper()} {result}"
          + (f"（{warns} 项提示级命中）" if warns else ""))
    print("═" * 60)
    if not ok:
        return 2
    return 1 if warns else 0


def run_p5(force: bool, reason: str) -> int:
    """P5 就是调 release.py：它是全仓唯一向 `输出/` 写入的组件，闸链不在此重列，
    **其退出码即本阶段结果**。"""
    m = load_manifest()
    print("\n" + "═" * 60)
    print("  P5　验收与发布")
    print("═" * 60)
    越过 = upstream_blockers(m, "p5")
    if 越过 and not force:
        print(f"\n⛔ 阶段门控：上游未就绪 —— {'、'.join(越过)}", file=sys.stderr)
        print("   先跑：python3 lib/scripts/harness_run.py run p4", file=sys.stderr)
        print("   确要越过：加 --force --reason \"…\"", file=sys.stderr)
        return 2

    # P4 已经装配好、且暂存件与清单的 sha256 一致 → 复用，不重新生成一遍 docx。
    # 复用**不减闸**：release 的源码闸与回扫三闸照跑（草稿在装配之后又改过，
    # check_draft_sync 会当场拦下）。sha 不符或清单缺失 → 照旧全链重跑。
    argv = [str(HERE / "release.py")]
    staged, why = _release_mod().staged_reusable()
    if staged is not None:
        print(f"\n▶ 复用 P4 的装配件：{staged.name}（sha256 与最近装配清单一致）")
        argv.append("--reuse-staged")
    else:
        print(f"\n▶ 无可复用的装配件（{why}）——全链重跑")
    print("▶ release.py（覆盖守卫 → 备份 → 原子移入 → 产物台账）")
    proc = subprocess.run([sys.executable, *argv], cwd=str(_harness_root()))
    rc = proc.returncode
    miss = missing_products("p5")
    if rc < 2 and miss:
        print(f"❌ release 返 {rc} 但产物缺失：{'、'.join(miss)}")
        rc = 2
    m["阶段"]["p5"] = {"状态": "PASS" if rc < 2 else "FAIL", "时间": _now(),
                       "指纹": stage_fingerprint("p5"), "越过": 越过,
                       "越过上游": ["p4"] if 越过 else [],
                       "闸": [{"程序": "release", "rc": rc, "说明": "退出码即本阶段结果"}],
                       "缺产物": miss, "未接线": []}
    if 越过:
        m["越过记录"].append({"谁": _who(), "何时": _now(), "阶段": "p5",
                              "越过": 越过, "原因": reason or "（未填原因）"})
    save_manifest(m)
    return rc


# ── status / next ───────────────────────────────────────────────────────────
_MARK = {"PASS": "✅", "FAIL": "❌", "SKIPPED": "⏭ ", "STALE": "⚠️ ", "PENDING": "·"}


def _pad(t: str, width: int) -> str:
    """按显示宽度补空格——中文占两格，用 len() 对齐会把整张表排歪。"""
    import unicodedata
    w = sum(2 if unicodedata.east_asian_width(c) in "WF" else 1 for c in t)
    return t + " " * max(0, width - w)


def cmd_status() -> int:
    m = load_manifest()
    print("\n" + "═" * 72)
    print(f"  阶段状态　项目 {_data_root().name}")
    print("═" * 72)
    for s in STAGE_ORDER:
        eff = effective_status(m, s)
        rec = m["阶段"].get(s) or {}
        ts = rec.get("时间", "—")
        fp = rec.get("指纹", "—")
        cur = stage_fingerprint(s)
        note = ""
        if eff == "STALE":
            note = "（依赖或产物已变，需重跑）"
        elif eff == "PENDING":
            note = "（未运行）"
        elif eff == "SKIPPED" and s == "p3a":
            note = "（测算章.启用=false）"
        if rec.get("越过"):
            note += f"⟨--force 越过 {len(rec['越过'])} 项⟩"
        if rec.get("未接线"):
            note += f"⟨未接线：{'、'.join(rec['未接线'])}⟩"
        print(f"  {_MARK[eff]} {_pad(s.upper(), 4)} {_pad(STAGES[s]['name'], 22)}"
              f"{eff:8s} @{ts}  指纹 {fp}→{cur}{note}")
    if m["越过记录"]:
        print("─" * 72)
        print(f"  ⚠️  --force 越过记录 {len(m['越过记录'])} 条：")
        for r in m["越过记录"][-5:]:
            print(f"     · {r['何时']} {r['谁']} 在 {r['阶段']} 越过 "
                  f"{'、'.join(r['越过'])}——{r['原因']}")
    print("═" * 72)
    return 0


def cmd_next() -> int:
    m = load_manifest()
    for s in STAGE_ORDER:
        eff = effective_status(m, s)
        if eff in 放行状态:
            continue
        st = STAGES[s]
        print("\n" + "═" * 60)
        print(f"  下一步：{s.upper()}　{st['name']}　（当前 {eff}）")
        print("═" * 60)
        blockers = upstream_blockers(m, s)
        if blockers:
            print(f"  上游未就绪：{'、'.join(blockers)}——先回到上一阶段。")
        miss = missing_products(s)
        if s == "p1":
            miss += _p1_product_defects()
        if s == "p2":
            miss += _p2_calc_defects()
        if miss:
            print("  还缺的产物：")
            for x in miss:
                print(f"     · {x}")
        if st["steps"]:
            print("  该做的事：")
            for x in st["steps"]:
                print(f"     · {x}")
        target = next((u for u in UPSTREAM[s]
                       if effective_status(m, u) not in 放行状态), s)
        print(f"\n  正门命令：python3 lib/scripts/harness_run.py run {target}")
        return 0
    print("\n✅ P0–P5 全部 PASS/SKIPPED，没有下一步了。改了东西就 `status` 看有没有 STALE。")
    return 0


# ── --map ───────────────────────────────────────────────────────────────────
def _wiring() -> tuple[int, dict]:
    """跑 check_wiring.py（A1），取其孤儿/幽灵。本入口不复制它的判据。"""
    gate = HERE / "check_wiring.py"
    if not gate.exists():
        return 2, {"错误": "check_wiring.py 不存在——接线自检无从跑起"}
    proc = subprocess.run([sys.executable, str(gate), "--json"],
                          cwd=str(_harness_root()), capture_output=True, text=True)
    try:
        return proc.returncode, json.loads(proc.stdout)
    except json.JSONDecodeError:
        return 2, {"错误": (proc.stdout or proc.stderr).strip()[:400]}


def _gate_label(g: dict) -> str:
    """闸在 --map 里的展示名：带子命令（p3a 两道都是 build_cost_model）与状态后缀。"""
    sub = [a for a in g["参数"] if not a.startswith(("@", "-"))]
    label = g["程序"] + (" " + " ".join(sub) if sub else "")
    if g.get("模式"):
        label += f"（{g['模式']}）"
    if g.get("条件"):
        label += f"（{g['条件']} 存在时）"
    if g.get("级别") == "提示":
        label += "（提示级）"
    if g.get("待落地") and not (HERE / f"{g['程序']}.py").exists():
        label += f"（未接线·{g['待落地']}）"
    return label


def _map_payload() -> dict:
    stages = []
    for s in STAGE_ORDER:
        st = STAGES[s]
        stages.append({
            "阶段": s, "名称": st["name"],
            "上游": list(UPSTREAM[s]),
            "闸": [_gate_label(g) for g in st["gates"]],
            "产物": list(st["products"]),
            "上游输入": list(st["depends"]),
            "动作": list(st["steps"]),
        })
    return {"阶段表": stages, "产物级依赖": DRAFT_DEPENDS}


def cmd_map(as_json: bool) -> int:
    rc, wiring = _wiring()
    if as_json:
        print(json.dumps({**_map_payload(), "接线自检": wiring},
                         ensure_ascii=False, indent=1))
        return rc

    print("\n" + "═" * 72)
    print("  阶段映射（单一真源：docs/A3_阶段编排器_STAGES定义_2026-09-07.md）")
    print("═" * 72)
    for row in _map_payload()["阶段表"]:
        print(f"\n【{row['阶段'].upper()}】{row['名称']}"
              + (f"　上游 {'＋'.join(row['上游'])}" if row["上游"] else "　（起点）"))
        print(f"  闸  ：{'、'.join(row['闸']) if row['闸'] else '—'}")
        print(f"  产物：{'、'.join(row['产物'])}")
        print(f"  动作：{'、'.join(row['动作']) if row['动作'] else '—'}")
    print("\n  产物级依赖：")
    for k, v in DRAFT_DEPENDS.items():
        print(f"     {k} ← {'、'.join(v)}")

    print("\n" + "─" * 72)
    print("  接线自检（并入 check_wiring.py 的孤儿/幽灵，判据只此一份）")
    if "错误" in wiring:
        print(f"  ❌ {wiring['错误']}")
        return 2
    orphans = wiring.get("孤儿", [])
    ghosts = wiring.get("幽灵", [])
    if orphans:
        print(f"  ❌ 孤儿 {len(orphans)}（建了没起作用）：")
        for r in orphans:
            print(f"     · {r['脚本']}" + ("（仅测试覆盖）" if r.get("仅测试覆盖") else ""))
    else:
        print(f"  ✅ {wiring.get('脚本总数', '?')} 个脚本均有归属")
    if ghosts:
        print(f"  ❌ 幽灵 {len(ghosts)}（说了没建）：")
        for g in ghosts:
            print(f"     · [{g['类别']}] {g['引用']}　{g['位置']}")
    else:
        print("  ✅ 注释与契约引用的开关/脚本/命中键均有实现")
    print("═" * 72)
    return rc


# ── main ────────────────────────────────────────────────────────────────────
def main() -> int:
    ap = argparse.ArgumentParser(description="售前方案 Harness 阶段编排器")
    ap.add_argument("--map", action="store_true", help="打印阶段表 + 接线自检")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出（配合 --map）")
    sub = ap.add_subparsers(dest="cmd")
    r = sub.add_parser("run", help="跑某阶段的闸、核产物、写门禁清单")
    r.add_argument("stage", choices=list(STAGE_ORDER))
    r.add_argument("--force", action="store_true", help="越过阶段门控与产物级依赖（留痕）")
    r.add_argument("--reason", default="", help="--force 的原因，写进门禁清单")
    mp = sub.add_parser("map", help="打印阶段表 + 接线自检")
    mp.add_argument("--json", action="store_true")
    sub.add_parser("status", help="各阶段 PASS/FAIL/SKIPPED/STALE + 指纹 + 时间")
    sub.add_parser("next", help="下一步该做什么")
    a = ap.parse_args()

    if a.map or a.cmd == "map":
        return cmd_map(bool(getattr(a, "json", False)))
    if a.cmd == "status":
        return cmd_status()
    if a.cmd == "next":
        return cmd_next()
    if a.cmd == "run":
        if a.stage == "p5":
            return run_p5(a.force, a.reason)
        return run_stage(a.stage, force=a.force, reason=a.reason)
    ap.print_help()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议：未捕获异常一律归一为 2（Python 本身返 1，会被读成「提示」）。
        print(f"❌ harness_run 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
