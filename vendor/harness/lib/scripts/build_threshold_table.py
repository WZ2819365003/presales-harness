#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""把阈值真源渲染进契约的标记区间——契约与代码从此不会各说各话。

**为什么要有这个**：2026-08-19 实测，`块级要素契约.md` 写「论证型二级叶子 ≥3 段 / 450 字」，
而 `check_granularity.py` 按实施型 2 段 / 250 字判。写作子代理拿到的是契约（450 字），
机械闸用的是代码（250 字），两边都以为自己对，谁也不会报错。
契约是给人看的展示值，代码是执行值——**只要它们是两份手写的数字，就一定会漂移**。

处置：`assets/contracts/颗粒度基准.json` 是唯一真源，代码从它读，
契约里的阈值表由本脚本生成并插进标记区间：

    <!-- 阈值表:开始 -->
    …（本脚本生成，勿手改）…
    <!-- 阈值表:结束 -->

标记区间**之外**不得再出现数字阈值。完整性闸校验区间内容与 JSON 一致，不一致返 2。

用法:
    python3 lib/scripts/build_threshold_table.py            # 写入契约
    python3 lib/scripts/build_threshold_table.py --check    # 只校验是否一致
退出码: 0 一致/已写入 / 2 不一致或真源损坏
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT  # noqa: E402

SRC = HARNESS_ROOT / "assets" / "contracts" / "颗粒度基准.json"
BEGIN, END = "<!-- 阈值表:开始 -->", "<!-- 阈值表:结束 -->"

TARGETS = ["assets/contracts/块级要素契约.md", "assets/contracts/报告体契约.md"]


def _v(node):
    return node["值"] if isinstance(node, dict) and "值" in node else node


def _cal(node) -> str:
    if isinstance(node, dict) and node.get("已标定") is False:
        return "　⚠️ 未标定"
    return ""


def _fmt(v):
    """布尔阈值渲进中文契约要写成是/否——`False` 三个字母在表格里读不出意思。"""
    if isinstance(v, bool):
        return "是" if v else "否"
    return v


def render(base: dict, which: str) -> str:
    g, r = base["颗粒度"], base["报告体"]
    out = ["", f"> 本表由 `build_threshold_table.py` 从 `颗粒度基准.json` 生成，**勿手改**。",
           "> 标记区间之外不得再写数字阈值——两份手写的数字一定会漂移。", ""]
    if which.endswith("块级要素契约.md"):
        out += ["| 叶子类型 | 正文下限 | 健康目标 |", "|---|---|---|"]
        for t in ("决策型", "实施型"):
            for lv, name in ((2, "论证型二级叶子"), (3, "论述型三级叶子")):
                f, h = g["FLOORS"][t][str(lv)], g["HEALTH"][t][str(lv)]
                out.append(f"| {t}·{name} | ≥{f[0]} 段 / {f[1]} 字 | {h[0]} 段 / {h[1]} 字 |")
        out += [f"| 清单型叶子 | 表 ≥{_v(g['BIG_TABLE_ROWS'])} 行 + 引出句 | — |", ""]
        out += ["**有效内容量**：字数下限按 `正文汉字 + 表格文字量 × 折算系数` 判，"
                "**段数下限不变**——表不能顶段。"
                f"二级叶子含 ≥{_v(g['BIG_TABLE_ROWS'])} 行表且正文至少一段时按清单型判。", "",
                "| 参数 | 值 | 状态 |", "|---|---|---|"]
        for k in ("表格文字折算系数", "节奏无图表段数", "节奏提示进退出码"):
            node = g[k]
            out.append(f"| {k} | {_fmt(_v(node))} | "
                       f"{'已标定' if not _cal(node) else '⚠️ 未标定'} |")
        out += [""]
        out += ["**从简档上限**（任一维超限即提示）：", "",
                "| 维度 | 上限 | 状态 |", "|---|---|---|"]
        for k, node in g["从简档上限"].items():
            if k == "标定状态":
                continue
            out.append(f"| {k} | {_v(node)} | {'已标定' if not _cal(node) else '⚠️ 未标定'} |")
        out += ["", f"实质段的判定门槛：≥{_v(g['MIN_PARA_ZH'])} 汉字。", ""]
    else:
        out += ["| 判据 | 阈值 | 状态 |", "|---|---|---|"]
        for k, node in r.items():
            out.append(f"| {k} | {_v(node)} | {'已标定' if not _cal(node) else '⚠️ 未标定'} |")
        out += [""]
    return "\n".join(out)


def main() -> int:
    check = "--check" in sys.argv
    if not SRC.exists():
        print(f"❌ 阈值真源缺失：{SRC}")
        return 2
    try:
        base = json.loads(SRC.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        print(f"❌ 颗粒度基准.json 解析失败：{e}")
        return 2

    bad = 0
    for rel in TARGETS:
        p = HARNESS_ROOT / rel
        if not p.exists():
            print(f"❌ 契约缺失：{rel}")
            bad += 1
            continue
        s = p.read_text(encoding="utf-8")
        if BEGIN not in s or END not in s:
            print(f"❌ {rel} 缺标记区间——请先插入 {BEGIN} … {END}")
            bad += 1
            continue
        want = render(base, rel)
        cur = s.split(BEGIN, 1)[1].split(END, 1)[0]
        if cur.strip() == want.strip():
            print(f"  ✅ {rel} 与真源一致")
            continue
        if check:
            print(f"  ❌ {rel} 与真源不一致——跑 build_threshold_table.py 重新生成")
            bad += 1
            continue
        p.write_text(s.split(BEGIN)[0] + BEGIN + want + END + s.split(END, 1)[1],
                     encoding="utf-8")
        print(f"  ✍️  {rel} 已更新")
    return 2 if bad else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ build_threshold_table 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
