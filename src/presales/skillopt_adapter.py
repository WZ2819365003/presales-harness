"""售前 Harness 接入 Skill 优化插件的适配器（拔掉插件时连同这个文件一起删，主流程不引用它）。

用法：skillopt --adapter presales.skillopt_adapter:make collect RUN-…
"""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Any

from presales.domain import lessons
from presales.llm import local_ark
from presales.settings import PROJECT_ROOT, Settings
from skillopt.model import FAILURE, FEEDBACK, GATE, Signal

_AGENTS = Path(__file__).parent / "agents"
SKILLS = {
    "写作提示词": _AGENTS / "prompts.py",
    "测算取参提示词": _AGENTS / "calc_planner.py",
    "评分标准": _AGENTS / "scorer_rubric.md",
}
_SPLIT = re.compile(r"[\n；;]+|(?<=。)")
_VARIABLE = re.compile(r"「[^」]*」|“[^”]*”|\d+(?:\.\d+)?|[（(][^）)]*[）)]")
_MARK = re.compile(r"^[\s❌⚠️⏭✅•\-]+")


def _key(text: str) -> str:
    """闸意见的问题键：去掉引号内容、数字和括注，取开头一段，跨项目同类意见归到一起。"""
    head = _VARIABLE.sub("", _MARK.sub("", text.splitlines()[0] if text else ""))
    return re.split(r"[，,：:。\s]", head.strip())[0][:16] or "其他"


class PresalesAdapter:
    """从运行目录读信号；可改的 Skill 只有自己仓库里的三份提示词，不碰 vendor 引擎。"""

    name = "presales"

    def __init__(self, projects: Path) -> None:
        self.projects = projects

    def collect(self, ref: str) -> list[Signal]:
        """读一轮运行：改稿意见、各节退改意见、出件失败。"""
        run_dir = Path(ref) if Path(ref).is_dir() else self.projects / ref
        status = json.loads((run_dir / "status.json").read_text())
        run = str(status.get("id") or run_dir.name)
        project = f"{status.get('customer') or ''}·{status.get('name') or ''}"
        base = {"版本": status.get("version"), "档位": status.get("tier_delivered")}
        at = str(status.get("created") or "")
        # 改稿意见说的是上一版的问题：按上一版的生成时间算，才分得清修复前后
        parent = run_dir.parent / str(status.get("parent_run") or "") / "status.json"
        said = json.loads(parent.read_text()).get("created") if parent.is_file() else None
        out = []
        feedback = (status.get("edit") or {}).get("feedback") or ""
        for item in (s.strip() for s in _SPLIT.split(feedback)):
            if len(item) > 4:  # noqa: PLR2004 - 太短的片段不是一条意见
                out.append(Signal(FEEDBACK, project, run, item, context=base, at=str(said or at)))
        for file in sorted((run_dir / "workspace/logs").glob("section-*-attempt-*.json")):
            section, attempt = file.stem.split("-")[1], file.stem.rsplit("-", 1)[1]
            for problem in json.loads(file.read_text()).get("problems") or []:
                hits = lessons.extract_hits(problem, [])
                key = "闸:" + (hits[0].key if hits else _key(problem))
                where = f"第{section}节"
                ctx = {**base, "稿": attempt}
                out.append(Signal(GATE, project, run, problem[:600], key, where, ctx, at))
        if status.get("status") == "failed":
            error = str(status.get("error") or "")
            rows = [ln.strip() for ln in error.splitlines()]
            lines = [ln for ln in rows if "❌" in ln] or [
                ln for ln in rows if re.search(r"exit=|Error", ln)
            ]
            text = "\n".join(lines[:6]) or error[:600]
            key = "失败:" + _key(text)
            out.append(Signal(FAILURE, project, run, text, key, "出件", base, at))
        return out

    def skills(self) -> dict[str, Path]:
        """可改的 Skill 文件。"""
        return dict(SKILLS)

    def validate(self, name: str, text: str) -> str:
        """改完的提示词文件还得是合法的 Python。"""
        if SKILLS[name].suffix == ".py":
            try:
                compile(text, str(SKILLS[name]), "exec")
            except SyntaxError as error:
                return f"改完不是合法的 Python：{error.msg}"
        return ""

    def ask(self, prompt: str) -> str:
        """用写作模型的配置调一次对话接口。"""
        ark = local_ark.load_local_ark("writer")
        if ark is None:
            raise RuntimeError("没有配置写作模型的密钥")
        payload = {"model": ark.model or local_ark.default_model("writer", ark.base_url),
                   "messages": [{"role": "user", "content": prompt}],
                   "thinking": {"type": "disabled"}}  # fmt: skip
        with ark._post("/chat/completions", json.dumps(payload).encode(), 240) as response:  # noqa: SLF001
            data: dict[str, Any] = json.load(response)
        return data["choices"][0]["message"]["content"]


def make() -> PresalesAdapter:
    """CLI 用的工厂函数。"""
    projects = Settings().projects_dir
    return PresalesAdapter(projects if projects.is_absolute() else PROJECT_ROOT / projects)
