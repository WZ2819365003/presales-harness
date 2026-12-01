#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""案例参照闸——让「编制大纲前检索案例库」真正有入口，并把「外部参考件」纳入防火墙。

为什么需要它：方案总纲里写了「编制大纲前检索案例库」，但那是提示不是闸。
按本 Harness 反复踩过的教训——**没入口的机制等于没建**：引擎没 CLI 就被临时
脚本绕开，钩子只扫草稿就被旁路 docx 绕开。案例库同理，光有库没人查等于没有。

本闸不猜「有没有参照」，而是**强制做出一次决定并留痕**：
案例库里存在同类型或同标签的案例时，项目配置必须登记 `参照案例`——
参照哪个、参照了什么；确实不参照也要写明理由。写「不参照」是合法结果，
写不出来才是问题。

匹配口径：案例类型相同，或标签有交集。

**外部参考件（2026-09 补）**：案例库只收纳「入库」案例，但实战里作者经常
拿一份没入库的外部文件（客户给的同类项目建议书、竞品方案）当格式参照物。
这类文件此前完全在防火墙之外——闸不知道有这么个东西，它的客户名称、
投资额、政策事实有没有漏进本项目，没有任何机器检查。本闸补上两件事：

  1. 项目配置里的 `外部参考件` 必须登记齐 `文件`（相对项目根、须存在）、
     `参照`、`说明`三项——跟 `参照案例` 一样，「写清楚参照什么」是强制项。
     缺项或文件不存在属登记不全，阻断。
  2. 对每个外部参考件抽全文候选（政策文件名/机构名/引用语气数值——
     复用 `check_fact_safety` 的三个正则，不重开一份判据），
     再看这些候选串归一化后是否逐字出现在当前项目的草稿里——命中即提示，
     除非该候选串已经在 `数据来源.json` 里以「外部事实」或「客户输入」
     类别登记过（说明是本项目自己核实过的同一公开事实，不是抄参考件）。

用法:
    python3 lib/scripts/check_case_reference.py
    python3 lib/scripts/check_case_reference.py --project projects/<项目目录>
退出码: 0 通过 / 1 提示级命中（同类案例未登记参照 / 外部参考件事实疑似泄入）
        / 2 阻断级命中（案例参照登记有误 / 外部参考件登记不全）或执行错误
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import mdblocks  # noqa: E402
import check_fact_safety as FS  # noqa: E402 —— 复用其三个候选正则与 _norm，不复制一份
import _docx_text as DT  # noqa: E402
import project_config as PC  # noqa: E402 —— 母本/extends 合并视图
from _paths import HARNESS_ROOT, DATA_ROOT, project_dir  # noqa: E402

INDEX = HARNESS_ROOT / "assets" / "案例资源库" / "index.json"
REUSABLE = ("章节结构", "表格列式", "图表范式", "写作画像", "颗粒度选型", "原文组织方式")
FORBIDDEN = ("客户名称", "规模", "价格", "投资收益", "政策事实")

# 外部参考件登记必须齐的三项——跟「参照案例」的「写清楚参照什么」同一 doctrine。
EXTERNAL_REQUIRED = ("文件", "参照", "说明")
# 数据来源.json 里能豁免「外部参考件事实疑似泄入」提示的类别：
# 说明作者已就同一事实自行核实登记，不是照抄参考件。
EXEMPT_CATEGORIES = ("外部事实", "客户输入")


class ConfigError(Exception):
    """配置文件存在但读不动。按闸协议属执行错误，返 2，不能当成"提示"。"""


