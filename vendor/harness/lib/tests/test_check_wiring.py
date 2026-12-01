#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""接线自检闸的回归测试。

在 `tmp_path` 里造一个**迷你仓库**（几个假脚本 + 假 settings.json + 假 skill md
+ 假契约），而不是对着真仓库断言——真仓库每落一个工作包，孤儿与幽灵的清单就变一次，
拿它当基准的测试第二天就红。迷你仓库让判据本身可被钉死。

本测试**不读也不改 `.current_project`**：`check_wiring.py` 的根由 `--root` 显式给定，
它压根不经过 `_paths`。

两组断言各管一头：
  ① 该报的报出来——五条归属渠道各一个正例、孤儿两个（含"只被测试覆盖"那个）、
     幽灵三类各一个；
  ② 不该报的别报——这才是判据的成本所在。四个近形反例全部必须放行：
     全仓存在的开关、跨 harness 对照的脚本名、不带反引号的顺口提及、
     省略共同前缀的命中键简写。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

GATE = Path(__file__).resolve().parents[1] / "scripts" / "check_wiring.py"


def _w(p: Path, s: str) -> None:
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(s, encoding="utf-8")


def _run(root: Path) -> tuple[int, dict]:
    proc = subprocess.run([sys.executable, str(GATE), "--root", str(root), "--json"],
                          capture_output=True, text=True)
    assert proc.stdout.strip(), f"闸无输出：{proc.stderr}"
    return proc.returncode, json.loads(proc.stdout)


def _base_repo(root: Path) -> None:
    """五条归属渠道各配一个正例，且全部干净——没有孤儿也没有幽灵。"""
    s = root / "lib" / "scripts"

    # 渠道 1：被 release.py 以 subprocess 字符串引用
    _w(s / "release.py", '''#!/usr/bin/env python3
"""正式出件。"""
import subprocess, sys
GATES = ["check_used.py"]
def main():
    for g in GATES:
        subprocess.run([sys.executable, g])
    if "--real" in sys.argv:
        pass
    return 0
''')
    # verify_all.py 2026-09-07 已并入 release --dry-run 并删除（C6），入口只剩 release.py
    _w(s / "check_used.py", '''#!/usr/bin/env python3
"""被 release 调用的闸。"""
import sys
sys.path.insert(0, ".")
import lib_used
hits = []
def scan():
    hits.append(("symbol_two_units", "x"))
    return lib_used
''')

    # 渠道 2：钩子挂在 .claude/settings.json
    _w(s / "hook_x.py", '"""钩子。"""\nprint("hook")\n')
    _w(root / ".claude" / "settings.json", json.dumps({
        "hooks": {"PostToolUse": [{"matcher": "Write", "hooks": [
            {"type": "command", "command": "python3 lib/scripts/hook_x.py"}]}]}},
        ensure_ascii=False))

    # 渠道 3：被别的脚本 import
    _w(s / "lib_used.py", '"""被 import 的库件。"""\ndef load_wordlist():\n    return {}\n')

    # 渠道 4：被 skill 以命令形式（带后缀）提及
    _w(s / "tool_by_skill.py", '"""skill 里点名跑的工具。"""\nprint(1)\n')
    _w(root / "skills" / "总纲" / "SKILL.md",
       "# 总纲\n\n```bash\npython3 lib/scripts/tool_by_skill.py\n```\n")

    # 渠道 5：package.json 的 scripts
    _w(s / "gen.js", '// 生成器\nconsole.log("gen");\n')
    _w(root / "package.json", json.dumps({
        "scripts": {"gen": "node lib/scripts/gen.js", "出件": "python3 lib/scripts/release.py"}},
        ensure_ascii=False))

    # 下划线内部件：不进候选，虽然谁都没提它
    _w(s / "_internal.py", '"""私有零件。"""\nX = 1\n')

    _w(root / "assets" / "contracts" / "闸清单.json", json.dumps(
        {"检查项": [{"程序": "check_used", "检查项ID": "U-001", "命中键": "常规档薄小节",
                     "级别": "阻断", "进dry_run": True, "进release": True,
                     "进hook": False, "状态": "active"}]}, ensure_ascii=False))
    _w(root / "assets" / "contracts" / "契约.md", "# 契约\n\n正文。\n")


# ── ① 该报的报出来 ────────────────────────────────────────────────────────
def test_干净仓库全清且返0(tmp_path: Path) -> None:
    _base_repo(tmp_path)
    rc, d = _run(tmp_path)
    assert d["孤儿"] == [], f"五条归属渠道应各自生效，实际报出：{d['孤儿']}"
    assert d["幽灵"] == [], f"干净仓库不应有幽灵：{d['幽灵']}"
    assert rc == 0


