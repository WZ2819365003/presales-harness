#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公式健全性闸：查"排得漂亮但数学上错"的那一类。**薄包装，判据在共用模块。**

判据与输入层的真源是 `lib/scripts/formula_kit/`（由 `harness_project/公式模块/`
同步进来的副本，版本戳 `FORMULA_KIT_VERSION`）。本文件只做三件事：
售前的 CLI 形态（位置参数草稿文件 / 无参时按 .current_project 找草稿 / --hook）、
按闸清单过滤命中键、按闸协议映射退出码（0/1/2，异常归一 2）。

七类失效模式（命中键与 assets/contracts/闸清单.json 的 FS-001~007 逐字对应）：

  dim_conversion_missing  功率量纲 × 时间量纲相乘，式中却无 60/3600 换算系数
  dim_mismatch_mul        相乘两项的量纲不可乘
  dim_mismatch_addsub     加减两侧量纲不同
  symbol_undefined        符号出现在公式里，却没有符号说明行
  symbol_two_notations    同一个量两种记号（P_{pv,meas} 与 P_{pv}^{meas}）
  symbol_two_definitions  同一符号被两条公式各自定义为不同表达式
  symbol_two_units        同一符号被标了两种单位（kW 与 MW）——数量级错误

级别由共用模块的 `sanity.LEVEL` 给出，与闸清单一致：
  阻断 = symbol_undefined / symbol_two_definitions / symbol_two_units
  提示 = 量纲三项 / symbol_two_notations（启发式分析，存在代数等价判不了的情况）

**刻意不做**：领域知识错误、加权和分项是否同尺度、范数内分量量纲是否一致——
这些需人判，留给要素审。

## 这四句踩坑记录留在这里，因为它们是判据成型的过程（哨兵句，勿删）

