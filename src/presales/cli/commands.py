"""各子命令的实现。每个函数接收解析好的参数，返回进程退出码。"""

from __future__ import annotations

import argparse
import json
from datetime import datetime
from pathlib import Path

from presales.cli.app_client import AppClient
from presales.config import AppConfig, token_prices
from presales.domain.run_id import is_run_dir_name
from presales.pipeline import materials
from presales.pipeline.offline import OfflineOptions, run_offline
from presales.report import diagnose
from presales.runtime import replay
from presales.settings import Settings
from presales.storage.lessons_store import LessonsStore
from presales.storage.run_sync import sync_to_ledger


class InvalidRunIdError(ValueError):
    """运行编号格式不对。"""


def run_dir(settings: Settings, run_id: str) -> Path:
    """运行目录。

    Raises:
        InvalidRunIdError: 编号格式不对。
    """
    if not is_run_dir_name(run_id):
        raise InvalidRunIdError("运行编号格式无效。")
    return settings.projects_dir / run_id


def _delivery_path(settings: Settings, run_id: str, filename: str) -> Path:
    deliver = run_dir(settings, run_id) / "交付" / filename
    return (
        deliver
        if deliver.is_file()
        else run_dir(settings, run_id) / "workspace/project/输出" / filename
    )


def submit(args: argparse.Namespace, settings: Settings) -> int:
    """提交一个情景给本地 App。"""
    payload = json.loads(Path(args.target).read_text())
    payload["workflow"] = "materials"
    if args.writer:
        payload["writer"] = args.writer
    if args.length:
        payload["length"] = args.length
    payload["figure_mode"] = args.images
    client = AppClient(settings.app_url)
    job = client.call("/api/projects", payload)
    print(job["id"], flush=True)
    if not args.watch:
        return 0
    return _report_final(client.follow(job["id"], watch=True), settings, job["id"])


def _report_final(state: dict, settings: Settings, run_id: str) -> int:
    if state["status"] == "ready":
        print(_delivery_path(settings, run_id, state["filename"]))
    return 1 if state["status"] == "error" else 0


def logs(args: argparse.Namespace, settings: Settings) -> int:
    """查看一轮运行的事件。"""
    run_dir(settings, args.target)
    state = AppClient(settings.app_url).follow(args.target, watch=args.watch)
    return _report_final(state, settings, args.target)


def retry(args: argparse.Namespace, settings: Settings) -> int:
    """从当前阶段续跑一轮出错的运行。"""
    run_dir(settings, args.target)
    client = AppClient(settings.app_url)
    client.call("/api/projects/" + args.target + "/retry", {})
    return _report_final(client.follow(args.target, watch=args.watch), settings, args.target)


def diagnose_run(args: argparse.Namespace, settings: Settings, config: AppConfig) -> int:
    """生成运行诊断。"""
    folder = run_dir(settings, args.target)
    print(diagnose.write(folder, config.diagnose.shingle_chars))
    print(sync_to_ledger(settings, folder, token_prices(config)))
    return 0


def score(args: argparse.Namespace, settings: Settings, config: AppConfig) -> int:
    """真实评分（会调用模型 API）。"""
    from presales.agents.scorer import ScoreRuntime
    from presales.agents.scorer import score as run_score
    from presales.llm.gateway import serve_gateway
    from presales.llm.local_ark import load_local_ark
    from presales.runtime.opencode import ModelRoute

    local_ark = load_local_ark() if args.model == "doubao" else None
    with serve_gateway(local_ark=local_ark) as gateway:
        route = ModelRoute(gateway.url, gateway.token)
        runtime = ScoreRuntime(settings.opencode_binary, route, args.model or "deepseek")
        store = LessonsStore(settings.lessons_path, config.lessons)
        print(run_score(run_dir(settings, args.target), config, runtime, store))
    print(sync_to_ledger(settings, run_dir(settings, args.target), token_prices(config)))
    return 0


def lessons(args: argparse.Namespace, settings: Settings, config: AppConfig) -> int:
    """查看经验库，或人工确认、否决一条经验。"""
    store = LessonsStore(settings.lessons_path, config.lessons)
    key = args.approve or args.reject
    if key:
        row = store.set_status(key, "生效" if args.approve else "否决")
        print(key, row["状态"])
        return 0
    rows = sorted(store.load()["经验"].items(), key=lambda kv: (kv[1]["状态"], -kv[1]["命中次数"]))
    for name, row in rows:
        print(f"[{row['状态']}] {name}  命中 {row['命中次数']}  {row['规则']}")
    return 0


def replay_run(args: argparse.Namespace, settings: Settings, config: AppConfig) -> int:
    """用录制离线重跑（不调用任何模型或生图接口）。"""
    source = Path(args.cassette)
    if source.is_file():
        cassette = replay.load(source)
    else:
        cassette = replay.from_run_traces(run_dir(settings, args.cassette))
    stamp = datetime.now().astimezone().strftime("%Y%m%d-%H%M%S")
    work = (settings.projects_dir.parent / "replays" / stamp / "workspace").resolve()
    paths = materials.paths_from(settings)
    paths = materials.Paths(
        paths.engine, paths.ruler, paths.image_cache, work.parent / "lessons.json"
    )
    options = OfflineOptions(length=args.length, nearest=args.nearest, publish=args.publish)
    scenario = json.loads(Path(args.scenario).read_text())
    result = run_offline(scenario, cassette, work, (config, paths), options)
    for label, message in result.events:
        print(label, message)
    pool = result.sessions
    print(
        f"\n回放完成：{len(result.sections)} 节，回放调用 {len(pool.used)} 次，"
        f"近似 {len(pool.approximate)} 次，真实调用 0 次。工作区 {work}"
    )
    if result.published:
        print(f"Word：{work.parent / '交付' / result.published['filename']}")
    return 0
