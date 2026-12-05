"""运行配置：从环境变量和项目根目录的 .env 读取，启动时校验。

业务代码不直接读 os.environ（开发规范第 9 条、13.3 第 2 条），需要配置的组件由调用方
把 Settings 或其中的字段作为参数传进去。
"""

from __future__ import annotations

from enum import StrEnum
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

PROJECT_ROOT = Path(__file__).resolve().parents[2]


class StorageKind(StrEnum):
    """对象存储的实现选择。"""

    LOCAL = "local"
    S3 = "s3"


class Settings(BaseSettings):
    """全部基础设施配置。字段名加前缀 PRESALES_ 即对应的环境变量名。"""

    model_config = SettingsConfigDict(
        env_prefix="PRESALES_",
        env_file=PROJECT_ROOT / ".env",
        extra="ignore",
    )

    database_url: str = "postgresql+psycopg://presales:presales-dev@127.0.0.1:5432/presales"
    redis_url: str = "redis://127.0.0.1:6379/0"
    storage: StorageKind = StorageKind.LOCAL
    s3_endpoint: str = "http://127.0.0.1:8333"
    s3_access_key: str = "presales-dev"
    s3_secret_key: SecretStr = SecretStr("presales-dev-only-not-a-secret")
    s3_bucket: str = "presales"
    local_storage_dir: Path = PROJECT_ROOT / ".runtime" / "object-store"
    vendor_harness_dir: Path = PROJECT_ROOT / "vendor" / "harness"
    opencode_binary: Path = PROJECT_ROOT / ".runtime" / "bin" / "opencode"
    length_ruler: Path = PROJECT_ROOT / "config" / "篇幅标尺.json"
    image_cache_dir: Path = PROJECT_ROOT / ".runtime" / "image-cache"
    lessons_path: Path = PROJECT_ROOT / ".runtime" / "lessons.json"
    projects_dir: Path = PROJECT_ROOT / ".runtime" / "projects"
    intakes_dir: Path = PROJECT_ROOT / ".runtime" / "intakes"
    web_dist: Path = PROJECT_ROOT / "frontend" / "dist"
    app_url: str = "http://127.0.0.1:8765"
    api_url: str = "http://127.0.0.1:8770"
    probe_enabled: bool = True
    trace_file: Path | None = None
    log_json: bool = True


def load_settings() -> Settings:
    """读取并校验配置。

    Returns:
        校验通过的配置对象。
    """
    return Settings()
