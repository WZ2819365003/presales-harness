#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测试的项目上下文：让每个用例自带一个最小项目，不再借用 `.current_project`。

**为什么要有这一层（问题清单 3.1）**：一批用例用 `ROOT.glob("projects/*/配置/xxx.json")`
抓一个**真实**项目"改坏再恢复"，而被测闸读的是 `.current_project` 指向的那个项目——
**改坏的和读到的不是同一个**，于是"损坏输入应返 2"永远等不到 2。
实测：`.current_project` 指向 汇报简版 时 13 红、指向 临港物流园区 时 5 红、
指向 算电协同 时 8 红，**不存在一个能让全套绿的当前项目**，测试套件在说谎。

本文件给出三件东西：

1. `mini_project` —— 在 `tmp_path` 里现造一个最小但完整的售前项目（八目录 + 四份配置
   + 两章合规草稿）。**造法复用 `new_project.build()` 与 `project_schema`**，
   不另写一份"测试专用的项目长什么样"——那会变成第二个真源，与骨架必然漂移。
2. `as_current_project` —— 把被测代码的"当前项目"切到 `mini_project`，收尾**逐字节还原**。
   切法见 `point_current_project()` 的注释（进程内 + 子进程两条路都要管）。
3. `current_project_pointer_unchanged` —— session 级 autouse 守卫，全套跑完断言
   `.current_project` 与开始时逐字节相同。没有这道断言，某个用例漏还原就会
   悄悄改掉用户正在写的项目，而测试全绿。