判据本身一条没改，只是搬了家。四句话如今各自落在共用模块的哪里：

  ① 「**输入层是重写的**」——专利只认单行 `[FORMULA:]`，售前是多行 ```formula
     围栏，不适配就会**静默假绿**（量纲判据抽不到单位，于是一条都不报，闸看着通过）。
     现在两种形态加上行内 `$…$` 统一进 `formula_kit.corpus`：判据只有一份，
     源码形态有三种，两边不再分叉。
  ② 「**索引不是新符号**」——`w_{ahp,j}` 与符号表里的 `w_ahp` 是同一个量；
     i/j/k/t/n 标的是"第几个"，要求逐个索引都写符号说明行等于把闸变成噪声源。
     现落在 `formula_kit.sanity` 的 `_core()`（剥索引下标的语义核）。
  ③ 「**`E/T` 得到的就是功率**」——换算系数只在**相乘**时判，
     `P=(E_target-E_actual)/T_remain` 这类除法不该报。共用模块另收紧一层：
     kW×h 本就配套（写 /1 反而是错的），只有 kW×min 才必须带 60。
  ④ 「**大小写不归一**」——`T` 是时段总数、`t` 是时段序号，`K` 是类别数、
     `k` 是类别序号，数学记号里大小写有意义，归一化会把这对标准约定判成"两种记号"。

`strictness=strict` 就是售前口径：**必须有符号说明行**（或正文里有带定义提示词的
定义句）。专利那份的 loose 口径判的是"语义核在正文任意处出现过"，对围栏体例太松。

用法:
    python3 lib/scripts/check_formula_sanity.py [草稿/0X.md ...]
退出码: 0 通过 / 1 仅提示级 / 2 有阻断级或执行错误
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT, project_dir  # noqa: E402
from formula_kit import corpus as FKC, protocol as FKP, sanity as FKS  # noqa: E402

PROTOCOL = FKP.THREE                     # 售前/投标协议：0 通过 / 1 提示 / 2 阻断或执行错误
STRICTNESS = FKS.STRICT                  # 售前口径：符号必须有说明行
BLOCKING = {k for k, v in FKS.LEVEL.items() if v == FKP.BLOCK}


class GateError(Exception):
    """闸自身的执行错误（清单缺失、清单解析失败）。按协议归一为 2。"""


# ── 库 API：保留旧签名，测试与别的脚本按它调 ────────────────────────────────
def build_corpus(files, units=None):
    """[路径] → Corpus。三种源码形态由共用模块的输入层统一抽。"""
    return FKC.build([Path(f) for f in files], units)


def findings(c, strictness: str = STRICTNESS, units=None) -> list:
    """Corpus → `sanity.Finding` 列表（带级别，供退出码映射用）。"""
    return FKS.check(c, strictness, units)


def check(c, strictness: str = STRICTNESS, units=None) -> list:
    """Corpus → [(命中键, 文件, 行号, 说明)]。

    **四元组形态是旧接口**，`lib/tests/test_formula.py` 按它解包；判据搬进共用
    模块之后仍旧照原样透出，免得一次内部搬家把所有调用方都拖着改一遍。
    """
    return [(f.code, f.file, f.line, f.msg) for f in findings(c, strictness, units)]


def _manifest_rows() -> list:
    """闸清单的全部检查项行。

    **两处读，同一个真源**：`闸清单.json` 是正表；`闸清单.pending/*.json` 是尚未
    合并的新登记（合并台账的规矩：代理只写 pending，fable 验收后并入正表）。
    两处都读不是"两个源"，是同一份清单的两个生命周期阶段——不读 pending 的话，
    新闸的 `--hook` 会过滤出空集合，钩子于是对一份有阻断级命中的稿子静默返 0，
    等到合并那天才恢复；那正是"闸建了没入口"的翻版。pending 合并后目录清空，
    这条分支自动收敛回单表。
    """
    f = HARNESS_ROOT / "assets" / "contracts" / "闸清单.json"
    if not f.exists():
        raise GateError(f"闸清单缺失：{f}")
    try:
        rows = list(json.loads(f.read_text(encoding="utf-8"))["检查项"])
    except Exception as e:                       # noqa: BLE001
        raise GateError(f"闸清单.json 解析失败：{e}") from e
    pending = HARNESS_ROOT / "assets" / "contracts" / "闸清单.pending"
    if pending.is_dir():
        for g in sorted(pending.glob("*.json")):
            try:
                d = json.loads(g.read_text(encoding="utf-8"))
            except Exception as e:               # noqa: BLE001
                raise GateError(f"{g.name} 解析失败：{e}") from e
            # 顶层可以是 {检查项: [...]}，也可以是裸列表（历史上两种都出现过）
            items = (d.get("检查项", []) if isinstance(d, dict)
                     else d if isinstance(d, list) else [])
            rows += [r for r in items if isinstance(r, dict)]
    return rows


def hook_keys(program: str = "check_formula_sanity") -> set:
    """清单里标了 进hook 的命中键。判据只有一份，清单是唯一真源。

    `check_formula_syntax` / `check_numeric_consistency` 两个薄包装也调它——
    读清单这件事只有这一处实现，免得三个闸各写一份过滤逻辑再各自漂移。
    """
    return {r["命中键"] for r in _manifest_rows()
            if r.get("程序") == program and r.get("进hook")}


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    files = [Path(a) for a in args] or sorted(project_dir("草稿").glob("*.md"))
    files = [f for f in files if f.exists() and not f.name.startswith("_")]
    if not files:
        print("⚠️  没有找到草稿 md")
        return 0

    c = build_corpus(files)
    hits = findings(c)
    # --hook：只留清单里标了 进hook 的判据。
    # 钩子**只消费退出码**，不解析人类可读输出——旧实现按 stdout 是否含
    # "symbol_undefined" 判断，两头都错：围栏未闭合这类执行错误返 2 但不含该串，
    # 钩子会静默放行；文件名里恰好含该串又会误阻断。
    if "--hook" in sys.argv:
        only = hook_keys()
        hits = [h for h in hits if h.code in only]

    print(f"\n🧮 公式健全性闸（{len(c.display())} 个公式 / {len(c.files)} 个文件）")
    print("─" * 62)
    if not hits:
        print("✅ 七类失效模式均未命中")
        return 0

    by: dict[str, list] = {}
    for f in hits:
        by.setdefault(f.code, []).append(f)
    n_block = sum(1 for f in hits if f.level == FKP.BLOCK)
    for code, arr in by.items():
        print(f"\n  [{arr[0].level}·{code}] {len(arr)} 处")
        for f in arr[:5]:
            where = f"{f.file}:{f.line}　" if f.file else ""
            print(f"     · {where}{f.msg}")
        if len(arr) > 5:
            print(f"     · …另 {len(arr) - 5} 处")

    print("\n" + "─" * 62)
    print(f"{'❌' if n_block else '⚠️ '} 合计 {len(hits)} 处"
          f"（阻断 {n_block}、提示 {len(hits) - n_block}）。"
          "改法见 assets/contracts/块级要素契约.md 的公式五条硬规矩。")
    return FKP.exit_code(hits, PROTOCOL)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ check_formula_sanity 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
