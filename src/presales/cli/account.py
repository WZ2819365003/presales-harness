"""账号命令：login / logout / whoami（命令行登录），user add / passwd / list（在服务器上管账号）。

user 系列直连数据库，只在装着服务的机器上用；第一个管理员就靠它建：

    uv run presales user add 管理员账号 --role admin --password-stdin < 密码文件
"""

from __future__ import annotations

import argparse
import getpass
import sys

from presales.cli import credentials
from presales.settings import Settings
from presales.storage import accounts
from presales.storage.ledger_db import make_engine, make_sessions


def add_parsers(sub: argparse._SubParsersAction) -> None:
    """注册 login / logout / whoami / user。"""
    login = sub.add_parser("login", help="命令行登录：粘贴网页左下角生成的命令行令牌")
    login.add_argument("--api", help="API 地址，默认取配置 PRESALES_API_URL")
    login.add_argument("--token-stdin", action="store_true", help="从标准输入读令牌")
    sub.add_parser("logout", help="删掉本机保存的令牌")
    sub.add_parser("whoami", help="看当前命令行登录的是谁")
    user = sub.add_parser("user", help="在服务器上管账号（直连数据库）")
    user_sub = user.add_subparsers(dest="user_command", required=True)
    add = user_sub.add_parser("add", help="新建账号")
    add.add_argument("username")
    add.add_argument("--role", choices=accounts.ROLES, default="user")
    add.add_argument("--password-stdin", action="store_true", help="从标准输入读密码")
    passwd = user_sub.add_parser("passwd", help="改密码（同时让这个账号的令牌全部失效）")
    passwd.add_argument("username")
    passwd.add_argument("--password-stdin", action="store_true")
    user_sub.add_parser("list", help="列出账号")


def _secret(prompt: str, *, from_stdin: bool) -> str:
    """读密码或令牌：不出现在命令行参数里，免得留在 shell 历史。"""
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    return getpass.getpass(prompt)


def login(args: argparse.Namespace, settings: Settings) -> int:
    """校验令牌后保存到本机。"""
    api = (args.api or settings.api_url).rstrip("/")
    token = _secret("命令行令牌：", from_stdin=args.token_stdin).strip()
    user = credentials.whoami(api, token) if token else None
    if user is None:
        print("令牌无效或已吊销。", file=sys.stderr)
        return 1
    credentials.save(credentials.Credentials(api, token))
    print(f"已登录：{user['username']}（{user['role']}），API {api}")
    return 0


def whoami(settings: Settings) -> int:
    """打印当前登录的人。"""
    saved = credentials.load(settings.api_url)
    user = credentials.whoami(saved.api, saved.token) if saved else None
    if user is None:
        print("没有登录。", file=sys.stderr)
        return 1
    print(f"{user['username']}（{user['role']}），API {saved.api}")
    return 0


def user(args: argparse.Namespace, settings: Settings) -> int:
    """管账号：add / passwd / list。"""
    engine = make_engine(settings.database_url)
    db = make_sessions(engine)
    try:
        with db() as session, session.begin():
            if args.user_command == "list":
                for row in accounts.list_accounts(session):
                    print(row["username"], row["role"], row["created"][:19], sep="\t")
                return 0
            password = _secret("密码：", from_stdin=args.password_stdin)
            if args.user_command == "add":
                made = accounts.create_account(session, args.username, password, args.role)
                print(f"已建账号：{made.username}（{made.role}）")
            else:
                accounts.set_password(session, args.username, password)
                print(f"已改密码：{args.username}（旧令牌全部失效）")
        return 0
    finally:
        engine.dispose()


def run(args: argparse.Namespace, settings: Settings) -> int:
    """分派账号命令。"""
    if args.command == "login":
        return login(args, settings)
    if args.command == "logout":
        print("已退出。" if credentials.forget() else "本来就没登录。")
        return 0
    if args.command == "whoami":
        return whoami(settings)
    return user(args, settings)
