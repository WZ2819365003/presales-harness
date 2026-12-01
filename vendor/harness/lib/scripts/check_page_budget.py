#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""页数预算闸——把「目标页数」从项目配置里的一句注释变成能算的账（工作包 C7）。

为什么需要它（问题清单 4.1 / 用户改稿复盘 4.4 / 完善规划 C7）：
`项目配置.篇幅口径.目标页数` 全仓 grep 确认此前**没有任何代码读它**。
实测最贵的一次：用户明确「大致 10 页左右」+「配图可以多一点」，按 8,500 字目标写、
压过一轮到 11,900 字，成稿仍是 34 页——因为 15 张图 + 7 张表本身就要占约 7.7 页，
「10 页 + 15 张图」内部是矛盾的，而 harness 从头到尾没有一处能算出这笔账。

**doctrine（完善规划第十节，据用户改稿复盘 4.4 改判）**：页数是模糊偏好，配图密度是硬偏好。
用户最终接受了「10 页左右」变成 20+ 页、23 张真图的稿子——本闸因此**只提示、不阻断**，
超支时默认建议**加页**，其次**合并小节**，**不建议删图**（`报告框架与颗粒度.md`
附录「不写死数量」的既定 doctrine 优先于页数目标）。

两种输入：
  - `--outline 预处理/大纲.md`：P2 大纲阶段，从大纲每节的「图表」列声明数图表
    （`图N-M`/`表N-M` 标记），正文按该报告类型的颗粒度下限 × 叶子节数估算——
    这时还没有正文可数，用下限当"最少会写这么多"的估计。
  - 缺省：对 `草稿/*.md` 实测——图数取 `[IMAGE`/`[IMAGE_ASSET`，表数取 `[TABLE`，
    正文汉字取 `mdblocks` 的正文块字数（与颗粒度闸、报告体闸同一口径，不另开一份）。

换算常量（图占页 / 表占页 / 汉字每页）单一真源见 `assets/contracts/颗粒度基准.json`
的 `页数预算` 节，本文件不得硬编码。

用法:
    python3 lib/scripts/check_page_budget.py                          # P3+：对草稿实测
    python3 lib/scripts/check_page_budget.py --outline 预处理/大纲.md   # P2：对大纲预声明估算
    python3 lib/scripts/check_page_budget.py --project <项目目录> [--outline …]
退出码: 0 通过（含未设目标页数，不判）/ 1 提示级超支或与配图要求冲突 / 2 执行错误
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mdblocks  # noqa: E402
import check_granularity as G  # noqa: E402
from _paths import HARNESS_ROOT, project_dir  # noqa: E402


class GateError(Exception):
    """闸的输入损坏。按闸协议（assets/contracts/闸协议.md）属执行错误级，返 2。"""


BASE_FILE = HARNESS_ROOT / "assets" / "contracts" / "颗粒度基准.json"


def _base() -> dict:
    if not BASE_FILE.exists():
        raise GateError(f"阈值真源缺失：{BASE_FILE}")
    try:
        return json.loads(BASE_FILE.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"颗粒度基准.json 解析失败：{e}") from e


def _v(node, default):
    """叶子若是 {值,来源,已标定} 结构则取「值」，否则原样返回（带缺省）。"""
    if node is None:
        return default
    return node["值"] if isinstance(node, dict) and "值" in node else node


def _consts() -> tuple[float, float, int]:
    """(图占页, 表占页, 汉字每页)——单一真源是 颗粒度基准.json 的「页数预算」节。

    该节不在 build_threshold_table.py 的渲染范围内（它只读 颗粒度/报告体 两个
    顶层键），故新增此节不会打乱既有契约的标记区间；换算口径改写进
    `报告框架与颗粒度.md`「五、页数预算」一节的说明文字里，不进标记表格。
    """
    node = _base().get("页数预算", {})
    return (float(_v(node.get("图占页"), 0.35)),
            float(_v(node.get("表占页"), 0.35)),
            int(_v(node.get("汉字每页"), 450)))


