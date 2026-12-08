"""三张测算图：稳定年收益与支出、累计净现金流、净现值敏感性。数值来自锁定载荷与测算引擎。"""

from __future__ import annotations

import importlib
import json
import sys
from copy import deepcopy
from pathlib import Path

import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt  # noqa: E402 - 须在 matplotlib.use 之后导入
from matplotlib import font_manager  # noqa: E402

FONTS = (
    "/System/Library/Fonts/STHeiti Medium.ttc",  # macOS
    "/usr/share/fonts/opentype/noto/NotoSansCJK-Regular.ttc",  # Debian/Ubuntu fonts-noto-cjk
    "/usr/share/fonts/noto-cjk/NotoSansCJK-Regular.ttc",
)
FONT = next((f for f in FONTS if Path(f).is_file()), "")
BLUE = "#1f6399"
INK = "#153b65"
ORANGE = "#d66d32"
GRID = "#e1e7eb"

if FONT and Path(FONT).is_file():
    font_manager.fontManager.addfont(FONT)
    plt.rcParams["font.family"] = font_manager.FontProperties(fname=FONT).get_name()
plt.rcParams.update({"axes.unicode_minus": False, "font.size": 11})


def scenario_rows(work: Path) -> list[dict]:
    """单变量敏感性：年迁移电量、综合价差各 ±20% 时的净现值（调用 Harness 测算引擎）。"""
    scripts = work / "lib/scripts"
    for source in (scripts, scripts / "costmodel"):
        sys.path.insert(0, str(source))
    # 测算引擎在工作区的 Harness 脚本里，只能运行时按路径导入
    compute = importlib.import_module("compute").compute

    model = json.loads((work / "project/配置/测算模型.json").read_text())
    data = []
    for label in ("年迁移电量", "综合价差"):
        for delta in (-0.2, 0.2):
            trial = deepcopy(model)
            row = next(p for p in trial["参数"] if p["参数ID"] == label)
            row["取值"] *= 1 + delta
            npv = compute(trial, "默认")["结论"]["NPV"] / 10000
            data.append({"变量": label, "变化率": delta, "净现值万元": round(npv, 2)})
    return data


def _style_axes(ax, ylabel: str) -> None:  # noqa: ANN001 - matplotlib 坐标轴
    ax.set_ylabel(ylabel)
    ax.grid(axis="y", color=GRID)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)


def _save(fig, path: Path) -> None:  # noqa: ANN001 - matplotlib 图
    fig.tight_layout(pad=1)
    fig.savefig(path, dpi=210, facecolor="white")
    plt.close(fig)


def create(work: Path, payload: dict, names: dict[str, str]) -> list[dict]:
    """画三张测算图存进素材库，返回敏感性试算结果。

    Args:
        work: 工作区。
        payload: 锁定载荷的默认口径。
        names: 图位 31/32/41 → 文件名。
    """
    dest = work / "project/素材库/AI生图"
    cf = payload["现金流"]
    fig, ax = plt.subplots(figsize=(7.3, 3.3))
    rev = payload["结论"]["年收益合计"] / 10000
    cost = cf["运营成本"][-1] / 10000
    amounts = [rev, cost, rev - cost]
    bars = ax.bar(
        ["稳定年收益", "固定现金支出", "稳定年净现金流"],
        amounts,
        color=[BLUE, ORANGE, INK],
        width=0.52,
    )
    ax.bar_label(bars, labels=[f"{v:.2f}" for v in amounts], padding=4)
    ax.set_ylim(0, max(amounts) * 1.22)
    _style_axes(ax, "稳定年金额（万元）")
    _save(fig, dest / names["31"])

    fig, ax = plt.subplots(figsize=(7.3, 3.3))
    years = cf["年份"]
    cumulative = [n / 10000 for n in cf["累计净现金流"]]
    ax.axhline(0, color="#7d8e99", linewidth=1)
    ax.plot(years, cumulative, marker="o", markersize=4.5, linewidth=2.3, color=BLUE)
    pay = payload["结论"]["静态回收期"]
    if pay is not None:
        ax.scatter([pay], [0], s=46, color=ORANGE, zorder=3)
        ax.annotate(
            f"静态回收期 {pay:.2f} 年",
            xy=(pay, 0),
            xytext=(5.65, -53),
            color=INK,
            arrowprops={"color": ORANGE, "arrowstyle": "->"},
        )
    ax.set_xlabel("测算年度（年）")
    ax.set_xticks(years)
    _style_axes(ax, "累计净现金流（万元）")
    _save(fig, dest / names["32"])

    data = scenario_rows(work)
    fig, ax = plt.subplots(figsize=(7.3, 3.3))
    base = payload["结论"]["NPV"] / 10000
    offsets = [-0.17, 0.17]
    for i, name in enumerate(("年迁移电量", "综合价差")):
        for j, row in enumerate([item for item in data if item["变量"] == name]):
            value = row["净现值万元"]
            ax.barh(
                i + offsets[j],
                value - base,
                left=base,
                height=0.27,
                color=(ORANGE, BLUE)[j],
                label=("-20%", "+20%")[j] if i == 0 else None,
            )
            ax.text(
                value + (-2 if j == 0 else 2),
                i + offsets[j],
                f"{value:.2f}",
                ha="right" if j == 0 else "left",
                va="center",
                color=INK,
            )
    ax.axvline(base, color="#486172", linestyle="--", label=f"基准 {base:.2f}")
    ax.set_yticks([0, 1], ["年迁移电量", "综合价差"])
    ax.set_ylim(-0.49, 1.49)
    ax.set_xlabel("净现值（万元）")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.20), frameon=False, ncol=3)
    ax.set_xlim(min(x["净现值万元"] for x in data) - 13, max(x["净现值万元"] for x in data) + 15)
    ax.grid(axis="x", color=GRID)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    _save(fig, dest / names["41"])
    return data


