#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""正式出件的结构性约束与事务语义。

**核心断言是"失败时什么都没变"**：任一步返 2，`输出/` 的内容、mtime、
产物台账三者都必须原样。旧流水线是"生成器直接写 输出/"，
一旦回扫不过，不合格的 docx 已经躺在正式目录里了。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"


# ── 结构性约束：生成器代码里不能有任何写 输出/ 的路径 ──────────────────────
def test_generator_cannot_write_output_dir():
    """环境变量方案（RELEASE=1）不算强制——谁都能设。

    唯一可靠的做法是：生成器的产物路径只能来自 release 传进来的暂存目录。
    """
    src = (SCRIPTS / "generate_docx.js").read_text(encoding="utf-8")
    code = [ln for ln in src.splitlines()
            if not ln.strip().startswith(("//", "*", "/*"))]
    # 允许注释里提"输出/"（要解释为什么不写它），但代码里不能拼出这个目录
    bad = [ln for ln in code if re.search(r'path\.join\([^)]*["\']输出["\']', ln)]
    assert not bad, f"生成器仍有写 输出/ 的路径：{bad}"
    assert "HARNESS_STAGE_DIR" in src, "生成器未接受 release 指定的暂存目录"


def test_release_is_the_only_component_that_replaces_into_output():
    """全仓库只有 release.py 能做原子移入。"""
    movers = []
    for f in SCRIPTS.glob("*.py"):
        s = f.read_text(encoding="utf-8")
        if "os.replace(" in s and f.name != "release.py":
            movers.append(f.name)
    assert not movers, f"这些脚本也在做原子移入：{movers}"


def test_no_force_overwrite_anywhere():
    """FORCE_OVERWRITE 与"不提供强制覆盖旁路"直接矛盾，必须全仓绝迹。"""
    # 查**实际使用**而非文字出现——注释里要解释"为什么删掉它"，那是应当保留的。
    use = re.compile(r"(?:process\.env|os\.environ|getenv)[\.\[(][\"']?FORCE_OVERWRITE")
    hits = []
    for f in list(SCRIPTS.glob("*.py")) + list(SCRIPTS.glob("*.js")):
        if use.search(f.read_text(encoding="utf-8")):
            hits.append(str(f.relative_to(ROOT)))
    # skill 文档里不得再教人用它
    for f in (ROOT / "skills").rglob("*.md"):
        t = f.read_text(encoding="utf-8")
        if "FORCE_OVERWRITE=1" in t and "已从代码里删除" not in t and "已经没有了" not in t:
            hits.append(str(f.relative_to(ROOT)))
    assert not hits, f"仍有 FORCE_OVERWRITE 旁路：{hits}"


def test_staging_dir_is_unique_per_release():
    """暂存目录用 mkdtemp 原子创建——时间戳会碰撞，且会诱使 release 去扫目录。"""
    s = (SCRIPTS / "release.py").read_text(encoding="utf-8")
    assert "mkdtemp" in s, "暂存目录未用 mkdtemp 创建"
    assert "只接生成器返回的**精确路径**" in s or "精确路径" in s


def test_draft_sync_runs_after_generation():
    """check_draft_sync 在 输出/ 无 docx 时返 2，放生成前会阻断首次出件。"""
    s = (SCRIPTS / "release.py").read_text(encoding="utf-8")
    gen_at = s.index("② 生成到暂存目录")
    sync_at = s.index("check_draft_sync.py")
    assert sync_at > gen_at, "check_draft_sync 必须排在生成之后"


def test_guard_has_no_first_run_bypass():
    """「台账不存在时首次放行」必须删掉——目标已存在而登记缺失恰恰更可疑。"""
    s = (SCRIPTS / "release.py").read_text(encoding="typing" and "utf-8")
    assert "无法确认它是不是本流水线产出" in s
    assert "更该拦" in s or "恰恰说明它来路不明" in s