**别的测试文件不要再自己写 `.current_project` 的存档/还原**：conftest 已是单一入口。
"""
from __future__ import annotations

import contextlib
import fcntl
import json
import os
import sys
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPTS = ROOT / "lib" / "scripts"
CURRENT_PROJECT = ROOT / ".current_project"

# 同一棵树上**同时**跑两次 pytest，就会有两个进程轮流改同一个 `.current_project`：
# 甲刚把它指向自己的临时项目、乙就把它指走了，甲的子进程于是读到乙的项目——
# 表现为"闸随机返 0 而不是 2"，且每次红的用例都不一样。
# 实测（2026-09-07 多代理并行改同一棵树）：同一组用例连跑六次，三次绿三次红。
# 根因是 `_paths.py` 只认这一个全局文件、没有环境变量或参数覆盖入口，
# 而那是被测代码、本工作包不改。测试侧能做的是**让并发的 pytest 会话排队**：
# 每个会话整场持有一把文件锁，跑完再放。
SESSION_LOCK = ROOT / ".current_project.lock"
NESTED_ENV = "HARNESS_PYTEST_CP_LOCK"        # 子会话（元测试起的那层）不再抢锁
LOCK_WAIT_S = 180

if str(SCRIPTS) not in sys.path:
    sys.path.insert(0, str(SCRIPTS))


@contextlib.contextmanager
def _session_lock():
    """整场持有 `.current_project` 的排他锁；已由父会话持有时直接放行。

    等不到就打印警告后照跑——锁是为了减少并发噪声，不该变成"某个进程崩了
    以后谁都跑不了测试"的新故障源。
    """
    if os.environ.get(NESTED_ENV) == "1":
        yield False
        return
    fh = open(SESSION_LOCK, "w")
    deadline = time.monotonic() + LOCK_WAIT_S
    got = False
    while time.monotonic() < deadline:
        try:
            fcntl.flock(fh, fcntl.LOCK_EX | fcntl.LOCK_NB)
            got = True
            break
        except OSError:
            time.sleep(0.2)
    if not got:
        print(f"\n⚠️  等不到 {SESSION_LOCK.name}（{LOCK_WAIT_S}s），"
              "与其他 pytest 会话并发跑，`.current_project` 相关用例可能随机红。")
    try:
        yield got
    finally:
        if got:
            fcntl.flock(fh, fcntl.LOCK_UN)
        fh.close()


# ── session 守卫：跑完必须逐字节还原 ────────────────────────────────────────
@pytest.fixture(scope="session", autouse=True)
def current_project_pointer_unchanged():
    """整场独占 `.current_project`，并在跑完断言它与开始时逐字节相同。

    这是"测试不许有副作用"里最要紧的一格：它决定用户下一次出件读哪个项目。
    发现被改动时**先还原再失败**——把守卫做成"报错但把现场留成脏的"，
    第二次跑就会连锁失败，反而掩盖真正的肇事者。
    """
    with _session_lock() as exclusive:
        before = CURRENT_PROJECT.read_bytes() if CURRENT_PROJECT.exists() else None
        yield
        after = CURRENT_PROJECT.read_bytes() if CURRENT_PROJECT.exists() else None
        if after != before:
            if before is None:
                CURRENT_PROJECT.unlink(missing_ok=True)
            else:
                CURRENT_PROJECT.write_bytes(before)
            pytest.fail(
                "有用例改了 .current_project 却没有还原（已代为还原）：\n"
                f"  开始 {before!r}\n  结束 {after!r}\n"
                + ("  切当前项目请用 conftest 的 as_current_project / point_current_project。"
                   if exclusive else
                   "  本场未拿到会话锁，也可能是另一个并发的 pytest 会话改的。"))


# ── 切当前项目 ──────────────────────────────────────────────────────────────
@contextlib.contextmanager
def point_current_project(project_root: Path, monkeypatch=None):
    """把"当前项目"切到 `project_root`，退出时逐字节还原 `.current_project`。

    要同时管住**两条**取数路径，少一条就会出现"改坏的和读到的不是同一个"：

    ① 子进程（`subprocess.run([python, check_xxx.py])`、`node generate_docx.js`）
       各自重新 import，读的是盘上的 `.current_project`。
       `_paths.data_root()` 用 `HARNESS_ROOT / rel`，`generate_docx.js` 用
       `path.resolve(ROOT, rel)`——**两者遇到绝对路径都会直接取绝对路径**
       （pathlib 与 node 的 join/resolve 同语义），所以临时项目建在仓库外也能指得到，
       不必在 `projects/` 下留垃圾。已实测。
    ② 进程内（测试直接 `import check_fact_safety` 再调函数）：`_paths.DATA_ROOT`
       是**模块级常量、import 期求值**，改盘上的文件对它无效。所以额外 monkeypatch
       `_paths.DATA_ROOT`，以及已经 `from _paths import DATA_ROOT` 把它绑成自己
       模块属性的那几个脚本（check_layout / check_case_reference / load_config …）。
       `docx_to_md._formula_names` 带 lru_cache，一并清掉。

    `monkeypatch=None` 时只做 ①——给纯子进程用例用。
    """
    project_root = Path(project_root).resolve()
    before = CURRENT_PROJECT.read_bytes() if CURRENT_PROJECT.exists() else None
    try:
        CURRENT_PROJECT.write_text(str(project_root) + "\n", encoding="utf-8")
        if monkeypatch is not None:
            import _paths
            monkeypatch.setattr(_paths, "DATA_ROOT", project_root)
            for mod in list(sys.modules.values()):
                if (getattr(mod, "__file__", None)
                        and Path(mod.__file__).parent == SCRIPTS
                        and getattr(mod, "DATA_ROOT", None) is not None
                        and mod.__name__ != "_paths"):
                    monkeypatch.setattr(mod, "DATA_ROOT", project_root, raising=False)
            _clear_path_caches()
        yield project_root
    finally:
        if before is None:
            CURRENT_PROJECT.unlink(missing_ok=True)
        else:
            CURRENT_PROJECT.write_bytes(before)
        _clear_path_caches()


def _clear_path_caches() -> None:
    """清掉按项目缓存的派生数据（目前只有公式名表）。"""
    mod = sys.modules.get("docx_to_md")
    if mod is not None:
        with contextlib.suppress(AttributeError):
            mod._formula_names.cache_clear()


# ── 最小项目 ────────────────────────────────────────────────────────────────
# 两章合规草稿。三条硬要求，缺一条夹具本身就会把闸染红、看起来像被测代码坏了：
#   ① 过报告体闸：引子段 ≥110 汉字、引子里出现小节标题词、正文无「第X章式(n-m)」这类交叉引用；
#   ② 过颗粒度闸：二级叶子站在 assets/contracts/颗粒度基准.json 的决策型下限/健康目标之上并留余量（阈值由知识库按认可稿实测投影，会变；甲节还要过重点档的健康目标）；
#   ③ md → docx → md 回流等价：只用 `##` 与普通段落，章标题由配置派生、源码里不写 `#`。
_SECTIONS: tuple[tuple[str, tuple[str, ...]], ...] = (
    ("甲节", (
        "测试甲节用于测试套件的项目上下文自检，其作用是给出一段足够厚的引子文字，"
        "使厚度判据与相关性判据都能通过，从而让最小项目在报告体闸与颗粒度闸下都返回零，"
        "而不是因为草稿本身不合格而返回非零。此处的文字不承载任何业务含义，"
        "只用来把汉字数堆过引子段的厚度线。",

        "本段是甲节的第二段实质正文，同样只为凑够叶子节点的段数与字数下限而写，"
        "内容与任何真实客户、任何真实项目都没有关系，因此也不会触发事实安全闸的"
        "引用语气判据；段落里既没有机构名，也没有带引用语气的外部数据，"
        "更没有政策文件的书名号引用，可以放心作为回归输入长期保留。",

        "本段继续补足甲节的实质段数。夹具草稿的唯一职责是让机制层的判据有一份合规输入可读，"
        "它既不是写作样例，也不承担任何示范作用，因此不必追求可读性与信息密度，"
        "只要求在各道闸下的结果稳定可预期，且不随外部环境与当前项目而变化。",

        "本段把甲节的汉字数继续往上抬，为的是让这一节即使被分量表标成重点档，"
        "也仍然过得了健康目标那条更高的线。分量表校验那组用例要拿一个真实存在的小节"
        "去走一遍重点档的路径，若夹具本身过不了健康目标，那组用例验到的就只是"
        "夹具写得短，而不是分量表校验有没有正常工作。",

        "本段是甲节的收束段，写在这里是为了让二级叶子的汉字数留出余量，"
        "免得日后阈值上调一点点就把夹具本身判成薄小节，让人误以为是被测代码退化。"
        "阈值真正的标定输入是认可稿，不是这份夹具；夹具只要求稳定地站在线以上，"
        "不参与任何阈值的标定。",

        "本段是二〇二六年十月颗粒度阈值改由知识库按认可稿实测投影之后补的余量段。"
        "健康目标从此跟着认可稿走（决策型二级当前为五段六百字），夹具必须比它再高出一截，"
        "所以这里再加一段与前文不重复的占位正文，仍然不含机构名、政策书名号与引用语气，"
        "也不含任何交叉引用编号，只负责把段数与汉字数抬到健康目标之上并留出两成余量。",

        "本段是甲节真正的收尾，作用与上一段相同：让重点档路径在夹具上稳定通过。"
        "如果将来认可稿换了、健康目标再往上走，优先在这里继续补段，而不是去改闸的判据；"
        "夹具的职责始终只是提供一份站在线上的合规输入，而非参与任何一次标定。",
    )),
    ("乙节", (
        "测试乙节与甲节同为最小项目的骨架章节，其存在的意义是让配置里的章节段有两章可读，"
        "从而覆盖单文件生成、章数比对与回流对账这三条路径。这一段的写法与甲节保持一致，"
        "都是纯粹的占位文字，不包含任何需要登记来源的外部事实与引用数据，也不包含任何示意值。",

        "本段是乙节的第二段实质正文，用于让叶子节点的实质段数达到常规档下限，"
        "避免颗粒度闸把这一节判成薄小节；它同样不含任何外部机构、政策文件与引用数据，"
        "也不含任何跨章的交叉引用编号，因此在报告体闸的六条铁律下不会留下命中。",

        "本段继续补足乙节的实质段数。夹具草稿刻意写得平直，既不用设问句式，"
        "也不用口语关联词，目的是让口语闸与报告体闸在这份输入上都不留命中，"
        "从而使得任何一次命中都必然来自被测代码的改动，而不是来自夹具本身的写法波动。",

        "本段是乙节的收束段，与甲节的收束段一样只为留出字数余量而写。"
        "两章的段落刻意不同字不同句，避免日后新增的段落雷同判据在夹具上先自己报一次，"
        "把机制的真实表现盖住。",

        "本段是乙节在颗粒度阈值改由知识库按认可稿实测投影之后补的余量段，"
        "常规档下限如今等于认可稿最薄的二级叶子，会随认可稿更新而上下浮动，"
        "乙节必须始终明显高于它；这一段同样只是占位正文，不含任何外部事实与引用，"
        "只把这一节的段数与汉字数抬到下限之上并留出余量。",
    )),
)


def _draft_text(index: int) -> str:
    title, paras = _SECTIONS[index % len(_SECTIONS)]
    return f"## {title}\n\n" + "\n\n".join(paras) + "\n"


def build_mini_project(dest: Path, *, 类型: str = "决策型报告",
                       章节标题: tuple[str, ...] = ("测试章甲", "测试章乙"),
                       测算章启用: bool = False) -> Path:
    """在 `dest` 下建一个最小但完整的售前项目，返回项目根。

    目录与四份配置的形状**取自 `project_schema`**（即 `new_project.py` 用的同一套骨架），
    这里只补三样脚手架故意留空的东西：骨架里的「（待补）」占位、两章草稿、
    以及一条已登记的示意值事实（好让事实登记那组用例有真东西可校验）。
    """
    import new_project

    root = new_project.build("pytest最小项目", 类型=类型, 章节标题=list(章节标题),
                             projects_dir=Path(dest), 测算章启用=测算章启用,
                             带日期=False)
    conf = root / "配置"

    cfg = json.loads((conf / "项目配置.json").read_text(encoding="utf-8"))
    cfg["客户名称"] = "测试客户单位"
    cfg["框架依据"] = "测试夹具：最小项目，读者与锚点均为占位，仅用于验证机制不验证内容。"
    cfg["参照案例说明"] = "测试夹具不参照案例库。"
    cfg["单文件输出名"] = "最小项目.docx"
    cfg["配图要求"]["整节字数门槛"] = 0
    (conf / "项目配置.json").write_text(
        json.dumps(cfg, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    src = json.loads((conf / "数据来源.json").read_text(encoding="utf-8"))
    src["事实型章节"] = []
    src["事实型章节说明"] = "测试夹具无事实型章节：两章草稿都不陈述外部世界的状态。"
    src["登记"] = [{
        "id": "F-T01",
        "规范文本": "示意值",
        "类别": "示意值",
        "证据": {"标注句式": "以下数值为示意值，实际以甲方核定为准"},
        "作用域": [c["draft"] for c in cfg["章节"].values()],
        "失效时间": None,
        "豁免理由": None,
    }]
    (conf / "数据来源.json").write_text(
        json.dumps(src, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")

    draft = root / "草稿"
    chapters = sorted(cfg["章节"].values(), key=lambda c: c["章号"])
    for i, c in enumerate(chapters):
        (draft / c["draft"]).write_text(_draft_text(i), encoding="utf-8")
    return root


# 公式小节。单列出来是因为公式是**渲染端与反解端最容易脱节**的一处结构：
# 生成端出 `m:f`/`m:nary`，反解端只认 `m:r` 时回流就静默丢内容。
# 两条式子分别覆盖分式与求和，名称只在源码里（版面上只有编号），正是回流要取回的那一格。
FORMULA_SECTION_TITLE = "公式小节"
FORMULA_NAMES = {"1-1": "测试余量甲", "1-2": "测试余量乙"}
_FORMULA_SECTION = (
    f"\n### {FORMULA_SECTION_TITLE}\n\n"
    "公式小节给出两条用于回流对账的算式，写法与正文其余部分保持一致，只是多了两个公式围栏；"
    "夹具需要它们，是因为公式是渲染端与反解端最容易脱节的一处结构，"
    "生成端升级成真数学对象而反解端没跟上时，回流闭环会在无人察觉的情况下断掉。"
    "测试余量甲如下式（1-1）所示。\n\n"
    "```formula 1-1 | 测试余量甲\n"
    "Y_{a}=\\frac{P_{x}}{T_{y}}\n"
    "Y_a|测试余量甲（kW）\nP_x|测试功率（kW·h）\nT_y|测试时长（h）\n```\n\n"
    "上式说明测试余量甲由测试功率与测试时长共同决定，两个输入量都是夹具自定的设计取值，"
    "不引用任何外部数据，因此不需要在数据来源里登记。测试余量乙如下式（1-2）所示。\n\n"
    "```formula 1-2 | 测试余量乙\n"
    "Y_{b}=\\sum_{i=1}^{n}x_{i}\n"
    "Y_b|测试余量乙\nx|测试分项\nn|分项个数\n```\n\n"
    "上式说明测试余量乙是各测试分项的求和，用于覆盖求和号这一类数学对象的渲染与反解，"
    "它同样不含任何外部事实与引用数据。\n")


def add_formula_section(project_root: Path) -> Path:
    """往最小项目的第一章追加一个含两条公式的小节，返回被改的草稿文件。"""
    cfg = json.loads((project_root / "配置" / "项目配置.json").read_text(encoding="utf-8"))
    first = min(cfg["章节"].values(), key=lambda c: c["章号"])
    f = project_root / "草稿" / first["draft"]
    f.write_text(f.read_text(encoding="utf-8") + _FORMULA_SECTION, encoding="utf-8")
    return f


@pytest.fixture
def mini_project(tmp_path) -> Path:
    """一个自足的最小项目（不改 `.current_project`）。

    只想拿它当"一堆文件"用（例如给闸传显式路径）时用这个；
    需要被测代码把它认作**当前项目**时用 `as_current_project`。
    """
    return build_mini_project(tmp_path / "projects")


@pytest.fixture
def as_current_project(mini_project, monkeypatch) -> Path:
    """把 `mini_project` 切成当前项目，用例结束逐字节还原 `.current_project`。"""
    with point_current_project(mini_project, monkeypatch) as root:
        yield root


@pytest.fixture
def as_current_formula_project(mini_project, monkeypatch) -> Path:
    """带两条公式的最小项目，并切成当前项目。给回流闭环那组用例用。"""
    add_formula_section(mini_project)
    with point_current_project(mini_project, monkeypatch) as root:
        yield root
