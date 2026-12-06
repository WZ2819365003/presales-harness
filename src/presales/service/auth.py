"""登录与权限：谁能写、谁能配密钥。

- 不登录：所有 GET 都能看（回放、看板、下载），任何写操作都拒绝（401）。
- user：能提交、确认、重试。
- admin：另外能加删账号、配写作和画图的 API Key（/api/admin/…）。
网页和命令行用同一种令牌：请求头 Authorization: Bearer <令牌>。
"""

from __future__ import annotations

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker

from presales import observability
from presales.llm import local_ark
from presales.storage import accounts
from presales.storage.accounts import User

_BEARER = "bearer "


def bearer(header: str | None) -> str | None:
    """从 Authorization 头取令牌。"""
    if header and header[: len(_BEARER)].lower() == _BEARER:
        return header[len(_BEARER) :].strip() or None
    return None


class Accounts:
    """账号服务：包一层数据库会话。"""

    def __init__(self, db: sessionmaker) -> None:
        """参数是账本数据库的会话工厂。"""
        self.db = db

    def user_for(self, header: str | None) -> User | None:
        """Authorization 头对应的人；没带、过期、吊销都返回 None。"""
        token = bearer(header)
        if token is None:
            return None
        with self.db() as session, session.begin():
            return accounts.resolve_token(session, token)


def key_source(db: sessionmaker) -> local_ark.KeySource:
    """从数据库读网页配置的密钥；数据库读不出来就当没配（退回 .env）。"""

    def read(purpose: str) -> str | None:
        try:
            with db() as session:
                return accounts.read_secret(session, purpose)
        except SQLAlchemyError as error:
            observability.log.warning("key_source_failed", error=type(error).__name__)
            return None

    return read


def install_key_source(db: sessionmaker) -> None:
    """让本进程的写作、画图优先用管理员在网页上配的密钥。"""
    local_ark.use_key_source(key_source(db))


def key_status(db: sessionmaker) -> dict[str, dict[str, str]]:
    """两把密钥的来源和末 4 位（不回显明文）。"""
    status = {}
    for purpose in accounts.SECRET_NAMES:
        key, origin = local_ark.resolve_key(purpose, key_source(db))
        status[purpose] = {"origin": origin or "未配置", "tail": key[-4:] if key else ""}
    return status