# ── 路径逃逸：三条都不得改变 输出/ ─────────────────────────────────────────
# 原先这两条改 `projects/20260806_*/配置/项目配置.json`，而 `generate_docx.js` 的
# `dataRoot()` 读的是 `.current_project` 指向的项目——当前项目不是算电协同时，
# **改坏的配置根本没被读到**，生成器照常出件返 0，断言 `== 2` 必红；
# 更糟的是它会往当时的当前项目里真写一份 docx（实测：临港物流园区的 中间件/待发布/ 平白多出交付件）。
# 现在改成：`as_current_project` 造的最小项目既是被改的那份配置，也是生成器读的那份。
@pytest.fixture
def cfg_file(as_current_project) -> Path:
    return as_current_project / "配置" / "项目配置.json"


def _out_state(project: Path | None = None) -> tuple:
    """输出/ 的（名、大小、mtime）快照。默认看当前用例的最小项目。"""
    if project is None:
        return ()
    d = project / "输出"
    if not d.exists():
        return ()
    return tuple(sorted((p.name, p.stat().st_size, int(p.stat().st_mtime))
                        for p in d.iterdir()))


def _gen() -> subprocess.CompletedProcess:
    return subprocess.run(["node", str(SCRIPTS / "generate_docx.js"), "all"],
                          capture_output=True, text=True, cwd=ROOT)


def test_escaping_output_dir_is_rejected(as_current_project, cfg_file):
    """把配置里的输出目录写成 `../..`，生成器必须拒绝，且 输出/ 不变。"""
    before = _out_state(as_current_project)
    d = json.loads(cfg_file.read_text(encoding="utf-8"))
    d["输出目录"] = "../.."
    cfg_file.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    r = _gen()
    assert r.returncode == 2, f"含 .. 的输出目录应被拒绝，实际 {r.returncode}：{r.stdout[-300:]}"
    assert _out_state(as_current_project) == before, "输出/ 不应有任何变化"


def test_escaping_output_name_is_rejected(as_current_project, cfg_file):
    """单文件输出名写成 `../x.docx` 同理。"""
    before = _out_state(as_current_project)
    d = json.loads(cfg_file.read_text(encoding="utf-8"))
    d["单文件输出名"] = "../逃逸.docx"
    cfg_file.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    r = _gen()
    assert r.returncode == 2, f"含 .. 的输出名应被拒绝，实际 {r.returncode}：{r.stdout[-300:]}"
    assert not (as_current_project.parent / "逃逸.docx").exists()
    assert _out_state(as_current_project) == before


def test_clean_config_generates_into_staging_not_output(as_current_project):
    """反面：配置干净时生成器要能出件，而且只落 中间件/待发布/，不碰 输出/。

    没有这条，上面两个"应被拒绝"就可能因为别的原因（草稿缺失、配置读不到）
    恰好也返 2，看起来绿实际什么都没验到。
    """
    before = _out_state(as_current_project)
    r = _gen()
    assert r.returncode == 0, f"干净配置应能出件：{r.stdout[-400:]}{r.stderr[-300:]}"
    assert (as_current_project / "中间件" / "待发布" / "最小项目.docx").exists()
    assert _out_state(as_current_project) == before, "生成器不得写 输出/"


# ── 闸清单驱动 ─────────────────────────────────────────────────────────────
def test_release_consumes_only_active_gates():
    """清单里可能登记着尚未创建的程序，release 只跑 active 的。"""
    s = (SCRIPTS / "release.py").read_text(encoding="utf-8")
    assert '状态"] == "active"' in s
    assert '进release' in s


def test_release_runs_full_gate_chain():
    """v3 的闸链漏了 layout / case_reference / 测算回归 / formula_sanity。"""
    s = (SCRIPTS / "release.py").read_text(encoding="utf-8")
    for prog in ("check_contract_integrity.py", "check_case_reference.py",
                 "check_layout.py", "check_colloquial.py", "check_granularity.py",
                 "check_report_style.py", "check_formula_sanity.py",
                 "check_fact_safety.py", "check_colloquial_docx.py",
                 "check_numbering.py", "check_draft_sync.py"):
        assert prog in s, f"release 闸链漏了 {prog}"


