"""LLM 配置：一套锁住的默认配置 + 每人最多 3 套个人配置，以及“任务用哪套”。

- 默认配置：服务器 .env（或数据库 app_secrets 表）里的那套，网页上谁都改不了，
  只能看到模型、地址和密钥末 4 位。
- 个人配置：用户自己建、自己测、自己切换；只有本人看得到、用得上。
- 任务发起时记下发起人和他当时在用的配置编号；Worker 跑这轮时按编号取出、解密来用。
"""

from __future__ import annotations

from typing import Any

from sqlalchemy.orm import sessionmaker

from presales.llm import local_ark
from presales.service.auth import key_status
from presales.storage import llm_confs
from presales.storage.accounts import AccountError, User
from presales.storage.ledger_db import LlmConf

DEFAULT_NAME = "默认配置"


def _host(url: str) -> str:
    return url.split("://", 1)[-1].split("/", 1)[0]


def default_view(db: sessionmaker) -> dict[str, Any]:
    """默认配置给网页看的样子（锁定，只读）。"""
    status = key_status(db)
    groups = {}
    for purpose in llm_confs.PURPOSES:
        group = status[purpose]
        groups[purpose] = {
            "base_url": group["base_url"]["value"],
            "host": _host(group["base_url"]["value"]),
            "model": group["model"]["value"] or group["model"]["default"],
            "tail": group["key"]["tail"],
            "configured": bool(group["key"]["tail"]),
        }
    return {"id": None, "name": DEFAULT_NAME, "locked": True, **groups}


def overview(db: sessionmaker, vault: llm_confs.Vault, user: User) -> dict[str, Any]:
    """LLM 配置页：默认配置、我的配置、正在用哪套、最多几套。"""
    with db() as session:
        rows = llm_confs.mine(session, user)
        mine = [{**llm_confs.view(r, vault), "locked": False} for r in rows]
        active = llm_confs.active(session, user)
    if active not in {m["id"] for m in mine}:
        active = None
    return {"default": default_view(db), "mine": mine, "active": active, "limit": llm_confs.LIMIT}


def probe_values(values: dict[str, str]) -> dict[str, dict[str, Any]]:
    """测一套个人配置（明文只在这次请求里用）：两组各测一次。"""
    result = {}
    for purpose in llm_confs.PURPOSES:
        try:
            ark = local_ark.conf_ark(purpose, values)
        except ValueError as error:
            result[purpose] = {"ok": False, "message": str(error), "ms": 0}
            continue
        if ark is None:
            result[purpose] = {"ok": False, "message": "还没有 API Key。", "ms": 0}
            continue
        result[purpose] = local_ark.probe(purpose, ark)
    return result


def probe_default() -> dict[str, dict[str, Any]]:
    """测默认配置的两组。"""
    result = {}
    for purpose in llm_confs.PURPOSES:
        with local_ark.using_conf(None):
            ark = local_ark.load_local_ark(purpose)
        result[purpose] = (
            local_ark.probe(purpose, ark)
            if ark
            else {"ok": False, "message": "服务器上还没有配置 API Key。", "ms": 0}
        )
    return result


def probe_saved(db: sessionmaker, vault: llm_confs.Vault, user: User, conf_id: str) -> dict:
    """测自己已存的一套。

    Raises:
        LookupError: 没有这套（或不是自己的）。
        AccountError: 密钥解不开。
    """
    with db() as session:
        row = llm_confs.get(session, user, conf_id)
        values = llm_confs.values(row, vault)
    return probe_values(values)


def form_values(  # noqa: PLR0913 - 表单两组 + 身份
    db: sessionmaker,
    vault: llm_confs.Vault,
    user: User,
    conf_id: str | None,
    writer: llm_confs.Group,
    image: llm_confs.Group,
) -> dict[str, str]:
    """表单里的值；密钥留空时用这套已存的（编辑时测试不必重填密钥）。"""
    saved: dict[str, str] = {}
    if conf_id:
        with db() as session:
            saved = llm_confs.values(llm_confs.get(session, user, conf_id), vault)
    out = {
        "writer": writer.key.strip() or saved.get("writer", ""),
        "writer_base_url": writer.base_url.strip().rstrip("/") or saved.get("writer_base_url", ""),
        "writer_model": writer.model.strip() or saved.get("writer_model", ""),
        "image": image.key.strip() or saved.get("image", ""),
        "image_base_url": image.base_url.strip().rstrip("/"),
        "image_model": image.model.strip(),
    }
    return {k: v for k, v in out.items() if v}


def all_ok(result: dict[str, dict[str, Any]]) -> bool:
    """两组都能用才算跑通。"""
    return all(result.get(p, {}).get("ok") for p in llm_confs.PURPOSES)


def task_conf(
    db: sessionmaker, vault: llm_confs.Vault, owner: str | None, conf_id: str | None
) -> local_ark.PersonalConf | None:
    """Worker 跑一轮时用哪套：没记编号 = 默认配置；记了但已删掉 = 报错的空配置。"""
    if not conf_id:
        return None
    with db() as session:
        row = session.get(LlmConf, conf_id)
        if row is None or row.owner != owner:
            return local_ark.PersonalConf(conf_id)
        try:
            return local_ark.PersonalConf(row.name, llm_confs.values(row, vault))
        except AccountError:
            return local_ark.PersonalConf(row.name)


def chosen_for(db: sessionmaker, user: User | None) -> str | None:
    """发起任务时记下的配置编号（这个人当前在用的；默认配置记为空）。"""
    if user is None:
        return None
    with db() as session:
        return llm_confs.active(session, user)
