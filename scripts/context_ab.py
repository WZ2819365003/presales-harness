"""生成上下文盲评材料。

同一轮运行，每节“旧方法（全量交底）”和“新方法（小节事实）”各一份，随机标成 X / Y。

用法：
    uv run python scripts/context_ab.py <运行目录> <输出目录> [--seed 20261201]

输出：pack-g1.json（11、12、21、22）、pack-g2.json（31、32、41、42）给评审；
answer-key.json 是答案，别给评审看。
写作时两种方法都有的槽位（样板、契约、经验、定稿摘要）不放进来，评审只比差异。
默认先用同一规则重算小节事实，和运行时落盘的哈希对不上就停，保证材料就是实跑看到的内容。
改了分发规则后要评新规则，加 --current：按当前代码重新编译“新方法”的上下文，不再比对落盘哈希。
"""

from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

from presales.domain import plan as plan_rules
from presales.domain.evidence import Evidence, compile_sections
from presales.scenario import template

GROUPS = {"g1": ["11", "12", "21", "22"], "g2": ["31", "32", "41", "42"]}


def main() -> None:
    """生成盲评材料。"""
    parser = argparse.ArgumentParser()
    parser.add_argument("run_dir", type=Path)
    parser.add_argument("out", type=Path)
    parser.add_argument("--seed", type=int, default=20261201)
    parser.add_argument("--current", action="store_true", help="按当前代码编译新方法的上下文")
    args = parser.parse_args()
    run, out = args.run_dir, args.out
    out.mkdir(parents=True, exist_ok=True)
    brief = json.loads((run / "status.json").read_text())["brief"]
    plan = json.loads((run / "workspace/logs/checkpoint-waves.json").read_text())["plan"]
    saved = json.loads((run / "workspace/logs/section-context.json").read_text())
    evidence = Evidence.model_validate(json.loads((run / "input/facts.json").read_text()))
    headings = {
        f"{i}{j}": section[0]
        for i, (_, sections) in enumerate(template.CHAPTERS, 1)
        for j, section in enumerate(sections, 1)
    }
    topics = {
        k: h
        + "。"
        + "。".join(p["内容"] for p in plan["要点"] if p["主述"] == k)
        + "。"
        + "。".join(plan["各节"][k]["须展开"])
        for k, h in headings.items()
    }
    recomputed = compile_sections(evidence, topics)
    if not args.current and any(recomputed[k].sha256 != saved[k]["sha256"] for k in headings):
        raise SystemExit(
            "重算的小节事实与实跑落盘不一致：分发规则已变。要评当前规则请加 --current。"
        )
    contexts = {k: r.model_dump() for k, r in recomputed.items()} if args.current else saved
    rng = random.Random(args.seed)  # noqa: S311 - 只用来打乱盲评顺序，不涉及安全
    key, packs = {}, {}
    for k, h in headings.items():
        old = (
            "客户交底（唯一事实输入）：\n" + brief
            + "\n\n全文分工：\n" + plan_rules.division(plan, k, headings)
        )  # fmt: skip
        if args.current:
            new = (
                "客户交底（唯一事实输入）：\n" + contexts[k]["shared_text"]
                + "\n\n本节主述的已核验事实（重点展开；其余事实见上面的客户交底，"
                "主述在别节的只作一句指回）：\n" + contexts[k]["text"]
                + "\n\n全文分工：\n" + plan_rules.division(plan, k, headings)
            )  # fmt: skip
        else:
            new = (
                "本节已核验的项目事实（数字和单位保持原样；出处编号用于核对，不写进成稿）：\n"
                + saved[k]["text"]
                + "\n\n全文分工：\n"
                + plan_rules.division(plan, k, headings, explicit_refs=True)
            )
        old_first = rng.random() < 0.5
        key[k] = {"X": "old" if old_first else "new", "Y": "new" if old_first else "old"}
        packs[k] = {
            "小节": k,
            "标题": h,
            "本节须展开": plan["各节"][k]["须展开"],
            "本节不写": plan["各节"][k].get("不写", []),
            "上下文X": old if old_first else new,
            "上下文Y": new if old_first else old,
        }
    (out / "answer-key.json").write_text(json.dumps(key, ensure_ascii=False, indent=1))
    for group, keys in GROUPS.items():
        pack = [packs[k] for k in keys]
        (out / f"pack-{group}.json").write_text(json.dumps(pack, ensure_ascii=False, indent=1))
    print(f"已生成 {out}；答案在 answer-key.json，别给评审看。")


if __name__ == "__main__":
    main()