FIG_RE = re.compile(r"\[(IMAGE_ASSET|IMAGE)\b", re.I)
TBL_MARK_RE = re.compile(r"\[TABLE\b", re.I)
OUTLINE_FIG_RE = re.compile(r"图\d+-\d+")
OUTLINE_TBL_RE = re.compile(r"表\d+-\d+")
# 大纲表格的「节」列形如 `| 1.1 项目背景与定位 | 写什么… | 图1-1 … |`——编号与
# 标题同格、编号段数即层级，与 check_granularity._depth_of 同口径（点分编号段数
# = 层级）。编号后跟空白或直接跟 `|`（编号独占一格的写法也兼容）。
LEAF_ROW_RE = re.compile(r"^\|\s*(\d+(?:\.\d+)+)(?:\s|\|)")


# ─── --project 支持：不依赖 .current_project，测试可各建 tmp 项目独立跑 ──────
# 与 check_case_reference.py 同一 doctrine，不重新发明。
def _project_override() -> Path | None:
    argv = sys.argv[1:]
    if "--project" in argv:
        i = argv.index("--project")
        if i + 1 < len(argv):
            return Path(argv[i + 1]).resolve()
    return None


def _arg_after(flag: str) -> str | None:
    argv = sys.argv[1:]
    if flag in argv:
        i = argv.index(flag)
        if i + 1 < len(argv):
            return argv[i + 1]
    return None


def _dir(root: Path | None, kind: str) -> Path:
    if root is None:
        return project_dir(kind)
    # 与 _paths._DIR_ALIASES 同口径的最小子集。
    aliases = {"配置": ("配置", "config"), "草稿": ("草稿",)}
    for n in aliases.get(kind, (kind,)):
        p = root / n
        if p.is_dir():
            return p
    return root / aliases.get(kind, (kind,))[0]


def _load_config(root: Path | None) -> dict:
    f = _dir(root, "配置") / "项目配置.json"
    if not f.exists():
        raise GateError(f"项目配置.json 不存在：{f}")
    try:
        return json.loads(f.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"项目配置.json 解析失败：{e}") from e


def _target_pages(cfg: dict) -> float | None:
    node = (cfg.get("篇幅口径") or {}).get("目标页数")
    if node is None:
        return None
    if isinstance(node, (int, float)):
        return float(node)
    m = re.search(r"(\d+(?:\.\d+)?)", str(node))
    if not m:
        return None
    return float(m.group(1))


def _report_type(cfg: dict) -> str:
    """报告类型决定叶子颗粒度下限——与 check_granularity._report_type 同一判据
    （框架类型子串匹配 FLOORS 键），此处接受显式 cfg 而不是重新读一遍项目配置，
    因为本闸支持 --project 覆盖，G._report_type() 内部不知道这个覆盖。"""
    t = cfg.get("框架类型", "")
    for k in G.FLOORS:
        if k in t:
            return k
    return "决策型"


# ── 大纲期：从「图表」列声明数图表，正文按 FLOORS 下限 × 叶子节数估 ──────────
def _outline_estimate(path: Path, rtype: str) -> dict:
    text = path.read_text(encoding="utf-8")
    figs = len(OUTLINE_FIG_RE.findall(text))
    tbls = len(OUTLINE_TBL_RE.findall(text))

    floors = G.FLOORS.get(rtype, G.FLOORS["决策型"])
    depths: list[int] = []
    for line in text.splitlines():
        m = LEAF_ROW_RE.match(line.strip())
        if m:
            depths.append(len(m.group(1).split(".")))
    if not depths:
        raise GateError(
            f"{path.name} 未解析出任何节行——大纲须用「节｜写什么｜图表」三列表格，"
            "节列形如 `1.1`（点分编号即层级），见 预处理/大纲.md 示例")

    deepest = max(floors)
    zh_est = 0
    for d in depths:
        _mp, mz = floors.get(d) or floors[deepest]
        zh_est += mz
    return {"图": figs, "表": tbls, "汉字": zh_est, "节数": len(depths)}


# ── 撰写期：对草稿实测 ───────────────────────────────────────────────────────
def _draft_measure(files: list[Path]) -> dict:
    figs = tbls = zh = 0
    for f in files:
        for b in mdblocks.parse(f):
            if b.kind == "图表":
                if FIG_RE.match(b.text):
                    figs += 1
                elif TBL_MARK_RE.match(b.text):
                    tbls += 1
            elif b.kind == "正文":
                zh += b.zh
    return {"图": figs, "表": tbls, "汉字": zh}


