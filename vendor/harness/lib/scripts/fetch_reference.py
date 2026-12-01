#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""按单元取认可稿对应节的全文——写一块之前，一条命令拿到"成品颗粒度标尺"。

不是模糊检索出一堆摘要：定位靠 `slice_case.py` 切出来的确定文件，本脚本只负责
把标题/序号解析成那一片，然后**原样吐出整节**（正文 + [TABLE:] 表格 + [IMAGE_ASSET:] 图位）。
子代理备料时把它整段贴进 prompt，不要让子代理自己去翻案例目录。

🔥 事实防火墙：吐出来的是**别的项目的成品**。只借段落节奏、总分结构、表格承载方式与图位，
案例的客户名称、规模、价格、投资收益、政策事实一律不得进入新稿。

用法：
  python3 lib/scripts/fetch_reference.py --list
  python3 lib/scripts/fetch_reference.py --case 某综合能源综合能源管理平台 --list
  python3 lib/scripts/fetch_reference.py --case 某综合能源综合能源管理平台 --unit 资源聚合
  python3 lib/scripts/fetch_reference.py --case 某铝业分区电价预测 --unit 0021
  python3 lib/scripts/fetch_reference.py --case 某市 --unit 特征 --paths
"""
from __future__ import annotations

import argparse
import re
import sys
from pathlib import Path

HARNESS_ROOT = Path(__file__).resolve().parents[2]
CASE_ROOT = HARNESS_ROOT / "assets" / "案例资源库"
SLICE_DIRNAME = "切片"

HEAD_RE = re.compile(r"字数:(\d+)\s*\|\s*段:(\d+)\s*\|\s*图:(\d+)\s*\|\s*表:(\d+)")
SEQ_RE = re.compile(r"^\d{1,4}$")
THIN_CHARS = 120

FIREWALL = (
    "🔥 事实防火墙：以上是其他项目的成品，只借段落节奏、总分结构、表格承载方式与图位；"
    "客户名称、规模、价格、投资收益、政策事实一律不得带入新稿。"
)


def list_cases(case_root: Path) -> list[Path]:
    if not case_root.is_dir():
        return []
    return sorted(d for d in case_root.iterdir()
                  if d.is_dir() and not d.name.startswith(".") and (d / SLICE_DIRNAME).is_dir())


def resolve_case(case_root: Path, name: str | None) -> list[Path]:
    cases = list_cases(case_root)
    if not name:
        return cases
    exact = [c for c in cases if c.name == name]
    if exact:
        return exact
    return [c for c in cases if name in c.name]


def slice_files(case_dir: Path) -> list[Path]:
    return sorted((case_dir / SLICE_DIRNAME).glob("[0-9][0-9][0-9][0-9]_*.md"))


def unit_title(path: Path) -> str:
    return path.stem.split("_", 1)[1] if "_" in path.stem else path.stem


def unit_seq(path: Path) -> int:
    return int(path.stem.split("_", 1)[0])


def stats(path: Path) -> tuple[int, int, int, int]:
    match = HEAD_RE.search(path.read_text(encoding="utf-8")[:200])
    return tuple(int(g) for g in match.groups()) if match else (0, 0, 0, 0)  # type: ignore[return-value]


def match_units(cases: list[Path], unit: str) -> list[Path]:
    """标题模糊匹配；纯数字按序号匹配。返回全部命中，由调用方决定列出还是直吐。"""
    hits: list[Path] = []
    numeric = unit.strip() if SEQ_RE.match(unit.strip()) else None
    for case_dir in cases:
        for path in slice_files(case_dir):
            if numeric is not None:
                if unit_seq(path) == int(numeric):
                    hits.append(path)
                continue
            if unit in unit_title(path):
                hits.append(path)
    return hits


def print_index(cases: list[Path]) -> None:
    for case_dir in cases:
        files = slice_files(case_dir)
        print(f"\n📚 {case_dir.name}（{len(files)} 片）")
        for path in files:
            chars, paras, figs, tabs = stats(path)
            print(f"  {unit_seq(path):04d}  {unit_title(path):<40s} {chars:>5d}字 {paras:>2d}段 {figs}图 {tabs}表")


def emit(path: Path, show_path_only: bool) -> None:
    case_id = path.parents[1].name
    if show_path_only:
        print(path)
        return
    chars, paras, figs, tabs = stats(path)
    print(f"===== {case_id} / {unit_seq(path):04d} {unit_title(path)} "
          f"（{chars}字 / {paras}段 / {figs}图 / {tabs}表）=====")
    print(path.read_text(encoding="utf-8").rstrip())
    print()
    if chars < THIN_CHARS:
        print(f"⚠ 这一片只有 {chars} 字，多半是父节引子段而非完整标尺；"
              f"用 --list 看看同章下一级的片是不是你要的那一节。")
    print(FIREWALL)


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("--case", help="案例名（支持部分匹配）")
    parser.add_argument("--unit", help="单元名（标题模糊匹配）或 4 位序号")
    parser.add_argument("--list", action="store_true", dest="do_list", help="列出切片索引")
    parser.add_argument("--paths", action="store_true", help="只打印命中的文件路径")
    parser.add_argument("--all", action="store_true", help="多命中时全部吐出，不停下来让人选")
    parser.add_argument("--case-root", type=Path, default=CASE_ROOT)
    return parser


def main(argv: list[str] | None = None) -> int:
    args = _parser().parse_args(argv)
    cases = resolve_case(args.case_root, args.case)
    if not cases:
        print(f"❌ 没找到案例切片：{args.case or '(全部)'}。"
              f"先跑 `python3 lib/scripts/slice_case.py` 建切片。", file=sys.stderr)
        return 2
    if args.do_list or not args.unit:
        if not args.unit:
            print_index(cases)
            if not args.do_list:
                print("\n提示：用 --unit <单元名或序号> 取某一片全文。")
            return 0
    hits = match_units(cases, args.unit)
    if not hits:
        print(f"❌ 「{args.unit}」在 {'、'.join(c.name for c in cases)} 里没匹配到切片。"
              f"用 --list 看有哪些单元。", file=sys.stderr)
        return 1
    if len(hits) > 1 and not args.all and not args.paths:
        print(f"⚠ 「{args.unit}」命中 {len(hits)} 片，请指定序号或换更具体的单元名："
              f"（加 --all 可全部吐出）")
        for path in hits:
            chars, paras, figs, tabs = stats(path)
            print(f"  --case {path.parents[1].name} --unit {unit_seq(path):04d}   "
                  f"{unit_title(path):<40s} {chars:>5d}字 {paras:>2d}段 {figs}图 {tabs}表")
        return 3
    for path in hits:
        emit(path, args.paths)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
