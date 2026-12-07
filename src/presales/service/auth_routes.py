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

from presales.service import llm_service
from presales.service.auth import Accounts, bearer
from presales.storage import accounts, llm_confs
from presales.storage.accounts import AccountError, User

_READ_METHODS = ("GET", "HEAD", "OPTIONS")
_OPEN_WRITES = ("/api/auth/login",)
COOKIE = "presales_view"
"""只读 Cookie：EventSource 和下载链接带不了请求头，靠它认人；写操作不认它（防跨站伪造）。"""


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
    """一组配置：接口地址、API Key、模型。编辑时 key 留空 = 不改。"""

    base_url: str = Field(default="", max_length=300)
    key: str = Field(default="", max_length=300)
    model: str = Field(default="", max_length=120)

    def group(self) -> llm_confs.Group:
        """转成存储层的表单。"""
        return llm_confs.Group(self.base_url, self.key, self.model)


class ConfIn(BaseModel):
    """新建或修改一套个人配置。图片组整组留空 = 沿用文字组。"""

    name: str = Field(default="", max_length=60)
    writer: Endpoint = Endpoint()
    image: Endpoint = Endpoint()


class ConfTestIn(ConfIn):
    """测试：conf 是已存的编号（"default" = 默认配置）；表单里没填的密钥用已存的。"""

    conf: str | None = Field(default=None, max_length=16)


class ActiveIn(BaseModel):
    """切换在用的配置：None = 默认配置。"""

    conf: str | None = Field(default=None, max_length=16)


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


def mount_auth(
    app: FastAPI,
    service: Accounts,
    guard: LoginGuard | None = None,
    vault: llm_confs.Vault | None = None,
) -> None:
    """装上拦截和接口。vault 加解密个人 LLM 配置的密钥。"""
    guard = guard or LoginGuard()

    @app.middleware("http")
    async def require_login(
        request: Request, call_next: Callable[[Request], Awaitable[Response]]
    ) -> Response:
        """不登录只能看；/api/admin/ 只给管理员；/mcp（给 AI 客户端）一律要令牌。

        每个 /api/ 请求都认一下人（request.state.user，可能为空），接口按它决定能看哪些任务。
        写操作只认请求头里的令牌；只读请求也认 Cookie。
        """
        path = request.url.path
        admin_only = path.startswith("/api/admin/")
        writes = request.method not in _READ_METHODS and path not in _OPEN_WRITES
        mcp = path == "/mcp" or path.startswith("/mcp/")
        request.state.user = None
        if mcp or path.startswith("/api/"):
            token = bearer(request.headers.get("authorization"))
            if token is None and not (mcp or writes):
                token = request.cookies.get(COOKIE)
            user = await run_in_threadpool(service.user_for_token, token)
            if user is None and (mcp or admin_only or writes):
                return JSONResponse({"detail": "请先登录（左下角）。"}, status_code=401)
            if admin_only and user is not None and not user.admin:
                return JSONResponse({"detail": "只有管理员可以做这件事。"}, status_code=403)
            request.state.user = user
        return await call_next(request)

    def current(request: Request) -> User:
        user = request.state.user
        if user is None:
            raise HTTPException(401, "请先登录（左下角）。")
        return user

    def remember(response: Response, token: str) -> None:
        response.set_cookie(
            COOKIE, token, max_age=accounts.WEB_TOKEN_DAYS * 86400, httponly=True,
            samesite="strict", path="/api",
        )  # fmt: skip

    @app.post("/api/auth/login")
    def login(body: LoginIn, request: Request, response: Response) -> dict:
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
        remember(response, token)
        return {"token": token, "user": _view(user)}

    @app.post("/api/auth/logout")
    def logout(response: Response, authorization: str | None = Header(default=None)) -> dict:
        token = bearer(authorization)
        if token:
            with service.db() as session, session.begin():
                accounts.revoke_token(session, token)
        response.delete_cookie(COOKIE, path="/api")
        return {"ok": True}

    @app.get("/api/auth/me")
    def me(response: Response, authorization: str | None = Header(default=None)) -> dict:
        token = bearer(authorization)
        user = service.user_for_token(token)
        if user is not None and token is not None:
            remember(response, token)  # 早先登录、还没有 Cookie 的网页补上
        elif token is not None:
            response.delete_cookie(COOKIE, path="/api")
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

    def vault_() -> llm_confs.Vault:
        if vault is None:
            raise HTTPException(503, "服务器没有配置密钥加密，暂时不能用个人配置。")
        return vault

    def overview(user: User) -> dict:
        return llm_service.overview(service.db, vault_(), user)

    @app.get("/api/llm/confs")
    def llm_overview(request: Request) -> dict:
        """LLM 配置页：锁定的默认配置 + 我的配置（最多 3 套）+ 正在用哪套。"""
        return overview(current(request))

    @app.post("/api/llm/confs", status_code=201)
    def llm_create(body: ConfIn, request: Request) -> dict:
        user = current(request)
        try:
            with service.db() as session, session.begin():
                row = llm_confs.create(
                    session, vault_(), user, body.name, body.writer.group(), body.image.group()
                )
                made = row.id
        except AccountError as error:
            raise HTTPException(400, str(error)) from error
        return {**overview(user), "created": made}

    @app.put("/api/llm/confs/{conf_id}")
    def llm_update(conf_id: str, body: ConfIn, request: Request) -> dict:
        user = current(request)
        try:
            with service.db() as session, session.begin():
                row = llm_confs.get(session, user, conf_id)
                llm_confs.update(
                    session, vault_(), row, body.name, body.writer.group(), body.image.group()
                )
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        except AccountError as error:
            raise HTTPException(400, str(error)) from error
        return overview(user)

    @app.delete("/api/llm/confs/{conf_id}")
    def llm_delete(conf_id: str, request: Request) -> dict:
        user = current(request)
        try:
            with service.db() as session, session.begin():
                llm_confs.delete(session, user, llm_confs.get(session, user, conf_id))
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        return overview(user)

    @app.post("/api/llm/test")
    def llm_test(body: ConfTestIn, request: Request) -> dict:
        """测一套：默认配置、已存的个人配置、或表单里还没存的值。两组都测。"""
        user = current(request)
        if body.conf == "default":
            return llm_service.probe_default()
        try:
            values = llm_service.form_values(
                service.db, vault_(), user, body.conf, body.writer.group(), body.image.group()
            )
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        except AccountError as error:
            raise HTTPException(400, str(error)) from error
        return llm_service.probe_values(values)

    @app.put("/api/llm/active")
    def llm_switch(body: ActiveIn, request: Request) -> dict:
        """切换在用的配置。切到个人配置前先测一遍，两组都能用才切。"""
        user = current(request)
        if body.conf:
            try:
                result = llm_service.probe_saved(service.db, vault_(), user, body.conf)
            except LookupError as error:
                raise HTTPException(404, str(error)) from error
            except AccountError as error:
                raise HTTPException(400, str(error)) from error
            if not llm_service.all_ok(result):
                raise HTTPException(
                    409, "这套配置还没跑通（文字、图片两组都要能用），先修好再切换。"
                )
        try:
            with service.db() as session, session.begin():
                llm_confs.set_active(session, user, body.conf or None)
        except LookupError as error:
            raise HTTPException(404, str(error)) from error
        return overview(user)
