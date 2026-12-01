#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""配图溯源闸：图里的字也是正文，必须跟着正文一起改。

## 为什么有这道闸

2026-09-12 某县项目实测。客户批注要求「不提超融合算力底座」「不体现与上一版的
差别」，正文照改了、闸也全绿，**五张图里仍然印着「超融合算力底座」「本方案较前序
材料的主要增量」「前序材料年节省 200 万元」**——出件给客户看的就是这几张图。

根因不是谁偷懒，是结构性的盲区：

* 图描述写在草稿的 `[IMAGE: 描述 | 图名]` 里，生成后 `gen_image --apply` 把它
  改写成 `[IMAGE_ASSET: 路径 | 图名]`，**描述本身从仓库里消失了**；
* 于是口语闸、事实闸、案例参照闸、报告体闸扫的都只是 md 里剩下的那行路径，
  图里那几十个字谁也扫不到；
* 正文改了图不改，没有任何一处会红。

`gen_image` 现在在回填时把描述记进 `素材库/AI生图/生成留痕.json`，本闸据此判三件事：

| 检查项 | 级别 | 判据 |
|---|---|---|
| 正文含禁用表述 | 阻断 | 草稿正文命中 `项目配置.json` 的 `禁用表述` |
| 配图含禁用表述 | 阻断 | 留痕描述命中同一份 `禁用表述` |
| 配图比草稿旧 | 提示 | 留痕记下的草稿指纹与当前草稿不符——正文改过，图未必还对 |
| 配图缺生成留痕 | 提示 | 有 `[IMAGE_ASSET:]` 但留痕里没有这张，描述已不可考 |

「禁用表述」缺省为空，不声明就只剩两条提示级判据，对存量项目零影响。
它是项目级而非全仓级的：哪些词不许出现在这份稿子里，只有这个项目的客户说了算。

**为什么正文也要查**：本闸最初只查图，当天就漏了第二遍——「算力底座」在前言与第三章的
正文里各留了一处，图全干净、正文没人管，又是出件后才发现。客户说「不许出现」指的是
整份稿子，判据就得覆盖整份稿子；只查一半的闸会给人"已经查过了"的错觉，比没有更糟。

退出码（见 assets/contracts/闸协议.md）：0 通过 / 1 提示 / 2 阻断。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import gen_image  # noqa: E402  草稿指纹的算法只此一份，别在闸里另写一遍
from _paths import project_dir  # noqa: E402

ASSET_RE = re.compile(r"\[IMAGE_ASSET:\s*([^\]|]+?)(?:\s*\|\s*([^\]]+))?\]")
# 图描述里有一种标准的否定写法——「图中不出现任何与上一版本的对比标注」。
# 这种句子是在**要求引擎别画**某样东西，它本身含有禁用词，却恰恰证明图里没有。
# 2026-09-19 实测：两张描述里写了这句的图被判成「图中出现『上一版』」，
# 而图本身干净。扫描前先把这类否定小句整段剔掉，再比对禁用词。
_NEG = re.compile(r"[^。；;，,]*?(?:不出现|不得出现|不标注|不显示|不写|禁止出现)[^。；;，,]*[。；;，,]?")
BLOCKING = {"配图含禁用表述", "正文含禁用表述"}


def _level(cat: str) -> str:
    return "阻断" if cat in BLOCKING else "提示"


def 禁用表述(root: Path) -> list[str]:
    """项目自己声明的「这份稿子里不许出现的说法」。缺省空。

    键名 `禁用表述`；`配图禁用表述` 是本闸只查图那一版留下的旧名，继续认。
    """
    for name in ("配置", "config"):
        p = root / name / "项目配置.json"
        if p.exists():
            try:
                cfg = json.loads(p.read_text(encoding="utf-8"))
            except Exception:
                return []
            v = cfg.get("禁用表述") or cfg.get("配图禁用表述") or []
            return [str(x) for x in v if str(x).strip()]
    return []


def 留痕(root: Path) -> dict:
    p = root / "素材库" / "AI生图" / "生成留痕.json"
    if not p.exists():
        return {}
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        return {}


