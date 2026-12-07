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

import fcntl
import os
import shutil
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from presales import observability
from presales.config import AppConfig
from presales.domain.evidence import CUSTOMER_TEXT
from presales.domain.run_id import is_intake_id, new_intake_id, new_run_id
from presales.intake import extract, param_search
from presales.intake.layers import Role, clean_role, group_sources
from presales.intake.models import Block, Draft
from presales.intake.normalize import (
    INTAKE_SYSTEM,
    IntakeError,
    build_evidence,
    normalize,
    to_scenario,
    verify,
)
from presales.llm.gateway import serve_gateway
from presales.llm.local_ark import known_keys, load_local_ark
from presales.llm.mini_bridge import MiniBridgeError
from presales.llm.public_references import financial_references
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


class IntakeQueueError(RuntimeError):
    """运行输入已准备好，但写作任务没有成功入队。"""


@dataclass(frozen=True)
class IntakeModel:
    """整理用哪个模型：writer 是真实模型；cassette 是录制；simulated_reply 是模拟回复文本。"""

    writer: str = "doubao"
    cassette: Path | None = None
    simulated_reply: str | None = None


def _now() -> datetime:
    return datetime.now().astimezone()


def _step(state: dict[str, Any], node: str, phase: str) -> None:
    """记一个整理步骤的时间（input 整理、web 检索、brief 交底），探针用它还原卡片出现的时刻。"""
    steps = state.setdefault("steps", {})
    record = steps.setdefault(node, {})
    if phase == "started":
        record.pop("finished", None)
    record[phase] = _now().isoformat()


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


