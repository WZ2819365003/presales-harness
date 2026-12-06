"""命令行登录：令牌存在 ~/.config/presales/credentials.json（只有自己能读）。

令牌在网页左下角菜单“命令行与 AI 接入”里生成；也可以用环境变量 PRESALES_TOKEN 临时指定。
"""

from __future__ import annotations

import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import ProxyHandler, Request, build_opener

CONFIG = Path.home() / ".config" / "presales" / "credentials.json"
_LOCAL = build_opener(ProxyHandler({}))


class LoginRequiredError(RuntimeError):
    """没登录或令牌失效。"""


@dataclass(frozen=True)
class Credentials:
    """API 地址和令牌。"""

    api: str
    token: str

    def header(self) -> dict[str, str]:
        """带上令牌的请求头。"""
        return {"Authorization": f"Bearer {self.token}"}


def _http(url: str) -> str:
    if not url.startswith(("http://", "https://")):
        raise ValueError(f"API 地址须为 http(s)：{url}")
    return url.rstrip("/")


def whoami(api: str, token: str) -> dict[str, str] | None:
    """问 API 这个令牌是谁；无效返回 None。"""
    request = Request(  # noqa: S310 - 地址已限定为 http(s)
        _http(api) + "/api/auth/me", headers={"Authorization": f"Bearer {token}"}
    )
    try:
        with _LOCAL.open(request, timeout=10) as response:
            return json.load(response).get("user")
    except HTTPError:
        return None
    except URLError as error:
        raise LoginRequiredError(f"连不上 API（{api}）：{error.reason}") from error


def save(credentials: Credentials, path: Path = CONFIG) -> None:
    """保存到本机，文件权限 600。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    mode = stat.S_IRUSR | stat.S_IWUSR
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, mode)
    with os.fdopen(fd, "w") as file:
        json.dump({"api": credentials.api, "token": credentials.token}, file)
    path.chmod(mode)


def load(default_api: str, path: Path = CONFIG) -> Credentials | None:
    """读本机保存的令牌；环境变量 PRESALES_TOKEN 优先。"""
    env = os.environ.get("PRESALES_TOKEN", "").strip()
    if env:
        return Credentials(default_api, env)
    if not path.is_file():
        return None
    data = json.loads(path.read_text())
    return Credentials(data.get("api") or default_api, data["token"])


def forget(path: Path = CONFIG) -> bool:
    """删掉本机保存的令牌。"""
    if path.is_file():
        path.unlink()
        return True
    return False


def require(default_api: str, path: Path = CONFIG) -> Credentials:
    """拿到有效登录，否则提示怎么登录。

    Raises:
        LoginRequiredError: 没登录或令牌已失效。
    """
    credentials = load(default_api, path)
    if credentials is None or whoami(credentials.api, credentials.token) is None:
        raise LoginRequiredError(
            "命令行需要先登录：网页左下角菜单“命令行与 AI 接入”生成令牌，再运行 presales login。"
        )
    return credentials
