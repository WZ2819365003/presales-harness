#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""开工预检：只读，不改任何文件。

为什么要有它（问题清单 1.5）：建项目全靠手工 mkdir + 抄配置，
`check_case_reference` 报「参照案例未登记」、`check_fact_safety` 报
「缺证据字段『来源文件』」，全是**出件时**才暴露。
本闸把这些判据提到开工那一刻——判据不新造，全部引自各闸自己的真源
（见 `project_schema.py` 每条 `Field.依据`）。

检查：
  ① 八目录齐全（旧命名 config/inputs/tools 经 _paths 兼容层认账）
  ② `.current_project` 存在且指向存在目录
  ③ `项目配置.json` 可解析、必填字段齐、合法值合规
  ④ `章节` 声明的 draft 文件是否存在（一份都没有＝开工态，INFO；缺一部分＝WARN）
  ⑤ `参照案例` 已登记，或写明不参照的理由
  ⑥ `数据来源.json` 可解析、`事实型章节` 已声明、登记项证据齐
  ⑦ `分量表.json` 的 重点/从简 对得上章节与草稿小节标题
  ⑧ `术语表.json` 的形状 check_report_style 读得懂
  ⑨ 公式模块副本与源一致（框架层，与具体项目无关）
  ⑩ 知识库导出戳与 kb_vendor 副本：案例库/图表密度基准的生成部分没被手改、vendored 解析器没被改（框架层，只读戳）

用法:
    python3 lib/scripts/harness_doctor.py [--project <项目目录>] [--json]
退出码: 0 全绿 / 1 只有 WARN / 2 有 ERROR
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT, DATA_ROOT  # noqa: E402
import project_schema as S  # noqa: E402
import project_config as PC  # noqa: E402 —— 母本/extends 合并视图（C2）
from project_schema import Check, E, W, I  # noqa: E402
import mdblocks  # noqa: E402


