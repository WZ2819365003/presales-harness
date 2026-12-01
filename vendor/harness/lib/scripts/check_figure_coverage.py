#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配图缺口闸——逐节盘"无图无表"的缺口，并对全文视觉密度给建议线提示。

**它回答的问题**：图文并茂**到没到位**。这个问题此前在本 harness 里不可回答——
某港区简版实测：我的 12 页稿 13 张占位图、用户用 GPT 重写的 23 张真图，
两版在全部闸下都全绿，因为没有任何判据看得见"图不够"。
用户 2026-09-07 拍板的处置是三样，都不写死数量：

  ① 建议线：从认可稿抽的视觉密度（`build_figure_baseline.py` → `assets/图表密度基准.json`），
     全文密度低于该报告类型基准 × 0.7 → 提示；
  ② 缺口盘点：逐节看"无图**且**无表"，列清单 → 提示，可书面豁免；
  ③ 预声明对账：大纲期声明 vs 草稿实况（在 `figure_plan.py --check`，本闸一并转述）。

**与 `check_report_style` 的「整节无配图」不重复**，两者判的是两件事：

| | 判据 | 触发条件 | 开关 |
|---|---|---|---|
| `check_report_style` ⑦ 整节无配图 | **字多无图** | 节汉字数 ≥ `配图要求.整节字数门槛` 且无图（有表也照报） | 项目配置写门槛才跑，缺省 0 = 不跑 |
| 本闸 配图缺口 | **无图且无表** | 该节图 0 且表 0，与字数无关 | 恒跑，按报告类型取基准 |

一句话：那条问"这么长一节怎么一张图都没有"，本闸问"这一节凭什么什么都不配"。
一节 200 字、有一张表 → 那条不报（未过门槛）、本闸也不报（有表）；
一节 1200 字、有三张表零张图 → 那条报（字多无图）、本闸不报（有表）；
一节 150 字、无图无表 → 那条不报、本闸报。**互补，不重叠。**

盘点粒度：二级节（简报型逐三级——简报型的软件类能力按"能力→应用"切三级、
每项一图，父节只是引子，按二级盘会把 5 个三级项算成 1 格）。

豁免：节标题前一行（或节内）写 `<!-- 配图豁免：理由 -->`。**理由必须写**——
"可以豁免但要写下来为什么"是本 harness 对提示级判据的通用处置。

用法：
    python3 lib/scripts/check_figure_coverage.py                 # 扫 草稿/*.md
    python3 lib/scripts/check_figure_coverage.py 草稿/03_xx.md
    python3 lib/scripts/check_figure_coverage.py --type 简报型
    python3 lib/scripts/check_figure_coverage.py --strict         # 开发者自查：缺口升为阻断
退出码：0 通过 / 1 提示级命中（配图缺口 / 视觉密度偏低 / 预声明未达标）
        / 2 --strict 下有缺口，或执行错误
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import figure_plan  # noqa: E402  单元切分、图表计数、预声明对账都在那儿，此处不另写一份
import mdblocks  # noqa: E402
from _paths import HARNESS_ROOT, project_dir  # noqa: E402

BASELINE = HARNESS_ROOT / "assets" / "图表密度基准.json"


def _baseline(path: Path = BASELINE) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}


def density_hint(rtype: str, figs: int, tbls: int, han: int, base: dict) -> tuple[str | None, dict]:
    """全文视觉密度对建议线。返回 (提示串或 None, 明细)。基准缺该类型时不判。"""
    info = {"图": figs, "表": tbls, "正文汉字": han}
    tb = (base.get("类型基准") or {}).get(rtype) or {}
    ref = tb.get("视觉密度_每千字_中位")
    ratio = base.get("提示线系数", 0.7)
    if not han or ref is None:
        return None, info
    actual = round((figs + tbls) / (han / 1000.0), 3)
    line = round(ref * ratio, 3)
    info.update({"视觉密度": actual, "建议线": ref, "提示线": line,
                 "样本数": tb.get("样本数")})
    if actual < line:
        return (f"全文视觉密度 {actual}/千字 < 提示线 {line}"
                f"（{rtype}建议线 {ref} × {ratio}，样本 {tb.get('样本数')} 份认可稿）"), info
    return None, info


def analyze(drafts: list[Path], rtype: str, base: dict) -> dict:
    leaf = 3 if rtype == "简报型" else 2
    units = figure_plan.collect_units(drafts, leaf_depth=leaf)
    gaps = [u for u in units if u["figures"] == 0 and u["tables"] == 0 and not u["豁免"]]
    exempted = [u for u in units if u["figures"] == 0 and u["tables"] == 0 and u["豁免"]]
    # 密度按**整份草稿**算，不按单元求和：章级引子、以及简报型里被三级节顶替的
    # 二级节引子，都不在任何单元名下——按单元求和会把它们的字漏掉，密度虚高。
    figs = tbls = han = 0
    for md in drafts:
        f, t, h = figure_plan.count_visuals(mdblocks.parse(md))
        figs += f
        tbls += t
        han += h
    hint, info = density_hint(rtype, figs, tbls, han, base)
    return {"单元": units, "缺口": gaps, "已豁免": exempted,
            "密度提示": hint, "密度": info, "叶层": leaf}