def test_孤儿判出_零引用与只被测试覆盖(tmp_path: Path) -> None:
    _base_repo(tmp_path)
    s = tmp_path / "lib" / "scripts"
    _w(s / "check_orphan.py", '"""谁都没调过。"""\nprint(1)\n')
    # 只被测试覆盖——测试证明它能跑，不证明有人跑它，仍判孤儿
    _w(s / "only_tested.py", '"""只有测试碰过。"""\nVALUE = 42\n')
    _w(tmp_path / "lib" / "tests" / "test_only.py",
       "import only_tested\n\n\ndef test_v():\n    assert only_tested.VALUE == 42\n")

    rc, d = _run(tmp_path)
    names = {r["脚本"] for r in d["孤儿"]}
    assert names == {"lib/scripts/check_orphan.py", "lib/scripts/only_tested.py"}, names
    only = next(r for r in d["孤儿"] if r["脚本"].endswith("only_tested.py"))
    assert only["仅测试覆盖"] is True, "报告要说明它是被测试覆盖但无人调用"
    assert rc == 2


def test_幽灵判出_三类各一(tmp_path: Path) -> None:
    _base_repo(tmp_path)
    s = tmp_path / "lib" / "scripts"
    # ① 开关：注释里指向一个全仓不存在的开关
    _w(s / "check_used.py", (s / "check_used.py").read_text(encoding="utf-8")
       + "\n# 改阈值前先重跑标定（见 --calibrate），别凭感觉调。\n")
    # ②③ 脚本名与规则名：契约里引用不存在的闸与命中键
    _w(tmp_path / "assets" / "contracts" / "契约.md",
       "# 契约\n\n"
       "颗粒度由 `check_missing.py` 负责。\n\n"
       "写后闸对此类段落报 `ghost_rule` WARN 属预期，不必消除。\n")

    rc, d = _run(tmp_path)
    got = {(g["类别"], g["引用"]) for g in d["幽灵"]}
    assert ("开关", "--calibrate") in got, got
    assert ("脚本", "check_missing") in got, got
    assert ("规则名", "ghost_rule") in got, got
    assert rc == 2
    pos = next(g for g in d["幽灵"] if g["引用"] == "ghost_rule")["位置"]
    assert pos.endswith(":5"), f"要报到行：{pos}"


# ── ② 不该报的别报（近形放行）────────────────────────────────────────────
@pytest.mark.parametrize("标签,契约正文", [
    # 全仓存在的开关：release.py 代码里有 `--real`，契约谈它不算幽灵
    ("跨脚本开关", "流水线永不使用 `--real`——闸自己按级别返 0/1/2。\n"),
    # 跨 harness 对照：那个脚本本来就不在本仓
    ("跨harness对照", "与投标 Harness 的 check_effective_thickness.py 的差异见下。\n"),
    # 不带反引号的顺口提及：函数名/配置键/符号下标，不是命中键
    ("无反引号提及", "闸复用 check_used.py 的 load_wordlist 与 case_id，不另立标准。\n"),
    # 省略共同前缀的并列简写：真键是 symbol_two_units
    ("命中键简写", "`two_units` 是跨公式判据，闸会报在文件级而非行级。\n"),
])
def test_近形反例必须放行(tmp_path: Path, 标签: str, 契约正文: str) -> None:
    _base_repo(tmp_path)
    _w(tmp_path / "assets" / "contracts" / "契约.md", f"# 契约\n\n{契约正文}")
    rc, d = _run(tmp_path)
    assert d["幽灵"] == [], f"{标签} 被误报成幽灵：{d['幽灵']}"
    assert rc == 0


def test_闸自身的注释不自造幽灵(tmp_path: Path) -> None:
    """check_wiring.py 的职责就是点名不存在的东西，它的散文必须自我豁免。"""
    _base_repo(tmp_path)
    import shutil
    shutil.copy2(GATE, tmp_path / "lib" / "scripts" / GATE.name)
    _w(tmp_path / "skills" / "总纲" / "SKILL.md",
       "# 总纲\n\n```bash\npython3 lib/scripts/tool_by_skill.py\n"
       "python3 lib/scripts/check_wiring.py\n```\n")
    rc, d = _run(tmp_path)
    assert d["幽灵"] == [], d["幽灵"]
    assert d["孤儿"] == [], d["孤儿"]
    assert rc == 0


def test_退出码只有0和2(tmp_path: Path) -> None:
    """接线断了就是断了，本闸不设提示级——见 assets/contracts/闸协议.md。"""
    _base_repo(tmp_path)
    assert _run(tmp_path)[0] == 0
    _w(tmp_path / "lib" / "scripts" / "check_orphan.py", '"""孤儿。"""\n')
    assert _run(tmp_path)[0] == 2
