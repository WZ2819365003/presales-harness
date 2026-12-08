#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""正式出件：全仓库唯一向 `输出/` 写入的组件。

**为什么要有它**：此前 `npm run gen` 直接写 `输出/`，跑不跑验收全靠人记得。
"机制建了没入口等于没建"——闸再全，只要还有一条无提示的旁路，它就会被走。

结构性约束（不是提示，是代码层面做不到）：

  1. `generate_docx.js` 只写 release 传进去的暂存目录（`HARNESS_STAGE_DIR`）；
     它的代码里没有任何路径能写 `输出/`。
  2. 暂存目录用 `mkdtemp` 原子创建，每次唯一——不扫描、不按时间戳猜。
  3. release 只接生成器返回的**精确路径**。
  4. 覆盖守卫在**原子移入前**对真正的 `输出/` 目标执行；
     曾经它长在生成器里，生成目标改成暂存后就检查错了对象、失去保护对象。
  5. 没有 `FORCE_OVERWRITE`。守卫拦住时唯一出路是走意见回流。
  6. 任一步返 2 即中止，`输出/` 内容、mtime、登记表三者均不变。

闸序（见 assets/contracts/闸清单.json，只消费 `状态=active` 的项）：

    源码闸 → 生成到暂存 → 暂存件回扫 → 覆盖守卫 → 备份 → 原子移入

`check_draft_sync` 排在**生成之后**：它在 `输出/` 无 docx 时直接返 2，
放生成前会阻断首次出件与任何正常重建。正确位置是拿新暂存件与草稿比对。

`--dry-run` 是全仓库唯一的"总验收"入口（原有一个同功能的独立总验收脚本，
闸链与本模式完全相同，2026-09-07 起合并删除，见 `docs/删除记录.md`）：
只跑①源码闸，不生成、不发布；若 `输出/` 已有旧 docx，额外把口语（docx 回扫）与
编号连续性两项也跑一遍（没有旧 docx 时天然等价于快速自查）。

`--stage-only` 是**装配（P4）的正门**（A3b）。此前 P4 没有正门：暂存目录由本脚本
`mkdtemp` 建、发布或失败后 `rmtree` 删，于是编排器把暂存件写成 P4 产物，却没有
任何命令能留下它——P5 跑完还会把它删掉，下一次 `status` 就把 P4 判成"缺产物"。
本模式跑到③为止：

    源码闸 → 生成到暂存 → 暂存件回扫 → **保留暂存件** → 写 `中间件/待发布/最近装配.json`

清单记 {docx 路径、sha256、时间、闸链结果}，是 P4 产物的唯一落点；成功时顺手把更早
的暂存目录清掉只留最新一份（`check_layout` 有备份体积上限，暂存堆积同样占空间）。
失败照旧 `rmtree` 且**不写清单**——半成品不许留下"装配过"的痕迹。

`--reuse-staged` 是 P5 的复用路径：跳过②的 `node generate_docx.js`，改用清单指向的
暂存件（sha256 须与清单一致），**闸链一道不减**——①源码闸、③回扫三闸照跑，
所以草稿在装配之后又改过时 `check_draft_sync` 仍会当场拦下。复用发布是"先复制一份
再原子移入"，暂存件与清单都留在原地，P4 不会因为自己被发布而变成缺产物。

用法:
    npm run 出件
    python3 lib/scripts/release.py [--dry-run | --stage-only | --reuse-staged]
退出码: 0 已发布 / 1 有提示级命中但已发布 / 2 中止，未发布
       （--dry-run / --stage-only 下含义相同，只是"发布"换成"到此为止"）
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from _paths import HARNESS_ROOT, DATA_ROOT, project_dir  # noqa: E402

PY = sys.executable
MANIFEST = HARNESS_ROOT / "assets" / "contracts" / "闸清单.json"

