"""成稿评分（旧接口）。实现已迁到 presales.agents.scorer（P1）。"""
from __future__ import annotations

from presales.config import default_config
from presales.domain import scoring as _scoring

WEIGHTS = _scoring.WEIGHTS
SEVERITIES = _scoring.SEVERITIES
SCOPES = _scoring.SCOPES
loads_lenient = _scoring.loads_lenient
validate = _scoring.validate_answer


def scale_caps(ratio):
    return _scoring.scale_caps(ratio, default_config().scoring)


def score(root, provider=None):
    """真实评分（会调用模型 API）：起本机网关，评分模型默认 DeepSeek。"""
    from presales.agents.scorer import ScoreRuntime, score as _score
    from presales.llm.gateway import serve_gateway
    from presales.llm.local_ark import load_local_ark
    from presales.runtime.opencode import ModelRoute
    from presales.settings import load_settings
    from presales.storage.lessons_store import LessonsStore

    config, settings = default_config(), load_settings()
    local_ark = load_local_ark() if provider == "doubao" else None
    with serve_gateway(local_ark=local_ark) as gateway:
        runtime = ScoreRuntime(settings.opencode_binary, ModelRoute(gateway.url, gateway.token),
                               provider or "deepseek")
        return _score(root, config, runtime, LessonsStore(settings.lessons_path, config.lessons))
