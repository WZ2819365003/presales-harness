#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测算章形态闸——按骨架契约校验源 markdown。

只管可机器判定的结构项。写法质量（解释段是否讲成因、弱环节是否充分披露）
属人工评审，见契约里的「人工评审项」与 spec §1.9 验收矩阵。

层识别靠标题文本匹配别名表，**不靠序号**——序号取决于摘要是否单列为一章，
旧 spec 称测算章为第 5 章、本项目为第 6 章，锚定序号必然脆。

用法:
    python3 lib/scripts/check_chapter_shape.py <测算章.md>
退出码: 0 通过 / 1 有 WARN / 2 有 ERROR
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT  # noqa: E402

CONTRACT = HARNESS_ROOT / "assets" / "contracts" / "测算章骨架.json"
BACKREF = ("见表", "取表", "取自", "见式", "按表", "计算结果", "见第", "详见")


def parse_blocks(lines: list[str]) -> list[dict]:
    """把 markdown 切成块序列：heading / table / formula / para。"""
    blocks, i = [], 0
    while i < len(lines):
        ln = lines[i]
        if ln.startswith("#"):
            lv = len(ln) - len(ln.lstrip("#"))
            blocks.append({"t": "h", "lv": lv, "x": ln.lstrip("# ").strip(), "i": i})
            i += 1
        elif ln.startswith("```formula"):
            numbered = bool(re.match(r"^```formula\s+\S", ln))
            j = i + 1
            while j < len(lines) and not lines[j].startswith("```"):
                j += 1
            blocks.append({"t": "f", "numbered": numbered, "i": i})
            i = j + 1
        elif ln.startswith("|"):
            j = i
            while j < len(lines) and lines[j].startswith("|"):
                j += 1
            header = [c.strip() for c in lines[i].strip("|").split("|")]
            blocks.append({"t": "tbl", "header": header, "rows": j - i - 1, "i": i})
            i = j
        elif ln.strip() and not ln.startswith("["):
            blocks.append({"t": "p", "x": ln.strip(), "i": i})
            i += 1
        else:
            i += 1
    return blocks


def main() -> int:
    if len(sys.argv) < 2:
        print(__doc__.strip())
        return 2
    src = Path(sys.argv[1])
    if not src.exists():
        print(f"❌ 文件不存在: {src}")
        return 2
    spec = json.loads(CONTRACT.read_text(encoding="utf-8"))

    lines = src.read_text(encoding="utf-8").split("\n")
    blocks = parse_blocks(lines)
    heads = [b for b in blocks if b["t"] == "h"]
    errs: list[str] = []
    warns: list[str] = []

    # ── 层识别与必选层齐备 ─────────────────────────────
    found: dict[int, dict] = {}
    for layer in spec["层"]:
        for h in heads:
            if any(a in h["x"] for a in layer["标题别名"]):
                found.setdefault(layer["层"], {"layer": layer, "head": h})
                break
    for layer in spec["层"]:
        if layer["必选"] and layer["层"] not in found:
            errs.append(f"缺必选层 {layer['层']}「{layer['名称']}」"
                        f"（可用标题：{'、'.join(layer['标题别名'][:2])}…）")

    # ── 层内表格校验 ───────────────────────────────────
    order = sorted(found.values(), key=lambda v: v["head"]["i"])
    for k, item in enumerate(order):
        layer, head = item["layer"], item["head"]
        end = order[k + 1]["head"]["i"] if k + 1 < len(order) else len(lines)
        inner = [b for b in blocks if head["i"] < b["i"] < end]
        tables = [b for b in inner if b["t"] == "tbl"]
        if len(tables) < layer["最少表数"]:
            errs.append(f"层 {layer['层']}「{layer['名称']}」表数 {len(tables)} < 要求 {layer['最少表数']}")
        if layer["必备表头"]:
            allhdr = " ".join(" ".join(t["header"]) for t in tables)
            if not any(kw in allhdr for kw in layer["必备表头"]):
                errs.append(f"层 {layer['层']}「{layer['名称']}」表缺必备列："
                            f"须含 {' 或 '.join(layer['必备表头'])}")
        # 层 3 过程表须逐行展开
        if layer["层"] == 3 and tables and tables[0]["rows"] < 5:
            errs.append(f"层 3 过程表仅 {tables[0]['rows']} 行——每步运算须单独成行，不得压缩连乘")

    # ── 全章：公式配对 ─────────────────────────────────
    fs = [b for b in blocks if b["t"] == "f"]
    n_num = sum(1 for b in fs if b["numbered"])
    n_sub = sum(1 for b in fs if not b["numbered"])
    if n_num != n_sub:
        errs.append(f"公式未配对：带式号 {n_num} 个、代入式 {n_sub} 个，须相等")

    # ── 全章：表前引出句 / 表后解释段 ──────────────────
    for k, b in enumerate(blocks):
        if b["t"] != "tbl":
            continue
        prev = [x for x in blocks[:k] if x["t"] in ("p", "h")]
        nxt = [x for x in blocks[k + 1:] if x["t"] in ("p", "h")]
        if not prev or prev[-1]["t"] != "p":
            warns.append(f"第 {b['i']+1} 行的表缺引出句（表前应有正文段）")
        if not nxt or nxt[0]["t"] != "p":
            warns.append(f"第 {b['i']+1} 行的表缺解释段（表后应有正文段）")

    # ── 全章：跨节回指 ─────────────────────────────────
    text = "\n".join(lines)
    if not any(k in text for k in BACKREF):
        warns.append("全章无跨节回指串（见表／取自／计算结果…）——链式推进要求下游显式指回上游")

    # ── 输出 ───────────────────────────────────────────
    print(f"\n📄 {src.name}")
    print("─" * 56)
    print(f"  识别到层：{'、'.join(str(v['layer']['层']) for v in order)}"
          f"　公式 {n_num} 组配对　表 {sum(1 for b in blocks if b['t']=='tbl')} 张")
    for e in errs:
        print(f"  ❌ {e}")
    for w in warns[:8]:
        print(f"  ⚠️  {w}")
    if len(warns) > 8:
        print(f"  ⚠️  （另有 {len(warns)-8} 项 WARN 省略）")
    print()
    if errs:
        print(f"形态闸：{len(errs)} 项 ERROR，{len(warns)} 项 WARN。")
        return 2
    if warns:
        print(f"形态闸：{len(warns)} 项 WARN，无 ERROR。")
        return 1
    print("✅ 形态闸通过：必选层齐备、表列合规、公式配对。")
    print("   写法质量（解释段讲成因、弱环节披露）属人工评审项，见契约。")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议（assets/contracts/闸协议.md）：未捕获异常必须归一为 2。
        # Python 未捕获异常本身返 1，会被聚合器读成"提示"——配置损坏、文件读不动
        # 这类执行错误于是静默降级成 WARN，闸看着绿其实根本没跑完。
        print(f"❌ {Path(__file__).stem} 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
