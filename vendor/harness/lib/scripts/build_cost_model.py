#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""测算引擎 CLI——引擎的唯一正门。

为什么必须有这个：引擎模块（dsl_eval/unit_check/cashflow/compute）都是库，
没有入口就没人用。某综合能源第六章的数字曾由 scratchpad 里的临时脚本算出，
随会话消失、改一个参数要手工重算全章——不是纪律问题，是没有可调用的入口。

子命令:
    validate            校验模型契约完整性
    compute             算出锁定载荷 → <配置>/锁定载荷.json
    amend <json>        受控增补：新增收益品种并当场校验口径不重叠
    render <层>         按骨架层号渲染表格/公式块 → 草稿片段
    sensitivity         参数扰动与情景批量求解
    verify              与基准值比对（回归用）

退出码: 0 通过 / 1 有 WARN / 2 有 ERROR
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
sys.path.insert(0, str(HERE / "costmodel"))

from _paths import project_dir  # noqa: E402
from compute import ComputeError, compute  # noqa: E402
from load_config import load_costmodel  # noqa: E402

W = 10_000.0


def _scopes(model: dict) -> list[str]:
    """从『双口径说明』取口径名；缺省时退回单口径。"""
    d = model.get("双口径说明", {})
    names = [k.replace("口径", "") for k in d if k.endswith("口径")]
    return names or ["默认"]


# ─────────────────────────────────────────────── validate
def cmd_validate(model: dict) -> int:
    errs, warns = [], []
    if not model.get("期次"):
        errs.append("缺『期次』——capex 与收益无法落到年份上")
    if not model.get("参数"):
        errs.append("缺『参数』")

    ids = [p.get("参数ID") for p in model.get("参数", [])]
    dup = {i for i in ids if i and ids.count(i) > 1}
    if dup:
        errs.append(f"参数ID 重复: {'、'.join(sorted(dup))}")
    if None in ids:
        errs.append("存在缺 参数ID 的参数条目")

    # 同资源同事件允许按互补分配系数拆分；存在无分配系数项才是真重叠。
    groups: dict[tuple, list[dict]] = {}
    for r in model.get("收益品种", []) + model.get("新增收益品种", []):
        if r.get("启用") is False:
            continue
        key = (r.get("资源基底ID"), r.get("收益事件ID"))
        if key != (None, None):
            groups.setdefault(key, []).append(r)
    params = {p["参数ID"]: p.get("取值") for p in model.get("参数", [])}
    for key, items in groups.items():
        if len(items) < 2:
            continue
        bare = [item["id"] for item in items if not item.get("分配系数参数")]
        if bare:
            errs.append(f"口径重叠：{'、'.join(i['id'] for i in items)} 同资源同事件 {key}，"
                        f"其中 {'、'.join(bare)} 未带分配系数")
            continue
        total = sum(params.get(item["分配系数参数"]) or 0 for item in items)
        if total > 1.0 + 1e-9:
            errs.append(f"分配系数求和 {total:.4f} > 1：{'、'.join(i['id'] for i in items)} {key}")

    pend = [p["参数ID"] for p in model.get("参数", []) if p.get("取值") is None]
    if pend:
        warns.append(f"待补参数 {len(pend)} 项：{'、'.join(pend[:5])}"
                     + ("…" if len(pend) > 5 else "") + "（相关收益品种整条不计）")

    for e in errs:
        print(f"  ❌ {e}")
    for w in warns:
        print(f"  ⚠️  {w}")
    if errs:
        print(f"\n模型校验：{len(errs)} 项 ERROR")
        return 2
    print(f"\n✅ 模型校验通过（参数 {len(ids)} 项，期次 {len(model['期次'])} 个）"
          + (f"，{len(warns)} 项 WARN" if warns else ""))
    return 1 if warns else 0


# ─────────────────────────────────────────────── compute
def cmd_compute(model: dict, quiet: bool = False) -> int:
    payloads = {}
    for scope in _scopes(model):
        try:
            payloads[scope] = compute(model, scope)
        except ComputeError as e:
            print(f"  ❌ {scope}口径计算失败：{e}")
            return 2
    out = project_dir("配置", create=True) / "锁定载荷.json"
    out.write_text(json.dumps(payloads, ensure_ascii=False, indent=1), encoding="utf-8")

    if not quiet:
        for scope, p in payloads.items():
            c = p["结论"]
            pb = f"{c['静态回收期']:.2f} 年" if c["静态回收期"] else "期内不回收"
            print(f"\n【{scope}口径】收益 {len(p['收益'])} 项、成本 {len(p['成本'])} 项")
            print(f"  年收益 {c['年收益合计']/W:,.2f} 万　总投资 {c['总投资']/W:,.2f} 万"
                  f"　回收 {pb}　NPV {c['NPV']/W:,.2f} 万")
            if p["未纳入"]:
                print(f"  未纳入 {len(p['未纳入'])} 项（缺上游参数）："
                      + "、".join(x["名称"] for x in p["未纳入"][:4]))
    print(f"\n✅ 锁定载荷已写入 {out.relative_to(out.parents[2])}")
    return 0


