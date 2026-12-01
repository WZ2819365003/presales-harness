"""执行编号：RUN-日期-ULID。

ULID 前 10 位是毫秒时间戳，后 16 位是随机数，按字符串排序就等于按时间排序。
编号本身是纯计算：时间和随机字节都由调用方传入，所以同样的输入永远得到同样的编号。
"""

from __future__ import annotations

import re
from datetime import UTC, datetime

_CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
_RANDOM_BYTES = 10
_PATTERN = re.compile(r"^RUN-(\d{8})-([0-9A-HJKMNP-TV-Z]{26})$")


class InvalidRunIdError(ValueError):
    """执行编号格式不对。"""


def encode_ulid(timestamp_ms: int, randomness: bytes) -> str:
    """把毫秒时间戳和 10 字节随机数编码成 26 位 ULID。

    Args:
        timestamp_ms: Unix 毫秒时间戳，须在 48 位范围内。
        randomness: 恰好 10 个字节的随机数。

    Returns:
        26 位 Crockford Base32 字符串。

    Raises:
        ValueError: 时间戳越界或随机数长度不对。
    """
    if not 0 <= timestamp_ms < 2**48:
        raise ValueError(f"时间戳越界：{timestamp_ms}")
    if len(randomness) != _RANDOM_BYTES:
        raise ValueError(f"随机数须为 {_RANDOM_BYTES} 字节，收到 {len(randomness)} 字节")
    value = (timestamp_ms << 80) | int.from_bytes(randomness, "big")
    chars = []
    for _ in range(26):
        chars.append(_CROCKFORD[value & 0x1F])
        value >>= 5
    return "".join(reversed(chars))


def new_run_id(now: datetime, randomness: bytes) -> str:
    """生成执行编号。

    Args:
        now: 带时区的当前时间。
        randomness: 10 字节随机数，生产环境传 os.urandom(10)。

    Returns:
        形如 RUN-20261201-01JF3K9Q8R6T0B2X4W5Y7Z8A9C 的编号。

    Raises:
        ValueError: now 不带时区。
    """
    if now.tzinfo is None:
        raise ValueError("now 必须带时区，避免不同机器日期不一致")
    utc = now.astimezone(UTC)
    ulid = encode_ulid(int(utc.timestamp() * 1000), randomness)
    return f"RUN-{utc:%Y%m%d}-{ulid}"


def is_run_id(text: str) -> bool:
    """判断字符串是不是合法的执行编号。

    Args:
        text: 待检查的字符串。

    Returns:
        合法返回 True。
    """
    return _PATTERN.match(text) is not None


def run_date(run_id: str) -> str:
    """取出执行编号里的日期部分。

    Args:
        run_id: 执行编号。

    Returns:
        八位日期，如 20261201。

    Raises:
        InvalidRunIdError: 编号格式不对。
    """
    match = _PATTERN.match(run_id)
    if match is None:
        raise InvalidRunIdError(f"不是合法的执行编号：{run_id}")
    return match.group(1)


_LEGACY = re.compile(r"^[a-f0-9]{24}$")


def is_legacy_id(text: str) -> bool:
    """判断是不是 V0.0.1 的 24 位十六进制旧编号。

    Args:
        text: 待检查的字符串。

    Returns:
        是旧编号返回 True。
    """
    return _LEGACY.match(text) is not None


def is_run_dir_name(text: str) -> bool:
    """运行目录名可以是新编号，也可以是旧编号（旧运行不改目录名）。

    Args:
        text: 目录名。

    Returns:
        合法返回 True。
    """
    return is_run_id(text) or is_legacy_id(text)


_INTAKE = re.compile(r"^IN-(\d{8})-([0-9A-HJKMNP-TV-Z]{26})$")


def new_intake_id(now: datetime, randomness: bytes) -> str:
    """附件整理单的编号：IN-日期-ULID（与运行编号同一套规则，前缀不同）。

    Args:
        now: 带时区的当前时间。
        randomness: 10 字节随机数。

    Returns:
        形如 IN-20261201-01JF3K9Q8R6T0B2X4W5Y7Z8A9C 的编号。
    """
    return "IN-" + new_run_id(now, randomness).removeprefix("RUN-")


def is_intake_id(text: str) -> bool:
    """判断是不是合法的整理单编号。"""
    return _INTAKE.match(text) is not None
