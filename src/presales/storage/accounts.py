"""账号、登录令牌、网页配置的密钥。

- 密码只存 scrypt 哈希（标准库，不引第三方包）；令牌只存 SHA-256，明文只在签发时给一次。
- 网页登录令牌 30 天过期；命令行令牌不过期，靠吊销。
- 密钥（写作、画图）存 app_secrets 表；读出来只给运行时用，接口只回末 4 位。
"""

from __future__ import annotations

import hashlib
import hmac
import secrets
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from presales.storage.ledger_db import Account, AppSecret, AuthToken

ROLES = ("admin", "user")
TOKEN_KINDS = ("web", "cli")
SECRET_NAMES = ("writer", "image")
SECRET_FIELDS = ("key", "base_url", "model")
WEB_TOKEN_DAYS = 30
MIN_PASSWORD = 8
_SCRYPT = {"n": 2**14, "r": 8, "p": 1}


class AccountError(ValueError):
    """账号操作不成立（重名、密码太短、角色不对……）。"""


@dataclass(frozen=True)
class User:
    """已登录的人。"""

    id: int
    username: str
    role: str

    @property
    def admin(self) -> bool:
        """是否管理员。"""
        return self.role == "admin"


def _now() -> datetime:
    return datetime.now(UTC)


def hash_password(password: str) -> str:
    """scrypt$n$r$p$盐$哈希。"""
    salt = secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode(), salt=salt, dklen=32, **_SCRYPT)
    n, r, p = _SCRYPT["n"], _SCRYPT["r"], _SCRYPT["p"]
    return f"scrypt${n}${r}${p}${salt.hex()}${digest.hex()}"


def check_password(password: str, stored: str) -> bool:
    """核对密码；格式不对一律不通过。"""
    try:
        scheme, n, r, p, salt, digest = stored.split("$")
        if scheme != "scrypt":
            return False
        actual = hashlib.scrypt(
            password.encode(), salt=bytes.fromhex(salt), n=int(n), r=int(r), p=int(p), dklen=32
        )
    except ValueError:
        return False
    return hmac.compare_digest(actual.hex(), digest)


def _token_hash(token: str) -> str:
    return hashlib.sha256(token.encode()).hexdigest()


def _user(row: Account) -> User:
    return User(row.id, row.username, row.role)


def create_account(session: Session, username: str, password: str, role: str) -> User:
    """新建账号。

    Raises:
        AccountError: 用户名为空或重名、密码太短、角色不对。
    """
    name = username.strip()
    if not name or len(name) > 120:
        raise AccountError("用户名不能为空，最长 120 个字符。")
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"密码至少 {MIN_PASSWORD} 位。")
    if role not in ROLES:
        raise AccountError("角色只能是 admin 或 user。")
    if session.scalar(select(Account).where(Account.username == name)):
        raise AccountError(f"账号 {name} 已存在。")
    row = Account(
        username=name, password_hash=hash_password(password), role=role, created_at=_now()
    )
    session.add(row)
    session.flush()
    return _user(row)


def set_password(session: Session, username: str, password: str) -> None:
    """改密码，并吊销这个账号的全部令牌。

    Raises:
        AccountError: 账号不存在或密码太短。
    """
    if len(password) < MIN_PASSWORD:
        raise AccountError(f"密码至少 {MIN_PASSWORD} 位。")
    row = session.scalar(select(Account).where(Account.username == username.strip()))
    if row is None:
        raise AccountError(f"没有账号 {username}。")
    row.password_hash = hash_password(password)
    session.execute(delete(AuthToken).where(AuthToken.account_id == row.id))


def list_accounts(session: Session) -> list[dict[str, str]]:
    """全部账号（不含密码）。"""
    rows = session.scalars(select(Account).order_by(Account.created_at)).all()
    return [
        {"username": r.username, "role": r.role, "created": r.created_at.isoformat()} for r in rows
    ]


def admin_names(session: Session) -> list[str]:
    """全部管理员的账号名。"""
    return list(session.scalars(select(Account.username).where(Account.role == "admin")))


def delete_account(session: Session, username: str) -> bool:
    """删除账号及其令牌；返回是否删到了。"""
    row = session.scalar(select(Account).where(Account.username == username))
    if row is None:
        return False
    session.execute(delete(AuthToken).where(AuthToken.account_id == row.id))
    session.delete(row)
    return True


def authenticate(session: Session, username: str, password: str) -> User | None:
    """账号密码对上就返回这个人。"""
    row = session.scalar(select(Account).where(Account.username == username.strip()))
    if row is None:
        hash_password(password)  # 账号不存在也花同样的时间，不让人试出哪些账号存在
        return None
    return _user(row) if check_password(password, row.password_hash) else None


