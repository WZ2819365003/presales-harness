"""登录、账号、密钥配置的接口，以及“写操作要登录”的拦截。"""

from __future__ import annotations

from collections.abc import Awaitable, Callable
from typing import Literal

from fastapi import FastAPI, Header, HTTPException, Request, Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field
from starlette.concurrency import run_in_threadpool

from presales.service.auth import Accounts, bearer, key_status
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
    """管理员新建账号。"""

    username: str = Field(min_length=1, max_length=120)
    password: str = Field(min_length=8, max_length=200)
    role: Literal["admin", "user"] = "user"


class KeysIn(BaseModel):
    """不传 = 不改；空串 = 删掉网页配置、退回 .env；其他 = 换成这把。"""

    writer: str | None = Field(default=None, max_length=300)
    image: str | None = Field(default=None, max_length=300)


def _view(user: User) -> dict[str, str]:
    return {"username": user.username, "role": user.role}


def mount_auth(app: FastAPI, service: Accounts) -> None:
    """装上拦截和接口。"""

    @app.middleware("http")
    async def require_login(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """不登录只能看；/api/admin/ 只给管理员。"""
        path = request.url.path
        admin_only = path.startswith("/api/admin/")
        writes = request.method not in _READ_METHODS and path not in _OPEN_WRITES
        if path.startswith("/api/") and (admin_only or writes):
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
    def login(body: LoginIn) -> dict:
        with service.db() as session, session.begin():
            user = accounts.authenticate(session, body.username, body.password)
            if user is None:
                raise HTTPException(401, "账号或密码不对。")
            token = accounts.issue_token(session, user, "web")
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
        try:
            with service.db() as session, session.begin():
                for name in accounts.SECRET_NAMES:
                    value = getattr(body, name)
                    if value is not None:
                        accounts.write_secret(
                            session, name, value.strip(), current(request).username
                        )
        except AccountError as error:
            raise HTTPException(400, str(error)) from error
        return key_status(service.db)
