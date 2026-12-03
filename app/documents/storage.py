import logging
from dataclasses import dataclass
from functools import cache
from typing import BinaryIO, Protocol

import boto3
from botocore.config import Config
from botocore.exceptions import BotoCoreError, ClientError
from botocore.response import StreamingBody
from starlette.concurrency import run_in_threadpool

from app.core.config import IsolatedTestSettings, get_settings

# SDK debug output includes signed requests, credentials and object identifiers.
for library in ("boto3", "botocore", "urllib3"):
    logging.getLogger(library).setLevel(logging.CRITICAL + 1)


class StorageError(Exception):
    pass


class ObjectBody(Protocol):
    def read(self, size: int) -> bytes: ...
    def close(self) -> None: ...


@dataclass
class StoredObject:
    body: ObjectBody
    size: int


class ObjectStorage(Protocol):
    async def put(
        self, key: str, file: BinaryIO, size: int, content_type: str
    ) -> None: ...
    async def open(self, key: str) -> StoredObject: ...
    async def delete(self, key: str) -> None: ...
    async def list_page(
        self, prefix: str, cursor: str | None
    ) -> tuple[list[str], str | None]: ...


class S3Body:
    def __init__(self, stream: StreamingBody) -> None:
        self.stream = stream

    def read(self, size: int) -> bytes:
        try:
            return self.stream.read(size)
        except BotoCoreError, OSError:
            raise StorageError("Object stream interrupted") from None

    def close(self) -> None:
        try:
            self.stream.close()
        except BotoCoreError, OSError:
            raise StorageError("Object stream close failed") from None


class S3Storage:
    def __init__(
        self, endpoint: str, bucket: str, access_key: str, secret: str
    ) -> None:
        self.bucket = bucket
        self.client = boto3.client(
            "s3",
            endpoint_url=endpoint,
            region_name="us-east-1",
            aws_access_key_id=access_key,
            aws_secret_access_key=secret,
            config=Config(
                signature_version="s3v4",
                s3={"addressing_style": "path"},
                connect_timeout=3,
                read_timeout=15,
                retries={"total_max_attempts": 1},
                request_checksum_calculation="when_required",
                proxies={},
            ),
        )

    async def put(self, key: str, file: BinaryIO, size: int, content_type: str) -> None:
        try:
            await run_in_threadpool(
                self.client.put_object,
                Bucket=self.bucket,
                Key=key,
                Body=file,
                ContentLength=size,
                ContentType=content_type,
            )
        except BotoCoreError, ClientError, OSError:
            raise StorageError("Object write failed") from None

    async def open(self, key: str) -> StoredObject:
        try:
            result = await run_in_threadpool(
                self.client.get_object, Bucket=self.bucket, Key=key
            )
        except BotoCoreError, ClientError, OSError:
            raise StorageError("Object open failed") from None
        return StoredObject(S3Body(result["Body"]), result["ContentLength"])

    async def delete(self, key: str) -> None:
        try:
            await run_in_threadpool(
                self.client.delete_object, Bucket=self.bucket, Key=key
            )
        except BotoCoreError, ClientError, OSError:
            raise StorageError("Object cleanup failed") from None

    async def list_page(
        self, prefix: str, cursor: str | None
    ) -> tuple[list[str], str | None]:
        options = {"ContinuationToken": cursor} if cursor else {}
        try:
            result = await run_in_threadpool(
                self.client.list_objects_v2,
                Bucket=self.bucket,
                Prefix=prefix,
                **options,
            )
        except BotoCoreError, ClientError, OSError:
            raise StorageError("Object listing failed") from None
        next_cursor = result.get("NextContinuationToken")
        if result.get("IsTruncated") and (not next_cursor or next_cursor == cursor):
            raise StorageError("Invalid object listing cursor")
        return [item["Key"] for item in result.get("Contents", [])], next_cursor


@cache
def get_storage() -> ObjectStorage:
    settings = get_settings()
    try:
        if isinstance(settings, IsolatedTestSettings):
            return S3Storage(
                settings.TEST_S3_ENDPOINT,
                settings.TEST_S3_BUCKET,
                "documind-test",
                settings.TEST_S3_SECRET_KEY.get_secret_value(),
            )
        if settings.DEV_S3_SECRET_KEY is None:
            raise StorageError("Object storage credentials missing")
        return S3Storage(
            settings.S3_ENDPOINT,
            settings.S3_BUCKET,
            settings.S3_ACCESS_KEY_ID,
            settings.DEV_S3_SECRET_KEY.get_secret_value(),
        )
    except BotoCoreError, ValueError, OSError:
        raise StorageError("Object storage configuration failed") from None