def analyze(drafts: list[Path], root: Path) -> list[tuple[str, str, str]]:
    rec, bans = 留痕(root), 禁用表述(root)
    hits: list[tuple[str, str, str]] = []
    imgdir = root / "素材库" / "AI生图"
    for d in sorted(drafts):
        try:
            text = d.read_text(encoding="utf-8")
        except Exception:
            continue
        fp = gen_image.草稿指纹(text)
        for n, line in enumerate(text.splitlines(), 1):
            bad = [w for w in bans if w in line]
            if bad:
                hits.append(("正文含禁用表述", f"{d.name}:{n}",
                             f"「{'、'.join(bad)}」——项目已声明本稿不得出现"))
        for m in ASSET_RE.finditer(text):
            rel = m.group(1).strip()
            fname = Path(rel).name
            png = root / rel
            r = rec.get(fname)
            if r is None:
                hits.append(("配图缺生成留痕", f"{d.name}:{fname}",
                             "无从判断图里写了什么——重跑 gen_image --apply 补记，"
                             "或删图重生"))
                continue
            desc = _NEG.sub("", str(r.get("描述") or ""))
            bad = [w for w in bans if w in desc]
            if bad:
                hits.append(("配图含禁用表述", f"{d.name}:{fname}",
                             f"图中出现「{'、'.join(bad)}」——正文已删，图未重画"))
            # 用指纹而非 mtime：`gen_image --apply` 在生成之后才改写草稿，
            # 按 mtime 判的话每张刚出炉的图都会立刻被判成旧的。指纹里不计图标记本身。
            old = str(r.get("草稿指纹") or "")
            if old and old != fp:
                hits.append(("配图比草稿旧", f"{d.name}:{fname}",
                             "草稿在这张图之后改过，核对图里的数字与说法是否还成立"))
    return hits


def 确认(drafts: list[Path], root: Path, 名单: list[str]) -> int:
    """人工核对后刷新草稿指纹。

    提示级判据一旦长期挂着不清零，就跟没有一样——所以「核对完了」必须有个
    落得下去的动作，否则下一个人看到一屏黄字只会直接略过。
    """
    lp = root / "素材库" / "AI生图" / "生成留痕.json"
    rec = 留痕(root)
    if not rec:
        return 0
    n = 0
    for d in sorted(drafts):
        text = d.read_text(encoding="utf-8")
        fp = gen_image.草稿指纹(text)
        for m in ASSET_RE.finditer(text):
            fname = Path(m.group(1).strip()).name
            r = rec.get(fname)
            if r is None:
                continue
            if 名单 and not any(x in (fname, str(r.get("图名", ""))) for x in 名单):
                continue
            if r.get("草稿指纹") != fp:
                r["草稿指纹"] = fp
                r["确认时间"] = __import__("datetime").datetime.now().strftime(
                    "%Y-%m-%d %H:%M:%S")
                n += 1
    lp.write_text(json.dumps(rec, ensure_ascii=False, indent=1, sort_keys=True) + "\n",
                  encoding="utf-8")
    return n


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="配图溯源闸：图里的字跟着正文走")
    ap.add_argument("drafts", nargs="*", help="草稿 md；缺省取 草稿/*.md")
    ap.add_argument("--confirm", metavar="图名或文件名", nargs="*",
                    help="人工核对过「图还对」之后，把留痕里的草稿指纹刷到当前版本，"
                         "清掉 FV-002 提示。不给参数则确认全部。"
                         "**只清提示，不碰禁用表述那条阻断**——那条只能靠重画消除。")
    a = ap.parse_args(argv)

    root = project_dir("草稿").parent
    drafts = [Path(x) for x in a.drafts] or sorted(project_dir("草稿").glob("*.md"))
    drafts = [d for d in drafts if d.exists()]
    if not drafts:
        print("⚠️  没有找到草稿 md")
        return 0

    if a.confirm is not None:
        n = 确认(drafts, root, a.confirm)
        print(f"\n🖼  已确认 {n} 张图仍与当前草稿相符，指纹已刷新。")
        return 0

    hits = analyze(drafts, root)
    print("\n🖼  配图溯源闸（图里的字也是正文）")
    print("─" * 62)
    if not hits:
        print("✅ 配图与草稿同步，无禁用表述。")
        return 0

    by: dict[str, list] = {}
    for cat, where, why in hits:
        by.setdefault(cat, []).append((where, why))
    rc = 0
    for cat, rows in by.items():
        lv = _level(cat)
        rc = max(rc, 2 if lv == "阻断" else 1)
        print(f"   [{lv}·{cat}] {len(rows)} 处")
        for where, why in rows[:12]:
            print(f"      · {where}　{why}")
        if len(rows) > 12:
            print(f"      …… 另 {len(rows) - 12} 处")
    print("─" * 62)
    print(("❌" if rc == 2 else "⚠️ ") + f" 合计 {len(hits)} 处。"
          "重画的图走 gen_image：把 [IMAGE_ASSET:] 改回 [IMAGE: 描述 | 图名] 再 --go --apply。")
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except SystemExit:
        raise
    except Exception as e:                                   # 未知异常一律阻断
        print(f"❌ 配图溯源闸执行错误：{e}")
        sys.exit(2)
