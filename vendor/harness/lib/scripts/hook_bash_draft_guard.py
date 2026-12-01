#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PostToolUse(Bash) 钩子：堵「Bash 落盘绕过内容钩子」的漏（A4 前半，问题清单 N6）。

为什么要它（实测）：四道内容钩子（口语/颗粒度/报告体/公式）都挂在 Write|Edit|MultiEdit 上，
2026-09-07 我全程用 `cat > 草稿/x.md <<EOF` 落盘，四道钩子零触发——机制形同虚设。
子代理回传、脚本拼接（assemble）、heredoc 都走 Bash，这条口子不堵，钩子就只管"用 Write 写的人"。

做法：**挂在文件变化上，不挂在工具名上**（规划设计原则 5）。
  1. 每次 Bash 结束后，对 `.current_project` 的 `草稿/*.md` 算 md5，与 `中间件/.草稿快照.json` 比对；
  2. 首次无快照 → 只建快照、不判（避免开场一堵墙）；
  3. 有变动/新增的文件 → 逐个调四道内容闸（`--hook` 模式），**只消费退出码**：
       任一返 2 → 本钩子返 2，把闸的输出转给写作者；只有 1 → 打印提示、返 0；
  4. 无论判定如何，快照更新到当前状态（同一改动不重复报）。

不判的情形（一律返 0）：非 Bash 事件、`.current_project` 失效、`草稿/` 不存在、异常。
逃生口：项目 `配置/flow_guard_off` 存在 → 只提示不阻断（与 A4 后半的流程守卫共用同一开关）。

