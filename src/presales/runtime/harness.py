"""调用原 Harness 的脚本：准备工作区、运行检查脚本与阶段闸门。

Harness 快照在 vendor/harness（见 docs/工程化方案.md 5.5）。脚本在工作区里以子进程运行，
环境变量里的模型密钥会被去掉，脚本拿不到 Key。
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from collections.abc import Mapping
from pathlib import Path

from presales.llm.models import MODELS
from presales.storage.files import write_json

SCRIPT_TIMEOUT_SECONDS = 90
FATAL_EXIT = 2
LINKED_DIRS = ("assets", "skills", "docs", "node_modules", "lib/tests", ".claude", ".codex")


class GateFailedError(RuntimeError):
    """阶段闸门返回阻断级失败。"""


def _script_env() -> dict[str, str]:
    secret_names = {spec.key_env for spec in MODELS.values()}
    env = {k: v for k, v in os.environ.items() if k not in secret_names}
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def run_script(work: Path, name: str, *args: str) -> subprocess.CompletedProcess[str]:
    """在工作区里运行 lib/scripts 下的一个脚本，返回完整结果（不判断成败）。"""
    return subprocess.run(
        [sys.executable, str(work / "lib/scripts" / name), *args],
        cwd=work,
        text=True,
        capture_output=True,
        timeout=SCRIPT_TIMEOUT_SECONDS,
        env=_script_env(),
        check=False,
    )


def run_gate(work: Path, name: str, *args: str) -> subprocess.CompletedProcess[str]:
    """运行一道闸门并把输出存进 logs/；退出码 0/1（通过/提示）放行，≥2 或被杀视为阻断。

    Raises:
        GateFailedError: 闸门阻断。
    """
    result = run_script(work, name, *args)
    log = work / "logs" / (name + "-" + "-".join(args).replace("/", "_") + ".txt")
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_text(result.stdout + result.stderr)
    if result.returncode >= FATAL_EXIT or result.returncode < 0:
        raise GateFailedError(f"{name} {args}: " + (result.stderr + result.stdout)[-5300:])
    return result


def prepare_workspace(work: Path, engine: Path, job: Mapping[str, str]) -> None:
    """按原 Harness 新建一个项目工作区，写入客户交底，跑完 p0、p1 两道闸。

    Args:
        work: 工作区目录。
        engine: Harness 快照目录（vendor/harness）。
        job: 需含 name、customer、brief、chapter。
    """
    work.mkdir(parents=True, exist_ok=True, mode=0o700)
    # Python 按源文件真实路径解析导入，脚本必须是工作区里的一份实体拷贝。
    shutil.copytree(
        engine / "lib/scripts",
        work / "lib/scripts",
        dirs_exist_ok=True,
        ignore=shutil.ignore_patterns("__pycache__"),
    )
    for name in LINKED_DIRS:
        path = work / name
        if not path.exists():
            path.symlink_to(engine / name, target_is_directory=True)
    if not (work / "project").exists():
        run_script(
            work, "new_project.py", "project", "--type", "决策型", "--chapters", job["chapter"],
            "--no-costing", "--projects-dir", str(work), "--no-date",
        )  # fmt: skip
    (work / ".current_project").write_text("project\n")
    _write_project_config(work / "project", job)
    run_gate(work, "harness_run.py", "run", "p0")
    run_gate(work, "harness_run.py", "run", "p1")


def _write_project_config(project: Path, job: Mapping[str, str]) -> None:
    conf = project / "配置"
    cfg = json.loads((conf / "项目配置.json").read_text())
    cfg.update(
        客户名称=job["customer"],
        报告标题=job["name"],
        单文件输出名=job["name"] + ".docx",
        框架依据="面向售前决策与实施评审，按决策型报告结构制作单章试写。",
        参照案例说明="首轮按匿名写法样例校准，客户事实只取本项目交底。",
    )
    cfg["参照案例"] = [{"case_id": "不参照", "参照": [], "说明": "采用匿名结构样例进行单章试写。"}]
    cfg["测算章"]["理由"] = "此工作区用于非测算章节试写。"
    write_json(conf / "项目配置.json", cfg)
    facts = json.loads((conf / "数据来源.json").read_text())
    facts["事实型章节说明"] = "本章描述客户输入与拟采取的实施步骤，外部事实须单独登记。"
    write_json(conf / "数据来源.json", facts)
    write_json(conf / "客户交底.json", {"客户名称": job["customer"], "建设需求": job["brief"]})
    (project / "输入" / "交底.md").write_text(job["brief"] + "\n")