def test_prerelease_backup_is_auto_named():
    """发布前备份是 release **自动**产生的，命名必须匹配自动快照模式。

    实测：命名为 `…-发布前` 时不匹配 `AUTO_SNAPSHOT`，被布局闸当成人工归档
    而永不清理——三次发布就把备份从 48 MB 涨回 142 MB。
    "自动产生却按人工归档保护"是保留策略里最容易漏的一格。
    """
    import sys as _s
    _s.path.insert(0, str(SCRIPTS))
    import check_layout as L
    s = (SCRIPTS / "release.py").read_text(encoding="utf-8")
    m = re.search(r'f"\{ts\}-([^"]+)"', s)
    assert m, "未找到发布前备份的命名"
    assert L.AUTO_SNAPSHOT.match(f"2026-01-01T00-00-00-{m.group(1)}"), \
        f"发布前备份命名 `{m.group(1)}` 不匹配自动快照模式，会被当成人工归档永不清理"


def test_dry_run_does_not_touch_output(as_current_project):
    """--dry-run 只跑源码闸，绝不生成、绝不发布。

    在最小项目上跑：真实项目的 输出/ 不该被测试当成观察对象，
    否则"没变化"既可能是 dry-run 守规矩，也可能是当前项目根本不是它。
    """
    before = _out_state(as_current_project)
    subprocess.run([sys.executable, str(SCRIPTS / "release.py"), "--dry-run"],
                   capture_output=True, text=True)
    assert _out_state(as_current_project) == before


# ── 装配（P4）正门与发布复用（A3b）─────────────────────────────────────────
# 缺口原样：P4 的产物是暂存件，可暂存目录由 release `mkdtemp` 建、发布或失败后
# `rmtree` 删——没有任何命令能留下它，P5 跑完还会顺手删掉。下面两条钉住新契约：
# 成功装配留件 + 写清单；失败一律不留清单（半成品不许留下"装配过"的痕迹）。
def _release(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(SCRIPTS / "release.py"), *args],
                          capture_output=True, text=True, cwd=ROOT)


def test_stage_only_留下暂存件与清单且不碰输出(as_current_project):
    import release as REL
    before = _out_state(as_current_project)
    r = _release("--stage-only")
    assert r.returncode < 2, r.stdout[-1500:]

    d = json.loads((as_current_project / "中间件" / "待发布"
                    / REL.装配清单名).read_text(encoding="utf-8"))
    staged = as_current_project / d["docx"]
    assert staged.is_file(), d
    assert d["sha256"] == REL.sha256_of(staged)
    assert d["已发布"] is None
    assert _out_state(as_current_project) == before, "--stage-only 不得写 输出/"


def test_stage_only_回扫不过时不写清单也不留暂存件(as_current_project):
    """半成品若留下清单，`status` 会把 P4 判成 PASS——那正是"空过"。"""
    import release as REL
    draft = sorted((as_current_project / "草稿").glob("*.md"))[0]
    draft.write_text("# 违规的一级标题\n\n" + draft.read_text(encoding="utf-8"),
                     encoding="utf-8")
    r = _release("--stage-only")
    assert r.returncode == 2, r.stdout[-1500:]
    assert not (as_current_project / "中间件" / "待发布" / REL.装配清单名).exists()
    assert not list((as_current_project / "中间件" / "待发布").glob("rel-*"))


def test_reuse_staged_发布后暂存件与清单都还在(as_current_project):
    """复用发布走"复制一份再原子移入"：搬走暂存件等于发布一次就毁掉 P4 的产物。"""
    import release as REL
    assert _release("--stage-only").returncode < 2
    mf = as_current_project / "中间件" / "待发布" / REL.装配清单名
    staged = as_current_project / json.loads(mf.read_text(encoding="utf-8"))["docx"]
    sha = REL.sha256_of(staged)

    r = _release("--reuse-staged")
    assert r.returncode < 2, r.stdout[-1500:]
    assert "复用最近装配件" in r.stdout, r.stdout[-1500:]
    out = list((as_current_project / "输出").glob("*.docx"))
    assert len(out) == 1 and REL.sha256_of(out[0]) == sha, "发布出去的不是那份装配件"
    assert staged.is_file(), "暂存件被搬走了——下次 status 又会把 P4 判成缺产物"

    d = json.loads(mf.read_text(encoding="utf-8"))
    assert d["已发布"] == f"输出/{out[0].name}", d
    assert d["sha256"] == sha, "发布回填不该动装配件的身份"
