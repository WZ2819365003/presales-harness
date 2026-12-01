#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""接线自检闸——查「建了没起作用」与「说了没建」两类失配。

为什么需要它（记忆里已记过一次，但没有任何自动件在持续检查）：
「机制建了没入口等于没建」。组件失配有两个方向，两边都会静默：

  ① **孤儿**——脚本躺在 `lib/scripts/` 里，没人调、没挂钩子、没被 import、
     skill 里也没提。它写得再对也等于不存在。实测三个：
     `render_charts` / `measure_docx` / `fix_numbering` 全仓零引用。
  ② **幽灵**——注释或契约里引用了一个 `--开关` / 一个脚本 / 一个闸命中键，
     而它在代码里根本不存在。读到这句话的人以为有这个东西。实测两个：
     `check_granularity.py` 注释指向 `--calibrate`（该文件 `add_argument` 计数为 0，
     于是「阈值源自认可稿实测」这句话当前无法复现）、
     `报告体契约.md` §〇 引用闸名 `prose_enumeration`（全仓无实现）。

孤儿判定的五条归属渠道（满足任一即「起作用」）取自 `通用投标Harness`
的 `harness_run.py --map`，按售前的形态重写输入层：售前是全中文目录、
入口是 `release.py`（`verify_all.py` 2026-09-07 已并入其 `--dry-run` 并删除）、钩子挂在 `.claude/settings.json`。

  1. 被 `release.py` 以 subprocess 或 import 引用
  2. 作为钩子挂在 `.claude/settings.json`
  3. 被别的脚本 import（库件即算起作用）
  4. 被 `skills/**/*.md` 或 `assets/**/*.md` 以**命令形式**（带 `.py`/`.js` 后缀）提及
  5. 在 `package.json` 的 scripts 里

**只被 `lib/tests/` 覆盖不算起作用**——测试证明它能跑，不证明有人跑它。

幽灵判定按**全仓存在性**而非「该脚本自己有没有」：契约文件谈的 `--strict`
是所有闸共有的开关、`release.py` 的提示里印的是 `docx_to_md.py --apply`，
按「谁提到就必须是谁的」判会大批误报。跨脚本引用是常态，真正的病是
**全仓谁都没有**。

A3 编排器落地后本闸并入其 `--map`，届时归属渠道 1 换成「挂在某阶段的 gates/steps 上」。

用法:
    python3 lib/scripts/check_wiring.py           # 人类可读表
    python3 lib/scripts/check_wiring.py --json    # 机器可读
    python3 lib/scripts/check_wiring.py --root <目录>   # 指定仓库根（测试用）