def _load(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_current_project(explicit: bool) -> list[Check]:
    """`.current_project` 失效时 `_paths.DATA_ROOT` 会**静默回落到 harness 根**，
    于是所有闸都拿框架根当项目扫——这条比"文件不存在"更危险，所以单列。

    显式 `--project` 时本组一律降为 INFO：预检不该依赖活动项目指针，
    否则「别人切了当前项目」会让本闸对着一个明确指定的目录报错。
    """
    cp = HARNESS_ROOT / ".current_project"
    mk = I if explicit else E
    if not cp.exists():
        return [mk("current_project_missing",
                   ".current_project 不存在——脚本会把 harness 根当项目目录"
                   "（_paths.data_root 的回落分支）")]
    rel = cp.read_text(encoding="utf-8").strip()
    if not rel:
        return [mk("current_project_empty", ".current_project 为空")]
    p = (HARNESS_ROOT / rel).resolve()
    if not p.exists():
        return [mk("current_project_dangling",
                   f".current_project 指向不存在的目录：{rel}——脚本会静默回落到 harness 根")]
    return [I("current_project_ok", f".current_project → {rel}")]


def check_formula_kit() -> list[Check]:
    """公式模块副本与源是否一致（框架层，不判项目）。

    三个 harness（专利 / 售前 / 投标）共用一份公式判据与渲染器，形态是
    **复制 + 版本戳**而不是跨目录 import——跨目录 import 会让任何一个 harness
    被单独拷走时当场报错。代价是副本会漂：有人直接改了 lib/scripts/formula_kit/
    里的副本、或源升级了没同步下来，两边都没有任何提示，而"共用"会在三个月内
    退化成三份各自演化的抄件。指纹比对由共用模块自己的同步脚本做，本闸只调它。

    **只提示不阻断**，两条理由：① 源目录（`harness_project/公式模块/`）是
    harness **外面**的东西，把它做成开工硬条件，等于让"这台机器上有没有那个目录"
    决定能不能开工——单独拷走一份 harness 就永远开不了工；② 副本自带全部判据，
    漂移只影响"要不要同步一次"，不影响这份稿子能不能查。
    """
    # 公式模块已挪到 harness_project/通用模块/ 下；旧位置留作兼容
    src = HARNESS_ROOT.parent / "通用模块" / "公式模块" / "sync.py"
    if not src.exists():
        src = HARNESS_ROOT.parent / "公式模块" / "sync.py"
    if not src.exists():
        return [I("formula_kit_source_absent",
                  f"公式模块源不在（{src}）——跳过副本一致性比对；"
                  "副本 lib/scripts/formula_kit/ 自带全部判据，照常可用")]
    import subprocess
    try:
        r = subprocess.run([sys.executable, str(src), "--to", str(HARNESS_ROOT), "--check"],
                           capture_output=True, text=True, timeout=60)
    except Exception as e:                       # noqa: BLE001
        return [W("formula_kit_drift", f"公式模块副本比对跑不起来：{type(e).__name__}: {e}")]
    if r.returncode == 0:
        head = (r.stdout or "").strip().splitlines()
        return [I("formula_kit_ok", head[0] if head else "公式模块副本与源一致")]
    # 只取漂移条目（同步脚本用 `  - ` 起头），不要把它末尾那句"修法"也当成一条漂移
    items = [ln.strip()[2:] for ln in (r.stdout or "").splitlines()
             if ln.strip().startswith("- ")]
    detail = " / ".join(items[:3]) + ("…" if len(items) > 3 else "")
    return [W("formula_kit_drift",
              f"公式模块副本与源漂移：{detail}——同步一次："
              f"python3 {src} --to {HARNESS_ROOT}")]


KB_EXPORT_STAMP = HARNESS_ROOT / "assets" / "KB_EXPORT_STAMP.json"
KB_VENDOR_DIR = HARNESS_ROOT / "lib" / "scripts" / "kb_vendor"
KB_EXPORT_CMD = "cd ../知识库抽取harness && ./kb 导出 --target 售前 --write"
KB_VENDOR_CMD = "cd ../知识库抽取harness && ./kb vendor --to 售前"


def _sha256(p: Path) -> str:
    import hashlib
    return hashlib.sha256(p.read_bytes()).hexdigest()


# 照抄 知识库抽取harness assets/exports/售前.json 的 merge 段（路径 glob → 手工键）。手工键不进哈希：改它们不算漂移。
# 知识库侧改了 merge 段，这里要跟着改。哈希口径与知识库 engine.gen_hash 逐位相同（同 PPT 的 kb_stamp_check）。
KB_MERGE_KEYS = {
    "assets/contracts/颗粒度基准.json": ("说明", "边界", "标定样本", "报告体", "事实安全", "图占页", "表占页", "订正记录",
                                       "BIG_TABLE_ROWS", "MIN_PARA_ZH", "表格文字折算系数", "节奏无图表段数",
                                       "节奏提示进退出码", "从简档上限", "下限余量"),
}


def _kb_glob(pattern: str, rel: str) -> bool:
    import fnmatch
    if pattern.endswith("/**"):
        return rel.startswith(pattern[:-3] + "/") or fnmatch.fnmatch(rel, pattern[:-3] + "/*")
    return fnmatch.fnmatch(rel, pattern)


def _kb_strip_keys(obj, keys):
    import fnmatch
    if not isinstance(obj, dict):
        return obj
    return {k: (_kb_strip_keys(v, keys) if isinstance(v, dict) else v)
            for k, v in obj.items() if not any(fnmatch.fnmatch(k, pat) for pat in keys)}


def _kb_gen_hash(rel: str, p: Path) -> str:
    """merge 文件只哈希生成子树（规范化 JSON），其余文件整文件哈希。"""
    import hashlib
    data = p.read_bytes()
    keys = None
    for pat, mk in KB_MERGE_KEYS.items():
        if _kb_glob(pat, rel):
            keys = list(mk)
    if keys is not None:
        try:
            data = json.dumps(_kb_strip_keys(json.loads(data.decode("utf-8")), keys),
                              ensure_ascii=False, sort_keys=True).encode("utf-8")
        except (UnicodeDecodeError, json.JSONDecodeError):
            pass
    return hashlib.sha256(data).hexdigest()


def check_kb_assets() -> list[Check]:
    """知识库导出戳与 vendored 副本（框架层，只读，不 import 知识库代码）。

    K4（知识库计划 v2 §八/§9.2）之后，`assets/案例资源库/` 与 `assets/图表密度基准.json` 由
    `../知识库抽取harness` 导出，导出戳逐文件记 sha256（merge 文件——目前只有 assets/contracts/颗粒度基准.json——
    只记生成子树的哈希，手工键见 KB_MERGE_KEYS；其余整文件哈希）；
    `measure_against_anchor` 用的解析器是 `lib/scripts/kb_vendor/` 里的副本，`KB_VENDOR_VERSION` 记指纹。
    有人手改了案例库/基准、或改了副本，这里看得见。**只提示不阻断**（同 ⑨ 的理由：漂移只意味着
    该到知识库侧重新导出/同步一次，不影响这份稿子能不能查）。
    """
    out: list[Check] = []
    if not KB_EXPORT_STAMP.exists():
        out.append(W("kb_export_stamp_missing", f"缺 assets/KB_EXPORT_STAMP.json——案例库未经知识库导出认领：{KB_EXPORT_CMD}"))
    else:
        try:
            files = json.loads(KB_EXPORT_STAMP.read_text(encoding="utf-8")).get("files", {})
        except Exception as e:                   # noqa: BLE001
            files = None
            out.append(W("kb_export_stamp_invalid", f"导出戳解析失败：{e}"))
        if files is not None:
            bad = [rel for rel, h in sorted(files.items())
                   if not (HARNESS_ROOT / rel).is_file() or _kb_gen_hash(rel, HARNESS_ROOT / rel) != h]
            if bad:
                out.append(W("kb_export_drift", f"知识库导出的 {len(bad)} 个文件被改/删（{'、'.join(bad[:3])}"
                             f"{'…' if len(bad) > 3 else ''}）——改动请回知识库做，再 {KB_EXPORT_CMD}"))
            else:
                out.append(I("kb_export_ok", f"知识库导出戳与 {len(files)} 个文件一致"))
    vstamp = KB_VENDOR_DIR / "KB_VENDOR_VERSION"
    if not vstamp.exists():
        out.append(W("kb_vendor_missing", f"缺 lib/scripts/kb_vendor/（measure_against_anchor 依赖）：{KB_VENDOR_CMD}"))
    else:
        try:
            vfiles = json.loads(vstamp.read_text(encoding="utf-8")).get("files", {})
            bad = [f for f, h in sorted(vfiles.items())
                   if not (KB_VENDOR_DIR / f).is_file() or _sha256(KB_VENDOR_DIR / f) != h]
        except Exception as e:                   # noqa: BLE001
            bad = [f"戳解析失败：{e}"]
        if bad:
            out.append(W("kb_vendor_drift", f"kb_vendor 副本被改：{'、'.join(bad)}——不要手改副本：{KB_VENDOR_CMD}"))
        else:
            out.append(I("kb_vendor_ok", f"kb_vendor 副本与 KB_VENDOR_VERSION 一致（{len(vfiles)} 个文件）"))
    return out


def check_dirs(root: Path) -> list[Check]:
    out: list[Check] = []
    for d in S.DIRS:
        if S.resolve_dir(root, d) is None:
            out.append(E(f"dir_missing:{d}", f"缺项目目录「{d}」（{root.name}/）"))
    return out


def _draft_headings(files: list[Path]) -> list[str]:
    out: list[str] = []
    for f in files:
        try:
            out += [b.text for b in mdblocks.parse(f) if b.kind == "标题"]
        except Exception:                        # noqa: BLE001
            continue                             # 草稿语法错由 mdblocks 消费方报，不是本闸的事
    return out


def run(root: Path, *, explicit: bool) -> list[Check]:
    checks: list[Check] = []
    checks += check_current_project(explicit)
    checks += check_formula_kit()
    checks += check_kb_assets()

    if not root.exists():
        return checks + [E("project_missing", f"项目目录不存在：{root}")]
    checks.append(I("project", f"项目目录 {root}"))
    checks += check_dirs(root)

    conf = S.resolve_dir(root, "配置") or (root / "配置")
    draft_dir = S.resolve_dir(root, "草稿") or (root / "草稿")

    # ── 项目配置 ──────────────────────────────────────────────────────────
    cfg_path = conf / "项目配置.json"
    cfg: dict = {}
    if not cfg_path.exists():
        checks.append(E("project_config_missing", f"缺 {cfg_path.relative_to(root)}"
                                                  "——generate_docx 与全部闸都从它取口径"))
    else:
        try:
            cfg = _load(cfg_path)
        except Exception as e:                   # noqa: BLE001
            checks.append(E("project_config_invalid", f"项目配置.json 解析失败：{e}"))
            cfg = {}
        else:
            checks += S.validate_项目配置(cfg)

    # ── 章节声明的草稿 ────────────────────────────────────────────────────
    章节 = cfg.get("章节") if isinstance(cfg.get("章节"), dict) else {}
    declared = [c.get("draft") for c in 章节.values()
                if isinstance(c, dict) and isinstance(c.get("draft"), str)]
    present = [d for d in declared if (draft_dir / d).exists()]
    missing = [d for d in declared if d not in present]
    if declared:
        if not present:
            # 开工时本就没草稿，这是正常态，不是缺陷。
            checks.append(I("drafts_none_yet", f"{len(declared)} 章草稿均未开写（开工态）"))
        elif missing:
            checks.append(W("draft_missing",
                            f"已开写 {len(present)}/{len(declared)} 章，缺：{'、'.join(missing)}"))
        else:
            checks.append(I("drafts_all_present", f"{len(declared)} 章草稿齐"))
    有草稿 = bool(present)

    # ── 数据来源 / 分量表 / 术语表 ────────────────────────────────────────
    for fname, kind, validator, args in (
        ("数据来源.json", "数据来源", S.validate_数据来源, (有草稿,)),
        ("术语表.json", "术语表", S.validate_术语表, ()),
    ):
        p = conf / fname
        if not p.exists():
            checks.append(W(f"config_missing:{fname}",
                            f"缺 配置/{fname}——对应的闸会整个跳过（静默不跑）"))
            continue
        try:
            # 派生件继承（C2）：**判据要和闸看到的东西一致**。闸读的是
            # 「母本 ← 本项目增量」的合并视图，doctor 若还读原始文件，
            # 派生件只写 {"extends": "母本"} 就会被判「缺事实型章节」——
            # doctor 报红而闸全绿，预检从此没人信。只换读取的这一行，判据不动。
            d = PC.load_merged(kind, root=root)
        except Exception as e:                   # noqa: BLE001
            checks.append(E(f"config_invalid:{fname}", f"{fname} 解析失败：{e}"))
            continue
        checks += validator(d, *args)

    p = conf / "分量表.json"
    if not p.exists():
        checks.append(W("config_missing:分量表.json",
                        "缺 配置/分量表.json——全部小节按常规档判，重点/从简分档不生效"))
    else:
        try:
            d = _load(p)
        except Exception as e:                   # noqa: BLE001
            checks.append(E("config_invalid:分量表.json", f"分量表.json 解析失败：{e}"))
        else:
            标题 = [c.get("标题", "") for c in 章节.values() if isinstance(c, dict)]
            heads = _draft_headings([draft_dir / d2 for d2 in present]) if 有草稿 else None
            checks += S.validate_分量表(d, 标题, heads)
    return checks


def main() -> int:
    ap = argparse.ArgumentParser(description="售前方案 Harness 开工预检（只读）")
    ap.add_argument("--project", default=None,
                    help="项目目录；缺省用 .current_project 解析出的活动项目")
    ap.add_argument("--json", action="store_true", help="以 JSON 输出")
    a = ap.parse_args()

    explicit = a.project is not None
    root = Path(a.project).resolve() if explicit else DATA_ROOT
    checks = run(root, explicit=explicit)

    errors = [c for c in checks if c.level == "ERROR"]
    warns = [c for c in checks if c.level == "WARN"]

    if a.json:
        print(json.dumps([c.__dict__ for c in checks], ensure_ascii=False, indent=2))
    else:
        print("\n" + "═" * 62)
        print("  Harness Doctor · 开工预检")
        print("═" * 62)
        for c in checks:
            mark = {"ERROR": "❌", "WARN": "⚠️ ", "INFO": "ℹ️ "}[c.level]
            print(f"{mark} [{c.code}] {c.message}")
        print("─" * 62)
        if not errors and not warns:
            print("✅ 全绿：可以开工。")
        else:
            print(f"{'❌' if errors else '⚠️ '} ERROR {len(errors)} · WARN {len(warns)}")
            if errors:
                print("   ERROR 是「不补就会在出件时炸或静默判错」，先补齐再开工。")
        print("═" * 62)
    return 2 if errors else (1 if warns else 0)


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        # 闸协议：未捕获异常一律归一为 2（Python 本身返 1，会被聚合器读成「提示」）。
        print(f"❌ harness_doctor 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
