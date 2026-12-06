"""登录、账号、密钥配置的接口，以及“写操作要登录”的拦截。"""

from __future__ import annotations

import threading
import time
from collections import deque
from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from presales.service.auth import Accounts, bearer, key_status, probe_keys
from presales.storage import accounts
from presales.storage.accounts import AccountError, User

_READ_METHODS = ("GET", "HEAD", "OPTIONS")
_OPEN_WRITES = ("/api/auth/login",)


class LoginIn(BaseModel):
    """账号密码。"""

    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=1, max_length=200)


class TokenIn(BaseModel):
    """命令行令牌的备注（比如“我的笔记本”）。"""

    label: str = Field(default="命令行", max_length=80)


class AccountIn(BaseModel):
    """管理员新建账号：网页上只能建普通成员；管理员只能在服务器上用命令行建。"""

    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=200)
    role: Literal["user"] = "user"


class Endpoint(BaseModel):
    """一组配置。每项：不传 = 不改；空串 = 删掉网页配置（退回 .env / 默认）；其他 = 换成这个。"""

    key: str | None = Field(default=None, max_length=300)
    base_url: str | None = Field(default=None, max_length=300)
    model: str | None = Field(default=None, max_length=120)


class KeysIn(BaseModel):
    """写作、画图两组；不传的组不改。"""

    writer: Endpoint | None = None
    image: Endpoint | None = None


class ProbeIn(Endpoint):
    """测试哪一组；没填的项用当前在用的配置。"""

    purpose: Literal["writer", "image"]


class LoginGuard:
    """登录试错限制：同一 IP 或同一账号 10 分钟内错 10 次，先锁 10 分钟（挡住公网上猜密码）。"""

    def __init__(self, limit: int = 10, window: float = 600) -> None:
        """在 window 秒内错满 limit 次就锁。"""
        self.limit, self.window = limit, window
        self._fails: dict[str, deque[float]] = {}
        self._lock = threading.Lock()

    def _recent(self, key: str, now: float) -> deque[float]:
        fails = self._fails.setdefault(key, deque())
        while fails and fails[0] <= now - self.window:
            fails.popleft()
        return fails

    def blocked(self, *keys: str) -> bool:
        """这些键里有没有已经错满的。"""
        now = time.monotonic()
        with self._lock:
            return any(len(self._recent(k, now)) >= self.limit for k in keys)

    def failed(self, *keys: str) -> None:
        """记一次错误。"""
        now = time.monotonic()
        with self._lock:
            for key in keys:
                self._recent(key, now).append(now)
            if len(self._fails) > 10_000:  # noqa: PLR2004 - 防止被刷爆内存
                self._fails = {k: v for k, v in self._fails.items() if self._recent(k, now)}

    def cleared(self, *keys: str) -> None:
        """登录成功，清掉这个账号的记录。"""
        with self._lock:
            for key in keys:
                self._fails.pop(key, None)


def _view(user: User) -> dict[str, str]:
    return {"username": user.username, "role": user.role}


