# ruff: noqa
"""B 运行（仅实验）：同一份确认草稿转成情景，只把交底换成整包原文（按文件标注）。

API 对交底有 12000 字的硬上限；这里在脚本里放开这一条，走和 API 相同的 create_run 和排队。
"""

import json
import os
import sys
from datetime import datetime
from pathlib import Path

from presales.domain.run_id import new_run_id
from presales.intake import layers
from presales.intake.models import Block, Draft
from presales.intake.normalize import to_scenario
from presales.pipeline import stages
from presales.provenance import stamp
from presales.service.worker import default_deps, enqueuer, redis_broker, settings_and_client

st = json.load(open(sys.argv[1]))
scenario = to_scenario(Draft.model_validate(st["draft"]))
blocks = [Block(**b) for b in st["blocks"]]
roles = {k: layers.clean_role(v) for k, v in st["roles"].items()}
whole = layers.compile_context(layers.group_sources(blocks, roles), 40000).text
Path(sys.argv[2]).write_text(scenario["brief"])
print("A brief chars", len(scenario["brief"]), "B brief chars", len(whole))
scenario["brief"] = whole
scenario["writer"] = "doubao"
scenario["figure_mode"] = "placeholder"

stages._TEXT_LIMITS = tuple(
    (k, 40000 if k == "brief" else n, label) for k, n, label in stages._TEXT_LIMITS
)
settings, client = settings_and_client()
deps = default_deps(settings, client)
run_id = new_run_id(datetime.now().astimezone(), os.urandom(10))
job = stages.create_run(
    deps, stages.NewRun(scenario, run_id, None, "ctx-long", None, 6.0), stamp(deps.config)
)
enqueuer(redis_broker(settings))(job["id"])
print(
    json.dumps(
        {"id": job["id"], "status": job["status"], "estimate": job.get("estimate")},
        ensure_ascii=False,
    )
)
