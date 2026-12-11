"""Object storage for scanned pages (S3-compatible: RustFS locally, S3/GCS in cloud).

Code depends on the `ObjectStorage` protocol, so tests use `InMemoryStorage`
and production uses `S3Storage` without any other change.
"""

import asyncio
from functools import lru_cache
from typing import Protocol

import boto3
from botocore.config import Config

from common.settings import get_settings


class ObjectStorage(Protocol):
    async def put(self, key: str, data: bytes, content_type: str) -> None: ...
    async def get(self, key: str) -> bytes: ...


class S3Storage:
    def __init__(self, bucket: str) -> None:
        settings = get_settings()
        self._bucket = bucket
        self._client = boto3.client(
            "s3",
            endpoint_url=settings.s3_endpoint_url,
            aws_access_key_id=settings.s3_access_key,
            aws_secret_access_key=settings.s3_secret_key.get_secret_value(),
            region_name="us-east-1",
            config=Config(s3={"addressing_style": "path"}, retries={"max_attempts": 3}),
        )

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        # boto3 is synchronous; run it off the event loop.
        await asyncio.to_thread(
            self._client.put_object,
            Bucket=self._bucket,
            Key=key,
            Body=data,
            ContentType=content_type,
        )

    async def get(self, key: str) -> bytes:
        response = await asyncio.to_thread(self._client.get_object, Bucket=self._bucket, Key=key)
        body: bytes = response["Body"].read()
        return body


class InMemoryStorage:
    """Test double: keeps objects in a dict."""

    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}

    async def put(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    async def get(self, key: str) -> bytes:
        return self.objects[key][0]


@lru_cache
def get_scripts_storage() -> ObjectStorage:
    return S3Storage(get_settings().s3_bucket_scripts)