def issue_token(session: Session, user: User, kind: str, label: str | None = None) -> str:
    """签发令牌，返回明文（只这一次）。"""
    if kind not in TOKEN_KINDS:
        raise AccountError("令牌类型只能是 web 或 cli。")
    token = ("psw_" if kind == "web" else "psc_") + secrets.token_urlsafe(32)
    expires = _now() + timedelta(days=WEB_TOKEN_DAYS) if kind == "web" else None
    session.add(
        AuthToken(
            token_sha256=_token_hash(token),
            account_id=user.id,
            kind=kind,
            label=(label or "")[:80] or None,
            created_at=_now(),
            expires_at=expires,
        )
    )
    return token


def resolve_token(session: Session, token: str) -> User | None:
    """令牌有效就返回持有人，并记下最近使用时间。"""
    row = session.get(AuthToken, _token_hash(token))
    if row is None:
        return None
    if row.expires_at is not None and _aware(row.expires_at) <= _now():
        session.delete(row)
        return None
    account = session.get(Account, row.account_id)
    if account is None:
        return None
    row.last_used_at = _now()
    return _user(account)


def revoke_token(session: Session, token: str) -> None:
    """吊销一个令牌（退出登录）。"""
    session.execute(delete(AuthToken).where(AuthToken.token_sha256 == _token_hash(token)))


_TOKEN_ID = 12


def list_cli_tokens(session: Session, user: User) -> list[dict[str, str | None]]:
    """这个人的命令行令牌（只给编号、备注、时间，不含令牌本身）。"""
    rows = session.scalars(
        select(AuthToken)
        .where(AuthToken.account_id == user.id, AuthToken.kind == "cli")
        .order_by(AuthToken.created_at.desc())
    ).all()
    return [
        {
            "id": r.token_sha256[:_TOKEN_ID],
            "label": r.label,
            "created": _aware(r.created_at).isoformat(),
            "last_used": _aware(r.last_used_at).isoformat() if r.last_used_at else None,
        }
        for r in rows
    ]


def revoke_cli_token(session: Session, user: User, token_id: str) -> bool:
    """按编号吊销自己的一个命令行令牌；返回是否删到了。"""
    if len(token_id) != _TOKEN_ID:
        return False
    rows = session.scalars(
        select(AuthToken).where(
            AuthToken.account_id == user.id,
            AuthToken.kind == "cli",
            AuthToken.token_sha256.startswith(token_id, autoescape=True),
        )
    ).all()
    for row in rows:
        session.delete(row)
    return bool(rows)


def _aware(value: datetime) -> datetime:
    """SQLite 读回来没有时区，按 UTC 补上。"""
    return value if value.tzinfo else value.replace(tzinfo=UTC)


def read_secret(session: Session, name: str) -> str | None:
    """网页配置的密钥明文；没配返回 None。"""
    row = session.get(AppSecret, name)
    return row.value if row else None


def secret_name(purpose: str, field: str = "key") -> str:
    """数据库里的名字：密钥就叫 writer / image，地址叫 writer_base_url，模型叫 writer_model。"""
    return purpose if field == "key" else f"{purpose}_{field}"


def _check_secret(field: str, value: str) -> None:
    if any(c.isspace() for c in value):
        raise AccountError("不能有空格或换行。")
    if field == "key" and not 8 <= len(value) <= 300:  # noqa: PLR2004
        raise AccountError("API Key 格式不对：8–300 个字符。")
    if field == "base_url" and (not value.startswith("https://") or len(value) > 300):  # noqa: PLR2004
        raise AccountError("接口地址要以 https:// 开头，最长 300 个字符。")
    if field == "model" and len(value) > 120:  # noqa: PLR2004
        raise AccountError("模型名最长 120 个字符。")


def write_secret(
    session: Session, name: str, value: str | None, by: str, field: str = "key"
) -> None:
    """保存一项配置（name 是 writer / image，field 是 key / base_url / model）。

    value 为空则删掉这一项，回到 .env 或默认值。

    Raises:
        AccountError: 名称不对或格式不对。
    """
    if name not in SECRET_NAMES or field not in SECRET_FIELDS:
        raise AccountError("只有 writer（写作）和 image（画图）两组配置。")
    if field == "base_url" and value:
        value = value.rstrip("/")
    key = secret_name(name, field)
    row = session.get(AppSecret, key)
    if not value:
        if row is not None:
            session.delete(row)
        return
    _check_secret(field, value)
    if row is None:
        session.add(AppSecret(name=key, value=value, updated_at=_now(), updated_by=by))
    else:
        row.value, row.updated_at, row.updated_by = value, _now(), by