def _load(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise ConfigError(f"{path.name} 解析失败：{e}") from e


# ─── --project 支持：不依赖 .current_project，测试可各建 tmp 项目独立跑 ──────
def _project_override() -> Path | None:
    argv = sys.argv[1:]
    if "--project" in argv:
        i = argv.index("--project")
        if i + 1 < len(argv):
            return Path(argv[i + 1]).resolve()
    return None


_PROJECT_ROOT = _project_override()
# 与 _paths._DIR_ALIASES 同口径的最小子集：只有这两个目录会被本闸用到。
_DIR_ALIASES = {"配置": ("配置", "config"), "草稿": ("草稿",)}


def _root() -> Path:
    return _PROJECT_ROOT if _PROJECT_ROOT is not None else DATA_ROOT


def _proj_dir(kind: str) -> Path:
    if _PROJECT_ROOT is None:
        return project_dir(kind)
    for n in _DIR_ALIASES.get(kind, (kind,)):
        p = _PROJECT_ROOT / n
        if p.is_dir():
            return p
    return _PROJECT_ROOT / _DIR_ALIASES.get(kind, (kind,))[0]


# ─── 外部参考件：登记完整性 + 事实防火墙 ─────────────────────────────────────
def _docx_candidates(path: Path) -> list[tuple[str, str]]:
    """抽取 docx 全文里的候选串，判据与 check_fact_safety.candidates() 完全一致
    （政策文件名 / 机构名 / 引用语气数值），只是输入源从 md 块换成 docx 段落。"""
    xml = DT.document_xml(path)
    out: list[tuple[str, str]] = []
    for _level, text in DT.paragraphs(xml):
        for m in FS.DOC.finditer(text):
            out.append(("政策文件", m.group(0)))
        for m in FS.ORG.finditer(text):
            if m.group(0) in FS.GENERIC:
                continue
            out.append(("机构名称", m.group(0)))
        for m in FS.QUOTED.finditer(text):
            out.append(("引用数据", m.group(0)))
    return out


def _registered_exempt_norms() -> list["FS.Matcher"]:
    """本项目已登记的「外部事实」「客户输入」——用 check_fact_safety 的**同一套匹配器**判。

    C4（2026-09-07）后登记项可以是 模式/别名/规范文本 三种写法，且外部事实多半住在
    `assets/事实库/` 由 `引用` 并入；自己再读一份登记表只比规范文本的字面串，
    登记一改成模式就少认（实测：外部事实迁进共享库后本闸误报 2 处「疑似泄入」）。
    派生件继承（C2）在 FS.load_registry 里已经做了，这里不再重复读合并视图。
    """
    if not (_proj_dir("配置") / "数据来源.json").exists():
        return []
    try:
        return FS.load_matchers(_root(), EXEMPT_CATEGORIES)
    except Exception as e:                       # noqa: BLE001
        raise ConfigError(f"数据来源.json 读取失败：{e}") from e


def _draft_blocks(files: list[Path]):
    for f in files:
        for b in mdblocks.parse(f):
            if b.kind not in ("正文", "列表", "表格"):
                continue
            yield f, b


def check_external_references(cfg: dict) -> int:
    """返回本子检查的级别：0 通过 / 1 提示 / 2 阻断。"""
    # 派生件继承（C2）：`外部参考件` 支持 {"extends": "母本", "增量": [...]}，此处读合并视图。
    refs = PC.load_merged("外部参考件", root=_root()) or []
    print("\n📎 外部参考件")
    print("─" * 56)
    if not refs:
        print("  ℹ️  未登记外部参考件，跳过")
        return 0

    root = _root()
    bad: list[str] = []
    for i, item in enumerate(refs):
        missing = [k for k in EXTERNAL_REQUIRED if not item.get(k)]
        file_rel = item.get("文件")
        file_exists = bool(file_rel) and (root / file_rel).exists()
        if missing:
            bad.append(f"外部参考件[{i}] 缺字段：{'、'.join(missing)}")
        elif not file_exists:
            bad.append(f"外部参考件[{i}] 文件不存在：{file_rel}")

    if bad:
        print("  ❌ 外部参考件登记不全：")
        for b in bad:
            print(f"       · {b}")
        print("\n  请在 配置/项目配置.json 的『外部参考件』每项补齐 文件/参照/说明三项，"
              "『文件』须是相对项目根、真实存在的路径。")
        return 2

    exempt = _registered_exempt_norms()
    draft_files = sorted(f for f in _proj_dir("草稿").glob("*.md")
                         if not f.name.startswith("_"))

    leaks: list[str] = []
    for item in refs:
        ref_path = root / item["文件"]
        try:
            cands = _docx_candidates(ref_path)
        except Exception as e:                    # noqa: BLE001
            raise ConfigError(f"外部参考件读取失败：{item['文件']}：{e}") from e

        seen: set[str] = set()
        for _kind, txt in cands:
            norm = FS._norm(txt)
            if not norm or norm in seen:
                continue
            seen.add(norm)
            if FS.is_registered(txt, exempt) is not None:
                continue
            for f, b in _draft_blocks(draft_files):
                text = b.text or " ".join(b.raw)
                if norm in FS._norm(text):
                    leaks.append(f"{item['文件']} / {txt} / {f.name}:{b.line}")

    if leaks:
        print(f"  ⚠️  外部参考件事实疑似泄入 {len(leaks)} 处：")
        for l in leaks[:20]:
            print(f"       · {l}")
        if len(leaks) > 20:
            print(f"       · …另 {len(leaks) - 20} 处")
        print("\n  以上候选串来自外部参考件本身的政策文件名/机构名/引用语气数值，"
              "又逐字出现在当前草稿里。确属本项目自行核实的同一公开事实，"
              "请登记进 配置/数据来源.json（类别「外部事实」或「客户输入」）后放行；"
              "否则应删除或改写为本项目自己的表述。")
        return 1

    print(f"  ✅ 已登记 {len(refs)} 项，全部齐备；未发现事实疑似泄入")
    return 0


# ─── 案例库参照（原有逻辑，行为不变） ───────────────────────────────────────
def check_registered_cases(cases: list, cfg: dict) -> int:
    kind = cfg.get("报告类型") or cfg.get("行业") or ""
    tags = set(cfg.get("案例标签", []))
    # 匹配：类型相同，或标签有交集
    matched = [c for c in cases
               if (kind and c.get("case_type") == kind) or (tags & set(c.get("tags", [])))]

    # 派生件继承（C2）：同上，`参照案例` 也读合并视图，判据不变。
    ref = PC.load_merged("参照案例", root=_root())
    print(f"\n📚 案例资源库 {len(cases)} 个案例，与本项目同类 {len(matched)} 个")
    print("─" * 56)

    if not ref:
        if not matched:
            print("  ℹ️  库中无同类案例，无需参照登记")
            print(f"     （本项目类型「{kind or '未登记'}」，标签 {sorted(tags) or '无'}）")
            return 0
        print(f"  ⚠️  存在 {len(matched)} 个同类案例，但项目配置未登记『参照案例』：")
        for c in matched:
            print(f"       · {c['case_id']}（{c['case_type']}，"
                  f"{c['headings']} 标题 / {c['tables']} 表 / {c['figures']} 图）")
        print("\n  请在 配置/项目配置.json 增加：")
        print('    "参照案例": [{"case_id": "…", "参照": ["章节结构","写作画像"], "说明": "…"}]')
        print("  确实不参照也要登记，写明理由——写「不参照」是合法结果，写不出来才是问题。")
        return 1

    # 已登记：校验红线
    entries = ref if isinstance(ref, list) else [ref]
    known = {c["case_id"] for c in cases}
    bad = []
    for e in entries:
        cid = e.get("case_id")
        if cid and cid not in known and cid != "不参照":
            bad.append(f"登记的案例 {cid} 不在库中")
        for item in e.get("参照", []):
            if item in FORBIDDEN:
                bad.append(f"『{item}』属禁止跨项目复用项——客户名称、规模、价格、"
                           f"投资收益、政策事实一律不得复用")
            elif item not in REUSABLE:
                bad.append(f"『{item}』不在可复用清单内（{'、'.join(REUSABLE)}）")

    for e in entries:
        cid = e.get("case_id", "?")
        items = "、".join(e.get("参照", [])) or "—"
        print(f"  ✅ 参照 {cid}：{items}")
        if e.get("说明"):
            print(f"       {e['说明']}")
    for b in bad:
        print(f"  ❌ {b}")
    print()
    if bad:
        print("案例参照登记有误。")
        # 未知 case_id 与禁止复用项属事实防火墙红线，按闸协议是阻断级；
        # 只有"同类案例存在但未登记"才是提示级。
        return 2
    print("✅ 案例参照登记通过。")
    return 0


def main() -> int:
    cfg_path = _proj_dir("配置") / "项目配置.json"
    cfg = _load(cfg_path)
    if not cfg:
        print(f"❌ 项目配置不存在：{cfg_path}")
        return 2

    # 外部参考件与案例库参照相互独立——库尚未建立时前者仍要跑。
    rc_ext = check_external_references(cfg)

    if not INDEX.exists():
        print("\nℹ️  案例资源库尚未建立，跳过案例参照检查")
        rc_case = 0
    else:
        cases = _load(INDEX).get("cases", [])
        rc_case = check_registered_cases(cases, cfg)

    rc = max(rc_ext, rc_case)
    print()
    if rc == 2:
        print("❌ 案例参照闸未通过（阻断）。")
    elif rc == 1:
        print("⚠️  案例参照闸有提示级命中，可出件但建议先处理。")
    else:
        print("✅ 案例参照闸通过。")
    return rc


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ConfigError as e:
        print(f"❌ {e}")
        sys.exit(2)
    except mdblocks.MdError as e:
        print(f"❌ {e}")
        sys.exit(2)
    except Exception as e:                       # noqa: BLE001
        # 闸协议：未捕获异常必须归一为 2。Python 默认返 1，会被聚合器读成"提示"。
        print(f"❌ 案例参照闸执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