def _leaf_depths_from_draft(files: list[Path]) -> list[int]:
    """草稿里每个叶子标题（其后第一个标题不比它更深）的层级——用于配图冲突判据。

    草稿源码本身不写手写编号（章标题由配置派生，C8 静态闸禁止 `#` 一级标题、
    契约要求 `##` 起且不手写小节号），故 `Block.depth`（井号数）即层级，
    不需要 check_granularity._depth_of 那套点分编号覆盖——那是给回流 md
    （从 docx 反解、井号被压平）准备的，草稿源码不是这种输入。
    """
    heads: list[int] = []
    for f in files:
        blocks = mdblocks.parse(f)
        hs = [b.depth for b in blocks if b.kind == "标题" and b.depth >= 2]
        for i, d in enumerate(hs):
            is_leaf = not (i + 1 < len(hs) and hs[i + 1] > d)
            if is_leaf:
                heads.append(d)
    return heads


def _min_required_zh(depths: list[int], rtype: str) -> int:
    floors = G.FLOORS.get(rtype, G.FLOORS["决策型"])
    deepest = max(floors)
    total = 0
    for d in depths:
        _mp, mz = floors.get(d) or floors[deepest]
        total += mz
    return total


def main() -> int:
    proj_root = _project_override()
    outline_arg = _arg_after("--outline")

    cfg = _load_config(proj_root)
    target = _target_pages(cfg)
    if target is None:
        print("📄 页数预算闸：项目配置未设 篇幅口径.目标页数，不判。")
        return 0

    rtype = _report_type(cfg)
    fig_per_page, tbl_per_page, zh_per_page = _consts()

    if outline_arg is not None:
        outline_path = Path(outline_arg)
        if not outline_path.is_absolute() and proj_root is not None:
            cand = proj_root / outline_arg
            outline_path = cand if cand.exists() else outline_path
        if not outline_path.exists():
            raise GateError(f"大纲文件不存在：{outline_path}")
        est = _outline_estimate(outline_path, rtype)
        figs, tbls, zh = est["图"], est["表"], est["汉字"]
        min_required_zh, n_sections = zh, est["节数"]   # 大纲期估算本身就是下限之和
        source = f"大纲预声明 · {outline_path.name}"
    else:
        draft_dir = _dir(proj_root, "草稿")
        files = sorted(draft_dir.glob("*.md")) if draft_dir.is_dir() else []
        files = [f for f in files if not f.name.startswith("_")]
        if not files:
            print("📄 页数预算闸：草稿/ 无 md 文件，不判。")
            return 0
        m = _draft_measure(files)
        figs, tbls, zh = m["图"], m["表"], m["汉字"]
        depths = _leaf_depths_from_draft(files)
        min_required_zh, n_sections = _min_required_zh(depths, rtype), len(depths)
        source = "草稿实测"

    predicted_pages = zh / zh_per_page + figs * fig_per_page + tbls * tbl_per_page
    usable_zh = max(0.0, (target - figs * fig_per_page - tbls * tbl_per_page) * zh_per_page)

    print(f"\n📄 页数预算闸（{source} · {rtype}）")
    print("─" * 56)
    print(f"  图 {figs} 张 / 表 {tbls} 个 / 正文 {zh:,} 汉字")
    print(f"  预计页数 ≈ {predicted_pages:.1f} 页　目标 {target:.0f} 页　"
          f"差额 {predicted_pages - target:+.1f} 页")

    issues: list[str] = []
    if predicted_pages > target * 1.3:
        issues.append(
            f"预计页数超支：预计 {predicted_pages:.1f} 页超目标 {target:.0f} 页的 1.3 倍。"
            "建议：① 加页（默认——图表数量由内容决定，不因页数目标让步，"
            "用户最终接受过 10 页目标变 20+ 页的稿子）　"
            "② 合并小节压掉部分正文；不建议删图。")
    if n_sections and usable_zh < min_required_zh:
        issues.append(
            f"目标页数与配图要求冲突：扣掉 {figs} 图 {tbls} 表占版后，可用正文约 "
            f"{usable_zh:,.0f} 字，低于 {rtype} {n_sections} 个叶子节的颗粒度下限合计 "
            f"{min_required_zh:,} 字。建议：① 加页 ② 减节数/合并小节；不建议删图。")

    if issues:
        for msg in issues:
            print(f"  ⚠️  {msg}")
        print()
        return 1
    print("  ✅ 页数预算通过。\n")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议：未捕获异常必须归一为 2。
        print(f"❌ {Path(__file__).stem} 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
