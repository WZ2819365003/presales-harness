#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""目录结构闸。

管三件事：
  ① 输出/ 只放交付物——过程产物（QA 渲染、对照图、替换块、台账、锁文件）一律不许进
  ② 目录命名合规——项目内目录统一中文名，兼容期内旧英文名降为 WARN
  ③ 备份不失控——自动快照按策略保留，人工归档全留

备份策略的优先级（数量优先）：
  至少保留最近 KEEP_MIN 个自动快照（由项目配置 `备份保留策略` 声明，缺省 1 个）；
  在此之上按时间从旧到新清理直至总体积 ≤ SIZE_LIMIT_MB。
  若保留 KEEP_MIN 个后仍超限，仅告警不再删——继续删会失去可回滚点。
  这条优先级是必须的：实测最近 5 个自动快照合计约 77 MB，"保留 5 个"与"≤50 MB"
  两条规则无法同时满足，不定优先级脚本就没法写。

用法:
    python3 lib/scripts/check_layout.py            # 只检查
    python3 lib/scripts/check_layout.py --clean    # 顺带执行备份清理
退出码: 0 通过 / 1 有 WARN / 2 有 ERROR
"""
from __future__ import annotations

import re
import shutil
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import DATA_ROOT, HARNESS_ROOT, project_dir  # noqa: E402

DELIVERABLE_SUFFIX = {".docx", ".pdf"}
AUTO_SNAPSHOT = re.compile(r"^\d{4}-\d{2}-\d{2}T[\d-]+-auto-")
# 保留策略由项目配置声明，不再写死。
# 起因：硬编码「保留下限 3 个」与用户「只留最新一版」的要求正好相反——
# 闸不但没帮上忙，还在拦着不许清到用户想要的程度。
# 策略是项目的事（回滚需求因项目而异），不是机制的事。
_DEFAULT_KEEP, _DEFAULT_LIMIT = 1, 50


def _policy() -> tuple[int, int, int]:
    """(保留个数, 最低回滚数, 体积上限MB)。缺省保留 1 个——够回滚一步，且不占空间。

    「保留几个」与「最少留几个回滚点」是两件事，此前混成一条：
    写成"至少保留 N 个且仅在超体积时才删"，于是「保留 1 个」遇上多个小快照
    等于一个都不删——与用户要求正好相反。

    病因（本次修复）：此前"配置文件不存在"与"配置文件存在但 JSON 损坏"两条分支
    都 `return _DEFAULT_KEEP, _DEFAULT_LIMIT`——一个 2 元组，而调用方
    `KEEP_MAX, KEEP_MIN, SIZE_LIMIT_MB = _policy()` 按 3 元组解包，两条分支都会
    触发 ValueError；且那次解包写在模块顶层、落在 `main()` 的 try/except 之外，
    异常直接冒泡到解释器，退出码被 Python 默认成 1，不是闸协议要求的 2。
    现按语义分开处理，且调用点已移入 `main()`（见下），处于顶层 try/except 保护范围内：
      - 配置文件不存在：这不是错误，是"没配置"，静默给缺省值，返回与"配置存在但
        未写 `备份保留策略`"完全相同的 3 元组。
      - 配置文件存在但解析失败（JSON 损坏）：这是执行环境损坏，不该被静默吞成缺省值
        （吞了闸会看着绿，其实根本没读到用户配置），改为让异常继续冒泡，由
        `main()` 外层 try/except 归一成退出码 2。
    """
    import json
    default = (_DEFAULT_KEEP, min(_DEFAULT_KEEP, 1), _DEFAULT_LIMIT)
    cfg = project_dir("配置") / "项目配置.json"
    if not cfg.exists():
        return default
    d = json.loads(cfg.read_text(encoding="utf-8")).get("备份保留策略") or {}
    keep_max = max(0, int(d.get("自动快照保留个数", _DEFAULT_KEEP)))
    keep_min = max(0, int(d.get("最低回滚数", min(keep_max, 1))))
    return keep_max, min(keep_min, keep_max), max(1, int(d.get("体积上限MB", _DEFAULT_LIMIT)))


# 模块级只放不会失败的字面量缺省值——真正的策略解析（可能因配置损坏而抛异常）
# 移入 main()，确保异常发生在顶层 try/except 的保护范围内，而不是导入期间。
KEEP_MAX, KEEP_MIN, SIZE_LIMIT_MB = _DEFAULT_KEEP, min(_DEFAULT_KEEP, 1), _DEFAULT_LIMIT


def _safe_rmtree(d) -> None:
    """删自动快照前再确认一次它确实是自动快照。

    自动/人工此前只靠目录名正则区分——一个恰好叫 `2026-01-01T00-00-00-auto-归档`
    的人工备份会被永久删除。命名巧合不是机制保证：删除是不可逆的，
    在不可逆动作前多验一次，成本几乎为零。
    """
    import shutil as _sh
    if not AUTO_SNAPSHOT.match(d.name):
        print(f"  ⚠️  跳过 {d.name}：不匹配自动快照命名，按人工归档保护")
        return
    if (d / ".人工归档").exists():
        print(f"  ⚠️  跳过 {d.name}：带人工归档标记")
        return
    _sh.rmtree(d)
LEGACY_DIRS = {"config": "配置", "inputs": "输入", "tools": "工具"}


def _mb(p: Path) -> float:
    return sum(f.stat().st_size for f in p.rglob("*") if f.is_file()) / 1048576


def check_output() -> list[tuple[str, str]]:
    out = project_dir("输出")
    if not out.is_dir():
        return [("ERROR", f"输出目录不存在: {out}")]
    bad = []
    for f in out.iterdir():
        if f.name.startswith("~$"):
            bad.append(("ERROR", f"输出/ 含 Word 锁文件: {f.name}"))
        elif f.name == ".DS_Store":
            bad.append(("WARN", "输出/ 含 .DS_Store"))
        elif f.is_dir():
            bad.append(("ERROR", f"输出/ 含子目录 {f.name}/——过程产物应放 中间件/"))
        elif f.name.startswith("."):
            bad.append(("ERROR", f"输出/ 含隐藏文件 {f.name}——台账等过程数据应放 配置/"))
        elif f.suffix.lower() not in DELIVERABLE_SUFFIX:
            bad.append(("ERROR", f"输出/ 含非交付物 {f.name}"))
    return bad


def check_naming() -> list[tuple[str, str]]:
    issues = []
    if (HARNESS_ROOT / "输出").is_dir():
        issues.append(("ERROR", "框架层存在 输出/ 目录——框架不产出交付物，应删除"))
    for legacy, target in LEGACY_DIRS.items():
        if (DATA_ROOT / legacy).is_dir():
            issues.append(("WARN", f"项目内仍有旧目录名 {legacy}/，应改为 {target}/（兼容期内可用）"))
    if not (DATA_ROOT / "中间件").is_dir():
        issues.append(("WARN", "缺 中间件/ 目录——过程产物无处安放会倒灌进 输出/"))
    return issues


def check_backups(clean: bool = False) -> list[tuple[str, str]]:
    bak = project_dir("备份")
    if not bak.is_dir():
        return []
    autos = sorted((d for d in bak.iterdir() if d.is_dir() and AUTO_SNAPSHOT.match(d.name)),
                   key=lambda d: d.name)
    manual = [d for d in bak.iterdir() if d.is_dir() and not AUTO_SNAPSHOT.match(d.name)]
    issues: list[tuple[str, str]] = []

    total = sum(_mb(d) for d in autos)
    if clean:
        removed = 0
        # 两条独立判据，不能混：
        #   KEEP_MAX —— 保留几个（用户要「只留最新一版」时就是 1），无论体积
        #   SIZE_LIMIT_MB —— 体积上限，超了继续删，但不低于 KEEP_MIN 个回滚点
        # 旧实现只有一条，写成"至少保留 N 个且仅在超体积时才删"，
        # 于是「保留 1 个」在多个小快照的情形下等于一个都不删——与用户要求相反。
        while len(autos) > KEEP_MAX:
            oldest = autos.pop(0)
            total -= _mb(oldest)
            _safe_rmtree(oldest)
            removed += 1
        while len(autos) > KEEP_MIN and total > SIZE_LIMIT_MB:
            oldest = autos.pop(0)
            total -= _mb(oldest)
            _safe_rmtree(oldest)
            removed += 1
        if removed:
            issues.append(("INFO", f"已清理 {removed} 个最旧自动快照，现存 {len(autos)} 个 / {total:.0f} MB"))

    if total > SIZE_LIMIT_MB:
        lvl = "WARN"
        note = f"自动快照 {len(autos)} 个合计 {total:.0f} MB，超 {SIZE_LIMIT_MB} MB"
        if len(autos) <= KEEP_MIN:
            note += f"；已至保留下限 {KEEP_MIN} 个，不再删除以保留可回滚点"
        else:
            note += "；可加 --clean 清理"
        issues.append((lvl, note))
    if manual:
        issues.append(("INFO", f"人工归档 {len(manual)} 个（{'、'.join(d.name for d in manual)}），全部保留"))
    return issues


def main() -> int:
    global KEEP_MAX, KEEP_MIN, SIZE_LIMIT_MB
    KEEP_MAX, KEEP_MIN, SIZE_LIMIT_MB = _policy()
    clean = "--clean" in sys.argv
    issues = check_output() + check_naming() + check_backups(clean)

    print(f"\n📁 {DATA_ROOT.name}")
    print("─" * 56)
    errs = [i for i in issues if i[0] == "ERROR"]
    warns = [i for i in issues if i[0] == "WARN"]
    for lvl, msg in issues:
        print(f"  {'❌' if lvl == 'ERROR' else ('⚠️ ' if lvl == 'WARN' else 'ℹ️ ')} {msg}")
    if not issues:
        print("  ✅ 目录结构合规")
    print()
    if errs:
        print(f"布局闸：{len(errs)} 项 ERROR，{len(warns)} 项 WARN。")
        return 2
    if warns:
        print(f"布局闸：{len(warns)} 项 WARN，无 ERROR。")
        return 1
    print("✅ 布局闸通过。")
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
