#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""公式语法闸：查 LaTeX 本身完不完整。**薄包装，判据在共用模块。**

与公式健全性闸的分工（两道闸不重叠，各查一层）：

  check_formula_sanity   **内容层**——量纲不可乘、符号未定义、一符两定义。
                         它假定 LaTeX 本身是完整的。
  本闸                   **语法层**——命令残不残缺、环境闭没闭合、分支覆不覆盖。

共用模块的 syntax 还能把 sanity 的两类委托进来一并报，本包装**关掉了委托**：
两道闸各自登记在闸清单里，委托会让同一处问题被两个闸各报一次、各自阻断一次，
而清单里的命中键归属也会打架。判据不重复实现，报也不重复报。

## 三类命中键（与 assets/contracts/闸清单.pending/FK.json 的 FX-001~003 逐字对应）

  latex_syntax      环境配对、\\left/\\right 与 \\lvert/\\rvert 配对、花括号平衡、
                    控制字符残骸、裸命令残骸、\\operatorname 格式        （阻断，进hook）
  piecewise_logic   \\begin{cases} 分支是否覆盖全部情况、条件是否重复、有无兜底分支（提示）
  unknown_command   公式里出现渲染器不认的 \\命令（清单由 formula.js 导出；
                    清单缺失则整条判据跳过——宁可不判，也不因清单没同步而批量误报）（提示）

## 为什么这道闸要挂在钩子上

语法残骸这类错在出件时才查太晚：生图与装配都会拿着坏公式先跑一轮，等终审发现，
九张图与一份 docx 已经白出。根因是**写入路径吃掉了反斜杠**——Python 非 raw 字符串
把 `\\begin{cases}` 变成 `\\x08egin{cases}`（`\\b` = 退格）、`\\varnothing` 变成
`\\x0barnothing`（`\\v` = 垂直制表）。控制字符不可见，一路带到 Word 被吞掉，
就成了肉眼可见的 `begincases`；用户在交付的十份稿里逐一手改过这类残骸。

因为 `\\b \\v \\a \\f \\n \\r \\t` 到控制字符的映射是**双射**，这一类残骸的修复
可证明唯一，故 `--fix` 只修它们，一律不碰技术含义：\\left/\\right 不配对（补在哪端
有歧义）、分段函数缺分支（补「否则」会改变数学含义）、符号与量纲的一切问题，
都只报告不改。改盘前自动留 `.bak`。

用法:
    python3 lib/scripts/check_formula_syntax.py [草稿/0X.md ...] [--fix]
退出码: 0 通过 / 1 仅提示级 / 2 有阻断级或执行错误
"""
from __future__ import annotations

import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import project_dir  # noqa: E402
from check_formula_sanity import hook_keys  # noqa: E402 —— 读清单只有这一处实现
from formula_kit import corpus as FKC, protocol as FKP, syntax as FKX  # noqa: E402

PROTOCOL = FKP.THREE
# 委托关掉：符号一致性与量纲归 check_formula_sanity，两道闸不重复报（见模块头）
DELEGATE = False


def has_formula(path: Path) -> bool:
    """这份文件里有没有公式。只对含公式的文件跑——绝大多数章节没有公式，跑了纯属浪费。

    三种源码形态都要认，少认一种就是对那一类稿子静默不查：
    围栏 ```formula、单行标记 [FORMULA:、行内 $…$。

    `hook_formula` 与 `hook_bash_draft_guard` 的"要不要跑公式闸"也调它——
    这个前置判断只有一处实现，免得钩子认三种形态而闸认两种（或反过来）。
    """
    try:
        t = path.read_text(encoding="utf-8")
    except Exception:                            # noqa: BLE001
        return False
    low = t.lower()
    if "```formula" in low or "[formula:" in low or "[formula：" in low:
        return True
    return "$" in t and t.count("$") >= 2


def collect(files: list) -> list:
    """按上面的口径筛出真正含公式的文件。"""
    return [f for f in files if f.exists() and not f.name.startswith("_")
            and has_formula(f)]


def analyze(files: list, commands=None) -> tuple:
    """(findings, corpus)。commands=None 时由共用模块找同目录的命令清单。"""
    cmds = FKX.load_commands() if commands is None else commands
    c = FKC.build(files)
    return FKX.check(c, cmds, DELEGATE), c


def main() -> int:
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    raw = [Path(a) for a in args] or sorted(project_dir("草稿").glob("*.md"))
    files = collect(raw)
    if not files:
        print("⚠️  没有找到含公式的草稿 md（三种形态：```formula 围栏 / [FORMULA:] / 行内 $…$）")
        return 0

    hits, c = analyze(files)

    if "--fix" in sys.argv:
        total = 0
        # 修完必须**重新抽一遍**再判：按"原命中减去可修项"估算会漏掉修复顺带暴露
        # 出来的新问题——`\x08egin{cases}` 还原成 `\begin{cases}` 之后，"环境未闭合"
        # 才第一次看得见，而它同样是可自动修复的。故循环到不动点（最多三轮，
        # 防判据互相拉扯时死循环）。.bak 只留第一轮那份：那才是用户手上的原件。
        for _ in range(3):
            n = 0
            for p in files:
                todo = [f for f in hits if f.auto_fixable and f.file == p.name]
                if not todo:
                    continue
                bak = Path(str(p) + ".bak")
                if not bak.exists():
                    shutil.copy2(str(p), str(bak))
                n += FKX.fix(p, todo)
            if not n:
                break
            total += n
            hits, c = analyze(files)
        if total:
            print(f"🔧 已自动修复 {total} 处语法残骸（原件留在同名 .bak）")

    if "--hook" in sys.argv:
        only = hook_keys("check_formula_syntax")
        hits = [h for h in hits if h.code in only]

    print(f"\n🧾 公式语法闸（{len(c.formulas)} 个公式 / {len(files)} 个含公式文件）")
    print("─" * 62)
    if not hits:
        print("✅ 三类语法问题均未命中：命令完整、环境闭合、分支覆盖")
        return 0

    by: dict[str, list] = {}
    for f in hits:
        by.setdefault(f.code, []).append(f)
    n_block = sum(1 for f in hits if f.level == FKP.BLOCK)
    n_auto = sum(1 for f in hits if f.auto_fixable)
    for code, arr in by.items():
        print(f"\n  [{arr[0].level}·{code}] {len(arr)} 处")
        for f in arr[:5]:
            where = f"{f.file}:{f.line}　" if f.file else ""
            fixable = "（可自动修复）" if f.auto_fixable else ""
            print(f"     · {where}{f.msg}{fixable}")
            if f.suggestion:
                print(f"       修正建议：{f.suggestion}")
        if len(arr) > 5:
            print(f"     · …另 {len(arr) - 5} 处")

    print("\n" + "─" * 62)
    print(f"{'❌' if n_block else '⚠️ '} 合计 {len(hits)} 处"
          f"（阻断 {n_block}、提示 {len(hits) - n_block}）。")
    if n_auto and "--fix" not in sys.argv:
        print(f"   其中 {n_auto} 处是语法残骸，可加 --fix 自动修复；其余涉及技术含义，须人工确认。")
    return FKP.exit_code(hits, PROTOCOL)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ check_formula_syntax 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
