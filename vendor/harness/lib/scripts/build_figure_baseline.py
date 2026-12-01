#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""图表密度基准提取——从案例库里已入库的**认可稿**抽"图文并茂到什么程度"，按报告类型分档。

**为什么要有它（B5·用户 2026-09-07 拍板）**：`报告框架与颗粒度.md` 附录原先写的是
「不写图表数量要求——图表数量由内容决定」。这句话本身没错，但它把"到没到位"这个问题
变成了**不可回答**：某港区简版实测就是这么翻车的——我出的稿 13 张占位图、用户版 23 张真图，
两版在所有闸下都全绿，因为没有任何一道判据看得见"图不够"。

改法不是回头写死数量，而是**把数量换成密度、把密度换成从认可稿里抽出来的建议线**：

  · 数量由内容决定 → 保留，本文件不产出任何"必须几张图"的硬指标；
  · "到没到位"要可回答 → 用认可稿实测的 视觉密度（图+表 / 正文千汉字）作建议线，
    `check_figure_coverage.py` 拿它的 **0.7 倍**做提示线（不阻断）。

0.7 这个系数与颗粒度闸取下四分位是同一条道理：**下限必须低到不会把认可稿判成不合格**，
否则闸没有公信力，很快就被绕过去。

口径（全部只读案例库 `结构.json` 的 `statistics`，不重新解析 docx——
docx→结构.json 的解析真源是 `docx_case_ingest.py`，本文件不另开第二条解析链）：

  · 视觉密度 = (figures + tables) / (body_han_characters / 1000)
  · 图/千字、表/千字 同上分子拆开
  · 图每二级节中位 = `section_density` 每个桶的 figures 的中位数
    （桶 = 一个二级节，或一个没有二级节的章——见 `docx_case_ingest` 的分桶口径）
  · 零图节占比 = figures == 0 的桶数 / 桶数
  · 无图无表节占比 = figures == 0 且 tables == 0 的桶数 / 桶数
    （这一项对应 `check_figure_coverage` 的缺口判据，给"缺口盘点该不该报"一个实测参照）

报告类型归档：案例库 `index.json` 的 `case_type` 是自由文本（"综合能源管理平台"
"分区电价预测实施方案""简报型汇报稿"），不是三选一的枚举，故按关键词路由到
`project_schema.类型全称` 的三档。路由表见 `_REPORT_TYPE_RULES`，判不出时归"未分类"
并在输出里点名——**不静默塞进决策型**，否则新入库的案例会悄悄污染决策型基准。

多份样本时各指标取**样本间中位数**；单份样本时中位数即该样本值，`样本数` 字段
如实写 1，消费方据此判断这条基准有多可信。

用法：
    python3 lib/scripts/build_figure_baseline.py                # 写 assets/图表密度基准.json
    python3 lib/scripts/build_figure_baseline.py --print-only   # 只打印，不落盘
