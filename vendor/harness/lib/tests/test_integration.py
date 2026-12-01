#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""集成回归：九份实际草稿跑全部 active 闸，退出码与命中数对基线快照。

**为什么要快照而不是"全绿"**：有些提示级命中是当前稿的既有状态
（例如整节无配图已清零、但备份体积长期超限）。断言"全绿"会让人为了让测试过
去关掉闸；断言"与基线一致"才能真正发现"这次改动让某个闸多报/少报了"。

基线变了不一定是坏事——但必须被看见并明确接受，跟契约指纹是同一个道理。
更新基线：`python3 lib/tests/test_integration.py --accept`
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
SNAPSHOT = Path(__file__).resolve().parent / "fixtures" / "集成基线.json"
MANIFEST = ROOT / "assets" / "contracts" / "闸清单.json"

# 基线快照是**对着算电协同这一份稿子**测出来的（章数 9、图 40、表 25、公式 13），
# 换个项目它就该是别的数字。所以本模块的锚点项目写死在这里，并在整模块期间把
# `.current_project` 指过去——原先只有 `_drafts()` 写死 20260806，
# 各道闸却读当前项目：**基线记录的是"算电的稿子"，实测跑的是"当前项目的稿子"**，
# 当前项目一换，闸的命中数当然对不上基线（实测 test_gate_results_match_baseline 常红）。
# 不改成 mini_project 快照，是因为这条测试的价值恰恰在于"真稿上的闸结果别悄悄漂"，
# 对一份现造的空壳稿快照没有回归意义。
ANCHOR_GLOB = "projects/20260806_*"


@pytest.fixture(scope="module", autouse=True)
def _anchor_project():
    """整模块把 `.current_project` 指向锚点项目，收尾逐字节还原。"""
    from conftest import point_current_project
    root = next((p for p in ROOT.glob(ANCHOR_GLOB) if p.is_dir()), None)
    if root is None:
        pytest.skip(f"锚点项目不存在（{ANCHOR_GLOB}），集成基线无从比对")
    with point_current_project(root):
        yield root


def _drafts() -> list[str]:
    return [str(p) for p in sorted(ROOT.glob("projects/20260806_*/草稿/0*.md"))]


def _gates() -> list[tuple[str, list[str]]]:
    """按闸清单跑 active 且进 verify_all 的源码闸。"""
    rows = json.loads(MANIFEST.read_text(encoding="utf-8"))["检查项"]
    progs = sorted({r["程序"].split()[0] for r in rows
                    if r["状态"] == "active" and r.get("进dry_run")
                    and (SCRIPTS / f"{r['程序'].split()[0]}.py").exists()})
    out = []
    for p in progs:
        args = [str(SCRIPTS / f"{p}.py")]
        # 各闸的必需参数不同。不给对参数的话，基线记录的是"我调用错了"而不是真实状态——
        # 实测：check_numbering 不给 docx 目录会返 2，那不是稿子的问题。
        if p == "check_colloquial":
            args += _drafts()
        elif p in ("check_colloquial_docx", "check_numbering"):
            out_dir = next(ROOT.glob("projects/20260806_*/输出"), None)
            if out_dir is None:
                continue
            args.append(str(out_dir))
        elif p == "check_chapter_shape":
            calc = next(ROOT.glob("projects/20260806_*/草稿/*成本与收益测算*.md"), None)
            if calc is None:
                continue          # 本项目无测算章，条件性启用
            args.append(str(calc))
        elif p == "build_cost_model":
            base = next(ROOT.glob("projects/20260806_*/配置/测算基准.json"), None)
            if base is None:
                continue
            args += ["verify", str(base)]
        out.append((p, args))
    return out


# 环境噪声：不是稿子的问题，也不该固化进基线。
# Word 开着文件时会在 输出/ 留 `~$` 锁文件，布局闸据此报 ERROR——
# 那是真 ERROR（出件时确实该拦），但它随 Word 关闭而消失，
# 把它写进基线等于让基线记录"我测的那一刻用户正好开着 Word"。
TRANSIENT = {"check_layout": "Word 锁文件"}