# ─────────────────────────────────────────────── amend
def cmd_amend(model: dict, spec_path: str) -> int:
    """受控增补：新增收益品种并当场校验，不拖到回填阶段。

    旧 spec 的关键机制——冲突在增补当下暴露，而不是等第 4 章写完才发现打架。
    """
    item = json.loads(Path(spec_path).read_text(encoding="utf-8"))
    for k in ("id", "名称", "expr", "分层"):
        if k not in item:
            print(f"  ❌ 增补条目缺必填字段『{k}』")
            return 2
    key = (item.get("资源基底ID"), item.get("收益事件ID"))
    for r in model.get("收益品种", []) + model.get("新增收益品种", []):
        if r.get("id") == item["id"]:
            print(f"  ❌ id 已存在：{item['id']}")
            return 2
        if key != (None, None) and (r.get("资源基底ID"), r.get("收益事件ID")) == key:
            print(f"  ❌ 口径重叠：与既有品种 {r['id']} 同资源同事件 {key}")
            return 2

    f = project_dir("配置") / "测算模型.json"
    raw = json.loads(f.read_text(encoding="utf-8"))
    raw.setdefault("新增收益品种", []).append(item)
    raw.setdefault("增补日志", []).append(
        {"日期": "auto", "操作": "增补", "id": item["id"], "说明": item.get("备注", "")})
    f.write_text(json.dumps(raw, ensure_ascii=False, indent=1), encoding="utf-8")
    print(f"  ✅ 已增补 {item['id']}，口径校验通过")
    return cmd_compute(load_costmodel(), quiet=True)


# ─────────────────────────────────────────────── render
def cmd_render(model: dict, layer: str) -> int:
    from payload_render import render_layer  # noqa: E402
    payload = {s: compute(model, s) for s in _scopes(model)}
    text = render_layer(payload, layer)
    if text is None:
        print(f"  ❌ 层『{layer}』无对应渲染器")
        return 2
    print(text)
    return 0


# ─────────────────────────────────────────────── sensitivity
def cmd_sensitivity(model: dict) -> int:
    from sensitivity import run_sensitivity  # noqa: E402
    scope = _scopes(model)[0]
    rows = run_sensitivity(model, scope)
    base = compute(model, scope)["结论"]["静态回收期"]
    print(f"\n敏感性（{scope}口径回收期，基准 {base:.2f} 年）")
    print(f"  {'参数':<32}{'−20%':>10}{'+20%':>10}{'幅度':>10}")
    for r in rows:
        lo = f"{r['lo']:.2f}" if r["lo"] else "不回收"
        hi = f"{r['hi']:.2f}" if r["hi"] else "不回收"
        print(f"  {r['参数ID']:<32}{lo:>10}{hi:>10}{r['幅度']:>10.2f}")
    return 0


# ─────────────────────────────────────────────── verify
def cmd_verify(model: dict, base_path: str) -> int:
    base = json.loads(Path(base_path).read_text(encoding="utf-8"))
    ok = True
    for scope, exp in base.items():
        c = compute(model, scope)["结论"]
        got = {"收益": c["年收益合计"] / W, "投资": c["总投资"] / W,
               "回收": c["静态回收期"], "npv": c["NPV"] / W}
        print(f"\n【{scope}口径】")
        for k, v in exp.items():
            d = abs(got[k] - v)
            good = d < max(0.05, abs(v) * 0.005)
            ok &= good
            print(f"  {'✅' if good else '❌'} {k:4} 引擎 {got[k]:>11,.2f}   基准 {v:>11,.2f}")
    print("\n🎯 与基准一致" if ok else "\n❌ 与基准不符")
    return 0 if ok else 2


def main() -> int:
    ap = argparse.ArgumentParser(description="测算引擎 CLI")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("validate")
    sub.add_parser("compute")
    sub.add_parser("sensitivity")
    p = sub.add_parser("amend"); p.add_argument("spec")
    p = sub.add_parser("render"); p.add_argument("layer")
    p = sub.add_parser("verify"); p.add_argument("baseline")
    a = ap.parse_args()

    model = load_costmodel()
    return {
        "validate": lambda: cmd_validate(model),
        "compute": lambda: cmd_compute(model),
        "amend": lambda: cmd_amend(model, a.spec),
        "render": lambda: cmd_render(model, a.layer),
        "sensitivity": lambda: cmd_sensitivity(model),
        "verify": lambda: cmd_verify(model, a.baseline),
    }[a.cmd]()


if __name__ == "__main__":
    sys.exit(main())
