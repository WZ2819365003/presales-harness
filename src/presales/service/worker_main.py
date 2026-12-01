"""Worker 进程入口，给 dramatiq 命令行加载：

    uv run dramatiq presales.service.worker_main --processes 1 --threads 2

（也可以用 uv run presales worker。）导入本模块就会连上 Redis 并声明任务。
"""

import dramatiq

from presales import observability
from presales.service.worker import (
    RedisLocks,
    default_deps,
    make_actor,
    make_intake_actor,
    redis_broker,
    settings_and_client,
)

_settings, _client = settings_and_client()
observability.configure(_settings, "presales-worker")
broker = redis_broker(_settings)
dramatiq.set_broker(broker)
_deps = default_deps(_settings, _client)
advance_run = make_actor(broker, _deps, RedisLocks(_client))
draft_intake = make_intake_actor(broker, _deps)