退出码: 0 全清 / 2 有孤儿或幽灵（本闸无提示级——接线断了就是断了）
"""
from __future__ import annotations

import ast
import io
import json
import re
import sys
import tokenize
from pathlib import Path

# 内部件：下划线开头的是被 import 的私有零件，不单独判归属。
INTERNAL_PREFIX = "_"

# 幽灵扫描不判的开关：通用 shell/解释器开关，不属于本仓脚本。
GENERIC_FLAGS = {"--help", "--version", "--"}

# 命中键简写容错：契约里常把共同前缀省掉并列（`symbol_two_units` /
# `two_definitions` / `two_notations`），按后缀匹配即认，不报幽灵。
_HIT_SUFFIX_TOLERANCE = True

# 本文件自身的散文不进幽灵扫描：它的职责就是**点名那些不存在的东西**
# （`--calibrate`、`prose_enumeration`…）。不豁免，闸每加一条注释就自造一个幽灵。
SELF = "check_wiring.py"

# 跨 harness 对照：售前的注释里常拿投标/专利 harness 的组件作参照说明，
# 那些脚本本来就不在本仓——按"本仓没有"判会把每一处对照都报成幽灵。
CROSS_HARNESS_RE = re.compile(r"投标|专利|harness_run")

FLAG_RE = re.compile(r"--[a-zA-Z][a-zA-Z0-9-]*")
SNAKE_RE = re.compile(r"\b[a-z][a-z0-9]*(?:_[a-z0-9]+)+\b")
SCRIPTNAME_RE = re.compile(r"\b((?:check|hook|build|verify)_[a-z0-9_]+)(?:\.py)?\b")
_SCRIPT_PREFIXES = ("check_", "hook_", "build_", "verify_")
# 「这是个闸的事」的语境词——只有落在这类句子里的 snake_case 才当规则名核实。
GATE_CTX_RE = re.compile(r"闸|命中键|拦|WARN|ERROR")
# 且必须写成 `反引号形式` ——契约与注释里的命中键一律用反引号标注，
# 而顺口提到的函数名、配置键、符号下标（load_wordlist / case_id / net_pv）不带。
# 这一条是规则名判据的全部误报防线：去掉它，四处正常注释立刻变四个假幽灵。
BACKTICKED_RE = re.compile(r"`([^`]{1,60})`")


# ─── 源码切分：注释/文档串 与 真代码 ────────────────────────────────────────
def split_python(src: str) -> tuple[str, str]:
    """返回 (散文=注释+docstring, 代码=其余)。

    幽灵扫描只信代码：`argparse.add_argument("--x")` 与 `"--x" in sys.argv`
    都在代码里，而「见文件末尾 --calibrate」只在注释里。
    """
    prose: list[str] = []
    try:
        tree = ast.parse(src)
    except SyntaxError:
        return "", src
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.FunctionDef, ast.AsyncFunctionDef,
                             ast.ClassDef)):
            d = ast.get_docstring(node, clean=False)
            if d:
                prose.append(d)
    try:
        for tok in tokenize.generate_tokens(io.StringIO(src).readline):
            if tok.type == tokenize.COMMENT:
                prose.append(tok.string)
    except (tokenize.TokenError, IndentationError):
        pass
    code = src
    for p in prose:
        code = code.replace(p, "")
    return "\n".join(prose), code


def split_js(src: str) -> tuple[str, str]:
    prose = re.findall(r"//[^\n]*", src) + re.findall(r"/\*.*?\*/", src, re.S)
    code = re.sub(r"/\*.*?\*/", "", src, flags=re.S)
    code = re.sub(r"//[^\n]*", "", code)
    return "\n".join(prose), code


# ─── 仓库视图 ──────────────────────────────────────────────────────────────
class Repo:
    def __init__(self, root: Path):
        self.root = root
        self.scripts_dir = root / "lib" / "scripts"
        self.files: dict[str, Path] = {}       # 展示名 → 路径
        for p in sorted(self.scripts_dir.glob("*.py")):
            if p.stem.startswith(INTERNAL_PREFIX) or p.stem == "__init__":
                continue
            self.files[p.name] = p
        for p in sorted(self.scripts_dir.glob("*.js")):
            if p.name.startswith(INTERNAL_PREFIX):
                continue
            self.files[p.name] = p
        self.src: dict[str, str] = {}
        self.prose: dict[str, str] = {}
        self.code: dict[str, str] = {}
        for name, p in self.files.items():
            s = p.read_text(encoding="utf-8", errors="replace")
            self.src[name] = s
            self.prose[name], self.code[name] = (
                split_python(s) if name.endswith(".py") else split_js(s))

    # ── 归属渠道 ──────────────────────────────────────────────────────────
    def _entry_refs(self) -> set[str]:
        """渠道 1：被 release.py 以 subprocess 或 import 引用。"""
        out: set[str] = set()
        for entry in ("release.py",):
            src = self.code.get(entry)
            if src is None:
                continue
            out.add(entry)                                     # 入口自身算归位
            out |= {f"{n}.py" for n in re.findall(r'["\'](\w+)\.py["\']', src)}
            out |= {f"{n}.js" for n in re.findall(r'["\'](\w+)\.js["\']', src)}
            out |= {f"{n}.py" for n in re.findall(r"\bfrom\s+(\w+)\s+import\b", src)}
            out |= {f"{n}.py" for n in re.findall(r"^\s*import\s+(\w+)", src, re.M)}
        return out

    def _hook_refs(self) -> set[str]:
        """渠道 2：挂在 .claude/settings.json 上的钩子。"""
        f = self.root / ".claude" / "settings.json"
        if not f.exists():
            return set()
        blob = f.read_text(encoding="utf-8", errors="replace")
        return {n for n in self.files if n in blob}

    def _import_refs(self) -> set[str]:
        """渠道 3：被【别的】脚本 import / require。"""
        out: set[str] = set()
        py_sources = [(n, c) for n, c in self.code.items()]
        # 子目录里的库（如 costmodel/）也算消费者
        for p in sorted(self.scripts_dir.rglob("*.py")):
            if p.parent != self.scripts_dir:
                py_sources.append((p.name, p.read_text(encoding="utf-8",
                                                       errors="replace")))
        for owner, src in py_sources:
            if owner.endswith(".py"):
                mods = set(re.findall(r"^\s*import\s+(\w+)", src, re.M))
                mods |= set(re.findall(r"\bfrom\s+(\w+)\s+import\b", src))
                for m in mods:
                    if f"{m}.py" != owner:
                        out.add(f"{m}.py")
            if owner.endswith(".js"):
                for m in re.findall(r"""require\(\s*['"]\./(\w+)(?:\.js)?['"]""", src):
                    if f"{m}.js" != owner:
                        out.add(f"{m}.js")
        return out

    def _doc_refs(self) -> set[str]:
        """渠道 4：被 skills/**/*.md 或 assets/**/*.md 以命令形式（带后缀）提及。

        要带 `.py`/`.js` 后缀——散文里顺口提一句脚本名不算「有人跑它」。
        """
        blob = []
        for base in ("skills", "assets"):
            d = self.root / base
            if not d.exists():
                continue
            for md in sorted(d.rglob("*.md")):
                blob.append(md.read_text(encoding="utf-8", errors="replace"))
        text = "\n".join(blob)
        return {n for n in self.files if n in text}

    def _pkg_refs(self) -> set[str]:
        """渠道 5：package.json 的 scripts。"""
        f = self.root / "package.json"
        if not f.exists():
            return set()
        try:
            d = json.loads(f.read_text(encoding="utf-8"))
        except ValueError:
            return set()
        blob = " ".join(str(v) for v in d.get("scripts", {}).values())
        return {n for n in self.files if n in blob}

    def _test_refs(self) -> set[str]:
        """只被测试覆盖——**不算**起作用，仅用于报告里说明情况。"""
        d = self.root / "lib" / "tests"
        if not d.exists():
            return set()
        blob = "\n".join(p.read_text(encoding="utf-8", errors="replace")
                         for p in sorted(d.rglob("*.py")))
        return {n for n in self.files
                if n in blob or n.rsplit(".", 1)[0] in blob}

    def orphans(self) -> tuple[list[dict], dict[str, set[str]]]:
        channels = {
            "入口引用": self._entry_refs(),
            "钩子挂载": self._hook_refs(),
            "被import": self._import_refs(),
            "skill/契约命令": self._doc_refs(),
            "package.json": self._pkg_refs(),
        }
        tests = self._test_refs()
        rows = []
        for name in sorted(self.files):
            got = [ch for ch, s in channels.items() if name in s]
            if not got:
                rows.append({"脚本": f"lib/scripts/{name}",
                             "仅测试覆盖": name in tests})
        return rows, channels

    # ── 幽灵扫描 ──────────────────────────────────────────────────────────
    def _real_flags(self) -> set[str]:
        """全仓脚本【代码里】真实存在的开关。"""
        out: set[str] = set()
        for code in self.code.values():
            out |= set(FLAG_RE.findall(code))
        return out

    def _real_hit_keys(self) -> set[str]:
        """闸真实发出的命中键：`hits.append((\"x\"` + 闸清单.json 的 `命中键`。"""
        out: set[str] = set()
        for code in self.code.values():
            out |= set(re.findall(r"hits\.append\(\(\s*[\"']([A-Za-z0-9_]+)[\"']",
                                  code))
        manifest = self.root / "assets" / "contracts" / "闸清单.json"
        if manifest.exists():
            try:
                d = json.loads(manifest.read_text(encoding="utf-8"))
                out |= {r.get("命中键", "") for r in d.get("检查项", [])}
            except ValueError:
                pass
        pending = self.root / "assets" / "contracts" / "闸清单.pending"
        if pending.is_dir():
            for f in sorted(pending.glob("*.json")):
                try:
                    d = json.loads(f.read_text(encoding="utf-8"))
                except ValueError:
                    continue
                # 顶层可以是 {检查项: [...]}，也可以是裸列表（C7.json 就是）——
                # 原写法在裸列表上先调 d.get 才判类型，AttributeError 让整闸返 2。
                items = (d.get("检查项", []) if isinstance(d, dict)
                         else d if isinstance(d, list) else [])
                out |= {r.get("命中键", "") for r in items if isinstance(r, dict)}
        return {k for k in out if k}

    def _known_names(self) -> set[str]:
        """仓内一切「叫得出名字」的东西：脚本/库/测试的 stem + 函数与类名。

        函数名要进来：注释里写「复用 check_colloquial 的 load_wordlist」是在
        指一个真实存在的函数，不是幽灵。
        """
        out = {n.rsplit(".", 1)[0] for n in self.files}
        d = self.root / "lib"
        if d.exists():
            out |= {p.stem for p in d.rglob("*.py")}
            out |= {p.stem for p in d.rglob("*.js")}
        for name, code in self.code.items():
            if name.endswith(".py"):
                out |= set(re.findall(r"^\s*(?:async\s+)?def\s+(\w+)", code, re.M))
                out |= set(re.findall(r"^\s*class\s+(\w+)", code, re.M))
            else:
                out |= set(re.findall(r"function\s+(\w+)", code))
        return out

    def _prose_lines(self, name: str) -> set[int]:
        """脚本里属于「散文」的行号：注释行 + docstring 覆盖的行。"""
        src = self.src[name]
        rows: set[int] = set()
        if name.endswith(".js"):
            for i, ln in enumerate(src.split("\n"), 1):
                if ln.lstrip().startswith(("//", "*", "/*")):
                    rows.add(i)
            return rows
        try:
            for tok in tokenize.generate_tokens(io.StringIO(src).readline):
                if tok.type == tokenize.COMMENT:
                    rows.add(tok.start[0])
        except (tokenize.TokenError, IndentationError):
            pass
        try:
            tree = ast.parse(src)
        except SyntaxError:
            return rows
        for node in ast.walk(tree):
            if not isinstance(node, (ast.Module, ast.FunctionDef,
                                     ast.AsyncFunctionDef, ast.ClassDef)):
                continue
            body = getattr(node, "body", None)
            if not body:
                continue
            first = body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant) \
                    and isinstance(first.value.value, str):
                rows |= set(range(first.lineno, (first.end_lineno or first.lineno) + 1))
        return rows

    def _ghost_sources(self) -> list[tuple[str, str, int, str]]:
        """(来源标签, 文件相对路径, 行号, 行文本)。只扫散文，不扫代码。"""
        rows = []
        for name in self.files:
            if name == SELF:
                continue
            lines = self.src[name].split("\n")
            for i in sorted(self._prose_lines(name)):
                if 1 <= i <= len(lines):
                    rows.append(("脚本注释", f"lib/scripts/{name}", i, lines[i - 1]))
        for md in sorted((self.root / "assets" / "contracts").glob("*.md")):
            for i, ln in enumerate(md.read_text(encoding="utf-8",
                                                errors="replace").split("\n"), 1):
                rows.append(("契约", str(md.relative_to(self.root)), i, ln))
        skills = self.root / "skills"
        if skills.exists():
            for md in sorted(skills.rglob("*.md")):
                for i, ln in enumerate(md.read_text(encoding="utf-8",
                                                    errors="replace").split("\n"), 1):
                    rows.append(("skill", str(md.relative_to(self.root)), i, ln))
        return rows

    def ghosts(self) -> list[dict]:
        real_flags = self._real_flags()
        real_hits = self._real_hit_keys()
        known = self._known_names()
        out: list[dict] = []
        seen: set[tuple] = set()

        def add(kind, token, tag, path, line, text):
            key = (kind, token, path)
            if key in seen:
                return
            seen.add(key)
            out.append({"类别": kind, "引用": token, "来源": tag,
                        "位置": f"{path}:{line}", "原文": text.strip()[:90]})

        def _tolerated(tok: str, universe: set[str]) -> bool:
            """省略共同前缀的并列写法（`two_notations` ← `symbol_two_notations`、
            `formula_sanity` ← `check_formula_sanity`）不算幽灵。"""
            return _HIT_SUFFIX_TOLERANCE and any(k.endswith("_" + tok)
                                                 for k in universe)

        for tag, path, line, text in self._ghost_sources():
            if CROSS_HARNESS_RE.search(text):
                continue                       # 跨 harness 对照，不判本仓存在性
            # ① 命令行开关
            for fl in FLAG_RE.findall(text):
                if fl in GENERIC_FLAGS or fl in real_flags:
                    continue
                add("开关", fl, tag, path, line, text)
            # ② 脚本名（check_ / hook_ / build_）
            for nm in SCRIPTNAME_RE.findall(text):
                if nm in known or _tolerated(nm, known):
                    continue
                add("脚本", nm, tag, path, line, text)
            # ③ 闸规则名：须落在「闸会报」的语境里，且写成 `反引号` 形式
            if GATE_CTX_RE.search(text):
                for quoted in BACKTICKED_RE.findall(text):
                    for tok in SNAKE_RE.findall(quoted):
                        if tok.startswith(("check_", "hook_", "build_")):
                            continue      # 归 ② 判
                        if tok in known or tok in real_hits:
                            continue
                        if _tolerated(tok, real_hits) or _tolerated(tok, known):
                            continue
                        add("规则名", tok, tag, path, line, text)
        return sorted(out, key=lambda r: (r["类别"], r["引用"], r["位置"]))