🔴 钩子只调闸、只消费退出码，不自带判据（`test_gate_protocol.py` 两条元测试会核）。
"""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = Path(__file__).resolve().parent
sys.path.insert(0, str(SCRIPTS))


def _has_formula(path: Path) -> bool:
    """转调 check_formula_syntax.has_formula；它不在时按"有公式"处理。

    宁可多跑一次闸也不要静默跳过——跳过的症状是"含公式的稿子从此不过公式闸"，
    而多跑一次的代价只是几十毫秒。**延迟 import**：本钩子挂在所有 Bash 事件上，
    import 期抛异常会把整棵树的 Bash 都染红。
    """
    try:
        from check_formula_syntax import has_formula
        return has_formula(path)
    except Exception:  # noqa: BLE001
        return True

# 内容闸：与 .claude/settings.json 上 PostToolUse(Write|Edit) 挂的那几个钩子一一对应。
# 这里直接调闸脚本（不是调 hook_*.py）——钩子的 payload 形态是按 Write 设计的，
# 绕一层反而要伪造 tool_input；闸本身的 --hook 模式已按闸清单过滤命中键。
# 公式两道（健全性=内容层、语法=语法层）与 hook_formula 挂的是同一对，
# 两条路径（Write 落盘 / Bash 落盘）判的必须是同一份判据，否则 Bash 就成了旁路。
CONTENT_GATES = [
    ("口语", "check_colloquial.py", []),
    ("颗粒度", "check_granularity.py", []),
    ("报告体", "check_report_style.py", ["--hook"]),
    ("公式", "check_formula_sanity.py", ["--hook"]),
    ("公式语法", "check_formula_syntax.py", ["--hook"]),
]
# 只对含公式的文件跑的那几道。"有没有公式"的判断只有一处实现（见 check_formula_syntax）。
FORMULA_GATES = {"check_formula_sanity.py", "check_formula_syntax.py"}


def _current_project() -> Path | None:
    cp = ROOT / ".current_project"
    if not cp.exists():
        return None
    rel = cp.read_text(encoding="utf-8").strip()
    if not rel:
        return None
    p = Path(rel) if Path(rel).is_absolute() else (ROOT / rel)
    p = p.resolve()
    return p if p.is_dir() else None


def _draft_dir(project: Path) -> Path | None:
    for name in ("草稿",):
        d = project / name
        if d.is_dir():
            return d
    return None


def _md5(p: Path) -> str:
    return hashlib.md5(p.read_bytes()).hexdigest()


def _snapshot_path(project: Path) -> Path:
    d = project / "中间件"
    d.mkdir(parents=True, exist_ok=True)
    return d / ".草稿快照.json"


def _load_snapshot(p: Path) -> dict[str, str] | None:
    if not p.exists():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except Exception:  # noqa: BLE001
        return None


def _run_gate(prog: str, extra: list[str], target: Path) -> tuple[int, str]:
    proc = subprocess.run(
        [sys.executable, str(SCRIPTS / prog), str(target), *extra],
        capture_output=True, text=True, cwd=str(ROOT),
    )
    out = (proc.stdout or "").strip() or (proc.stderr or "").strip()
    return proc.returncode, out


def main() -> int:
    try:
        payload = json.load(sys.stdin)
    except Exception:  # noqa: BLE001
        return 0
    if payload.get("tool_name") != "Bash":
        return 0

    project = _current_project()
    if project is None:
        return 0
    drafts = _draft_dir(project)
    if drafts is None:
        return 0

    files = sorted(p for p in drafts.glob("*.md") if not p.name.startswith("_"))
    current = {p.name: _md5(p) for p in files}
    snap_file = _snapshot_path(project)
    before = _load_snapshot(snap_file)

    # 首次：只建快照，不判。开场对着一整套草稿报一堵墙没有意义，
    # 这道钩子管的是「从现在起谁改了什么」。
    if before is None:
        snap_file.write_text(json.dumps(current, ensure_ascii=False, indent=1), encoding="utf-8")
        return 0

    changed = [name for name, h in current.items() if before.get(name) != h]
    snap_file.write_text(json.dumps(current, ensure_ascii=False, indent=1), encoding="utf-8")
    if not changed:
        return 0

    soft = (project / "配置" / "flow_guard_off").exists()
    worst = 0
    report: list[str] = []
    for name in changed:
        target = drafts / name
        # 流程守卫（A4 后半）：Bash 落盘的草稿同样要过产物级依赖，判据在 harness_run 只此一份。
        if not name.startswith("_"):
            try:
                import hook_flow_guard as FG
                missing = FG._hr().draft_missing_depends(name)
            except Exception:  # noqa: BLE001
                missing = []
            if missing:
                worst = max(worst, 2)
                report.append("❌ 流程守卫 · " + name + "（exit=2）\n" +
                              "\n".join("     " + ln for ln in FG.guide_for(name, missing).splitlines()))
        for label, prog, extra in CONTENT_GATES:
            if not (SCRIPTS / prog).exists():
                continue
            # 公式两道闸只对含公式的文件跑——绝大多数章节没有公式
            if prog in FORMULA_GATES and not _has_formula(target):
                continue
            rc, out = _run_gate(prog, extra, target)
            if rc == 0:
                continue
            worst = max(worst, rc)
            mark = "❌" if rc >= 2 else "⚠️"
            lines = [ln for ln in out.splitlines() if ln.strip()][:12]
            report.append(f"{mark} {label}闸 · {name}（exit={rc}）\n" + "\n".join("     " + ln for ln in lines))

    if not report:
        return 0

    head = f"【Bash 落盘补检】{project.name}：本次 Bash 改动了 {len(changed)} 份草稿（{'、'.join(changed)}），内容闸补跑结果："
    body = head + "\n" + "\n".join(report)
    if worst >= 2 and not soft:
        print(body + "\n阻断级命中：Bash 落盘不豁免内容闸。按闸的提示改完再继续（逃生口：配置/flow_guard_off，留痕）。",
              file=sys.stderr)
        return 2
    print(body + ("\n（flow_guard_off 生效：只提示不阻断）" if soft and worst >= 2 else ""), file=sys.stderr)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # noqa: BLE001
        sys.exit(0)   # 钩子异常一律不阻断，避免误伤
