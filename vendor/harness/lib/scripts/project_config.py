#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""派生件继承：`母本` + `extends` 的合并视图（登记表 / 术语表 / 参照案例 / 外部参考件）。

**为什么需要它**：同一个客户常常要出两份件——完整版与汇报简版。简版是完整版的
派生件（事实、数字、口径完全一致，只做取舍与压缩），可它此前必须把母本的
数据来源登记、术语表逐条抄一遍：某港区简版就抄了 42 条登记。抄本一旦出现，
**母本改一个数字，派生件不会跟着改，而且没有任何机器提示**——两份件从此各说各话。

本模块把"抄一遍"换成"接一根线"：

    配置/数据来源.json ： {"extends": "母本", "登记": [ …只写本件的增量… ]}
    配置/术语表.json  ： {"extends": "母本", "统一术语": { …只写增量… }}
    项目配置.json     ： "参照案例": {"extends": "母本", "增量": [ … ]}

`extends` 的取值：
  · `"母本"`  —— 指向 `项目配置.json` 的 `母本` 字段（推荐写法，母本路径只写一处）
  · 项目相对路径（`projects/<目录>`）或绝对路径 —— 直接指定
`母本` 字段既可以是路径，也可以是**带路径的说明句**（既有项目就是这么写的，
如「projects/20260907_某临港园区物流园区能源项目 的初步规划方案；……」），
解析时从句子里取出第一个能落到实处的路径，不要求用户改写既有配置。

**合并口径**：母本在下、本项目在上，本项目覆盖同名项。
  · 对象 → 逐键深合并
  · 对象列表（登记 / 参照案例 / 外部参考件）→ 按对齐键（id / case_id / 文件）对齐，
    同键逐字段覆盖、新键追加、顺序以母本为准
  · 标量列表（例外 / 事实型章节）→ 本项目写了就整段以本项目为准

**只合并，不判断**：闸的判据一个字都不改，改的只是"读哪一份"。
（教训见 CLAUDE.md：第二个数据源、第二条闸是本 harness 反复踩的坑。）

用法（命令行自查）:
    python3 lib/scripts/project_config.py                 # 打印当前项目的继承状态
    python3 lib/scripts/project_config.py --kind 数据来源  # 打印合并视图
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import load_config as LC  # noqa: E402 —— 复用其 _deep_merge / _merge_list_by_id，不另写一套合并
from _paths import HARNESS_ROOT, DATA_ROOT, project_dir  # noqa: E402

EXTENDS_KEY = "extends"
PARENT_FIELD = "母本"
# 列表形态的 kind 在对象里写增量时用的键（三种写法都认，免得成为新的踩坑点）
INCREMENT_KEYS = ("增量", "追加", "条目", "列表")
# 派生件可记母本指纹；记了就按指纹判是否过期，没记才退回比 mtime。
FINGERPRINT_KEY = "母本指纹"


class InheritError(Exception):
    """继承链本身坏了（母本找不到、循环继承、JSON 解析失败）。

    按闸协议属执行错误级：调用方（各闸）捕获后归一为 2，不能当成"没有继承"静默放行——
    静默放行的后果是**登记表整个不见了而闸照样报绿**。
    """


# ── kind 定义（唯一真源：这四个 kind 的文件位置、形态与对齐键都只写在这里） ──
_KINDS: dict[str, dict] = {
    "数据来源": {"文件": "数据来源.json", "形态": "dict",
                 "列表对齐": {"登记": "id"}},
    "术语表":   {"文件": "术语表.json", "形态": "dict",
                 "列表对齐": {}},
    "参照案例": {"配置键": "参照案例", "形态": "list", "对齐键": "case_id"},
    "外部参考件": {"配置键": "外部参考件", "形态": "list", "对齐键": "文件"},
}
KINDS: tuple[str, ...] = tuple(_KINDS)


# ── 路径与配置 ──────────────────────────────────────────────────────────────
def _root(root: Path | None) -> Path:
    return Path(root).resolve() if root is not None else DATA_ROOT


def _config_dir(root: Path | None) -> Path:
    if root is None:
        return project_dir("配置")
    r = _root(root)
    for n in ("配置", "config"):
        if (r / n).is_dir():
            return r / n
    return r / "配置"


