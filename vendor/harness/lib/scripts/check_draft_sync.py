#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""草稿与交付件同步闸。

问题实例：用户在拼装好的 docx 里删掉了「敏感性分析与情景测算」整节，但草稿仍留着。
若不发现，下次按草稿重跑会把用户删掉的内容原样生回来——草稿就此失去真源地位。

本闸比对草稿的节标题集合与最新交付件的节标题集合，任一侧独有即报出。
交付件是派生物，出现分歧时**应回写草稿**，而不是接受两份并存。

用法:
    python3 lib/scripts/check_draft_sync.py                    # 自动取草稿目录与输出目录
    python3 lib/scripts/check_draft_sync.py <草稿目录> <docx>
退出码: 0 通过 / 2 有分歧或草稿含一级标题

实测教训（2026-09-07 某临港园区物流园区能源项目）：草稿写了 `# 章标题`（一级标题）。
章标题本应只由 `项目配置.json` 的 `章节.标题` 派生——但 `generate_docx.js` 的标题解析
把 `hashes <= 2` 一并当 `##` 处理（见该文件 ~565 行），于是 `# 项目概述` 被当成
`## 项目概述` 渲染成一个 Heading2 节，与章标题（Heading1，配置派生）重复。
draft_titles() 只收 `##` 起的行，这类 `#` 行不计入草稿侧计数，于是比对时只在
「仅交付件有」一侧多出这些标题，被旧版闸文案误判成「用户手工新增，须回写草稿」。
本版加两处修复：① 落盘前静态预检草稿是否含 `#` 一级标题，直接阻断并指出行号；
② 差异归因时，若「仅交付件有」的标题命中 `项目配置.json` 的章标题集合，
改用「即各章标题，多半是草稿含一级标题或生成器重复渲染」的措辞，
只有不属于章标题的多余节才继续说「用户手工新增」。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _docx_text import document_xml, headings  # noqa: E402
from _paths import project_dir  # noqa: E402
import project_config as PC  # noqa: E402 —— 派生件继承状态（C2）

NUM_PREFIX = re.compile(r"^[\d.]+\s*")
CH_PREFIX = re.compile(r"^[一二三四五六七八九十]+、\s*")
H1_RE = re.compile(r"^#\s")  # 行首单个 #，非 ##（章标题由配置派生，草稿不得自写）


def norm(t: str) -> str:
    """归一化标题：去编号、去空白。docx 里编号是渲染加的，草稿里没有。"""
    t = NUM_PREFIX.sub("", CH_PREFIX.sub("", t.strip()))
    return re.sub(r"\s+", "", t)


def draft_titles(draft_dir: Path) -> dict[str, str]:
    """草稿的 ## / ### 标题 → {归一化: 出处}"""
    out: dict[str, str] = {}
    for md in sorted(draft_dir.glob("*.md")):
        if md.name.startswith("_"):
            continue
        for ln in md.read_text(encoding="utf-8").split("\n"):
            if ln.startswith("##"):
                out.setdefault(norm(ln.lstrip("# ")), md.name)
    return out


def docx_titles(path: Path) -> dict[str, str]:
    return {norm(t): path.name for lv, t in headings(document_xml(path)) if lv >= 2}


def find_h1_lines(draft_dir: Path) -> list[tuple[str, int, str]]:
    """静态预检：草稿含行首 `# ` 一级标题（非 `##`）。返回 [(文件名, 行号, 行内容)]。

    章标题只应由 项目配置.json 的 章节.标题 派生；generate_docx.js 把 `hashes <= 2`
    一并当二级标题渲染（见该文件 formatChapterHeading 附近的 parseMd），
    草稿里出现的 `#` 一级标题会被渲染成重复的 Heading2 节，而不是被拒绝或忽略。
    """
    hits: list[tuple[str, int, str]] = []
    for md in sorted(draft_dir.glob("*.md")):
        if md.name.startswith("_"):
            continue
        for i, ln in enumerate(md.read_text(encoding="utf-8").split("\n"), start=1):
            if H1_RE.match(ln) and not ln.startswith("##"):
                hits.append((md.name, i, ln.strip()))
    return hits