# ── 装配清单（P4 的产物）──────────────────────────────────────────────────
# 单一真源：暂存件在哪、是哪一份、闸链跑成什么样，只此一处记。
# `harness_run` 的 P4 产物校验与 P5 复用判断都 import 本模块的这几个函数，
# 不另抄一份路径拼装或哈希算法——两份必然漂移。
装配清单名 = "最近装配.json"
# 历史上暂存目录只有 `rel-` 一种前缀；`stage-`/`dry-` 一并纳入清理范围，
# 免得换过前缀的旧目录永远留在盘上（清理只删目录，不碰 `npm run gen` 直接
# 落在待发布根目录的散件）。
暂存目录前缀 = ("rel-", "stage-", "dry-")


def _project_root() -> Path:
    """项目根。**运行期**取，不用模块级 `DATA_ROOT`——测试会切当前项目，
    而本模块可能在切换之后才被 import（那时模块级常量已经错了）。"""
    import _paths
    return _paths.DATA_ROOT


def staging_root() -> Path:
    return project_dir("中间件") / "待发布"


def staging_manifest_path() -> Path:
    return staging_root() / 装配清单名


def read_staging_manifest() -> dict:
    """读装配清单。缺失或损坏一律返回 `{}`——"读不出来"与"没装配过"同义。"""
    try:
        d = json.loads(staging_manifest_path().read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {}
    return d if isinstance(d, dict) else {}


def sha256_of(p: Path) -> str:
    import hashlib
    h = hashlib.sha256()
    with p.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def staged_docx(d: dict | None = None) -> Path | None:
    """清单指向的暂存件，**只查存在**（P4 的产物解引用用它）。

    清单里的 `docx` 是项目相对路径——项目整体挪位置后仍指得到；
    另存一份 `绝对路径` 只为人读，解引用不认它。
    """
    d = read_staging_manifest() if d is None else d
    rel = d.get("docx")
    if not isinstance(rel, str) or not rel:
        return None
    p = Path(rel)
    if not p.is_absolute():
        p = _project_root() / rel
    return p if p.is_file() else None


def staged_reusable(d: dict | None = None) -> tuple[Path | None, str]:
    """(可复用的暂存件, 不可复用的原因)。恰有一个非空。

    sha256 必须与清单一致才算可复用：暂存件被手工换过、或被另一次生成盖过，
    "复用"就变成了发布一份来路不明的 docx——那正是覆盖守卫在防的事。
    """
    d = read_staging_manifest() if d is None else d
    if not d:
        return None, f"没有 {装配清单名}（P4 的正门没跑过）"
    p = staged_docx(d)
    if p is None:
        return None, f"{装配清单名} 指向的暂存件已不在盘上"
    want = d.get("sha256")
    if not isinstance(want, str) or sha256_of(p) != want:
        return None, f"{p.name} 的 sha256 与清单不符（暂存件被改过或已重新生成）"
    return p, ""


def _write_staging_manifest(staged: Path, 闸链: list[dict]) -> Path:
    root = _project_root()
    try:
        rel = staged.relative_to(root).as_posix()
    except ValueError:                           # 暂存件不在项目内——不该发生，退回绝对路径
        rel = str(staged)
    d = {
        "docx": rel,
        "绝对路径": str(staged),
        "文件名": staged.name,
        "sha256": sha256_of(staged),
        "字节": staged.stat().st_size,
        "时间": datetime.now().strftime("%Y-%m-%d %H:%M:%S"),
        "闸链": 闸链,
        "已发布": None,
        "说明": "P4 装配产物清单，由 release.py --stage-only 写；"
                "`已发布` 由 P5 发布成功后回填。",
    }
    p = staging_manifest_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
    return p


def _mark_published(target: Path) -> None:
    """发布成功后给清单补 `已发布`。

    只在清单记的 sha256 与真正发布出去的字节一致时才回填——复用路径必然一致；
    全链重跑生成的是另一份 docx，那时清单说的不是这一次发布的东西，不能乱认领。
    """
    d = read_staging_manifest()
    if not d or d.get("sha256") != sha256_of(target):
        return
    root = _project_root()
    try:
        d["已发布"] = target.relative_to(root).as_posix()
    except ValueError:
        d["已发布"] = str(target)
    d["发布时间"] = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    staging_manifest_path().write_text(
        json.dumps(d, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")


def _prune_staging(keep: Path) -> int:
    """清掉 `keep` 以外的暂存目录，返回删除个数。只在装配成功后调。"""
    root = staging_root()
    if not root.is_dir():
        return 0
    keep = keep.resolve()
    n = 0
    for d in sorted(root.iterdir()):
        if not d.is_dir() or not d.name.startswith(暂存目录前缀) or d.resolve() == keep:
            continue
        shutil.rmtree(d, ignore_errors=True)
        n += 1
    return n


def _active_programs() -> set[str]:
    """只消费 `状态=active` 的闸——清单里可能登记着尚未创建的程序。"""
    d = json.loads(MANIFEST.read_text(encoding="utf-8"))
    return {r["程序"].split()[0] for r in d["检查项"]
            if r["状态"] == "active" and r.get("进release")}


def _run(name: str, args: list[str]) -> int:
    proc = subprocess.run([PY, *args], capture_output=True, text=True)
    rc = proc.returncode
    mark = "✅" if rc == 0 else ("⚠️ " if rc == 1 else "❌")
    print(f"  {mark} {name}　exit={rc}")
    if rc != 0:
        for ln in (proc.stdout or proc.stderr).strip().split("\n")[:10]:
            print(f"       {ln}")
    return rc


def _fingerprint(p: Path) -> tuple:
    if not p.exists():
        return ()
    return tuple(sorted((f.name, f.stat().st_size, int(f.stat().st_mtime))
                        for f in p.iterdir()))


def _guard(target: Path) -> bool:
    """覆盖守卫：目标若不是本流水线的产物，拒绝覆盖。

    没有「台账不存在时首次放行」这条分支——目标已存在而登记缺失或损坏，
    恰恰说明它来路不明，更该拦。
    """
    if not target.exists():
        return True
    ledger = project_dir("配置") / ".built_by_harness.json"
    if not ledger.exists():
        print(f"❌ {target.name} 已存在，但产物台账缺失——无法确认它是不是本流水线产出。")
        print("   若是你手工改过的版本，先走意见回流把改动收回源文件：")
        print(f"     python3 lib/scripts/docx_to_md.py \"{target}\" --apply")
        return False
    try:
        known = json.loads(ledger.read_text(encoding="utf-8")).get("hashes", [])
    except Exception as e:                       # noqa: BLE001
        print(f"❌ 产物台账损坏（{e}）——不能据此判断能否覆盖。")
        return False
    import hashlib
    h = hashlib.md5(target.read_bytes()).hexdigest()
    if h in known:
        return True
    print(f"❌ 拒绝覆盖：{target.name} 不是本流水线的产物（可能经手工编辑）。")
    print("   先走意见回流把改动收回源文件，再重新出件：")
    print(f"     python3 lib/scripts/docx_to_md.py \"{target}\" --apply")
    return False


def main() -> int:
    dry = "--dry-run" in sys.argv
    stage_only = "--stage-only" in sys.argv
    reuse = "--reuse-staged" in sys.argv
    out_dir = project_dir("输出")
    before = _fingerprint(out_dir)
    active = _active_programs()

    print("\n" + "═" * 60)
    print("  正式出件" + ("（--stage-only：只装配到暂存，不发布）" if stage_only else ""))
    print("═" * 60)

    # ── ① 源码闸 ──────────────────────────────────────────────────────────
    print("\n① 源码闸")
    warns = 0
    fails: list[str] = []
    # 闸链结果逐道记进装配清单：P4 的产物不只是"有个 docx"，还得说得清它是
    # 在哪几道闸下产出的。只记 (闸名, 退出码)——说明文字属于本次运行的日志。
    闸链: list[dict] = []
    # 口语（源）扫描范围与旧的独立总验收脚本对齐：草稿排除 `_` 前缀（工作稿/暂存），
    # 预处理只并入非「意见/台账/反馈」文件——那类文件逐字照录用户原话，本就满是
    # 口语，扫它是自我矛盾，与钩子只扫草稿同理。
    draft_files = [p for p in sorted(project_dir("草稿").glob("*.md"))
                   if not p.name.startswith("_")]
    prep_files = [p for p in sorted(project_dir("预处理").glob("*.md"))
                  if not re.search(r"意见|台账|反馈", p.name)]
    src_gates = [
        ("开工预检", "harness_doctor.py", []),
        ("契约完整性", "check_contract_integrity.py", []),
        ("案例参照", "check_case_reference.py", []),
        ("目录合规", "check_layout.py", []),
        ("口语（源）", "check_colloquial.py",
         [str(p) for p in draft_files + prep_files]),
        ("颗粒度", "check_granularity.py", []),
        ("报告体", "check_report_style.py", []),
        ("公式健全性", "check_formula_sanity.py", []),
        # 公式模块接线（2026-09-07）：语法层与数值复算两道，判据在共用模块
        # lib/scripts/formula_kit/，两个薄包装只做 CLI 与退出码映射。
        # 清单条目在 assets/contracts/闸清单.pending/FK.json，**合并进正表之前**
        # 这两行会打印「清单标记为未启用，跳过」——这是 active 口径的正常表现，
        # 不是接线断了（_active_programs 只认正表，pending 由 fable 验收后并入）。
        ("公式语法", "check_formula_syntax.py", []),
        ("数值复算", "check_numeric_consistency.py", []),
        ("事实安全", "check_fact_safety.py", []),
        # 批次二（2026-09-07）：两道提示级——配图缺口/密度（B5）、页数预算（C7）
        ("配图缺口", "check_figure_coverage.py", []),
        # 2026-09-12（某县）：缺口闸查"有没有图"，本闸查"图里的字对不对"——
        # 正文按客户意见删掉的说法，图里还印着，此前没有任何一道闸看得见。
        ("配图溯源", "check_figure_provenance.py", []),
        ("页数预算", "check_page_budget.py", []),
    ]
    calc = next(project_dir("草稿").glob("*成本与收益测算*.md"), None)
    # 售前方案 harness（2026-12）：测算章按档位披露，只有详版且成本齐全时才要十层骨架。
    # 项目配置里没有“测算”记录的老项目照旧过形态闸。
    plan = json.loads((project_dir("配置") / "项目配置.json").read_text()).get("测算")
    if plan is not None and not (plan.get("披露") == "详版" and plan.get("完整")):
        print("  ⏭  测算章形态　（按档位披露的简版、中版或成本不齐，不要求十层骨架）")
        calc = None
    if calc:
        src_gates.append(("测算章形态", "check_chapter_shape.py", [str(calc)]))
    baseline = project_dir("配置") / "测算基准.json"
    if baseline.exists():
        src_gates.append(("测算引擎回归", "build_cost_model.py", ["verify", str(baseline)]))

    for label, prog, extra in src_gates:
        if prog.replace(".py", "") not in active and prog != "build_cost_model.py":
            print(f"  ⏭  {label}　（清单标记为未启用，跳过）")
            continue
        rc = _run(label, [str(HERE / prog), *extra])
        闸链.append({"闸": label, "exit": rc})
        if rc >= 2:
            if not dry:
                print(f"\n❌ 源码闸未通过，中止。`输出/` 未改动。")
                return 2
            # --dry-run 是审计入口（原独立总验收脚本的角色）：跑完全部源码闸再
            # 汇总，不因为一项阻断就看不到后面几项的状态。真实出件仍先止损。
            fails.append(label)
            continue
        warns += rc

    if dry:
        # 既有输出回扫：旧的独立总验收脚本（2026-09-07 已删，见 docs/删除记录.md）默认还会核对
        # 已发布的 输出/；--dry-run 在生成之前就返回，够不到 ③ 暂存件回扫，
        # 这里补上口语（docx）与编号连续性两项等价能力——只在 输出/ 已有旧
        # docx 时才跑，没有旧 docx（尚未发布过）视为天然的 quick，跳过而不
        # 是报错。
        # 草稿与交付件同步（check_draft_sync）不在此列：它在 输出/ 无 docx 时
        # 直接返 2，必须严格排在真实生成之后（见 ③ 暂存件回扫），否则会把
        # "首次出件前跑一次 dry-run 自查"也判成阻断——那正是这项检查本身要
        # 避免的场景，不能为了对齐旧脚本的行为把这条不变量拆掉。
        cands = ([p for p in out_dir.glob("*.docx") if not p.name.startswith("~$")]
                  if out_dir.exists() else [])
        if cands:
            print("\n①′ 既有输出回扫（--dry-run 附加，比对 输出/ 现有 docx）")
            for label, prog, extra in [
                ("口语（docx）", "check_colloquial_docx.py", [str(out_dir)]),
                ("编号连续性", "check_numbering.py", [str(out_dir)]),
            ]:
                rc = _run(label, [str(HERE / prog), *extra])
                if rc >= 2:
                    fails.append(label)
                else:
                    warns += rc
        else:
            print("\n①′ 既有输出回扫　⏭  输出/ 无旧 docx（尚未发布过），跳过")

        print("\n（--dry-run，到此为止，未生成）")
        if fails:
            print(f"  ❌ 未通过：{'、'.join(fails)}")
            print("  出件前须全部清零。")
            return 2
        if warns:
            print(f"  ⚠️  有告警，可出件，建议先处理")
            return 1
        print("  ✅ 全部源码闸通过（dry-run）")
        return 0

    # ── ② 生成到唯一暂存目录（或复用 P4 已装配好的那一份）────────────────
    # `--reuse-staged` 只省掉生成这一步；③ 的回扫三闸照跑，所以"装配之后草稿又
    # 改了"不会被复用掩盖——check_draft_sync 拿的仍是这份暂存件与当下的草稿比。
    staged: Path | None = None
    if reuse:
        staged, why = staged_reusable()
        if staged is None:
            print(f"\n② 复用暂存件　⏭  {why}——改走全链生成")
            reuse = False
        else:
            stage = staged.parent
            print(f"\n② 复用最近装配件　{staged.name}"
                  f"（{staged.stat().st_size // 1024} KB，sha256 与清单一致）")
    if staged is None:
        print("\n② 生成到暂存目录")
        stage_root = staging_root()
        stage_root.mkdir(parents=True, exist_ok=True)
        stage = Path(tempfile.mkdtemp(dir=stage_root, prefix="rel-"))
        env = {**os.environ, "HARNESS_STAGE_DIR": str(stage)}
        proc = subprocess.run(["node", str(HERE / "generate_docx.js"), "all"],
                              capture_output=True, text=True, env=env)
        if proc.returncode != 0:
            print(f"  ❌ 生成失败 exit={proc.returncode}")
            for ln in (proc.stdout or proc.stderr).strip().split("\n")[-8:]:
                print(f"       {ln}")
            shutil.rmtree(stage, ignore_errors=True)
            return 2
        produced = [p for p in stage.glob("*.docx") if not p.name.startswith("~$")]
        if len(produced) != 1:
            print(f"  ❌ 暂存目录里有 {len(produced)} 个 docx，预期 1 个")
            shutil.rmtree(stage, ignore_errors=True)
            return 2
        staged = produced[0]
        print(f"  ✅ {staged.name}（{staged.stat().st_size // 1024} KB）")

    # ── ③ 暂存件回扫 ──────────────────────────────────────────────────────
    print("\n③ 暂存件回扫")
    for label, prog, extra in [
        ("口语（docx）", "check_colloquial_docx.py", [str(stage)]),
        ("编号连续性", "check_numbering.py", [str(stage)]),
        ("草稿与交付件同步", "check_draft_sync.py",
         [str(project_dir("草稿")), str(staged)]),
    ]:
        rc = _run(label, [str(HERE / prog), *extra])
        闸链.append({"闸": label, "exit": rc})
        if rc >= 2:
            print("\n❌ 回扫未通过，中止。`输出/` 未改动。")
            # 复用路径下这个暂存目录是**上一次**装配的成果，不是本次的半成品——
            # 删掉它等于因为一次发布未过就把 P4 的产物抹了。只有本次新建的才删。
            if not reuse:
                shutil.rmtree(stage, ignore_errors=True)
            return 2
        warns += rc

    # ── ③′ --stage-only：到此为止，留下暂存件并写装配清单 ──────────────────
    if stage_only:
        removed = _prune_staging(keep=stage)
        mf = _write_staging_manifest(staged, 闸链)
        print("\n④ 装配清单（--stage-only，不发布）")
        print(f"  ✅ 暂存件保留：{staged.relative_to(_project_root())}")
        print(f"  ✅ 清单已写：{mf.relative_to(_project_root())}")
        if removed:
            print(f"  🧹 清掉 {removed} 个更早的暂存目录，只留最新一份")
        print("\n" + "═" * 60)
        if warns:
            print(f"  ⚠️  有 {warns} 道闸报提示级命中，装配已完成，建议先处理")
        else:
            print("  ✅ 装配完成（源码闸 + 回扫三闸全通过），未发布")
        print("  下一步发布：python3 lib/scripts/harness_run.py run p5")
        print("═" * 60)
        assert _fingerprint(out_dir) == before, "--stage-only 不得改动 输出/"
        return 1 if warns else 0

    # ── ④ 覆盖守卫 → 备份 → 原子移入 ──────────────────────────────────────
    print("\n④ 发布")
    out_dir.mkdir(parents=True, exist_ok=True)
    target = out_dir / staged.name
    if not _guard(target):
        if not reuse:
            shutil.rmtree(stage, ignore_errors=True)
        assert _fingerprint(out_dir) == before, "守卫拒绝后 输出/ 不应有任何变化"
        return 2
    if target.exists():
        ts = datetime.now().strftime("%Y-%m-%dT%H-%M-%S")
        # 命名必须匹配 check_layout 的 AUTO_SNAPSHOT 模式（`…-auto-`），
        # 否则这份**自动产生**的备份会被当成人工归档而永不清理——
        # 实测三次发布就把备份从 48 MB 涨回 142 MB。
        bk = project_dir("备份") / f"{ts}-auto-发布前"
        bk.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, bk / target.name)
        print(f"  🗂  已备份 → 备份/{bk.name}/")
    # 复用路径不能把暂存件搬走：它是 P4 的产物，搬走等于发布一次就把上一阶段的
    # 产物销毁，下一次 `status` 又把 P4 判成缺产物（A3 回执点名的那条缺口）。
    # 先在同一目录里复制一份临时件，再由它做原子移入——移入仍是同盘的 rename，
    # 语义与直接搬暂存件完全一样。临时名不以 .docx 结尾，免得被 `*.docx` 扫到。
    src = staged
    if reuse:
        src = stage / f".publish-{os.getpid()}.tmp"
        shutil.copy2(staged, src)
    os.replace(src, target)             # 原子移入——全仓库唯一一处
    if not reuse:
        shutil.rmtree(stage, ignore_errors=True)

    import hashlib
    ledger = project_dir("配置") / ".built_by_harness.json"
    d = json.loads(ledger.read_text(encoding="utf-8")) if ledger.exists() else {}
    d.setdefault("hashes", []).append(hashlib.md5(target.read_bytes()).hexdigest())
    d["hashes"] = d["hashes"][-20:]
    ledger.write_text(json.dumps(d, ensure_ascii=False, indent=1), encoding="utf-8")
    _mark_published(target)

    print(f"  ✅ 已发布：{target}")
    print("\n" + "═" * 60)
    if warns:
        print(f"  ⚠️  有 {warns} 道闸报提示级命中，已发布，建议后续处理")
    else:
        print("  ✅ 全部门禁通过，已发布")
    print("═" * 60)

    # ── ⑤ 发布后报告（D1，只报告不阻断）─────────────────────────────────────
    # 不进闸链、不影响本函数的返回码：跑在 os.replace 之后，measure_against_anchor
    # 自己恒 exit 0，这里再包一层 try 是防它本身抛异常（案例库缺失等）反过来
    # 拖累已经成功的发布。
    try:
        sys.stdout.flush()   # 父进程 print() 在管道下是全缓冲的；不先冲刷，子进程
                              # 的输出会先落盘，报告显示在闸链结果之前，次序错乱。
        subprocess.run(
            [PY, str(HERE / "measure_against_anchor.py"), str(target),
             "--project", str(DATA_ROOT)],
            timeout=60,
        )
    except Exception as e:                       # noqa: BLE001
        print(f"  ⚠️  发布后锚点标尺报告未能运行（不影响本次发布）：{type(e).__name__}: {e}")

    return 1 if warns else 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ release 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
