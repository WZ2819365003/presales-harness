#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""阶段编排器的验收回归——规格第七节的七条判据各一条用例。

规格：`docs/A3_阶段编排器_STAGES定义_2026-09-07.md`。
每个用例自带一个 `mini_project`（conftest 现造的最小项目），**不借用真实项目、
不依赖 `.current_project` 原本指向谁**；需要被测代码把它认作当前项目时走
`as_current_project` / `point_current_project`，收尾逐字节还原（判据 7）。

判据 2 的第二处（草稿落盘时的钩子）归 A4，本文件只验 `run p3` 这一处；
两处共用同一个判据函数 `harness_run.draft_missing_depends`，不是两份实现。
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import build_mini_project, point_current_project

import harness_run as HR

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "lib" / "scripts" / "harness_run.py"


def _cli(*args: str) -> tuple[int, str]:
    """跑编排器 CLI，返回 (退出码, stdout+stderr)。"""
    proc = subprocess.run([sys.executable, str(SCRIPT), *args],
                          cwd=str(ROOT), capture_output=True, text=True)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


# ── 测算章项目：启用测算章 + 声明一章测算章（两源都标） ─────────────────────
大纲模板 = """# 最小项目大纲

**类型**：决策型报告

## 一、{甲}

| 节 | 写什么 | 图表 |
|---|---|---|
| 1.1 定位 | 夹具用，不承载业务含义 | |

## 二、{乙}

块型: 11 测算块　分量档: 重点

| 节 | 写什么 | 图表 |
|---|---|---|
| 2.1 投资匡算 | 由引擎渲染，正文不写自由数字 | 表2-1 |
"""