def chapter_titles(project_root: Path) -> set[str]:
    """项目配置.json 的 章节[*].标题（归一化）集合。

    用于差异归因：docx 里「仅交付件有」的多余标题，若命中这个集合，
    说明它们就是各章标题本身（重复渲染），不是用户手工新增的节。
    配置缺失/解析失败时返回空集，不影响其余判断（归因退化为旧版文案）。
    """
    for name in ("配置", "config"):
        cfg = project_root / name / "项目配置.json"
        if cfg.exists():
            try:
                data = json.loads(cfg.read_text(encoding="utf-8"))
            except Exception:
                return set()
            chs = data.get("章节") or {}
            vals = chs.values() if isinstance(chs, dict) else chs
            return {norm(c["标题"]) for c in vals if isinstance(c, dict) and c.get("标题")}
    return set()


def report_inheritance(project_root: Path) -> bool:
    """派生件继承的新鲜度提示（C2）。返回 True 表示有「母本已更新」的命中。

    为什么放在同步闸里：本闸管的就是「谁是当前版本」——草稿与交付件不同步是一种，
    **母本改了数字而派生件还挂着旧的合并视图**是另一种，症状一样（两份件各说各话），
    发现时机也一样（出件前）。不为它另开一个闸，是本 harness 的既定口径：
    能并进既有单一真源就并（见 CLAUDE.md）。

    提示级，不阻断：mtime 判据会有假阳性（母本重新保存一次就会报），
    按闸协议第三节的五因子，误报成本低但机械可判性不足，只能是提示。
    """
    st = PC.inheritance_status(project_root)
    if not st:
        return False
    print(f"\n🧬 派生件继承 {len(st)} 项")
    print("─" * 56)
    stale = [s for s in st if s["过期"]]
    for item in st:
        mark = "⚠️" if item["过期"] else "✅"
        print(f"  {mark} {item['继承项']}　← 母本 {Path(item['母本']).name}")
    if stale:
        print(f"\n  ⚠️  母本已更新·派生件未同步（{len(stale)} 项）：")
        for item in stale:
            print(f"       · {item['继承项']}　依据：{item['依据']}")
        print("     母本改了数字或术语，派生件的合并视图还是旧的。核对后：")
        print("     确认无需跟改 → 在本件对应配置里把 `母本指纹` 更新为 "
              f"{stale[0]['母本指纹']}（该项的当前指纹）；")
        print("     需要跟改 → 改完本件增量后同样更新指纹。")
    return bool(stale)


