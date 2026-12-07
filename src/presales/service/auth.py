"""登录与权限：谁能写、谁能配密钥。

- 不登录：只能看管理员跑的任务（回放、看板、下载），任何写操作都拒绝（401）。
- user：能提交、确认、重试自己的任务；看得到管理员的和自己的任务；可以建个人 LLM 配置。
- admin：看得到所有任务；另外能加删账号（/api/admin/…）。默认 LLM 配置网页上谁都改不了。
网页和命令行用同一种令牌：请求头 Authorization: Bearer <令牌>。
网页登录时另发一个 HttpOnly Cookie，只用来“看”（实时进度流、下载链接带不了请求头）；
写操作只认请求头。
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
        return self.user_for_token(bearer(header))

    def user_for_token(self, token: str | None) -> User | None:
        """令牌对应的人（来自请求头或只读 Cookie）。"""
        if not token:
            return None
        with self.db() as session, session.begin():
            return accounts.resolve_token(session, token)

    def admins(self) -> frozenset[str]:
        """全部管理员账号名：他们跑的任务所有人可见。"""
        with self.db() as session:
            return frozenset(accounts.admin_names(session))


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


def key_status(db: sessionmaker) -> dict[str, dict[str, dict[str, str]]]:
    """两组配置的现状：地址、模型（明文）和密钥（只给末 4 位）。"""
    source = key_source(db)
    status = {}
    for purpose in accounts.SECRET_NAMES:
        key, key_origin = local_ark.resolve_key(purpose, source)
        url, url_origin = local_ark.resolve_base_url(purpose, source)
        model, model_origin = local_ark.resolve_model(purpose, source)
        status[purpose] = {
            "key": {"origin": key_origin or "未配置", "tail": key[-4:] if key else ""},
            "base_url": {"value": url, "origin": url_origin},
            "model": {
                "value": model,
                "origin": model_origin,
                "default": local_ark.default_model(purpose, url),
            },
        }
    return status