def _建测算章项目(tmp_path: Path):
    """决策型 + `测算章.启用=true` + 第二章两处都标成测算章的最小项目。

    P2 的三份产物一并补齐（大纲、配图图谱、大纲已确认），好让 `run p3` 能走到
    产物级依赖那一格——否则它会先被阶段门控挡下，验不到本判据。
    """
    甲, 乙 = "测试章甲", "成本与收益测算"
    root = build_mini_project(tmp_path / "projects", 章节标题=(甲, 乙), 测算章启用=True)
    conf = root / "配置"
    cfg = json.loads((conf / "项目配置.json").read_text(encoding="utf-8"))
    calc_key = next(k for k, c in cfg["章节"].items() if c["标题"] == 乙)
    cfg["章节"][calc_key]["测算章"] = True
    (conf / "项目配置.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    (root / "预处理" / "大纲.md").write_text(大纲模板.format(甲=甲, 乙=乙), encoding="utf-8")
    (conf / "配图图谱.json").write_text(json.dumps({"图": []}, ensure_ascii=False),
                                        encoding="utf-8")
    (conf / "大纲已确认").touch()
    return root, cfg["章节"][calc_key]["draft"], next(
        c["draft"] for k, c in cfg["章节"].items() if k != calc_key)


# ── 判据 1：P2 未 PASS 时 run p3 被拒 ───────────────────────────────────────
def test_判据1_P2未过时run_p3被拒并指出大纲已确认(as_current_project):
    rc, out = _cli("run", "p3")
    assert rc == 2, out
    assert "阶段门控" in out
    assert "大纲已确认" in out, "拒绝时必须点名大纲铁律的机器落点"
    assert "run p2" in out, "拒绝时必须印出正门命令"


# ── 判据 2：测算章草稿的产物级依赖 ─────────────────────────────────────────
def test_判据2_无锁定载荷时测算章草稿被拒而其余章放行(tmp_path, monkeypatch):
    root, calc_draft, other_draft = _建测算章项目(tmp_path)
    with point_current_project(root, monkeypatch):
        rc, out = _cli("run", "p2", "--force", "--reason", "夹具：跳过 P0/P1")
        assert rc == 0, out

        rc, out = _cli("run", "p3")
        assert rc == 2, out
        assert "产物级依赖未满足" in out
        assert calc_draft in out, "必须点名是哪一份草稿被挡下"
        assert "锁定载荷.json" in out
        assert "run p3a" in out, "必须印出正门命令"
        assert other_draft in out and "不受影响" in out, "非测算章草稿要明确放行"

        # 补上锁定载荷后，产物级依赖这一格不再挡路（后面的闸另算）
        (root / "配置" / "锁定载荷.json").write_text('{"默认": {}}', encoding="utf-8")
        rc2, out2 = _cli("run", "p3")
        assert "产物级依赖未满足" not in out2, out2


def test_判据2b_测算章两源不一致时报错并指出(tmp_path, monkeypatch):
    """大纲标了测算块、项目配置没标（或反之）→ 报出来，不静默按其中一处走。

    落点是 **P2**（规格第二节："两处必须一致，不一致 → P2 FAIL 并指出"）——
    声明是 P2 的产物成色，越早报越省事。P3 侧保留同一道判据当第二张网：
    `--force` 越过阶段门控也照样拦，两处读的是同一个 `测算章草稿集`。
    """
    root, calc_draft, _ = _建测算章项目(tmp_path)
    conf = root / "配置"
    cfg = json.loads((conf / "项目配置.json").read_text(encoding="utf-8"))
    for c in cfg["章节"].values():
        c.pop("测算章", None)                     # 只留大纲那一处标记
    (conf / "项目配置.json").write_text(json.dumps(cfg, ensure_ascii=False, indent=1),
                                        encoding="utf-8")
    with point_current_project(root, monkeypatch):
        rc, out = _cli("run", "p2", "--force", "--reason", "夹具")
        assert rc == 2, out
        assert calc_draft in out and "测算章: true" in out, out

        rc, out = _cli("run", "p3", "--force", "--reason", "夹具：验 P3 侧同判")
        assert rc == 2, out
        assert "两源不一致" in out
        assert calc_draft in out


# ── 判据 3：测算章.启用=false → P3a SKIPPED，P4 可进 ────────────────────────
def test_判据3_测算章未启用时P3a为SKIPPED且不挡P4(as_current_project):
    cfg = HR.项目配置()
    assert HR.测算章启用(cfg) is False, "mini_project 缺省不启用测算章"

    rc, out = _cli("status")
    assert rc == 0
    assert "P3A" in out and "SKIPPED" in out

    # P4 的上游是 p3 PASS 且 p3a ∈ {PASS, SKIPPED}：p3 过了就能进，p3a 不挡
    m = {"阶段": {s: {"状态": "PASS", "时间": "—", "指纹": HR.stage_fingerprint(s)}
                  for s in ("p0", "p1", "p2", "p3")}, "越过记录": []}
    assert HR.effective_status(m, "p3a") == "SKIPPED"
    assert HR.upstream_blockers(m, "p4") == []

    # 反过来：p3 没过时 P4 仍进不去，SKIPPED 不是万能放行证
    assert any("p3（" in b for b in HR.upstream_blockers({"阶段": {}, "越过记录": []}, "p4"))


# ── 判据 4：改一份草稿 → P3/P4/P5 STALE，P0–P2 不变 ─────────────────────────
def test_判据4_改草稿只让P3及其下游STALE(as_current_project):
    root = as_current_project
    m = {"阶段": {s: {"状态": "PASS", "时间": "—", "指纹": HR.stage_fingerprint(s)}
                  for s in HR.STAGE_ORDER}, "越过记录": []}
    before = {s: HR.effective_status(m, s) for s in HR.STAGE_ORDER}
    assert before["p3a"] == "SKIPPED"             # 配置说了算，不看清单
    assert all(before[s] == "PASS" for s in ("p0", "p1", "p2", "p3", "p4", "p5")), before

    draft = sorted((root / "草稿").glob("*.md"))[0]
    draft.write_text(draft.read_text(encoding="utf-8") + "\n补一段。\n", encoding="utf-8")

    after = {s: HR.effective_status(m, s) for s in HR.STAGE_ORDER}
    assert [after[s] for s in ("p0", "p1", "p2")] == ["PASS", "PASS", "PASS"], after
    assert after["p3"] == "STALE", "P3 的产物就是草稿，指纹必变"
    assert after["p4"] == "STALE", "P4 的 depends 含草稿"
    assert after["p5"] == "STALE", "P5 不直接依赖草稿，靠传递失效——结论已经不作数了"


# ── 判据 5：--force 越过必须留痕 ────────────────────────────────────────────
def test_判据5_force越过在门禁清单留痕(as_current_project):
    rc, out = _cli("run", "p2", "--force", "--reason", "回归用例：验留痕")
    manifest = as_current_project / "配置" / "门禁清单.json"
    assert manifest.exists(), out
    m = json.loads(manifest.read_text(encoding="utf-8"))
    assert m["越过记录"], "越过了却没留痕，等于没有门控"
    r = m["越过记录"][-1]
    assert set(r) >= {"谁", "何时", "阶段", "越过", "原因"}
    assert r["阶段"] == "p2"
    assert r["原因"] == "回归用例：验留痕"
    assert any("p1" in x for x in r["越过"]), r
    assert m["阶段"]["p2"]["越过"], "阶段记录自身也要带越过项"
    # mini_project 没有大纲，本阶段仍应 FAIL——--force 越的是门控，不是产物契约
    assert rc == 2 and m["阶段"]["p2"]["状态"] == "FAIL", out


# ── 判据 6：--map 与 check_wiring 一致 ──────────────────────────────────────
def test_判据6_map的孤儿幽灵与check_wiring一致():
    wiring = subprocess.run(
        [sys.executable, str(ROOT / "lib" / "scripts" / "check_wiring.py"), "--json"],
        cwd=str(ROOT), capture_output=True, text=True)
    proc = subprocess.run([sys.executable, str(SCRIPT), "--map", "--json"],
                          cwd=str(ROOT), capture_output=True, text=True)
    payload = json.loads(proc.stdout)
    assert proc.returncode == wiring.returncode, "--map 的退出码就是接线自检的退出码"
    try:
        expect = json.loads(wiring.stdout)
    except json.JSONDecodeError:
        # check_wiring 自身执行错误（闸协议：归一为 2）——编排器如实转述，不吞掉。
        assert "错误" in payload["接线自检"], payload["接线自检"]
        pytest.skip("check_wiring.py 当前返回非 JSON（其自身执行错误），一致性只能验到退出码")
    assert payload["接线自检"]["孤儿"] == expect["孤儿"]
    assert payload["接线自检"]["幽灵"] == expect["幽灵"]


# ── 判据 7：不依赖 .current_project；模块 import 期不读项目 ─────────────────
def test_判据7_模块import期不读项目也不缓存项目路径():
    """A4 的钩子 import 本模块只为取 STAGES。若 import 期就把项目路径求了值，
    钩子加载那一刻的当前项目会被钉死，之后切项目就错位——所以模块级不得有
    DATA_ROOT 这类常量，路径一律进函数才解析。"""
    assert not hasattr(HR, "DATA_ROOT")
    assert not hasattr(HR, "MANIFEST")
    proc = subprocess.run(
        [sys.executable, "-c",
         "import sys; sys.path.insert(0, r'%s');"
         "import harness_run as h;"
         "print(sorted(h.STAGES), sorted(h.UPSTREAM), sorted(h.DRAFT_DEPENDS))"
         % (ROOT / "lib" / "scripts")],
        cwd=str(ROOT), capture_output=True, text=True)
    assert proc.returncode == 0, proc.stderr


# ── 阶段表本身对规格 ────────────────────────────────────────────────────────
def test_阶段表与规格第四节的上游映射一致():
    assert HR.STAGE_ORDER == ("p0", "p1", "p2", "p3a", "p3", "p4", "p5")
    assert HR.UPSTREAM == {"p0": (), "p1": ("p0",), "p2": ("p1",), "p3a": ("p2",),
                           "p3": ("p2",), "p4": ("p3", "p3a"), "p5": ("p4",)}
    assert set(HR.STAGES) == set(HR.STAGE_ORDER)
    assert HR.DRAFT_DEPENDS["*"] == ["预处理/大纲.md", "配置/大纲已确认"]
    assert HR.DRAFT_DEPENDS[HR.测算章草稿键] == ["配置/锁定载荷.json"]
    for s, st in HR.STAGES.items():
        assert set(st) >= {"name", "steps", "depends", "products", "gates"}, s
        assert st["products"], f"{s} 没有产物契约，就能空过"


def test_未落地的闸只跳过不假绿而缺闸要FAIL():
    """B5/C7 的脚本还没建：登记为「待落地」的跳过并标未接线；没登记的缺闸必须 FAIL。"""
    scripts = ROOT / "lib" / "scripts"
    for s, st in HR.STAGES.items():
        for g in st["gates"]:
            prog = g["程序"]
            if (scripts / f"{prog}.py").exists():
                continue
            assert g.get("待落地"), f"{s} 的 {prog}.py 不存在且未登记待落地——会被判成缺闸"
    rec = HR.run_gate({"程序": "check_不存在的闸", "参数": []})
    assert rec["rc"] == 2, "缺闸不得静默放行"


# ── A3b：P4 的正门（release --stage-only）与 P5 的复用 ──────────────────────
# A3 回执点名的缺口：P4 的产物写成 `中间件/待发布/rel-*/…docx`，可没有任何命令
# 会留下它——release 自己 mkdtemp 建、发布或失败后 rmtree 删。于是 P4 永远"缺产物"，
# P5 跑完还会把它删掉。下面几条钉的就是"正门产出 → 产物解引用 → 发布复用"这条链。
import release as REL                                            # noqa: E402


def _stage_only(cwd: Path = ROOT) -> tuple[int, str]:
    proc = subprocess.run([sys.executable, str(ROOT / "lib" / "scripts" / "release.py"),
                           "--stage-only"], cwd=str(cwd), capture_output=True, text=True)
    return proc.returncode, (proc.stdout or "") + (proc.stderr or "")


def test_A3b_p4正门产出装配清单与暂存件且清掉更早的暂存目录(as_current_project):
    """`release.py --stage-only` 跑完：暂存件留下、清单写出、P4 产物齐。

    顺带验清理：更早的暂存目录只留最新一份（`check_layout` 管备份体积，
    暂存目录同样会堆——一份交付件几十 MB，攒几次就吃掉一个备份配额）。
    """
    root = as_current_project
    stage_root = root / "中间件" / "待发布"
    stage_root.mkdir(parents=True, exist_ok=True)
    旧 = [stage_root / "rel-旧的一次", stage_root / "stage-更旧的一次"]
    for d in 旧:
        d.mkdir()
        (d / "陈年.docx").write_bytes(b"x")

    rc, out = _stage_only()
    assert rc < 2, out

    mf = stage_root / REL.装配清单名
    assert mf.exists(), out
    d = json.loads(mf.read_text(encoding="utf-8"))
    assert set(d) >= {"docx", "sha256", "时间", "闸链"}, d
    staged = root / d["docx"]
    assert staged.is_file(), f"清单指向的暂存件不在盘上：{d['docx']}"
    assert d["sha256"] == REL.sha256_of(staged)
    assert any(g["闸"] == "草稿与交付件同步" for g in d["闸链"]), d["闸链"]
    assert d["已发布"] is None, "只装配没发布，不该有 已发布"

    assert not any(x.exists() for x in 旧), "更早的暂存目录没清掉"
    assert HR.missing_products("p4") == [], "正门跑完 P4 仍报缺产物"
    assert not (root / "输出").exists() or not list((root / "输出").glob("*.docx")), \
        "--stage-only 不得写 输出/"


def test_A3b_p4产物解引用_清单在而docx不在算缺产物(as_current_project):
    """只查 json 存在是假绿：装配清单是**指针**，指空了就等于没装配。"""
    root = as_current_project
    stage_root = root / "中间件" / "待发布"
    stage_root.mkdir(parents=True, exist_ok=True)
    stage = stage_root / "rel-伪造"
    stage.mkdir()
    docx = stage / "假交付件.docx"
    docx.write_bytes("PK\x03\x04 假的但存在".encode("utf-8"))

    def 写清单(rel: str) -> None:
        (stage_root / REL.装配清单名).write_text(json.dumps(
            {"docx": rel, "sha256": REL.sha256_of(docx), "时间": "—", "闸链": [],
             "已发布": None}, ensure_ascii=False), encoding="utf-8")

    写清单("中间件/待发布/rel-伪造/假交付件.docx")
    assert HR.missing_products("p4") == []

    docx.unlink()                                  # 清单还在，交付件没了
    miss = HR.missing_products("p4")
    assert miss and "不在盘上" in miss[0], miss
    assert "--stage-only" in miss[0], "缺产物时要印出正门命令"


def test_A3b_发布字段不参与P4指纹(as_current_project):
    """P5 往清单里回填 `已发布`，不该把刚 PASS 的 P4 顶成 STALE。"""
    root = as_current_project
    stage_root = root / "中间件" / "待发布"
    stage_root.mkdir(parents=True, exist_ok=True)
    mf = stage_root / REL.装配清单名
    base = {"docx": "中间件/待发布/x.docx", "sha256": "ab", "时间": "—", "闸链": [],
            "已发布": None}
    mf.write_text(json.dumps(base, ensure_ascii=False), encoding="utf-8")
    fp = HR.stage_fingerprint("p4")

    mf.write_text(json.dumps({**base, "已发布": "输出/x.docx", "发布时间": "—"},
                             ensure_ascii=False), encoding="utf-8")
    assert HR.stage_fingerprint("p4") == fp, "发布回填不该改变 P4 的指纹"

    mf.write_text(json.dumps({**base, "sha256": "cd"}, ensure_ascii=False),
                  encoding="utf-8")
    assert HR.stage_fingerprint("p4") != fp, "换了装配件却指纹不变，STALE 就失灵了"


def _p5命令(monkeypatch) -> list[str]:
    """跑 run_p5，截下它真正交给 release.py 的 argv（不真发布）。"""
    got: list[str] = []

    class _R:
        returncode = 0

    def fake_run(argv, **kw):
        got.extend(str(a) for a in argv)
        return _R()

    monkeypatch.setattr(HR.subprocess, "run", fake_run)
    monkeypatch.setattr(HR, "missing_products", lambda s: [])
    HR.run_p5(force=True, reason="用例：只看命令面")
    return got


def _造装配清单(root: Path) -> Path:
    stage_root = root / "中间件" / "待发布"
    stage = stage_root / "rel-用例"
    stage.mkdir(parents=True, exist_ok=True)
    docx = stage / "用例交付件.docx"
    docx.write_bytes("PK\x03\x04 装配件".encode("utf-8"))
    (stage_root / REL.装配清单名).write_text(json.dumps(
        {"docx": "中间件/待发布/rel-用例/用例交付件.docx",
         "sha256": REL.sha256_of(docx), "时间": "—", "闸链": [], "已发布": None},
        ensure_ascii=False), encoding="utf-8")
    return docx


def test_A3b_p5复用最近装配件(as_current_project, monkeypatch):
    _造装配清单(as_current_project)
    argv = _p5命令(monkeypatch)
    assert "--reuse-staged" in argv, argv


def test_A3b_p5在sha不一致时不复用而全链重跑(as_current_project, monkeypatch):
    """暂存件被换过（或被另一次生成盖过）→ 复用等于发布一份来路不明的 docx。"""
    docx = _造装配清单(as_current_project)
    docx.write_bytes("PK\x03\x04 被人改过了".encode("utf-8"))
    assert REL.staged_reusable()[0] is None
    argv = _p5命令(monkeypatch)
    assert "--reuse-staged" not in argv, argv

    (as_current_project / "中间件" / "待发布" / REL.装配清单名).unlink()
    assert "--reuse-staged" not in _p5命令(monkeypatch)


def test_A3b_暂存目录清理只留最新(as_current_project):
    """`_prune_staging` 只删目录、只删登记过的前缀，不碰 `npm run gen` 的散件。"""
    stage_root = as_current_project / "中间件" / "待发布"
    stage_root.mkdir(parents=True, exist_ok=True)
    keep = stage_root / "rel-最新"
    keep.mkdir()
    for name in ("rel-旧一", "stage-旧二", "dry-旧三"):
        (stage_root / name).mkdir()
    (stage_root / "人工归档").mkdir()                # 前缀不在册，不许删
    散件 = stage_root / "直接跑生成器出的.docx"
    散件.write_bytes(b"x")

    assert REL._prune_staging(keep=keep) == 3
    assert keep.is_dir() and 散件.exists() and (stage_root / "人工归档").is_dir()
    assert not any((stage_root / n).exists() for n in ("rel-旧一", "stage-旧二", "dry-旧三"))


# ── A3b：启用了测算章却两处都没标 → P2 FAIL ────────────────────────────────
def test_A3b_启用测算章却两源都没标时P2_FAIL(tmp_path, monkeypatch):
    """只判"两处不一致"会漏掉"一致地漏了"：没有一份草稿被认成测算章，
    产物级依赖对谁都不生效，测算章就能在锁定载荷之前先写完。"""
    from conftest import build_mini_project as _build
    root = _build(tmp_path / "projects", 测算章启用=True)
    (root / "预处理" / "大纲.md").write_text(
        "# 大纲\n\n## 一、测试章甲\n\n夹具用。\n", encoding="utf-8")
    (root / "配置" / "配图图谱.json").write_text('{"图": []}', encoding="utf-8")
    (root / "配置" / "大纲已确认").touch()
    with point_current_project(root, monkeypatch):
        rc, out = _cli("run", "p2", "--force", "--reason", "夹具：跳过 P0/P1")
        assert rc == 2, out
        assert "测算章.启用=true" in out and "无从判定" in out, out


def test_A3b_两源都标出测算章时P2放行(tmp_path, monkeypatch):
    """反面：两处都标好就不该报——判据不能只会说"不行"。"""
    root, calc_draft, _ = _建测算章项目(tmp_path)
    with point_current_project(root, monkeypatch):
        assert HR.测算章草稿集()[1] == []
        rc, out = _cli("run", "p2", "--force", "--reason", "夹具：跳过 P0/P1")
        assert rc == 0, out
        assert "无从判定" not in out
