"""把一轮真实运行的记录整理成前端演示用的回放数据（只读，不改运行目录）。

用法：uv run python scripts/demo_from_run.py <运行目录> <评分目录> <输出 json>
输出放到 frontend/src/demo/run-c.json 即可替换演示数据。评分目录里要有 C-1/2/3.json（三次评分）。
"""

import json
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

run, scores_dir, out = Path(sys.argv[1]), Path(sys.argv[2]), Path(sys.argv[3])
logs = run / "workspace/logs"
status = json.loads((run / "status.json").read_text())


def ts(text: str) -> datetime:
    """ISO 时间串 → datetime。"""
    return datetime.fromisoformat(text)


start = ts(status["events"][0]["time"])
sec = lambda t: round((t - start).total_seconds(), 2)  # noqa: E731

events = [
    {
        "t": sec(ts(e["time"])),
        "label": e["label"],
        "message": e["message"],
        "detail": (e.get("detail") or "")[:400],
    }
    for e in status["events"]
]

calls = []
for line in (logs / "context-ledger.jsonl").read_text().splitlines():
    row = json.loads(line)
    end = ts(row["time"])
    if end.tzinfo is None:
        end = end.replace(tzinfo=start.tzinfo)
    seconds = float(row.get("seconds") or 0)
    name = row["call"]
    m = re.match(r"材料-(\d\d)-(\d+)", name)
    calls.append(
        {
            "call": name,
            "role": row["role"],
            "section": m.group(1) if m else None,
            "attempt": int(m.group(2)) if m else None,
            "start": sec(end - timedelta(seconds=seconds)),
            "end": sec(end),
            "seconds": seconds,
            "continued": row.get("continued"),
            "slots": {k: v for k, v in (row.get("slots") or {}).items() if isinstance(v, int)},
            "tokens": {k: row["tokens"].get(k, 0) for k in ("input", "output", "cache_read")},
            "cost": round(float(row.get("cost") or 0), 4),
        }
    )

board = json.loads((logs / "state-board.json").read_text())
plan = board["plan"]
context = json.loads((logs / "section-context.json").read_text())

sections = {}
for path in sorted(logs.glob("section-??.json")):
    key = path.stem.split("-")[1]
    body = json.loads(path.read_text())["body"]
    heading = body.splitlines()[0].lstrip("# ").strip()
    attempts = []
    for a in sorted(
        logs.glob(f"section-{key}-attempt-*.json"), key=lambda p: int(p.stem.rsplit("-", 1)[1])
    ):
        d = json.loads(a.read_text())
        attempts.append(
            {
                "attempt": int(a.stem.rsplit("-", 1)[1]),
                "problems": d.get("problems") or [],
                "target": d.get("target"),
                "han": d.get("han"),
                "units": d.get("units") or [],
                "figures_required": d.get("figures_required"),
                "figures_marked": d.get("figures_marked"),
            }
        )
    ctx = context.get(key, {})
    sections[key] = {
        "key": key,
        "heading": heading,
        "points": [p["内容"] for p in plan["要点"] if p["主述"] == key],
        "expand": plan["各节"][key]["须展开"],
        "skip": plan["各节"][key].get("不写") or [],
        "units": [u["标题"] for u in (plan.get("单元") or {}).get(key, [])],
        "facts": len(ctx.get("fact_ids") or []),
        "sources": len(ctx.get("source_ids") or []),
        "shared_chars": len(ctx.get("shared_text") or ""),
        "focus_chars": len(ctx.get("text") or ""),
        "han": len(re.findall(r"[一-鿿]", body)),
        "excerpt": "\n".join(
            line
            for line in body.splitlines()[1:]
            if line.strip() and not line.startswith(("[", "|"))
        )[:900],
        "attempts": attempts,
    }

figures = [
    {"slot": f.get("slot"), "caption": f.get("caption"), "placeholder": bool(f.get("placeholder"))}
    for f in json.loads((logs / "figures.json").read_text()).values()
]

runs = []
for i in (1, 2, 3):
    s = json.loads((scores_dir / f"C-{i}.json").read_text())
    runs.append({"total": s["total"], "dims": {k: v["points"] for k, v in s["scores"].items()}})
first = json.loads((scores_dir / "C-1.json").read_text())
diag = json.loads((run / "诊断/诊断.json").read_text())

data = {
    "meta": {
        "id": status["id"],
        "name": status["name"],
        "customer": status["customer"],
        "target": status.get("length"),
        "writer": status.get("writer"),
        "budget": status.get("budget_yuan"),
        "duration": events[-1]["t"],
        "experiment": status.get("experiment"),
        "source": "真实运行回放：长材料资料包（虚构客户），写作以客户原文为准（C 轮）",
    },
    "events": events,
    "calls": calls,
    "points": len(plan["要点"]),
    "sections": sections,
    "figures": figures,
    "score": {
        "runs": runs,
        "weights": {
            "facts": 25,
            "decision": 20,
            "delivery": 15,
            "finance": 20,
            "visuals": 15,
            "writing": 5,
        },
        "summary": first.get("summary", "")[:400],
        "issues": [
            {"severity": x["severity"], "problem": x["problem"][:160]}
            for x in first.get("issues", [])[:4]
        ],
    },
    "facts_check": {"kept": 15, "total": 18, "baseline_kept": 3},
    "diagnosis": {
        k: diag.get(k) for k in ("hook_blocks", "scale_ratio", "repetition") if k in diag
    },
}
out.write_text(json.dumps(data, ensure_ascii=False, indent=1))
print(
    "events",
    len(events),
    "calls",
    len(calls),
    "sections",
    len(sections),
    "figures",
    len(figures),
    "cost",
    round(sum(c["cost"] for c in calls), 3),
    "duration",
    data["meta"]["duration"],
    "bytes",
    out.stat().st_size,
)