# ─── 输出 ──────────────────────────────────────────────────────────────────
def main() -> int:
    argv = sys.argv[1:]
    root = Path(__file__).resolve().parents[2]
    if "--root" in argv:
        root = Path(argv[argv.index("--root") + 1]).resolve()
    repo = Repo(root)
    orphans, channels = repo.orphans()
    ghosts = repo.ghosts()

    if "--json" in argv:
        print(json.dumps({"根": str(root), "孤儿": orphans, "幽灵": ghosts,
                          "脚本总数": len(repo.files)},
                         ensure_ascii=False, indent=1))
        return 2 if (orphans or ghosts) else 0

    print("\n" + "═" * 62)
    print("  接线自检（孤儿 / 幽灵）")
    print("═" * 62)
    print(f"\n扫描 {len(repo.files)} 个脚本（lib/scripts/*.py|*.js，不含下划线内部件）")

    print("\n① 孤儿——建了没起作用")
    if orphans:
        print(f"  ❌ {len(orphans)} 个：")
        for r in orphans:
            note = "（仅 lib/tests 覆盖，测试不算归属）" if r["仅测试覆盖"] else ""
            print(f"     · {r['脚本']}{note}")
        print("     归属渠道：入口引用 / 钩子挂载 / 被import / skill·契约命令 / package.json")
        print("     处置：接线（挂进 release 或 skill 并写测试）或删除并记 docs/删除记录.md")
    else:
        print(f"  ✅ 全部 {len(repo.files)} 个脚本均有归属")

    print("\n② 幽灵——说了没建")
    if ghosts:
        print(f"  ❌ {len(ghosts)} 处：")
        for g in ghosts:
            print(f"     · [{g['类别']}] {g['引用']}　{g['位置']}")
            print(f"       {g['原文']}")
    else:
        print("  ✅ 注释与契约引用的开关/脚本/命中键均有实现")

    print("\n" + "═" * 62)
    if orphans or ghosts:
        print(f"  ❌ 孤儿 {len(orphans)} · 幽灵 {len(ghosts)}——接线断了")
        print("═" * 62)
        return 2
    print("  ✅ 接线自检通过")
    print("═" * 62)
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as e:                       # noqa: BLE001
        print(f"❌ check_wiring 执行错误：{type(e).__name__}: {e}")
        sys.exit(2)