def _measure() -> tuple[dict, dict]:
    """返回 (可比对的快照, 因环境噪声跳过的 {闸: 原因})。"""
    snap, skipped = {}, {}
    for name, args in _gates():
        r = subprocess.run([sys.executable, *args], capture_output=True, text=True)
        mark = TRANSIENT.get(name)
        if mark and mark in r.stdout:
            skipped[name] = mark
            continue
        hits = sum(1 for ln in r.stdout.splitlines() if ln.strip().startswith("·"))
        snap[name] = {"exit": r.returncode, "hits": hits}
    return snap, skipped


def test_structure_metrics_stable():
    """章数、图数、表数、公式数——结构量变了要被看见。"""
    if not SNAPSHOT.exists():
        pytest.skip("无基线，先跑 --accept")
    base = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    import re
    drafts = [Path(p) for p in _drafts()]
    cur = {
        "章数": len(drafts),
        "图数": sum(len(re.findall(r"^\[IMAGE", f.read_text(encoding="utf-8"), re.M))
                    for f in drafts),
        "表数": sum(len(re.findall(r"^\[TABLE", f.read_text(encoding="utf-8"), re.M))
                    for f in drafts),
        "公式数": sum(len(re.findall(r"^```formula", f.read_text(encoding="utf-8"), re.M))
                     for f in drafts),
    }
    assert cur == base["结构"], f"结构量与基线不符：\n  当前 {cur}\n  基线 {base['结构']}"


def test_gate_results_match_baseline():
    """每个闸的退出码与命中数都要与基线一致。"""
    if not SNAPSHOT.exists():
        pytest.skip("无基线，先跑 --accept")
    base = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["闸"]
    cur, skipped = _measure()
    for name, why in skipped.items():
        print(f"  ⏭  {name} 因环境噪声跳过：{why}")
    diffs = []
    for name in sorted(set(base) | set(cur)):
        if name in skipped:
            continue
        b, c = base.get(name), cur.get(name)
        if b != c:
            diffs.append(f"{name}: 基线 {b} → 当前 {c}")
    assert not diffs, "闸的结果与基线不符（改动让它多报或少报了）：\n  " + "\n  ".join(diffs)


def test_all_active_gates_are_runnable():
    """清单里标 active 的闸必须能跑起来——不能有 import 错误之类。"""
    for name, args in _gates():
        r = subprocess.run([sys.executable, *args], capture_output=True, text=True)
        assert r.returncode in (0, 1, 2), f"{name} 返回了协议外的退出码 {r.returncode}"
        assert "Traceback" not in r.stderr, f"{name} 抛异常：\n{r.stderr[:300]}"


if __name__ == "__main__":
    import re
    SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
    drafts = [Path(p) for p in _drafts()]
    from conftest import point_current_project
    _root = next(p for p in ROOT.glob(ANCHOR_GLOB) if p.is_dir())
    _ctx = point_current_project(_root)
    _ctx.__enter__()
    snap = {
        "说明": "集成回归基线（对着锚点项目 " + _root.name + " 测出）。"
                "改动让某个闸多报或少报，测试会指出来；确认无误后跑 --accept 更新。",
        "结构": {
            "章数": len(drafts),
            "图数": sum(len(re.findall(r"^\[IMAGE", f.read_text(encoding="utf-8"), re.M))
                        for f in drafts),
            "表数": sum(len(re.findall(r"^\[TABLE", f.read_text(encoding="utf-8"), re.M))
                        for f in drafts),
            "公式数": sum(len(re.findall(r"^```formula", f.read_text(encoding="utf-8"), re.M))
                         for f in drafts),
        },
        "闸": _measure()[0],
    }
    _ctx.__exit__(None, None, None)
    SNAPSHOT.write_text(json.dumps(snap, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"✅ 基线已记录 → {SNAPSHOT.name}")
    print(json.dumps(snap["结构"], ensure_ascii=False))
    for k, v in snap["闸"].items():
        print(f"  {k:28s} exit={v['exit']} hits={v['hits']}")
