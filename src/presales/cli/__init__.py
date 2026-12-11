"""命令行入口：presales <命令>。

| 命令 | 作用 | 花钱吗 |
|---|---|---|
| doctor | 检查开发环境 | 不花 |
| submit | 把情景交给本地 App 跑一轮 | 花（调模型） |
| logs / retry | 看运行事件 / 从出错阶段续跑 | retry 可能花 |
| diagnose | 生成运行诊断 | 不花 |
| score | 给已发布的运行评分 | 花（调模型） |
| lessons | 查看、确认、否决跨运行经验 | 不花 |
| replay | 用录制离线重跑，可一直跑到出 Word | 不花 |
| db upgrade / db import | 建表或升级账本数据库 / 导入运行目录 | 不花 |
| compare | 对比多轮运行的得分、篇幅、图表数、调用量 | 不花 |
| store setup / fetch | 写对象存储保留期规则 / 按编号取齐全部产物 | 不花 |
| context | 查看一轮每节拿到的事实、没用上的事实和原文 | 不花 |
| serve / worker | 启动队列版 API / 后台 Worker（需要 Redis、PostgreSQL） | 不花 |
| run | 经队列跑一轮；--replay 用录制回放 | 回放不花，真实运行花 |
| intake preview | 本地预览附件提取与分层 | 不花 |
| login / logout / whoami | 命令行登录（令牌在网页左下角生成） | 不花 |
| user add / passwd / list | 在服务器上管账号（直连数据库） | 不花 |

除 doctor、login 系列、user、db、serve、worker、replay 外，其他命令都要先 presales login。
"""

from __future__ import annotations

import argparse
import sys

from sqlalchemy.exc import SQLAlchemyError

from presales.cli import account, commands, credentials, ledger, queue, revise
from presales.cli.app_client import AppError
from presales.cli.doctor import run_doctor
from presales.config import load_config
from presales.settings import load_settings

IMAGE_MODES = ("cache-first", "cache-only", "generate", "placeholder")
MODELS = ("deepseek", "doubao")


def build_parser() -> argparse.ArgumentParser:
    """命令行参数。"""
    parser = argparse.ArgumentParser(prog="presales", description="售前方案平台命令行")
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("doctor", help="检查开发环境是否就绪")
    submit = sub.add_parser("submit", help="把情景交给本地 App 跑一轮（会调用模型 API）")
    submit.add_argument("target", help="情景 JSON 文件")
    submit.add_argument("--watch", action="store_true")
    submit.add_argument("--writer", choices=MODELS, help="文字模型：写作与规划")
    submit.add_argument("--length", type=int, help="全文目标篇幅（汉字），6000–30000")
    submit.add_argument(
        "--images", choices=IMAGE_MODES, default="cache-first",
        help="配图：默认复用同提示词缓存；cache-only 缺图即报错；placeholder 只画占位图",
    )  # fmt: skip
    for name, text in (("logs", "查看运行事件"), ("retry", "从出错阶段续跑")):
        cmd = sub.add_parser(name, help=text)
        cmd.add_argument("target", help="运行编号")
        cmd.add_argument("--watch", action="store_true")
    sub.add_parser("diagnose", help="生成运行诊断").add_argument("target", help="运行编号")
    score = sub.add_parser("score", help="给已发布的运行评分（会调用模型 API）")
    score.add_argument("target", help="运行编号")
    score.add_argument("--model", choices=MODELS, help="评分模型")
    lessons = sub.add_parser("lessons", help="查看或确认跨运行写作经验")
    lessons.add_argument("--approve", metavar="KEY")
    lessons.add_argument("--reject", metavar="KEY")
    replay = sub.add_parser("replay", help="用录制离线重跑，不调用任何模型或生图接口")
    replay.add_argument("cassette", help="录制文件 .jsonl，或一个历史运行编号")
    replay.add_argument("scenario", help="情景 JSON")
    replay.add_argument("--length", type=int, default=20000)
    replay.add_argument(
        "--nearest", action="store_true", help="缺失的调用用同节最近回复顶上（历史录制用）"
    )
    replay.add_argument(
        "--publish", action="store_true", help="继续插图（占位图）、装配、钩子并发布 Word"
    )
    ledger.add_parsers(sub)
    queue.add_parsers(sub)
    account.add_parsers(sub)
    revise.add_parsers(sub)
    return parser


# 不用登录：自检、登录本身、在服务器上建账号/建表/起服务、离线回放；run 在提交时自己校验令牌
NO_LOGIN = frozenset(
    {
        "doctor",
        "login",
        "logout",
        "whoami",
        "user",
        "db",
        "serve",
        "worker",
        "run",
        "replay",  # 离线回放：不调模型、不连服务，新用户不登录也能零成本试跑
        "about",
        "edit",
        "edit-confirm",
    }  # fmt: skip
)


def main(argv: list[str] | None = None) -> int:
    """命令行入口，返回进程退出码。"""
    args = build_parser().parse_args(argv)
    settings = load_settings()
    if args.command == "doctor":
        return run_doctor(settings)
    config = load_config()
    simple = {"submit": commands.submit, "logs": commands.logs, "retry": commands.retry}
    with_config = {
        "diagnose": commands.diagnose_run,
        "score": commands.score,
        "lessons": commands.lessons,
        "replay": commands.replay_run,
    }
    try:
        if args.command in ("login", "logout", "whoami", "user"):
            return account.run(args, settings)
        if args.command in ("about", "edit", "edit-confirm"):
            return revise.run(args, settings)
        if args.command not in NO_LOGIN:
            credentials.require(settings.api_url)
        if args.command in ("db", "compare", "store", "fetch", "context"):
            return ledger.run(args, settings, config)
        if args.command in ("serve", "worker", "run", "intake"):
            return queue.dispatch(args, settings, config)
        if args.command in simple:
            return simple[args.command](args, settings)
        return with_config[args.command](args, settings, config)
    except SQLAlchemyError as error:
        print(
            f"数据库出错（先 docker compose up -d 再 presales db upgrade）：{error}",
            file=sys.stderr,
        )
        return 1
    except (AppError, OSError, ValueError, LookupError, RuntimeError) as error:
        print(str(error), file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