def main() -> int:
    if len(sys.argv) >= 3:
        ddir, dx = Path(sys.argv[1]), Path(sys.argv[2])
    else:
        ddir = project_dir("草稿")
        cands = [p for p in project_dir("输出").glob("*.docx") if not p.name.startswith("~$")]
        if not cands:
            print("❌ 输出目录无 docx，无从比对")
            return 2
        dx = max(cands, key=lambda p: p.stat().st_mtime)

    # 派生件继承的新鲜度：先于比对打印，母本已更新时给提示级命中（C2）。
    inherit_stale = report_inheritance(ddir.parent)

    # 静态预检：先于一切比对——草稿含 `#` 一级标题就是错的，不必等到与交付件比对才发现。
    h1_hits = find_h1_lines(ddir)
    if h1_hits:
        print("\n❌ 草稿含一级标题·章标题由配置派生")
        for name, lineno, content in h1_hits:
            print(f"       {name}:{lineno}　{content}")
        print("     删掉这一行，章标题来自 项目配置.json 的 章节.标题；")
        print("     草稿只应从 `##` 起（见 assets/contracts/报告体契约.md）。")
        return 2

    d, x = draft_titles(ddir), docx_titles(dx)
    only_draft = sorted(set(d) - set(x))
    only_docx = sorted(set(x) - set(d))
    chap_titles = chapter_titles(ddir.parent)
    docx_extra_chapters = sorted(t for t in only_docx if t in chap_titles)
    docx_extra_other = sorted(t for t in only_docx if t not in chap_titles)

    print(f"\n📑 草稿 {ddir.name}/（{len(d)} 节）　vs　交付件 {dx.name}（{len(x)} 节）")
    print("─" * 56)
    if only_draft:
        print(f"  ❌ 仅草稿有、交付件无 {len(only_draft)} 节——用户可能已在交付件中删除：")
        for t in only_draft:
            print(f"       「{t}」　（{d[t]}）")
    if docx_extra_chapters:
        print(f"  ℹ️ 交付件多出的 {len(docx_extra_chapters)} 节即各章标题——"
              "多半是草稿含一级标题或生成器重复渲染，不是用户手工新增：")
        for t in docx_extra_chapters:
            print(f"       「{t}」")
    if docx_extra_other:
        print(f"  ❌ 仅交付件有、草稿无 {len(docx_extra_other)} 节——用户手工新增，须回写草稿：")
        for t in docx_extra_other:
            print(f"       「{t}」")
    print()
    if only_draft or only_docx:
        print("草稿是文本真源，交付件是派生物。出现分歧应以用户在交付件上的意图为准回写草稿，")
        print("否则下次重跑会覆盖用户的手工修改。")
        return 2
    # 只比节标题不够：实测（2026-08-19）第六章两个自然段在交付件里缺失而本闸全绿——
    # 节标题一个不少。成因是一次构建被覆盖守卫拒绝、而我只看了输出尾部没发现，
    # 交付件停留在旧版。逐段计数受引出句、公式符号行、图注口径影响过于脆弱，
    # 改为逐章抽样验在不在：每章取最后一个长段，其文本必须出现在交付件中。
    import zipfile as _zip
    from xml.etree import ElementTree as _ET
    _W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
    _flat = lambda t: re.sub(r"[\s*`]", "", t)

    doc_text = _flat("".join(
        "".join(x.text or "" for x in q.iter(_W + "t"))
        for q in _ET.fromstring(_zip.ZipFile(dx).read("word/document.xml")).iter(_W + "p")))

    stale = []
    for f in sorted(ddir.glob("*.md")):
        longs = [ln.strip() for ln in f.read_text(encoding="utf-8").splitlines()
                 if ln.strip() and not ln.strip().startswith(("#", "|", "[", "```", ">"))
                 and len(re.findall(r"[一-鿿]", ln)) >= 30]
        for probe in (longs[-1:] + longs[len(longs) // 2:len(longs) // 2 + 1]):
            if _flat(probe) not in doc_text:
                stale.append((f.name, probe[:34]))
                break
    if stale:
        print(f"\n  ❌ 交付件缺少草稿中的正文，{len(stale)} 章不同步：")
        for n, t in stale:
            print(f"       {n}　缺「{t}…」")
        print("     多半是构建被覆盖守卫拒绝而未察觉，交付件停留在旧版。")
        print("     处置：先跑 docx_to_md.py 回流确认无用户改动，再重建并确认输出 ✅。")
        return 2
    print("✅ 同步闸通过：节结构一致，逐章抽样正文均在交付件中。")
    # 继承过期是提示级：可出件，但母本与派生件已经各说各话，出件前应当核一遍。
    return 1 if inherit_stale else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议（assets/contracts/闸协议.md）：未捕获异常必须归一为 2。
        # Python 未捕获异常本身返 1，会被聚合器读成"提示"——配置损坏、文件读不动
        # 这类执行错误于是静默降级成 WARN，闸看着绿其实根本没跑完。
        print(f"❌ {Path(__file__).stem} 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
