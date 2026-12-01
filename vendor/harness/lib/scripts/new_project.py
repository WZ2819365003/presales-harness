#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""建项目脚手架：一条命令建八目录 + 按 schema 写四份配置骨架。

为什么要有它（问题清单 1.5）：本轮两个项目的配置都是照着旧项目手抄的，
漏字段只能等出件时闸报错才知道。字段该有哪些、合法值是什么，
唯一真源是 `project_schema.py`——本脚本只负责把它落到盘上。

用法:
    python3 lib/scripts/new_project.py <项目名> --type 决策型|实施型|简报型 \
        [--chapters "标题1,标题2,…"] [--report-type <案例库case_type>] \
        [--costing|--no-costing] [--set-current] [--projects-dir <目录>] [--no-date]

- 已存在同名项目目录即拒绝，不覆盖任何文件。
- **默认不写 `.current_project`**，要切当前项目须显式 `--set-current`。
退出码: 0 建成 / 2 拒绝（已存在、参数不合法、目标不可写）
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from datetime import date
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from _paths import HARNESS_ROOT  # noqa: E402
import project_schema as S  # noqa: E402

DATE_PREFIX = re.compile(r"^\d{8}_")


def _write_json(path: Path, data: dict) -> None:
    path.write_text(json.dumps(data, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def build(项目名: str, *, 类型: str, 章节标题: list[str], projects_dir: Path,
          报告类型: str | None = None, 测算章启用: bool | None = None,
          带日期: bool = True) -> Path:
    """建目录与配置骨架，返回项目根。目录已存在则抛 FileExistsError。"""
    名 = 项目名.strip()
    if not 名 or "/" in 名 or "\\" in 名 or ".." in 名:
        raise ValueError(f"项目名不合法：{项目名!r}")
    dirname = 名 if (not 带日期 or DATE_PREFIX.match(名)) else f"{date.today():%Y%m%d}_{名}"
    root = projects_dir / dirname
    if root.exists():
        raise FileExistsError(f"项目目录已存在，拒绝覆盖：{root}")

    显示名 = DATE_PREFIX.sub("", 名)
    cfg = S.项目配置骨架(项目名=显示名, 类型=类型, 章节标题=章节标题,
                         报告类型=报告类型, 测算章启用=测算章启用)

    for d in S.DIRS:
        (root / d).mkdir(parents=True, exist_ok=True)
    conf = root / "配置"
    _write_json(conf / "项目配置.json", cfg)
    _write_json(conf / "分量表.json", S.分量表骨架())
    _write_json(conf / "术语表.json", S.术语表骨架())
    _write_json(conf / "数据来源.json", S.数据来源骨架())
    return root


def main() -> int:
    ap = argparse.ArgumentParser(description="建售前方案项目脚手架（八目录 + 四份配置骨架）")
    ap.add_argument("项目名")
    ap.add_argument("--type", required=True,
                    help="框架类型档：" + " | ".join(S.框架档位()))
    ap.add_argument("--chapters", default="",
                    help="章标题，逗号分隔；决策型可省略（用方案总纲的标准骨架）")
    ap.add_argument("--report-type", default=None,
                    help="案例资源库 index.json 里 case_type 的措辞，缺省同框架类型")
    ap.add_argument("--costing", dest="costing", action="store_true", default=None,
                    help="强制启用测算章")
    ap.add_argument("--no-costing", dest="costing", action="store_false",
                    help="强制不启用测算章")
    ap.add_argument("--set-current", action="store_true",
                    help="建成后把 .current_project 切到新项目（默认不切）")
    ap.add_argument("--projects-dir", default=None, help="项目根目录，缺省 <harness>/projects")
    ap.add_argument("--no-date", action="store_true", help="目录名不加日期前缀")
    a = ap.parse_args()

    档 = S.框架档位()
    简称 = next((k for k in 档 if k in a.type), None)
    if 简称 is None:
        print(f"❌ --type 须含合法档名之一：{'/'.join(档)}（当前 {a.type!r}）")
        return 2

    titles = [t.strip() for t in re.split(r"[,，]", a.chapters) if t.strip()]
    if not titles:
        titles = S.缺省章节.get(简称, [])
        if not titles:
            print(f"❌ {简称}没有通用章节骨架，必须用 --chapters 显式给出。")
            print("   依据 assets/contracts/报告框架与颗粒度.md：实施型按系统分层组织"
                  "（每个功能层独立成章），简报型按汇报要点组织——骨架由内容定，不由脚手架猜。")
            print('   例：--chapters "概述,现状分析与技术挑战,总体设计,…"')
            return 2
        print(f"ℹ️  未给 --chapters，用 skills/方案总纲 的{简称}标准骨架（{len(titles)} 章）")

    projects_dir = Path(a.projects_dir).resolve() if a.projects_dir else HARNESS_ROOT / "projects"
    projects_dir.mkdir(parents=True, exist_ok=True)
    try:
        root = build(a.项目名, 类型=a.type, 章节标题=titles, projects_dir=projects_dir,
                     报告类型=a.report_type, 测算章启用=a.costing, 带日期=not a.no_date)
    except (FileExistsError, ValueError) as e:
        print(f"❌ {e}")
        return 2

    print(f"\n✅ 项目已建：{root}")
    print(f"   目录 {len(S.DIRS)} 个：{'、'.join(S.DIRS)}")
    print(f"   配置 {len(S.CONFIG_FILES)} 份：{'、'.join(S.CONFIG_FILES)}")
    print(f"   章节 {len(titles)} 章　测算章启用="
          f"{json.loads((root / '配置' / '项目配置.json').read_text(encoding='utf-8'))['测算章']['启用']}")

    if a.set_current:
        try:
            rel = root.resolve().relative_to(HARNESS_ROOT)
        except ValueError:
            print(f"⚠️  {root} 不在 harness 根下，不写 .current_project"
                  "（该文件只认相对 harness 根的路径）")
        else:
            (HARNESS_ROOT / ".current_project").write_text(str(rel) + "\n", encoding="utf-8")
            print(f"   .current_project → {rel}")
    else:
        print("   （未切 .current_project；要切请加 --set-current）")

    print("\n下一步：")
    print("   ① 填 配置/项目配置.json 里带「（待补）」的字段与 _说明 指出的口径")
    print(f"   ② python3 lib/scripts/harness_doctor.py --project {root}")
    print("   ③ 客户资料放 输入/，按 skills/方案总纲 的端到端流程走 P0→P2")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ new_project 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
