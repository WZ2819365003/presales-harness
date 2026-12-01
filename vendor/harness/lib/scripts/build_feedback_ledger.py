#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""从逐条多标签数据生成归类总账的计数表——手工汇总一定会算错。

**为什么要有这个**：2026-08-19 手工汇总的那版总账，Codex 审计逐条复核后发现
基础总数、五个主要类别的计数**全部不可采信**：总数按表头自报数相加得 91，
实际行数 92；「同一条可归多类」这条规则我自己执行得不一致，
「同上」「同修改N」这类继承行一律漏计，深度不足少算 5 条、口语少算 8 条。

问题不在算术，在于**手工汇总没有可复核的中间态**：改一个归类判据，
要把全部计数重算一遍，没人会真的重算。
处置：`assets/contracts/意见台账.json` 存逐条数据（稳定 ID + 原文 + 多标签），
计数表由本脚本生成并插进总账的标记区间，判据一改、计数自动跟着变。

用法:
    python3 lib/scripts/build_feedback_ledger.py           # 写入总账
    python3 lib/scripts/build_feedback_ledger.py --check   # 只校验是否一致
退出码: 0 一致/已写入 / 2 不一致或数据损坏
"""
from __future__ import annotations

import collections
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT  # noqa: E402

SRC = HARNESS_ROOT / "assets" / "contracts" / "意见台账.json"
DST = HARNESS_ROOT / "assets" / "contracts" / "意见归类总账.md"
BEGIN, END = "<!-- 计数表:开始 -->", "<!-- 计数表:结束 -->"

# 机制状态：哪些类已经建了闸、哪些还没有。改机制时同步改这里。
# 三层分工：钩子（写的时候）／闸（出件时）／要素审（语义）。
# 同一个问题放在能抓住它的**最早**那层——全压在闸层就是"写完两万字才知道"。
STATE = {
    "配图不足或图位不当": "🟢 闸：整节无配图（提示，按项目开关）",
    "口语化或非报告体": "🟢 钩子＋闸：词表/密度/句式正则；「机械化」仍交要素审",
    "深度不足或没讲明白": "🟡 闸判量不判「有没有回答标题」；语义部分→要素审第 1 项",
    "详略失配（该薄写胖）": "🟢 闸：分量分档五维上限（阈值未标定）；要素审第 6 项",
    "总分结构缺失": "🟢 钩子＋闸：并列缺总述；「关系与分类依据」→要素审第 3 项",
    "引子段问题": "🟢 钩子＋闸：有无/厚度/相关性三项独立判；三件事→要素审第 2 项",
    "合段或段落切分": "🔵 要素审第 4 项——做成闸只能判段长，那是判据比问题浅一层",
    "标题命名不当": "🟢 钩子＋闸：标题式样五条规则（15 组正反例）",
    "公式体例": "🟢 钩子＋闸：LaTeX 载体＋七类健全性＋引出句四项",
    "编号与交叉引用": "🟢 钩子＋闸，未再复发",
    "术语不一致": "🟢 钩子＋闸，第四轮起清零",
    "表格用法": "🔵 要素审第 5 项——「该用表还是文字」是语义判断",
    "事实或预设数据": "🟢 闸：事实安全（来源登记，首轮提示级）",
    "引擎或渲染缺陷": "✅ 已修，指纹闸＋哨兵看守",
    "删除冗余": "— 个案，不建机制",
    "图表应删除": "— 个案，不建机制",
}


def render(d: dict) -> str:
    items = d["意见"]
    rounds = sorted({i["轮次"] for i in items})
    per = collections.defaultdict(collections.Counter)
    for it in items:
        for t in it["标签"]:
            per[t][it["轮次"]] += 1
    total = collections.Counter(t for i in items for t in i["标签"])

    out = ["", "> 本表由 `build_feedback_ledger.py` 从 `意见台账.json` 生成，**勿手改**。",
           f"> 共 **{len(items)}** 条意见"
           f"（{' + '.join(str(sum(1 for i in items if i['轮次'] == r)) for r in rounds)}）。"
           "同一条可归多类，故列和大于总数。", ""]
    out.append("| 类别 | " + " | ".join(f"第{r}轮" for r in rounds) + " | 合计 | 机制状态 |")
    out.append("|---|" + "---|" * (len(rounds) + 2))
    for t, n in total.most_common():
        cells = " | ".join(str(per[t].get(r, 0)) for r in rounds)
        out.append(f"| **{t}** | {cells} | **{n}** | {STATE.get(t, '—')} |")
    out += ["", f"未分类：{total.get('其他', 0)} 条。", ""]
    return "\n".join(out)


def main() -> int:
    check = "--check" in sys.argv
    if not SRC.exists():
        print(f"❌ 意见台账数据缺失：{SRC}")
        return 2
    try:
        d = json.loads(SRC.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        print(f"❌ 意见台账.json 解析失败：{e}")
        return 2

    unlabeled = [i["id"] for i in d["意见"] if not i.get("标签") or i["标签"] == ["其他"]]
    if unlabeled:
        print(f"❌ {len(unlabeled)} 条未定标签：{'、'.join(unlabeled[:8])}")
        return 2

    s = DST.read_text(encoding="utf-8")
    if BEGIN not in s or END not in s:
        print(f"❌ {DST.name} 缺标记区间——请先插入 {BEGIN} … {END}")
        return 2
    want = render(d)
    cur = s.split(BEGIN, 1)[1].split(END, 1)[0]
    if cur.strip() == want.strip():
        print(f"  ✅ {DST.name} 与台账数据一致（{len(d['意见'])} 条）")
        return 0
    if check:
        print(f"  ❌ {DST.name} 与台账数据不一致——跑 build_feedback_ledger.py 重新生成")
        return 2
    DST.write_text(s.split(BEGIN)[0] + BEGIN + want + END + s.split(END, 1)[1], encoding="utf-8")
    print(f"  ✍️  {DST.name} 已更新（{len(d['意见'])} 条）")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ build_feedback_ledger 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
