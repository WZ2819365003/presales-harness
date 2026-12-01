"""附件整理单的生命周期：提取 → 整理（AI）→ 用户修改 → 确认后建运行。

整理单存在 .runtime/intakes/<IN-编号>/：
- attachments/ 原件；intake.json 状态、提取块、角色、草稿、上下文清单。
确认时把原件和 intake.json 拷进运行目录 input/，运行同步时一起进对象存储
runs/<运行编号>/input/，和这轮运行绑在一起，可追溯。

整理用的模型三选一：
- 真实模型（花钱）：起网关和 OpenCode，代理 intake 没有任何工具；
- 录制回放：用以前录下的整理调用；
- 模拟回复：直接用一份写好的回复文本，开发和演示用，不花钱，状态里会标明“模拟”。
"""

from __future__ import annotations

import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from presales.config import AppConfig
from presales.domain.run_id import is_intake_id, new_intake_id
from presales.intake import extract
from presales.intake.layers import Role, clean_role, group_sources
from presales.intake.models import Block, Draft
from presales.intake.normalize import INTAKE_SYSTEM, IntakeError, normalize, to_scenario, verify
from presales.llm.gateway import serve_gateway
from presales.llm.local_ark import load_local_ark
from presales.runtime import opencode, replay, sessions
from presales.settings import Settings
from presales.storage.files import read_json, write_json

EXTRACTED, DRAFTING, DRAFTED, FAILED, CONFIRMED = (
    "extracted",
    "drafting",
    "drafted",
    "failed",
    "confirmed",
)
AGENT = "intake"
_AGENTS = {
    AGENT: opencode.AgentSpec("整理交底：把原文整理成固定栏目，只输出 JSON。", INTAKE_SYSTEM)
}
_SAFE_NAME_CHARS = 120


class IntakeStateError(ValueError):
    """整理单不在能做这一步的状态。"""


@dataclass(frozen=True)
class IntakeModel:
    """整理用哪个模型：writer 是真实模型；cassette 是录制；simulated_reply 是模拟回复文本。"""

    writer: str = "doubao"
    cassette: Path | None = None
    simulated_reply: str | None = None


def _now() -> datetime:
    return datetime.now().astimezone()


def intake_dir(settings: Settings, intake_id: str) -> Path:
    """整理单目录。

    Raises:
        FileNotFoundError: 编号不合法或不存在。
    """
    path = settings.intakes_dir / intake_id
    if not is_intake_id(intake_id) or not (path / "intake.json").is_file():
        raise FileNotFoundError(intake_id)
    return path


def load(settings: Settings, intake_id: str) -> dict[str, Any]:
    """读取整理单。"""
    return read_json(intake_dir(settings, intake_id) / "intake.json")


def _save(settings: Settings, state: dict[str, Any]) -> dict[str, Any]:
    write_json(settings.intakes_dir / state["id"] / "intake.json", state)
    return state


def _safe_name(name: str) -> str:
    base = Path(name).name.strip() or "附件"
    if base.startswith(".") or len(base) > _SAFE_NAME_CHARS:
        raise extract.ExtractError(f"附件名不合法：{name[:40]}")
    return base


def create(
    settings: Settings,
    config: AppConfig,
    text: str,
    files: list[tuple[str, bytes]],
) -> dict[str, Any]:
    """① 提取：存原件、抽文字块、按文件名猜角色。不花钱。

    Raises:
        extract.ExtractError: 超出限制或附件不能解析。
    """
    limits = config.intake
    files = [(_safe_name(n), d) for n, d in files]
    if len({n for n, _ in files}) != len(files):
        raise extract.ExtractError("附件重名，请改名后再上传。")
    blocks = extract.extract_all(
        text,
        files,
        extract.Limits(limits.max_files, limits.max_file_mb * 1024 * 1024, limits.max_text_chars),
    )
    intake_id = new_intake_id(_now(), os.urandom(10))
    folder = settings.intakes_dir / intake_id
    (folder / "attachments").mkdir(parents=True, mode=0o700)
    for name, data in files:
        (folder / "attachments" / name).write_bytes(data)
    if text.strip():
        (folder / "attachments" / "文本栏.txt").write_text(text)
    state = {
        "id": intake_id,
        "created": _now().isoformat(timespec="seconds"),
        "status": EXTRACTED,
        "files": [{"name": n, "bytes": len(d)} for n, d in files],
        "roles": {s.file: s.role for s in group_sources(blocks)},
        "blocks": [b.model_dump() for b in blocks],
    }
    return _save(settings, state)


def set_roles(settings: Settings, intake_id: str, roles: dict[str, str]) -> dict[str, Any]:
    """用户改资料角色（整理前改才影响整理时给模型哪一层）。"""
    state = load(settings, intake_id)
    known = state["roles"]
    for file, role in roles.items():
        if file in known:
            known[file] = clean_role(role)
    return _save(settings, state)


