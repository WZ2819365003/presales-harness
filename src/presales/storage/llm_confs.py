"""用户自己的 LLM 配置：每人最多 3 套，每套有文字、图片两组（地址、密钥、模型）。

- 密钥用 Fernet 加密后入库；加密钥匙放在 .runtime/secret.key（API 和 Worker 共用，权限 600）。
  丢了这个文件，已存的个人密钥就解不开了，只能重新填。
- 接口只回末 4 位，明文只在 Worker 跑任务时解开用。
- 图片组可以不填，沿用同一套里的文字组。
"""

from __future__ import annotations

import json
import os
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cryptography.fernet import Fernet, InvalidToken
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from presales.storage.accounts import AccountError, User
from presales.storage.ledger_db import Account, LlmConf

LIMIT = 3
PURPOSES = ("writer", "image")


class Vault:
    """加解密个人密钥。"""

    def __init__(self, key_file: Path) -> None:
        """key_file 不存在时第一次用到再生成。"""
        self.key_file = key_file
        self._fernet: Fernet | None = None

    @classmethod
    def beside(cls, projects_dir: Path) -> Vault:
        """钥匙放在运行目录的上一层（即 .runtime/secret.key）。"""
        return cls(projects_dir.parent / "secret.key")

    def _box(self) -> Fernet:
        if self._fernet is None:
            if not self.key_file.is_file():
                self.key_file.parent.mkdir(parents=True, exist_ok=True)
                fd = os.open(self.key_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
                with os.fdopen(fd, "wb") as out:
                    out.write(Fernet.generate_key())
            self._fernet = Fernet(self.key_file.read_bytes().strip())
        return self._fernet

    def seal(self, values: dict[str, str]) -> str:
        """加密一组密钥。"""
        return self._box().encrypt(json.dumps(values).encode()).decode()

    def open(self, token: str) -> dict[str, str]:
        """解密；钥匙对不上（文件丢了、换了）就报错。"""
        try:
            return json.loads(self._box().decrypt(token.encode()))
        except InvalidToken as error:
            raise AccountError(
                "这套配置的密钥解不开了（服务器上的加密钥匙变了），请重新填写。"
            ) from error


@dataclass(frozen=True)
class Group:
    """一组的表单：key 为空表示不改（新建时图片组为空表示沿用文字组）。"""

    base_url: str = ""
    key: str = ""
    model: str = ""


def _now() -> datetime:
    return datetime.now(UTC)


def _clean_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if url and (not url.startswith("https://") or len(url) > 300 or " " in url):  # noqa: PLR2004
        raise AccountError("接口地址要以 https:// 开头，最长 300 个字符。")
    return url


def _clean_key(key: str) -> str:
    key = key.strip()
    if key and (any(c.isspace() for c in key) or not 8 <= len(key) <= 300):  # noqa: PLR2004
        raise AccountError("API Key 格式不对：8–300 个字符，不能有空格。")
    return key


def _clean_model(model: str) -> str:
    model = model.strip()
    if len(model) > 120 or any(c.isspace() for c in model):  # noqa: PLR2004
        raise AccountError("模型名最长 120 个字符，不能有空格。")
    return model


def _tail(key: str | None) -> str:
    return key[-4:] if key else ""


def view(row: LlmConf, vault: Vault) -> dict[str, Any]:
    """给网页看的样子：地址、模型明文，密钥只给末 4 位。"""
    try:
        keys = vault.open(row.keys)
        broken = ""
    except AccountError as error:
        keys, broken = {}, str(error)
    return {
        "id": row.id,
        "name": row.name,
        "writer": {"base_url": row.writer_base_url, "model": row.writer_model,
                   "tail": _tail(keys.get("writer"))},
        "image": {"base_url": row.image_base_url or "", "model": row.image_model or "",
                  "tail": _tail(keys.get("image")), "reuses_writer": not keys.get("image")},
        "error": broken,
    }  # fmt: skip


def mine(session: Session, user: User) -> list[LlmConf]:
    """这个人建的配置，按建的先后。"""
    return list(
        session.scalars(
            select(LlmConf).where(LlmConf.owner == user.username).order_by(LlmConf.created_at)
        )
    )


def get(session: Session, user: User, conf_id: str) -> LlmConf:
    """取自己的一套；别人的、不存在的一律当没有。"""
    row = session.get(LlmConf, conf_id)
    if row is None or row.owner != user.username:
        raise LookupError("没有这套配置。")
    return row


def create(  # noqa: PLR0913 - 两组表单
    session: Session, vault: Vault, user: User, name: str, writer: Group, image: Group
) -> LlmConf:
    """新建一套。文字组的地址、密钥、模型都要填；图片组可空（沿用文字组）。

    Raises:
        AccountError: 超过 3 套，或格式不对。
    """
    count = session.scalar(
        select(func.count()).select_from(LlmConf).where(LlmConf.owner == user.username)
    )
    if (count or 0) >= LIMIT:
        raise AccountError(f"个人配置最多 {LIMIT} 套，先删掉一套再建。")
    name = name.strip()[:60] or "我的配置"
    url, key, model = (
        _clean_url(writer.base_url),
        _clean_key(writer.key),
        _clean_model(writer.model),
    )
    if not (url and key and model):
        raise AccountError("文字组的接口地址、API Key、模型都要填。")
    image_key = _clean_key(image.key)
    row = LlmConf(
        id=secrets.token_hex(6),
        owner=user.username,
        name=name,
        writer_base_url=url,
        writer_model=model,
        image_base_url=_clean_url(image.base_url) or None,
        image_model=_clean_model(image.model) or None,
        keys=vault.seal({"writer": key, "image": image_key}),
        created_at=_now(),
        updated_at=_now(),
    )
    session.add(row)
    return row


def update(  # noqa: PLR0913 - 两组表单
    session: Session, vault: Vault, row: LlmConf, name: str | None, writer: Group, image: Group
) -> LlmConf:
    """修改一套：密钥留空 = 不改；图片组地址、模型留空 = 沿用文字组。"""
    keys = vault.open(row.keys)
    if name is not None:
        row.name = name.strip()[:60] or row.name
    row.writer_base_url = _clean_url(writer.base_url) or row.writer_base_url
    row.writer_model = _clean_model(writer.model) or row.writer_model
    row.image_base_url = _clean_url(image.base_url) or None
    row.image_model = _clean_model(image.model) or None
    keys["writer"] = _clean_key(writer.key) or keys.get("writer", "")
    keys["image"] = _clean_key(image.key) or keys.get("image", "")
    row.keys = vault.seal(keys)
    row.updated_at = _now()
    return row


def delete(session: Session, user: User, row: LlmConf) -> None:
    """删掉一套；正在用它的话，切回默认配置。"""
    account = session.scalar(select(Account).where(Account.username == user.username))
    if account is not None and account.llm_conf == row.id:
        account.llm_conf = None
    session.delete(row)


def active(session: Session, user: User) -> str | None:
    """这个人在用哪一套；None = 默认配置。"""
    account = session.scalar(select(Account).where(Account.username == user.username))
    return account.llm_conf if account else None


def set_active(session: Session, user: User, conf_id: str | None) -> None:
    """切换在用的配置（conf_id 为空 = 切回默认）。"""
    if conf_id is not None:
        get(session, user, conf_id)
    account = session.scalar(select(Account).where(Account.username == user.username))
    if account is None:
        raise LookupError("账号不存在。")
    account.llm_conf = conf_id


def values(row: LlmConf, vault: Vault) -> dict[str, str]:
    """Worker 跑任务用的明文配置，键名和网页配置一致：writer、writer_base_url、writer_model……"""
    keys = vault.open(row.keys)
    out = {
        "writer": keys.get("writer", ""),
        "writer_base_url": row.writer_base_url,
        "writer_model": row.writer_model,
        "image": keys.get("image", ""),
        "image_base_url": row.image_base_url or "",
        "image_model": row.image_model or "",
    }
    return {k: v for k, v in out.items() if v}