@contextmanager
def _lock(settings: Settings, intake_id: str) -> Iterator[None]:
    with (intake_dir(settings, intake_id) / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        yield


def _safe_name(name: str) -> str:
    base = Path(name).name.strip() or "附件"
    if base.startswith(".") or len(base) > _SAFE_NAME_CHARS:
        raise extract.ExtractError(f"附件名不合法：{name[:40]}")
    return base


def _archive_markdown(folder: Path, blocks: list[Block]) -> None:
    """保存按位置编号的原文，各行保持原样以便回溯。"""
    lines = ["# 原文归档"]
    for block in blocks:
        lines.append(f"\n## {block.id} · {block.file} · {block.locator}\n")
        lines.extend(f"> {line}" for line in block.text.splitlines())
    (folder / "原文.md").write_text("\n".join(lines) + "\n")


def create(
    settings: Settings,
    config: AppConfig,
    text: str,
    files: list[tuple[str, bytes]],
    *,
    owner: str | None = None,
) -> dict[str, Any]:
    """① 提取：存原件、抽文字块、按文件名猜角色。不花钱。owner 是发起人账号。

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
        (folder / "文本栏.md").write_text(text)
    _archive_markdown(folder, blocks)
    state = {
        "id": intake_id,
        "created": _now().isoformat(timespec="seconds"),
        "owner": owner,
        "status": EXTRACTED,
        "files": [{"name": n, "bytes": len(d)} for n, d in files],
        "roles": {s.file: s.role for s in group_sources(blocks)},
        "blocks": [b.model_dump() for b in blocks],
    }
    return _save(settings, state)


def set_roles(settings: Settings, intake_id: str, roles: dict[str, str]) -> dict[str, Any]:
    """用户改资料角色（整理前改才影响整理时给模型哪一层）。"""
    with _lock(settings, intake_id):
        state = load(settings, intake_id)
        if state["status"] in (DRAFTING, CONFIRMED) or state.get("pending_run"):
            raise IntakeStateError("资料角色须在开始整理前修改。")
        known = state["roles"]
        for file, role in roles.items():
            if file in known:
                known[file] = clean_role(role)
        return _save(settings, state)


def begin_drafting(
    settings: Settings, intake_id: str, enqueue: Callable[[], None], *, auto_run: bool = False
) -> dict[str, Any]:
    """标记为整理中（排队前调用）。

    Raises:
        IntakeStateError: 已开始整理或确认的整理单不能重复入队。
    """
    with _lock(settings, intake_id):
        state = load(settings, intake_id)
        if state["status"] in (CONFIRMED, DRAFTING) or state.get("pending_run"):
            raise IntakeStateError("正在整理或已进入确认的整理单不能重新整理。")
        state.update(status=DRAFTING, error=None, auto_run=auto_run, searching=False)
        state.pop("steps", None)
        _step(state, "input", "started")
        _save(settings, state)
        try:
            enqueue()
        except Exception:  # noqa: BLE001 - 队列提交失败时恢复操作入口
            state.update(status=FAILED, error="整理任务未成功入队，请重试。")
            _save(settings, state)
            raise
        return state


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
    with _lock(settings, intake_id):
        state = load(settings, intake_id)
        if state["status"] not in (DRAFTING, EXTRACTED):
            return state
        return _draft(settings, config, state, model)


def fail_drafting(settings: Settings, intake_id: str, message: str) -> None:
    """把被 Worker 中断的整理恢复为可重试状态。"""
    with _lock(settings, intake_id):
        state = load(settings, intake_id)
        if state["status"] == DRAFTING:
            state.update(status=FAILED, error=message)
            _save(settings, state)


def _draft(
    settings: Settings, config: AppConfig, state: dict[str, Any], model: IntakeModel
) -> dict[str, Any]:
    try:
        work = settings.intakes_dir / state["id"] / "work"
        (work / "logs").mkdir(parents=True, exist_ok=True)
        blocks = [Block.model_validate(b) for b in state["blocks"]]
        roles: dict[str, Role] = {f: clean_role(r) for f, r in state["roles"].items()}
        with _asker(settings, config, work, model) as ask:
            result, compiled = normalize(blocks, ask, config.intake.max_context_chars, roles)
        # 整理模型读到的原文原样留档：确认时随运行带走，评分以它为准而不是整理后的交底
        (settings.intakes_dir / state["id"] / CUSTOMER_TEXT).write_text(compiled.text)
        references = []
        search_outcome = "offline"
        if model.cassette is None and model.simulated_reply is None:
            if param_search.wanted(result):
                state["searching"] = True
                _step(state, "input", "finished")
                _step(state, "web", "started")
                _save(settings, state)
            result, search_outcome = _search_missing(result, work)
            if state.get("searching"):
                _step(state, "web", "finished")
            missing = {k for k, p in result.financial.items() if p.value is None}
            if missing:
                references = financial_references(missing)
        if "finished" not in state.get("steps", {}).get("input", {}):
            _step(state, "input", "finished")
        _step(state, "brief", "started")
        state.update(
            status=DRAFTED,
            error=None,
            draft=result.model_dump(),
            context={"layers": compiled.manifest, "chars": compiled.chars},
            simulated=model.simulated_reply is not None,
            financial_references=references,
            parameter_search=search_outcome,
            searching=False,
        )
        return _save(settings, state)
    except Exception as error:  # noqa: BLE001 - 后台异常也必须恢复整理入口
        observability.log.warning("intake_draft_failed", error_type=type(error).__name__)
        expected = (
            IntakeError,
            opencode.OpencodeStartError,
            sessions.AgentCallError,
            MiniBridgeError,
        )
        message = (
            str(error) if isinstance(error, expected) else f"整理失败（{type(error).__name__}）"
        )
        for key in known_keys():
            message = message.replace(key, "[密钥已隐藏]")
        state.update(status=FAILED, error=message[:2000])
        return _save(settings, state)


def _search_missing(result: Draft, work: Path) -> tuple[Draft, str]:
    """资料里没有的测算参数和资源清单：联网检索给建议值（仍待用户认可）。搜索失败不影响整理。"""
    if not param_search.wanted(result):
        return result, "unneeded"
    ark = load_local_ark()
    if ark is None:
        return result, "unconfigured"
    try:
        filled, log = param_search.fill(result, ark.web_answer)
    except MiniBridgeError as error:
        observability.log.warning("param_search_failed", error=str(error)[:200])
        write_json(work / "logs/param-search.json", {"错误": str(error)[:500]})
        return result, "failed"
    if log is not None:
        write_json(work / "logs/param-search.json", log)
    return filled, "searched"


def update_draft(settings: Settings, intake_id: str, edited: Draft) -> dict[str, Any]:
    """③ 用户修改草稿：用户标成“用户确认”的条目不再核对，其余重新核对出处和数字。

    Raises:
        IntakeStateError: 还没整理出草稿，或已确认。
    """
    with _lock(settings, intake_id):
        state = load(settings, intake_id)
        pending = state.get("pending_run")
        prepared = pending and (settings.projects_dir / pending / "status.json").is_file()
        if state["status"] != DRAFTED or prepared:
            raise IntakeStateError("先整理出草稿，并在确认执行前修改。")
        blocks = [Block.model_validate(b) for b in state["blocks"]]
        factual = [b for b in blocks if state["roles"].get(b.file) != "历史案例"]
        state["draft"] = verify(edited, factual).model_dump()
        return _save(settings, state)


def adopt_and_confirm(
    settings: Settings,
    intake_id: str,
    prepare: Callable[[dict[str, Any], str, Callable[[Path], None]], None],
    enqueue: Callable[[str], None],
) -> str | None:
    """直接出初稿：整理完不等人工确认，待确认的条目按原样采用后开跑。

    初稿要体现的是逻辑而不是精准，确认会卡住整个流程；核对说明留在草稿的 note 里，
    以后“用户意见 → 修改轮”时再用。仍缺必需信息（如参数没有数值、没有项目名称）
    开不了跑时，把原因记在整理单上，用户可以回到整理单补上再开跑。
    """
    with _lock(settings, intake_id):
        state = load(settings, intake_id)
        if state["status"] != DRAFTED:
            return state.get("run_id")
        state["draft"] = Draft.model_validate(state["draft"]).adopted().model_dump()
        state["auto_adopted"] = True
        _save(settings, state)
    try:
        return confirm(settings, intake_id, prepare, enqueue)
    except IntakeQueueError:
        return None  # confirm 已在锁内写入可重试状态
    except (ValueError, OSError) as error:
        with _lock(settings, intake_id):
            state = load(settings, intake_id)
            if state["status"] == CONFIRMED:
                return state["run_id"]
            reason = str(error) if isinstance(error, ValueError) else "准备运行文件失败"
            state["error"] = f"没能直接开写：{reason}。可在整理单里检查后重试。"
            _save(settings, state)
        return None


def confirm(
    settings: Settings,
    intake_id: str,
    prepare: Callable[[dict[str, Any], str, Callable[[Path], None]], None],
    enqueue: Callable[[str], None],
) -> str:
    """每份整理单预留一个运行编号，输入落盘并登记后才入队。"""
    with _lock(settings, intake_id):
        state = load(settings, intake_id)
        if state["status"] == CONFIRMED:
            return state["run_id"]
        if state["status"] != DRAFTED:
            raise IntakeStateError("先整理出草稿，并处理完待确认的条目。")
        draft = Draft.model_validate(state["draft"])
        scenario = to_scenario(draft)
        run_id = state.get("pending_run") or new_run_id(_now(), os.urandom(10))
        if not state.get("run_prepared"):
            state["pending_run"] = run_id
            _step(state, "brief", "finished")
            _save(settings, state)
            confirmed = {k: v for k, v in state.items() if k not in ("pending_run", "run_prepared")}
            confirmed.update(status=CONFIRMED, run_id=run_id)

            def attach(run_dir: Path) -> None:
                source = settings.intakes_dir / intake_id
                target = run_dir / "input"
                shutil.copytree(source / "attachments", target / "attachments", dirs_exist_ok=True)
                if (source / "文本栏.md").is_file():
                    shutil.copy2(source / "文本栏.md", target / "文本栏.md")
                _archive_markdown(target, [Block.model_validate(b) for b in state["blocks"]])
                if (source / CUSTOMER_TEXT).is_file():
                    shutil.copy2(source / CUSTOMER_TEXT, target / CUSTOMER_TEXT)
                write_json(target / "intake.json", confirmed)
                searched = source / "work/logs/param-search.json"
                if searched.is_file():
                    shutil.copy2(searched, target / "param-search.json")
                write_json(target / "facts.json", build_evidence(draft).model_dump(mode="json"))

            prepare(scenario, run_id, attach)
            state["run_prepared"] = True
            _save(settings, state)
        try:
            enqueue(run_id)
        except Exception as error:  # noqa: BLE001 - 队列适配器异常统一转为可重试状态
            state["error"] = "写作任务暂未成功入队，资料已保留，可以重试开写。"
            _save(settings, state)
            raise IntakeQueueError(state["error"]) from error
        state.pop("pending_run", None)
        state.pop("run_prepared", None)
        state.update(status=CONFIRMED, run_id=run_id, error=None)
        _save(settings, state)
        return run_id


def recent(
    settings: Settings, limit: int = 30, visible: Callable[[str | None], bool] | None = None
) -> list[dict[str, Any]]:
    """最近的整理单（新的在前），只给列表需要的字段；visible 按发起人过滤（看不到的不列）。"""
    if not settings.intakes_dir.is_dir():
        return []
    rows = []
    for folder in sorted(settings.intakes_dir.iterdir(), reverse=True):
        if is_intake_id(folder.name) and (folder / "intake.json").is_file():
            state = read_json(folder / "intake.json")
            if visible is not None and not visible(state.get("owner")):
                continue
            name = (state.get("draft") or {}).get("name") or ""
            rows.append(
                {
                    "id": state["id"],
                    "created": state["created"],
                    "status": state["status"],
                    "name": name,
                    "files": [f["name"] for f in state.get("files", [])],
                    "run_id": state.get("run_id"),
                    "auto_run": state.get("auto_run", False),
                    "run_prepared": state.get("run_prepared", False),
                    "error": state.get("error"),
                    "owner": state.get("owner"),
                }
            )
        if len(rows) >= limit:
            break
    return rows
