#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""PreToolUse 钩子：写命中 skill 的文件前，先确认已通读该 skill（问题清单 N12）。

**为什么是钩子而不是闸**：闸判"写出来的东西合不合格"，判不了"动手前有没有先看 skill"。
`skills/方案总纲` 的「⓪ Skill 优先」是铁律，但此前全靠执行者自觉——长会话里一跳步，
后面几道内容闸只查表面形态（口语/颗粒度/体例），全绿灯反而替跳步背书：
skill 没读、必跑的脚本没跑，输出却"达标"。本钩子把那条铁律变成硬机制。

**做法**：`Write|Edit|MultiEdit` 命中触发表时，若当前项目下没有 `配置/.skill_ack_<skill名>`，
则 **exit 2 阻断**，并在 stderr 打印三件事——必读的 SKILL.md、该 skill 里登记的必跑命令、
解锁命令。确认读过并按其流程走之后 `touch 配置/.skill_ack_<skill名>` 即放行，**一项目一确认**，
不是每次写都拦。

**判据只看两样**：`tool_input.file_path` 与本次写入内容。除此之外不猜、不扫全项目。
命中不了、拿不到载荷、任何异常 → **一律 exit 0**：钩子挂在所有写操作上，
误伤一次就会被整个关掉，宁可漏拦不可错拦。

**作用域只到当前项目**（`.current_project` 指向的那个目录）。写 `lib/` `assets/` `docs/`
一律放行——测试与子代理大量改框架层文件，拦它们等于让 harness 自己不能维护。

必跑命令不在本文件里硬写，而是**从 SKILL.md 正文里抽命令行**：判据的真源是 skill 自己，
钩子只做搬运。skill 改了流程，提示自动跟着改，不会出现"钩子说的和 skill 说的不一样"。
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

HARNESS_ROOT = Path(__file__).resolve().parents[2]
SKILLS_DIR = HARNESS_ROOT / "skills"

# 目录名兼容：项目内目录正由中英混用统一为全中文，两种都要认（同 `_paths._DIR_ALIASES`）。
_CONF_DIRS = ("配置", "config")


# ── 触发表：路径模式 → skill ────────────────────────────────────────────────
# 顺序即优先级，第一个命中者生效。`测算` 排在 `草稿` 之前，
# 因为「草稿/06_测算.md」既是草稿也是测算章，而测算章的铁律（数字只许引用锁定载荷）
# 比撰写流程更硬，先拦那一条。
def _hit_收益测算(rel: str) -> bool:
    if rel in ("配置/测算模型.json", "config/测算模型.json"):
        return True
    return rel.startswith("草稿/") and rel.endswith(".md") and "测算" in Path(rel).name


def _hit_逐块撰写(rel: str) -> bool:
    return rel.startswith("草稿/") and rel.endswith(".md")


def _hit_方案总纲(rel: str) -> bool:
    return rel.startswith("预处理/") and rel.endswith(".md") and Path(rel).name.startswith("大纲")


TRIGGERS: tuple[tuple[str, str, object], ...] = (
    ("收益测算", "写测算模型或测算章草稿", _hit_收益测算),
    ("逐块撰写", "写正文草稿", _hit_逐块撰写),
    ("方案总纲", "写大纲（大纲先行阶段）", _hit_方案总纲),
)

# 命令行抽取：只认这三种运行器开头的一行，遇 `|`（表格列分隔）、反引号、`#`（行内注释）即止。
_CMD_RE = re.compile(r"(?:python3|node|npm run)[ \t]+[^\n`|#]+")
_MAX_CMDS = 8


def project_root() -> Path | None:
    """`.current_project` 指向的项目根；未指向有效项目时返回 None（＝谁都不拦）。

    这里**每次现读盘上的文件**，不用 `_paths.DATA_ROOT`——那是 import 期求值的模块常量，
    钩子虽是一次性子进程无所谓，但测试要在进程内切当前项目，现读才跟得上。
    另外 `_paths.data_root()` 在指针失效时会回退到 harness 根，那会把整个框架层
    当成"当前项目"，与本钩子"只管项目内"的作用域相反，所以这里不复用它的回退分支。
    """
    cp = HARNESS_ROOT / ".current_project"
    try:
        if not cp.exists():
            return None
        rel = cp.read_text(encoding="utf-8").strip()
        if not rel:
            return None
        p = (HARNESS_ROOT / rel).resolve()
        return p if p.is_dir() else None
    except Exception:
        return None