def begin_drafting(settings: Settings, intake_id: str) -> dict[str, Any]:
    """标记为整理中（排队前调用）。

    Raises:
        IntakeStateError: 已确认的整理单不能重新整理。
    """
    state = load(settings, intake_id)
    if state["status"] == CONFIRMED:
        raise IntakeStateError("已确认的整理单不能重新整理。")
    state.update(status=DRAFTING, error=None)
    return _save(settings, state)


@contextmanager
def _asker(
    settings: Settings, config: AppConfig, work: Path, model: IntakeModel
) -> Iterator[Callable[[str, str], str]]:
    """按选择给出“问模型”的函数：模拟回复、录制回放或真实模型。"""
    if model.simulated_reply is not None:
        reply = model.simulated_reply
        yield lambda label, message: reply
        return
    ledger = sessions.Ledger(work)
    if model.cassette is not None:
        pool = replay.ReplaySessions(work, ledger, 1, config.context, replay.load(model.cassette))
        pool.nearest = True
        yield lambda label, message: pool.ask(AGENT, label, {"_head": message}, agent=AGENT)[0]
        return
    local_ark = load_local_ark() if model.writer == "doubao" else None
    with serve_gateway(local_ark=local_ark) as gateway:
        route = opencode.ModelRoute(gateway.url, gateway.token)
        config_path = opencode.write_config(work, route, model.writer, _AGENTS)
        env = opencode.server_env(work, config_path, route)
        with opencode.OpencodeServer(settings.opencode_binary, work, env) as server:
            pool = sessions.ChapterSessions(server, work, ledger, 1, config.context)
            yield lambda label, message: pool.ask(AGENT, label, {"_head": message}, agent=AGENT)[0]


def draft(
    settings: Settings, config: AppConfig, intake_id: str, model: IntakeModel
) -> dict[str, Any]:
    """② 整理：按层编译原文 → 模型整理 → 代码核对。失败时状态记为 failed。"""
    state = load(settings, intake_id)
    work = settings.intakes_dir / intake_id / "work"
    (work / "logs").mkdir(parents=True, exist_ok=True)
    blocks = [Block.model_validate(b) for b in state["blocks"]]
    roles: dict[str, Role] = {f: clean_role(r) for f, r in state["roles"].items()}
    try:
        with _asker(settings, config, work, model) as ask:
            result, compiled = normalize(blocks, ask, config.intake.max_context_chars, roles)
    except (IntakeError, opencode.OpencodeStartError, sessions.AgentCallError) as error:
        state.update(status=FAILED, error=str(error)[:2000])
        return _save(settings, state)
    state.update(
        status=DRAFTED,
        error=None,
        draft=result.model_dump(),
        context={"layers": compiled.manifest, "chars": compiled.chars},
        simulated=model.simulated_reply is not None,
    )
    return _save(settings, state)


def update_draft(settings: Settings, intake_id: str, edited: Draft) -> dict[str, Any]:
    """③ 用户修改草稿：用户标成“用户确认”的条目不再核对，其余重新核对出处和数字。

    Raises:
        IntakeStateError: 还没整理出草稿，或已确认。
    """
    state = load(settings, intake_id)
    if state["status"] not in (DRAFTED,):
        raise IntakeStateError("先整理出草稿才能修改。")
    blocks = [Block.model_validate(b) for b in state["blocks"]]
    state["draft"] = verify(edited, blocks).model_dump()
    return _save(settings, state)


def scenario_of(settings: Settings, intake_id: str) -> dict[str, Any]:
    """确认前预览：草稿转成情景。

    Raises:
        IntakeStateError: 还没有草稿。
        IntakeError: 还有待确认的条目。
    """
    state = load(settings, intake_id)
    if state["status"] != DRAFTED:
        raise IntakeStateError("先整理出草稿，并处理完待确认的条目。")
    return to_scenario(Draft.model_validate(state["draft"]))


def attach_to_run(settings: Settings, intake_id: str, run_dir: Path, run_id: str) -> None:
    """确认后：原件和整理单拷进运行目录 input/，整理单记下它变成了哪轮运行。"""
    source = settings.intakes_dir / intake_id
    target = run_dir / "input"
    shutil.copytree(source / "attachments", target / "attachments", dirs_exist_ok=True)
    state = load(settings, intake_id)
    state.update(status=CONFIRMED, run_id=run_id)
    _save(settings, state)
    write_json(target / "intake.json", state)


def recent(settings: Settings, limit: int = 30) -> list[dict[str, Any]]:
    """最近的整理单（新的在前），只给列表需要的字段。"""
    if not settings.intakes_dir.is_dir():
        return []
    rows = []
    for folder in sorted(settings.intakes_dir.iterdir(), reverse=True):
        if is_intake_id(folder.name) and (folder / "intake.json").is_file():
            state = read_json(folder / "intake.json")
            name = (state.get("draft") or {}).get("name") or ""
            rows.append(
                {
                    "id": state["id"],
                    "created": state["created"],
                    "status": state["status"],
                    "name": name,
                    "files": [f["name"] for f in state.get("files", [])],
                    "run_id": state.get("run_id"),
                }
            )
        if len(rows) >= limit:
            break
    return rows