退出码：0 正常 / 1 案例库为空或没有任何可用样本 / 2 执行错误
"""
from __future__ import annotations

import argparse
import json
import statistics
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT  # noqa: E402

CASE_LIB = HARNESS_ROOT / "assets" / "案例资源库"
BASELINE = HARNESS_ROOT / "assets" / "图表密度基准.json"

# 提示线系数：建议线 × 系数 = 提示线。与颗粒度闸"下限取下四分位"同源——
# 线必须低到不会把认可稿自己判成不合格。改这个数之前先重跑本脚本看三类实测值。
HINT_RATIO = 0.7

# case_type（自由文本）→ 报告类型三档。按序匹配，命中即止。
_REPORT_TYPE_RULES: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("简报型", ("简报", "汇报", "简版", "汇报稿")),
    ("实施型", ("实施方案", "实施", "建设方案", "详细设计")),
    ("决策型", ("平台", "解决方案", "规划", "建议书", "可研")),
)


class BaselineError(Exception):
    """基准提取的输入错误（案例库形状不对等）。"""


def report_type_of(case_type: str) -> str:
    """把案例库的自由文本 case_type 归到三档报告类型；判不出返「未分类」。"""
    t = (case_type or "").strip()
    for rtype, kws in _REPORT_TYPE_RULES:
        if any(k in t for k in kws):
            return rtype
    return "未分类"


def _median(vals: list[float], nd: int = 3) -> float | None:
    vals = [v for v in vals if v is not None]
    return round(statistics.median(vals), nd) if vals else None


def case_metrics(case_dir: Path) -> dict | None:
    """从一个案例目录的 `结构.json` 抽单案例指标。缺文件/缺字段/零字数 → None。"""
    f = case_dir / "结构.json"
    if not f.exists():
        return None
    try:
        st = json.loads(f.read_text(encoding="utf-8")).get("statistics") or {}
    except (OSError, json.JSONDecodeError) as e:
        raise BaselineError(f"{f} 读取失败：{e}") from e

    figs = int(st.get("figures") or 0)
    tbls = int(st.get("tables") or 0)
    han = int(st.get("body_han_characters") or 0)
    if han <= 0:
        return None
    kilo = han / 1000.0

    buckets = st.get("section_density") or {}
    bfigs = [int(v.get("figures") or 0) for v in buckets.values()]
    btbls = [int(v.get("tables") or 0) for v in buckets.values()]
    n = len(bfigs)
    zero_fig = sum(1 for x in bfigs if x == 0)
    zero_both = sum(1 for x, y in zip(bfigs, btbls) if x == 0 and y == 0)

    return {
        "图": figs,
        "表": tbls,
        "正文汉字": han,
        "二级节桶数": n,
        "视觉密度_每千字": round((figs + tbls) / kilo, 3),
        "图_每千字": round(figs / kilo, 3),
        "表_每千字": round(tbls / kilo, 3),
        "图每二级节_中位": _median([float(x) for x in bfigs], 2),
        "表每二级节_中位": _median([float(x) for x in btbls], 2),
        "零图节占比": round(zero_fig / n, 3) if n else None,
        "无图无表节占比": round(zero_both / n, 3) if n else None,
    }


_AGG_KEYS = ("视觉密度_每千字", "图_每千字", "表_每千字",
             "图每二级节_中位", "表每二级节_中位", "零图节占比", "无图无表节占比")


def _aggregate(samples: list[dict]) -> dict:
    """样本间取中位数。单样本时即该样本值。"""
    out: dict = {"样本数": len(samples)}
    for k in _AGG_KEYS:
        out[f"{k}_中位" if not k.endswith("_中位") else k] = _median(
            [s[k] for s in samples if s.get(k) is not None])
    out["样本"] = [{"case_id": s["case_id"], "case_type": s["case_type"],
                    **{k: s[k] for k in ("图", "表", "正文汉字", "二级节桶数", *_AGG_KEYS)}}
                   for s in samples]
    return out


def build(case_lib: Path = CASE_LIB) -> dict:
    """扫案例库 index.json，按报告类型归档聚合。返回可直接落盘的 payload。"""
    idx = case_lib / "index.json"
    if not idx.exists():
        raise BaselineError(f"案例库索引不存在：{idx}")
    try:
        cases = json.loads(idx.read_text(encoding="utf-8")).get("cases") or []
    except json.JSONDecodeError as e:
        raise BaselineError(f"{idx} 不是合法 JSON：{e}") from e

    by_type: dict[str, list[dict]] = {}
    skipped: list[str] = []
    for c in cases:
        cid = c.get("case_id") or ""
        cdir = case_lib / (c.get("path") or cid)
        m = case_metrics(cdir)
        if m is None:
            skipped.append(cid or str(cdir))
            continue
        m["case_id"] = cid
        m["case_type"] = c.get("case_type") or ""
        by_type.setdefault(report_type_of(m["case_type"]), []).append(m)

    return {
        "说明": "从案例库已入库认可稿抽的图表密度基准，按报告类型分档。"
                "**这不是数量要求**——图表数量仍由内容决定；本文件只把"
                "「图文并茂到没到位」变成可回答的问题：视觉密度低于该类型基准的"
                f"{HINT_RATIO} 倍时由 check_figure_coverage 出提示（不阻断）。"
                "口径与生成方式见 lib/scripts/build_figure_baseline.py 的文件头。",
        "口径": {
            "视觉密度_每千字": "(图数 + 表数) / (正文汉字 / 1000)",
            "图每二级节_中位": "结构.json 的 section_density 每桶 figures 的中位数（桶=二级节，或无二级节的章）",
            "零图节占比": "figures==0 的桶数 / 桶数",
            "无图无表节占比": "figures==0 且 tables==0 的桶数 / 桶数（对应缺口盘点的判据）",
            "聚合": "同一报告类型内各指标取样本间中位数；样本数=1 时中位数即该样本值",
            "来源": "assets/案例资源库/*/结构.json 的 statistics（唯一解析真源是 docx_case_ingest.py）",
        },
        "提示线系数": HINT_RATIO,
        "类型基准": {t: _aggregate(s) for t, s in sorted(by_type.items())},
        "跳过的案例": skipped,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="从案例库认可稿抽图表密度基准（B5 建议线）")
    ap.add_argument("--print-only", action="store_true", help="只打印，不写 assets/图表密度基准.json")
    ap.add_argument("--case-lib", default=str(CASE_LIB), help="案例库目录（默认 assets/案例资源库）")
    ap.add_argument("--out", default=str(BASELINE), help="输出文件（默认 assets/图表密度基准.json）")
    a = ap.parse_args()

    payload = build(Path(a.case_lib))
    tb = payload["类型基准"]
    if not tb:
        print("⚠️  案例库里没有可用样本（缺 结构.json 或正文汉字为 0），未生成基准。")
        return 1

    print("\n📊 图表密度基准（源：案例库认可稿 结构.json）")
    print("─" * 72)
    print(f"{'报告类型':<8}{'样本':<5}{'视觉密度/千字':<14}{'图/千字':<10}"
          f"{'表/千字':<10}{'图每二级节':<12}{'零图节占比':<10}")
    for t, b in tb.items():
        print(f"{t:<9}{b['样本数']:<6}{str(b['视觉密度_每千字_中位']):<16}"
              f"{str(b['图_每千字_中位']):<12}{str(b['表_每千字_中位']):<12}"
              f"{str(b['图每二级节_中位']):<14}{str(b['零图节占比_中位'])}")
    print("─" * 72)
    print(f"提示线 = 基准 × {HINT_RATIO}（check_figure_coverage 用；提示级，不阻断）")
    for t, b in tb.items():
        names = "、".join(s["case_id"] for s in b["样本"])
        print(f"  {t}：{names}")
    if payload["跳过的案例"]:
        print(f"⚠️  跳过（无 结构.json 或正文为空）：{'、'.join(payload['跳过的案例'])}")
    if "未分类" in tb:
        print("⚠️  有案例的 case_type 未能归档到三档报告类型，已单列「未分类」——"
              "请在 build_figure_baseline._REPORT_TYPE_RULES 补关键词，不要让它污染其他档。")

    text = json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    if a.print_only:
        print()
        print(text)
    else:
        Path(a.out).write_text(text, encoding="utf-8")
        print(f"\n📄 已写 {Path(a.out)}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except BaselineError as e:
        print(f"❌ {e}")
        sys.exit(2)
    except Exception as e:                       # noqa: BLE001
        # 闸协议：未捕获异常归一为 2（Python 默认返 1，会被聚合器读成"提示"）。
        print(f"❌ 图表密度基准提取执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