def rel_in_project(file_path: str, root: Path) -> str | None:
    """文件相对当前项目根的 posix 路径；不在项目内返回 None。"""
    try:
        p = Path(file_path)
        if not p.is_absolute():
            p = (Path.cwd() / p)
        return p.resolve().relative_to(root).as_posix()
    except Exception:
        return None


def ack_path(root: Path, key: str) -> Path:
    for name in _CONF_DIRS:
        if (root / name).is_dir():
            return root / name / f".skill_ack_{key}"
    return root / _CONF_DIRS[0] / f".skill_ack_{key}"


def required_commands(key: str) -> list[str]:
    """从 `skills/<key>/SKILL.md` 抽必跑命令行，按脚本去重、保留首次出现的那条。"""
    md = SKILLS_DIR / key / "SKILL.md"
    try:
        text = md.read_text(encoding="utf-8")
    except Exception:
        return []
    out: list[str] = []
    seen: set[str] = set()
    for m in _CMD_RE.finditer(text):
        cmd = " ".join(m.group(0).split()).rstrip("，。；、")
        parts = cmd.split()
        sig = " ".join(parts[:2])          # 「python3 lib/scripts/x.py」「npm run 预检」
        if sig in seen:
            continue
        seen.add(sig)
        out.append(cmd)
        if len(out) >= _MAX_CMDS:
            break
    return out


def new_text(evt: dict) -> str:
    """本次写入的新内容（当前触发表未用到，保留为内容型信号的唯一入口）。"""
    ti = evt.get("tool_input") or {}
    tool = evt.get("tool_name", "")
    if tool == "Write":
        return ti.get("content") or ""
    if tool == "Edit":
        return ti.get("new_string") or ""
    if tool == "MultiEdit":
        return "\n".join((e.get("new_string") or "") for e in (ti.get("edits") or []))
    return ""


def message(key: str, why: str, ack: Path, root: Path) -> str:
    cmds = required_commands(key)
    lines = [
        f"【skill 硬匹配闸】本次{why}，命中 skill《{key}》——动手前先按 skill 走，别凭印象直接写。",
        f"① 通读 skills/{key}/SKILL.md（`skills/方案总纲` ⓪ 铁律：有对应 skill 就先读再干）。",
    ]
    if cmds:
        lines.append(f"② 该 skill 登记的必跑命令（在 {HARNESS_ROOT} 下跑）：")
        lines += [f"     {c}" for c in cmds]
    else:
        lines.append("② 该 SKILL.md 未登记命令行，按其正文流程执行。")
    try:
        shown = ack.relative_to(root).as_posix()
    except Exception:
        shown = str(ack)
    lines += [
        f"③ 确认已通读并按其流程执行后，解锁：`touch {shown}`（在项目根 {root} 下），",
        "   或直接 `touch " + str(ack) + "`。一项目确认一次，之后本 skill 不再拦。",
    ]
    return "\n".join(lines)


def evaluate(evt: dict) -> tuple[int, str]:
    if evt.get("tool_name") not in ("Write", "Edit", "MultiEdit"):
        return 0, ""
    fp = (evt.get("tool_input") or {}).get("file_path") or ""
    if not fp:
        return 0, ""
    root = project_root()
    if root is None:
        return 0, ""
    rel = rel_in_project(fp, root)
    if rel is None:
        return 0, ""                      # 框架层（lib/ assets/ docs/）与别的项目：放行
    for key, why, hit in TRIGGERS:
        if not hit(rel):
            continue
        ack = ack_path(root, key)
        if ack.exists():
            return 0, ""
        return 2, message(key, why, ack, root)
    return 0, ""


def main() -> int:
    try:
        raw = sys.stdin.read()
        evt = json.loads(raw) if raw.strip() else {}
        if not isinstance(evt, dict):
            return 0
        code, out = evaluate(evt)
    except Exception:
        return 0                          # 异常不误伤：钩子挂在所有写操作上
    if code == 2:
        sys.stderr.write(out + "\n")
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