def _bars(payload: dict, *, complete: bool, path: Path) -> None:
    """稳定年各计入项金额（收益蓝、成本橙），成本齐全时加一根年净收益。"""
    rows = [(r["名称"], r["金额"] / 10000, BLUE) for r in payload["收益"]]
    rows += [(r["名称"], r["金额"] / 10000, ORANGE) for r in payload["成本"]]
    if complete:
        net = sum(r["金额"] for r in payload["收益"]) - sum(r["金额"] for r in payload["成本"])
        rows.append(("年净收益", net / 10000, INK))
    rows.reverse()
    fig, ax = plt.subplots(figsize=(7.3, 0.9 + 0.42 * len(rows)))
    values = [v for _, v, _ in rows]
    bars = ax.barh([n for n, _, _ in rows], values, color=[c for _, _, c in rows], height=0.55)
    ax.bar_label(bars, labels=[f"{v:.2f}" for v in values], padding=4)
    ax.set_xlim(min(0, *values) * 1.25, max(values) * 1.25)
    ax.set_xlabel("稳定年金额（万元）")
    ax.grid(axis="x", color=GRID)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    _save(fig, path)


def _cumulative(payload: dict, path: Path) -> None:
    """累计净现金流折线，标出静态回收期。"""
    cf = payload["现金流"]
    fig, ax = plt.subplots(figsize=(7.3, 3.3))
    years = cf["年份"]
    cumulative = [n / 10000 for n in cf["累计净现金流"]]
    ax.axhline(0, color="#7d8e99", linewidth=1)
    ax.plot(years, cumulative, marker="o", markersize=4.5, linewidth=2.3, color=BLUE)
    pay = payload["结论"]["静态回收期"]
    if pay is not None:
        ax.scatter([pay], [0], s=46, color=ORANGE, zorder=3)
        ax.annotate(
            f"静态回收期 {pay:.2f} 年",
            xy=(pay, 0),
            xytext=(pay + 1.2, min(cumulative) * 0.6),
            color=INK,
            arrowprops={"color": ORANGE, "arrowstyle": "->"},
        )
    ax.set_xlabel("测算年度（年）")
    ax.set_xticks(years)
    _style_axes(ax, "累计净现金流（万元）")
    _save(fig, path)


def _tornado(data: list[dict], base: float, path: Path) -> None:
    """单变量敏感性：每个变量 -20%、+20% 两根横条，竖虚线是基准净现值。"""
    names = list(dict.fromkeys(row["变量"] for row in data))
    span = max(abs(x["净现值万元"] - base) for x in data) or 1.0
    fig, ax = plt.subplots(figsize=(7.3, 3.3))
    for i, name in enumerate(names):
        for j, row in enumerate([item for item in data if item["变量"] == name]):
            value = row["净现值万元"]
            ax.barh(
                i + (-0.17, 0.17)[j],
                value - base,
                left=base,
                height=0.27,
                color=(ORANGE, BLUE)[j],
                label=("-20%", "+20%")[j] if i == 0 else None,
            )
            ax.text(value + (-1 if value < base else 1) * span * 0.04, i + (-0.17, 0.17)[j],
                    f"{value:.2f}", ha="right" if value < base else "left", va="center",
                    color=INK)  # fmt: skip
    ax.axvline(base, color="#486172", linestyle="--", label=f"基准 {base:.2f}")
    ax.set_yticks(range(len(names)), names)
    ax.set_ylim(-0.49, len(names) - 0.51)
    ax.set_xlabel("净现值（万元）")
    ax.legend(loc="upper center", bbox_to_anchor=(0.5, -0.20), frameon=False, ncol=3)
    values = [x["净现值万元"] for x in data]
    ax.set_xlim(min(values) - span * 0.35, max(values) + span * 0.35)
    ax.grid(axis="x", color=GRID)
    ax.set_axisbelow(True)
    for side in ("top", "right"):
        ax.spines[side].set_visible(False)
    _save(fig, path)


def create_planned(work: Path, payload: dict, names: dict[str, str], record: dict) -> list[dict]:
    """按测算记录画图：31 稳定年收益与成本构成、32 累计净现金流、41 敏感性（各档按需）。

    Returns:
        敏感性试算结果（没有图 41 时为空）。
    """
    dest = work / "project/素材库/AI生图"
    if "31" in record["图"]:
        _bars(payload, complete=record["完整"], path=dest / names["31"])
    if "32" in record["图"]:
        _cumulative(payload, dest / names["32"])
    data = record.get("敏感性") or []
    if "41" in record["图"] and data:
        _tornado(data, payload["结论"]["NPV"] / 10000, dest / names["41"])
    return data