def _read_json(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except Exception as e:                       # noqa: BLE001
        raise InheritError(f"{path.name} 解析失败：{e}") from e


def load_project_config(root: Path | None = None) -> dict:
    return _read_json(_config_dir(root) / "项目配置.json")


def _resolve_path(raw: str, root: Path | None) -> Path | None:
    """把一个路径串落到实处。四种基准都试：绝对 / harness 根 / 项目根 / 项目同级。"""
    raw = raw.strip().strip("｜|、，,；;：: ")
    if not raw:
        return None
    p = Path(raw)
    bases = [None, HARNESS_ROOT, _root(root), _root(root).parent]
    for b in bases:
        cand = p if (b is None and p.is_absolute()) else (None if b is None else b / p)
        if cand is not None and cand.is_dir():
            return cand.resolve()
    return None


def parent_root(root: Path | None = None, cfg: dict | None = None) -> Path | None:
    """解析 `母本` 字段指向的项目根；解析不出来返 None（不抛——没写母本是常态）。

    既有项目把母本写成带说明的句子（「projects/… 的初步规划方案；本件是其汇报版…」），
    所以整串解析不出时，再从句子里扫第一个能落到实处的路径片段——
    **不要求用户改写既有配置**才叫"字段生效"。
    """
    cfg = load_project_config(root) if cfg is None else cfg
    val = cfg.get(PARENT_FIELD)
    if isinstance(val, dict):
        val = val.get("项目") or val.get("路径") or val.get("path")
    if not isinstance(val, str) or not val.strip():
        return None
    hit = _resolve_path(val, root)
    if hit is not None:
        return hit
    for frag in re.findall(r"[^\s；;，,。]+", val):
        hit = _resolve_path(frag, root)
        if hit is not None:
            return hit
    return None


# ── 合并 ────────────────────────────────────────────────────────────────────
def _merge_by_key(base: list, over: list, key: str) -> list:
    """按对齐键合并对象列表。key == "id" 时直接用 load_config 的同名实现，不另开一份。"""
    if key == "id":
        return LC._merge_list_by_id(base, over)
    by: dict[str, dict] = {}
    order: list[str] = []
    for item in base:
        if isinstance(item, dict) and item.get(key) is not None:
            by[item[key]] = json.loads(json.dumps(item, ensure_ascii=False))
            order.append(item[key])
    for item in over:
        if not isinstance(item, dict):
            continue
        k = item.get(key)
        if k is None:
            continue
        if k in by:
            by[k] = LC._deep_merge(by[k], item)
        else:
            by[k] = json.loads(json.dumps(item, ensure_ascii=False))
            order.append(k)
    return [by[k] for k in order]


def _merge_dict(base: dict, over: dict, list_align: dict[str, str]) -> dict:
    out = json.loads(json.dumps(base, ensure_ascii=False))
    for k, v in over.items():
        if k in (EXTENDS_KEY, FINGERPRINT_KEY):
            continue
        if isinstance(out.get(k), dict) and isinstance(v, dict):
            out[k] = _merge_dict(out[k], v, list_align)
        elif k in list_align and isinstance(out.get(k), list) and isinstance(v, list):
            out[k] = _merge_by_key(out[k], v, list_align[k])
        else:
            out[k] = json.loads(json.dumps(v, ensure_ascii=False))
    return out


def _raw(kind: str, root: Path | None) -> dict | list:
    """本项目自己写的那一份（未合并）。"""
    spec = _KINDS[kind]
    if "文件" in spec:
        return _read_json(_config_dir(root) / spec["文件"])
    return load_project_config(root).get(spec["配置键"])


def _declared_extends(raw) -> str | None:
    if isinstance(raw, dict):
        v = raw.get(EXTENDS_KEY)
        if isinstance(v, str) and v.strip():
            return v.strip()
        if v is True:
            return PARENT_FIELD
    return None


def _increment(raw, 形态: str):
    """剥掉 extends 后本项目自己的增量部分。"""
    if 形态 == "list":
        if isinstance(raw, list):
            return raw
        if isinstance(raw, dict):
            for k in INCREMENT_KEYS:
                if isinstance(raw.get(k), list):
                    return raw[k]
        return []
    return raw if isinstance(raw, dict) else {}


def _extends_target(ext: str, root: Path | None, kind: str) -> Path:
    if ext == PARENT_FIELD:
        p = parent_root(root)
        if p is None:
            raise InheritError(
                f"{kind} 声明了 extends:「母本」，但 项目配置.json 的 `母本` 字段"
                "缺失或指不到一个存在的项目目录。母本路径只写一处，就写在那里。")
        return p
    p = _resolve_path(ext, root)
    if p is None:
        raise InheritError(f"{kind} 的 extends 指向的项目不存在：{ext}")
    return p


def load_merged(kind: str, *, root: Path | None = None,
                _seen: tuple[str, ...] = ()) -> dict | list:
    """母本 → 本项目增量的合并视图。未声明 extends 时**原样返回**本项目自己那份。

    返回形态与 kind 原本的形态一致（数据来源/术语表是 dict，参照案例/外部参考件是 list），
    调用方（闸）拿到的东西和以前逐字一样，只是内容多了母本那部分。
    """
    if kind not in _KINDS:
        raise InheritError(f"未登记的继承项：{kind}（可选：{'、'.join(KINDS)}）")
    spec = _KINDS[kind]
    raw = _raw(kind, root)
    ext = _declared_extends(raw)
    if ext is None:
        return raw

    target = _extends_target(ext, root, kind)
    key = str(target)
    if key in _seen:
        raise InheritError(f"{kind} 的继承链成环：{' → '.join(_seen + (key,))}")
    parent = load_merged(kind, root=target, _seen=_seen + (key,))
    inc = _increment(raw, spec["形态"])

    if spec["形态"] == "list":
        base = parent if isinstance(parent, list) else _increment(parent, "list")
        return _merge_by_key(base or [], inc or [], spec["对齐键"])
    base = parent if isinstance(parent, dict) else {}
    return _merge_dict(base, inc, spec.get("列表对齐", {}))


# ── 母本是否比派生件新 ──────────────────────────────────────────────────────
def _source_file(kind: str, root: Path | None) -> Path:
    spec = _KINDS[kind]
    return _config_dir(root) / spec.get("文件", "项目配置.json")


def fingerprint(kind: str, root: Path | None = None) -> str:
    """母本侧合并视图的指纹。派生件把它记进 `母本指纹`，就能按内容判过期而不靠时间戳。"""
    view = load_merged(kind, root=root)
    return hashlib.sha1(
        json.dumps(view, ensure_ascii=False, sort_keys=True).encode("utf-8")
    ).hexdigest()[:16]


def inheritance_status(root: Path | None = None) -> list[dict]:
    """本项目每一项继承的状态。`过期=True` 表示母本已更新而派生件未同步。

    判据两条，按可靠性排序：
      ① 派生件记了 `母本指纹` → 与母本当前指纹比对（内容判据，最可靠）
      ② 没记 → 比源文件 mtime：母本那份比派生件那份新即算过期
         （时间戳判据会有假阳性——重新保存一次母本就会报——所以是**提示级**，不阻断）
    """
    out: list[dict] = []
    for kind in KINDS:
        raw = _raw(kind, root)
        ext = _declared_extends(raw)
        if ext is None:
            continue
        target = _extends_target(ext, root, kind)
        cur = fingerprint(kind, target)
        rec = raw.get(FINGERPRINT_KEY) if isinstance(raw, dict) else None
        child_src, parent_src = _source_file(kind, root), _source_file(kind, target)
        if rec:
            过期, 依据 = (rec != cur), f"母本指纹 {rec} → 当前 {cur}"
        else:
            cm = child_src.stat().st_mtime if child_src.exists() else 0.0
            pm = parent_src.stat().st_mtime if parent_src.exists() else 0.0
            过期, 依据 = (pm > cm), f"母本 {parent_src.name} 的 mtime 晚于本件同名文件"
        out.append({"继承项": kind, "母本": str(target), "过期": 过期,
                    "依据": 依据, "母本指纹": cur, "记录指纹": rec})
    return out


def main() -> int:
    argv = sys.argv[1:]
    root = None
    if "--project" in argv:
        root = Path(argv[argv.index("--project") + 1])
    if "--kind" in argv:
        kind = argv[argv.index("--kind") + 1]
        print(json.dumps(load_merged(kind, root=root), ensure_ascii=False, indent=1))
        return 0
    p = parent_root(root)
    print(f"母本：{p or '（未声明或解析不出）'}")
    st = inheritance_status(root)
    if not st:
        print("本项目未声明任何 extends 继承。")
        return 0
    for s in st:
        print(f"  {'⚠️ 过期' if s['过期'] else '✅ 同步'}  {s['继承项']}"
              f"　← {Path(s['母本']).name}　（{s['依据']}）")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except InheritError as e:
        print(f"❌ {e}")
        sys.exit(2)
