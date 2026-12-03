# ruff: noqa
"""同一份整理好的整理单建两轮：A 现行（context_mode=full），B 资料库（context_mode=library）。

输入和正式“确认开写”一样拷进运行目录（原件、intake.json、客户原文、facts.json）；两轮只差资料用法。
用法：python make_ab.py <整理单编号> [full,library,full-req,openviking 中的一个或几个，逗号分隔]
"""

import json
import os
import shutil
import sys
from datetime import datetime

from presales.domain.evidence import CUSTOMER_TEXT
from presales.domain.run_id import new_run_id
from presales.intake.models import Block, Draft
from presales.intake.normalize import build_evidence, to_scenario
from presales.pipeline import intake_flow, stages
from presales.provenance import stamp
from presales.service.worker import default_deps, enqueuer, redis_broker, settings_and_client
from presales.storage.files import write_json

intake_id = sys.argv[1]
settings, client = settings_and_client()
deps = default_deps(settings, client)
state = intake_flow.load(settings, intake_id)


def accept_all(value):
    """模拟用户按原样确认：待确认的条目一律接受（和长材料对照实验一样）。"""
    if isinstance(value, dict):
        if value.get("status") == "待确认":
            print(
                "按原样确认：",
                str(value.get("text") or value.get("cells") or value.get("quote"))[:40],
            )
            value = {**value, "status": "用户确认"}
        return {k: accept_all(v) for k, v in value.items()}
    if isinstance(value, list):
        return [accept_all(v) for v in value]
    return value


state["draft"] = accept_all(state["draft"])
draft = Draft.model_validate(state["draft"])
source = settings.intakes_dir / intake_id


def attach(run_dir):
    target = run_dir / "input"
    shutil.copytree(source / "attachments", target / "attachments", dirs_exist_ok=True)
    if (source / "文本栏.md").is_file():
        shutil.copy2(source / "文本栏.md", target / "文本栏.md")
    intake_flow._archive_markdown(target, [Block.model_validate(b) for b in state["blocks"]])
    if (source / CUSTOMER_TEXT).is_file():
        shutil.copy2(source / CUSTOMER_TEXT, target / CUSTOMER_TEXT)
    write_json(target / "intake.json", {**state, "status": "confirmed"})
    write_json(target / "facts.json", build_evidence(draft).model_dump(mode="json"))


send = enqueuer(redis_broker(settings))
# 各对照轮：资料用法 + 是否列具体要求。full = 改版前的现行做法（整份原文、不列要求）
VARIANTS = {
    "full": ("lib-A-full", {"context_mode": "full", "requirements": False}),
    "library": ("lib-B-library", {"context_mode": "library", "requirements": True}),
    "full-req": ("req-B-full", {"context_mode": "full", "requirements": True}),
    "openviking": ("ov-B-openviking", {"context_mode": "openviking", "requirements": True}),
}
chosen = sys.argv[2].split(",") if len(sys.argv) > 2 else ["full", "library"]
for name in chosen:
    tag, extra = VARIANTS[name]
    scenario = {**to_scenario(draft), **extra, "figure_mode": "placeholder"}
    run_id = new_run_id(datetime.now().astimezone(), os.urandom(10))
    job = stages.create_run(
        deps,
        stages.NewRun(scenario, run_id, None, tag, None, None),
        stamp(deps.config),
        prepare_input=attach,
    )
    send(job["id"])
    print(json.dumps({"tag": tag, "id": job["id"], "status": job["status"]}, ensure_ascii=False))