def mount_auth(app: FastAPI, service: Accounts, guard: LoginGuard | None = None) -> None:
    """装上拦截和接口。"""
    guard = guard or LoginGuard()

    @app.middleware("http")
    async def require_login(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """不登录只能看；/api/admin/ 只给管理员；/mcp（给 AI 客户端）一律要令牌。"""
        path = request.url.path
        admin_only = path.startswith("/api/admin/")
        writes = request.method not in _READ_METHODS and path not in _OPEN_WRITES
        mcp = path == "/mcp" or path.startswith("/mcp/")
        if mcp or (path.startswith("/api/") and (admin_only or writes)):
            header = request.headers.get("authorization")
            user = await run_in_threadpool(service.user_for, header)
            if user is None:
                return JSONResponse({"detail": "请先登录（左下角）。"}, status_code=401)
            if admin_only and not user.admin:
                return JSONResponse({"detail": "只有管理员可以做这件事。"}, status_code=403)
            request.state.user = user
        return await call_next(request)

    def current(request: Request) -> User:
        return request.state.user

    @app.post("/api/auth/login")
    def login(body: LoginIn, request: Request) -> dict:
        keys = (f"ip:{request.client.host if request.client else '?'}", f"user:{body.username}")
        if guard.blocked(*keys):
            raise HTTPException(429, "密码错误次数太多，请 10 分钟后再试。")
        with service.db() as session, session.begin():
            user = accounts.authenticate(session, body.username, body.password)
            if user is None:
                guard.failed(*keys)
                raise HTTPException(401, "账号或密码不对。")
            token = accounts.issue_token(session, user, "web")
        guard.cleared(keys[1])
        return {"token": token, "user": _view(user)}

    @app.post("/api/auth/logout")
    def logout(authorization: str | None = Header(default=None)) -> dict:
        token = bearer(authorization)
        if token:
            with service.db() as session, session.begin():
                accounts.revoke_token(session, token)
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(authorization: str | None = Header(default=None)) -> dict:
        user = service.user_for(authorization)
        return {"user": _view(user) if user else None}

    @app.post("/api/auth/cli-token", status_code=201)
    def cli_token(body: TokenIn, request: Request) -> dict:
        with service.db() as session, session.begin():
            token = accounts.issue_token(session, current(request), "cli", body.label)
        return {"token": token}

    @app.get("/api/auth/tokens")
    def my_tokens(authorization: str | None = Header(default=None)) -> list[dict]:
        user = service.user_for(authorization)
        if user is None:
            raise HTTPException(401, "请先登录（左下角）。")
        with service.db() as session:
            return accounts.list_cli_tokens(session, user)

    @app.delete("/api/auth/tokens/{token_id}")
    def revoke_my_token(token_id: str, request: Request) -> dict:
        with service.db() as session, session.begin():
            if not accounts.revoke_cli_token(session, current(request), token_id):
                raise HTTPException(404, "没有这个令牌。")
        return {"ok": True}

    @app.get("/api/admin/accounts")
    def list_accounts() -> list[dict[str, str]]:
        with service.db() as session:
            return accounts.list_accounts(session)

    @app.post("/api/admin/accounts", status_code=201)
    def add_account(body: AccountIn) -> dict:
        try:
            with service.db() as session, session.begin():
                user = accounts.create_account(session, body.username, body.password, body.role)
        except AccountError as error:
            raise HTTPException(400, str(error)) from error
        return _view(user)

    @app.delete("/api/admin/accounts/{username}")
    def remove_account(username: str, request: Request) -> dict:
        if username == current(request).username:
            raise HTTPException(400, "不能删除自己。")
        with service.db() as session, session.begin():
            if not accounts.delete_account(session, username):
                raise HTTPException(404, "没有这个账号。")
        return {"ok": True}

    @app.get("/api/admin/keys")
    def keys() -> dict:
        return key_status(service.db)

    @app.put("/api/admin/keys")
    def save_keys(body: KeysIn, request: Request) -> dict:
        by = current(request).username
        try:
            with service.db() as session, session.begin():
                for purpose in accounts.SECRET_NAMES:
                    group = getattr(body, purpose)
                    if group is None:
                        continue
                    for field in accounts.SECRET_FIELDS:
                        value = getattr(group, field)
                        if value is not None:
                            accounts.write_secret(session, purpose, value.strip(), by, field)
        except AccountError as error:
            raise HTTPException(400, str(error)) from error
        return key_status(service.db)

    @app.post("/api/admin/keys/test")
    def test_keys(body: ProbeIn) -> dict:
        base_url = (body.base_url or "").strip() or None
        if base_url and not base_url.startswith("https://"):
            raise HTTPException(400, "接口地址要以 https:// 开头。")
        model = body.model.strip() if body.model is not None else None
        key = (body.key or "").strip() or None
        return probe_keys(service.db, body.purpose, key, base_url, model)
