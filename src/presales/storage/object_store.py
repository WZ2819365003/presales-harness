"""对象存储接口和两个实现：本地目录、S3 兼容服务（SeaweedFS、MinIO、云上 S3）。

业务代码只认 ObjectStore 接口（开发规范 13.3 第 1 条），测试用本地实现，运行用 S3 实现。
"""

from __future__ import annotations

from pathlib import Path, PurePosixPath
from typing import Any, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import ClientError

from presales.settings import Settings, StorageKind


class ObjectNotFoundError(KeyError):
    """对象不存在。"""


class InvalidKeyError(ValueError):
    """对象键不合法（如含 .. 或以 / 开头）。"""


def check_key(key: str) -> str:
    """校验对象键：只允许相对路径，不允许跳出根目录。

    Args:
        key: 形如 runs/RUN-…/交付/方案.docx 的键。

    Returns:
        原样返回合法的键。

    Raises:
        InvalidKeyError: 键为空、以 / 开头或含 ..。
    """
    path = PurePosixPath(key)
    if not key or key.startswith("/") or ".." in path.parts:
        raise InvalidKeyError(f"对象键不合法：{key!r}")
    return key


class ObjectStore(Protocol):
    """对象存储接口。"""

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        """写入对象，已存在则覆盖。"""
        ...

    def get(self, key: str) -> bytes:
        """读取对象，不存在时抛 ObjectNotFoundError。"""
        ...

    def exists(self, key: str) -> bool:
        """判断对象是否存在。"""
        ...

    def list_keys(self, prefix: str) -> list[str]:
        """列出某前缀下的全部键，按字典序。"""
        ...

    def delete(self, key: str) -> None:
        """删除对象，不存在时静默返回。"""
        ...


class LocalObjectStore:
    """用本地目录模拟对象存储，不起 Docker 也能开发和测试。"""

    def __init__(self, root: Path) -> None:
        """创建本地存储。

        Args:
            root: 存放对象的根目录，不存在会自动创建。
        """
        self._root = root
        self._root.mkdir(parents=True, exist_ok=True)

    def _path(self, key: str) -> Path:
        return self._root / check_key(key)

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        """写入对象（content_type 在本地实现里不保存）。"""
        del content_type
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temp = path.with_name(path.name + ".partial")
        temp.write_bytes(data)
        temp.replace(path)

    def get(self, key: str) -> bytes:
        """读取对象。"""
        path = self._path(key)
        if not path.is_file():
            raise ObjectNotFoundError(key)
        return path.read_bytes()

    def exists(self, key: str) -> bool:
        """判断对象是否存在。"""
        return self._path(key).is_file()

    def list_keys(self, prefix: str) -> list[str]:
        """列出某前缀下的全部键。"""
        return sorted(
            path.relative_to(self._root).as_posix()
            for path in self._root.rglob("*")
            if path.is_file()
            and not path.name.endswith(".partial")
            and path.relative_to(self._root).as_posix().startswith(prefix)
        )

    def delete(self, key: str) -> None:
        """删除对象。"""
        self._path(key).unlink(missing_ok=True)


class S3ObjectStore:
    """S3 兼容对象存储。"""

    def __init__(self, client: Any, bucket: str) -> None:
        """创建 S3 存储。

        Args:
            client: boto3 的 S3 客户端（由 from_settings 创建，测试时可传替身）。
            bucket: 桶名。
        """
        self._client = client
        self._bucket = bucket

    @classmethod
    def from_settings(cls, settings: Settings) -> S3ObjectStore:
        """按配置连接 S3 服务。

        Args:
            settings: 运行配置。

        Returns:
            S3 存储对象。
        """
        client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            region_name="us-east-1",
            config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 3}),
        )
        return cls(client, settings.s3_bucket)

    def ensure_bucket(self) -> None:
        """桶不存在时创建。"""
        try:
            self._client.head_bucket(Bucket=self._bucket)
        except ClientError:
            self._client.create_bucket(Bucket=self._bucket)

    def set_expiry(self, rules: dict[str, int]) -> None:
        """写生命周期规则：某前缀下的对象过多少天自动删除。会整体替换桶上已有的规则。

        Args:
            rules: 前缀 → 天数，如 {"logs/": 30}。
        """
        config = {
            "Rules": [
                {
                    "ID": "expire-" + prefix.strip("/").replace("/", "-"),
                    "Filter": {"Prefix": prefix},
                    "Status": "Enabled",
                    "Expiration": {"Days": days},
                }
                for prefix, days in sorted(rules.items())
            ]
        }
        self._client.put_bucket_lifecycle_configuration(
            Bucket=self._bucket, LifecycleConfiguration=config
        )

    def expiry(self) -> dict[str, int]:
        """读回生命周期规则：前缀 → 天数。没有规则时返回空字典。"""
        try:
            rules = self._client.get_bucket_lifecycle_configuration(Bucket=self._bucket)["Rules"]
        except ClientError:
            return {}
        return {r["Filter"]["Prefix"]: r["Expiration"]["Days"] for r in rules}

    def put(self, key: str, data: bytes, content_type: str = "application/octet-stream") -> None:
        """写入对象。"""
        self._client.put_object(
            Bucket=self._bucket, Key=check_key(key), Body=data, ContentType=content_type
        )

    def get(self, key: str) -> bytes:
        """读取对象。"""
        try:
            response = self._client.get_object(Bucket=self._bucket, Key=check_key(key))
        except ClientError as error:
            if error.response.get("Error", {}).get("Code") in ("NoSuchKey", "404"):
                raise ObjectNotFoundError(key) from error
            raise
        return response["Body"].read()

    def exists(self, key: str) -> bool:
        """判断对象是否存在。"""
        try:
            self._client.head_object(Bucket=self._bucket, Key=check_key(key))
        except ClientError:
            return False
        return True

    def list_keys(self, prefix: str) -> list[str]:
        """列出某前缀下的全部键。"""
        paginator = self._client.get_paginator("list_objects_v2")
        keys: list[str] = []
        for page in paginator.paginate(Bucket=self._bucket, Prefix=prefix):
            keys.extend(item["Key"] for item in page.get("Contents", []))
        return sorted(keys)

    def delete(self, key: str) -> None:
        """删除对象。"""
        self._client.delete_object(Bucket=self._bucket, Key=check_key(key))


def open_store(settings: Settings) -> ObjectStore:
    """按配置打开对象存储。

    Args:
        settings: 运行配置。

    Returns:
        本地或 S3 实现。
    """
    if settings.storage is StorageKind.S3:
        store = S3ObjectStore.from_settings(settings)
        store.ensure_bucket()
        return store
    return LocalObjectStore(settings.local_storage_dir)
