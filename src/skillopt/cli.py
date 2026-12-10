"""命令行：skillopt --adapter 模块:工厂函数 <命令>。

插入：装上包、指定适配器即可用；拔出：不再调用这个命令（删掉适配器），Harness 不受影响。
状态目录默认 .skillopt（可用 --store 或环境变量 SKILLOPT_STORE 指定）。
"""

from __future__ import annotations

import argparse
import importlib
import json
import os
import sys
from pathlib import Path

from skillopt import engine
from skillopt.model import Adapter
from skillopt.store import Store


def load_adapter(spec: str) -> Adapter:
    """按“模块:工厂函数”加载适配器。"""
    module, _, factory = spec.partition(":")
    if not module or not factory:
        raise SystemExit("--adapter 要写成 模块:工厂函数，例如 presales.skillopt_adapter:make")
    return getattr(importlib.import_module(module), factory)()


def main(argv: list[str] | None = None) -> int:
    """命令入口。"""
    parser = argparse.ArgumentParser(prog="skillopt", description="Skill 优化插件")
    parser.add_argument("--adapter", default=os.environ.get("SKILLOPT_ADAPTER", ""))
    parser.add_argument("--store", default=os.environ.get("SKILLOPT_STORE", ".skillopt"))
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("collect", help="收集运行里的问题信号").add_argument("refs", nargs="+")
    triage = sub.add_parser("triage", help="归并、分类、写根因")
    triage.add_argument("--min-projects", type=int, default=engine.MIN_PROJECTS)
    sub.add_parser("propose", help="给通用 Skill 缺陷生成候选修改").add_argument("--case")
    sub.add_parser("report", help="列出问题和候选修改")
    close = sub.add_parser("close", help="关闭已解决的问题（如代码已修复）")
    close.add_argument("id")
    close.add_argument("--note", required=True)
    close.add_argument("--since", default="", help="修复生效时间（ISO），默认现在")
    for name in ("approve", "reject", "apply", "rollback"):
        cmd = sub.add_parser(name)
        cmd.add_argument("id")
        if name in ("approve", "reject"):
            cmd.add_argument("--note", default="")
    args = parser.parse_args(argv)
    store = Store(Path(args.store))
    if args.command == "report":
        print(engine.report(store))
        return 0
    try:
        if args.command in ("approve", "reject"):
            row = engine.review(store, args.id, approve=args.command == "approve", note=args.note)
            print(f"{row['id']} → {row['status']}")
            return 0
        if args.command == "close":
            case = engine.close(store, args.id, args.note, since=args.since)
            print(f"{case['key']} → {case['status']}（{case['closed_at']}）")
            return 0
        adapter = load_adapter(args.adapter)
        if args.command == "collect":
            print(f"新增信号 {engine.collect(store, adapter, args.refs)} 条")
        elif args.command == "triage":
            fresh = engine.triage(store, adapter, min_projects=args.min_projects)
            for case in fresh:
                print(f"[{case.category}] {case.key}：{case.cause} {case.note}".rstrip())
        elif args.command == "propose":
            for p in engine.propose(store, adapter, case_id=args.case):
                print(json.dumps({"id": p.id, "skill": p.skill, "理由": p.reason},
                                 ensure_ascii=False))  # fmt: skip
        elif args.command in ("apply", "rollback"):
            row = getattr(engine, args.command)(store, adapter, args.id)
            print(f"{row['id']} → {row['status']}")
    except engine.SkillOptError as error:
        print(f"未执行：{error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
