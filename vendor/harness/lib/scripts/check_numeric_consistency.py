#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""数值复算闸：正文里的数字，按正文里的公式算得出来吗。**薄包装，判据在共用模块。**

**为什么有这道闸**：其余各闸只验"有没有公式、有没有参数范围"，从不验"这个数
算不算得出来"——而客户的技术负责人拿计算器按一下就会发现，材料的可信度当场归零。
实测出处：一份交底书里同一张表 6 行有 3 行的备用裕度与公式对不上（为了让某时段
落进目标档位而倒推数字）、煤机度电成本公式少除 1000、气机热耗高了 40 倍，
全是外部审计复算出来的，不是自己发现的。

**做法是声明式台账，不做通用的"公式↔表格自动对齐"**——那是 AI-complete 的；
能可靠做到的是"你声明了什么，我就替你算什么"。台账放 `配置/数值台账.json`：

    {
      "常量": {"C_avail": 9450, "T_in": 620},
      "校验项": [
        {"名称": "备用裕度", "表达式": "(C_avail + T_in - NL) / NL", "容差": 0.005,
         "样本": [{"入": {"NL": 5480}, "值": 0.838, "出处": "6.2 中间量表 03:00"}]},
        {"名称": "度电成本", "表达式": "P_coal * b / 1000", "容差": 5, "单位": "元/兆瓦时",
         "样本": [{"入": {"P_coal": 865, "b": 298}, "值": 257.8, "区间": [210, 400]}]}
      ]
    }

## 四类命中键（与 assets/contracts/闸清单.pending/FK.json 的 NC-001~004 逐字对应）

  数字与公式对不上        复算值与「值」相差超出容差                      （阻断）
  台账与正文脱节          台账登记的数字在草稿里根本找不到                （提示）
  复算值越出声称区间      复算值落在「区间」之外——量纲或系数有误         （提示）
  表达式无法求值/台账损坏  表达式写错、数值串认不出、台账 JSON 坏了       （阻断）

后两类的级别是本包装定的，共用模块把复算类错误一律按最重级别产出（专利那边
只有 0/1 两档，级别无从体现）。定在这里的理由见闸协议第三节的五因子：区间与
脱节两类的误报成本落在作者身上而违规后果只是"数字没对上出处"，够不上阻断线；
而"算不出来"意味着这道闸对该项**什么都没查**，与执行错误同级。

## 没有台账的项目不阻断

大多数售前方案没有需要复算的关键数字，缺台账时打印一行提示并返 0——
把"没登记"判成"没通过"，结果是所有人第一时间去关这道闸。

用法:
    python3 lib/scripts/check_numeric_consistency.py [草稿/0X.md ...]
退出码: 0 通过或无台账 / 1 仅提示级 / 2 有阻断级或执行错误
"""
from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import project_dir  # noqa: E402
from check_formula_sanity import hook_keys  # noqa: E402 —— 读清单只有这一处实现
from formula_kit import numeric as FKN, protocol as FKP  # noqa: E402

PROTOCOL = FKP.THREE
LEDGER_NAME = "数值台账.json"

# 共用模块的错误码 → 本闸的命中键与级别。命中键必须与闸清单逐字一致。
KEYS = {
    "numeric_mismatch": ("数字与公式对不上", FKP.BLOCK),
    "ledger_drift": ("台账与正文脱节", FKP.HINT),
    "numeric_out_of_range": ("复算值越出声称区间", FKP.HINT),
    "expr_error": ("表达式无法求值/台账损坏", FKP.BLOCK),
    "value_error": ("表达式无法求值/台账损坏", FKP.BLOCK),
}
LEDGER_BROKEN = KEYS["expr_error"][0]


class Hit:
    """一条命中：把共用模块的错误串挂上本闸的命中键与级别，供退出码映射。"""

    def __init__(self, key: str, level: str, msg: str):
        self.key, self.level, self.msg = key, level, msg


def ledger_path() -> Path:
    return project_dir("配置") / LEDGER_NAME


def analyze(ledger: dict, draft_text: str = "") -> list:
    """台账 + 全文 → Hit 列表。判据一条不在这里，全在共用模块。"""
    out = []
    for e in FKN.check(ledger, draft_text):
        key, level = KEYS.get(getattr(e, "code", ""), KEYS["numeric_mismatch"])
        out.append(Hit(key, level, str(e)))
    return out


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    files = [Path(a) for a in args] or sorted(project_dir("草稿").glob("*.md"))
    files = [f for f in files if f.exists() and not f.name.startswith("_")]

    lp = ledger_path()
    if not lp.exists():
        print(f"⚠️  没有数值台账（{lp}）——跳过复算，不阻断。")
        print("   建议登记：正文里每一个由公式算出来的关键数字（定义式 + 常量 + 样本）。")
        return 0

    try:
        ledger = FKN.load_ledger(lp)
    except FKN.LedgerError as e:
        # 台账损坏是执行错误：闸对这份稿子**什么都没查**，绝不能静默返 0。
        print(f"\n🔢 数值复算闸")
        print("─" * 62)
        print(f"\n  [{FKP.BLOCK}·{LEDGER_BROKEN}] 1 处")
        print(f"     · {e}")
        return FKP.error_code(PROTOCOL)

    text = "\n".join(f.read_text(encoding="utf-8") for f in files)
    hits = analyze(ledger, text)
    if "--hook" in sys.argv:
        only = hook_keys("check_numeric_consistency")
        hits = [h for h in hits if h.key in only]

    n_sample = sum(len(i.get("样本") or []) for i in ledger.get("校验项") or [])
    print(f"\n🔢 数值复算闸（{n_sample} 个样本 / {len(files)} 个文件）")
    print("─" * 62)
    if not hits:
        print("✅ 全部样本按正文公式复算一致")
        return 0

    by: dict[str, list] = {}
    for h in hits:
        by.setdefault(h.key, []).append(h)
    n_block = sum(1 for h in hits if h.level == FKP.BLOCK)
    for key, arr in by.items():
        print(f"\n  [{arr[0].level}·{key}] {len(arr)} 处")
        for h in arr[:5]:
            print(f"     · {h.msg}")
        if len(arr) > 5:
            print(f"     · …另 {len(arr) - 5} 处")

    print("\n" + "─" * 62)
    print(f"{'❌' if n_block else '⚠️ '} 合计 {len(hits)} 处"
          f"（阻断 {n_block}、提示 {len(hits) - n_block}）。"
          "数字与公式对不上，客户按一下计算器就会发现——改数字或改公式，别放着。")
    return FKP.exit_code(hits, PROTOCOL)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ check_numeric_consistency 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