def main() -> int:
    ap = argparse.ArgumentParser(description="配图缺口盘点 + 视觉密度建议线（B5）")
    ap.add_argument("drafts", nargs="*", help="草稿 md；缺省取 草稿/*.md")
    ap.add_argument("--type", dest="rtype", help="报告类型（缺省读项目配置）")
    ap.add_argument("--strict", action="store_true",
                    help="开发者自查：把缺口升为阻断（返 2）。流水线永不使用（闸协议 二）")
    ap.add_argument("--no-plan", action="store_true", help="不转述配图预声明对账")
    a = ap.parse_args()

    rtype = figure_plan.report_type(a.rtype)
    drafts = [Path(x) for x in a.drafts] or sorted(project_dir("草稿").glob("*.md"))
    drafts = [d for d in drafts if d.exists()]
    if not drafts:
        print("⚠️  没有找到草稿 md")
        return 0

    base = _baseline()
    r = analyze(drafts, rtype, base)
    units, gaps = r["单元"], r["缺口"]
    print(f"\n🖼  配图缺口闸（{rtype} · 逐{'三' if r['叶层'] == 3 else '二'}级节 · "
          f"缺口口径＝无图且无表）")
    print("─" * 66)
    last = None
    for u in units:
        if u["module"] != last:
            print(f"【{u['module']}】")
            last = u["module"]
        tag = "、".join(x for x in (f"图×{u['figures']}" if u["figures"] else "",
                                    f"表×{u['tables']}" if u["tables"] else "") if x)
        mark = "  "
        if not tag:
            tag = "—— 无图无表"
            mark = "⚠️" if not u["豁免"] else "✓ "
        note = f"（已豁免：{u['豁免']}）" if u["豁免"] else ""
        print(f"  {mark}{u['unit'][:24]:<26}{u['han']:>5}字  {tag}{note}")

    d = r["密度"]
    print("─" * 66)
    print(f"汇总：图 {d['图']}｜表 {d['表']}｜正文 {d['正文汉字']} 字"
          + (f"｜视觉密度 {d['视觉密度']}/千字（{rtype}建议线 {d['建议线']}、"
             f"提示线 {d['提示线']}）" if "视觉密度" in d else "｜（无密度基准，先跑 build_figure_baseline.py）"))

    rc = 0
    if gaps:
        print(f"\n配图缺口（{len(gaps)} 节无图无表）：")
        for u in gaps:
            print(f"  · {u['file']}:{u['line']} {u['module']} {u['unit']}（{u['han']} 字）")
        print("  处置：补一张图或一张表；确实不需要的，在节前写 "
              "`<!-- 配图豁免：理由 -->`。")
        rc = 1
    else:
        print("\n✓ 每个节都有图或表，无配图缺口。")
    if r["已豁免"]:
        print(f"（另有 {len(r['已豁免'])} 节书面豁免，不计入缺口）")
    if r["密度提示"]:
        print(f"\n视觉密度偏低：{r['密度提示']}")
        rc = 1

    # 图谱对账只在草稿确实属于当前项目时做。点名了别处的 md 还去读 `.current_project`
    # 的图谱，对出来的 43 项全是「声明了配图但草稿里没有这一节」——那是两份不相干的
    # 东西在对账。2026-09-12 某县项目成为首个有图谱的项目后，这条泄漏当场把
    # test_figure_trio 染红（闸不该因为"手头开着哪个项目"而对同一份输入给出不同结论）。
    try:
        draft_root = str(project_dir("草稿").resolve())
        own = all(str(d.resolve()).startswith(draft_root) for d in drafts)
    except Exception:
        own = False   # 没有当前项目就没有图谱可对，不是错误
    if not a.no_plan and own:
        plan = figure_plan.planned(figure_plan.figure_plan_path())
        if plan:
            lines, diffs = figure_plan.reconcile(plan, units)
            if diffs:
                print(f"\n配图预声明未达标（{len(diffs)} 项 · 详见 figure_plan.py --check）：")
                for x in diffs[:12]:
                    print(f"  · {x}")
                if len(diffs) > 12:
                    print(f"  …… 另 {len(diffs) - 12} 项")
                rc = 1
            else:
                print(f"\n✓ 配图预声明全部达标（核 {len(plan)} 节）。")

    print()
    if a.strict and gaps:
        print("❌ --strict：存在配图缺口，补齐或逐节书面豁免（开发者自查用，流水线不启用）。")
        return 2
    if rc:
        print("⚠️  配图缺口闸有提示级命中，可出件但建议先处理。")
    else:
        print("✅ 配图缺口闸通过。")
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (figure_plan.PlanError, mdblocks.MdError) as e:
        print(f"❌ {e}")
        sys.exit(2)
    except Exception as e:                       # noqa: BLE001
        # 闸协议：未捕获异常归一为 2（Python 默认返 1，会被聚合器读成"提示"）。
        print(f"❌ 配图缺口闸执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
