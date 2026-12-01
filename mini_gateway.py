"""兼容旧代码的转发引用。实现已迁到 presales.llm.mini_bridge（P1）。"""
from presales.llm.mini_bridge import (  # noqa: F401
    IMAGE_MODEL,
    MiniBridgeError,
    build_command as command,
    forward,
    generate_image as image,
    probe,
)
