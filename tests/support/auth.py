"""测试用登录：在测试库里建一个账号，令牌放进 TestClient 的请求头。"""

from __future__ import annotations

from presales.storage import accounts

PASSWORD = "test-only-password"  # noqa: S105  # pragma: allowlist secret


def sign_in(client, deps, *, role: str = "admin", username: str = "tester"):
    """建账号并登录；返回同一个 client（带上 Authorization 头）。"""
    with deps.db() as session, session.begin():
        user = accounts.create_account(session, username, PASSWORD, role)
        token = accounts.issue_token(session, user, "web")
    client.headers["Authorization"] = f"Bearer {token}"
    return client
