import os
from functools import cache
from typing import Annotated, Literal
from urllib.parse import quote

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL

UploadLimit = Annotated[int, Field(gt=0, le=2_147_483_647)]
DEFAULT_MAX_UPLOAD_BYTES = 25 * 1024 * 1024
EMBEDDING_CONTEXT_TOKENS = 2048
# Qwen uses byte-level BPE. Reserve context for runtime-added tokens.
MAX_EMBEDDING_CHUNK_BYTES = EMBEDDING_CONTEXT_TOKENS - 64
EmbeddingChunkBytes = Annotated[int, Field(ge=4, le=MAX_EMBEDDING_CHUNK_BYTES)]
LocalAIBaseURL = Literal[
    "http://127.0.0.1:1235/v1",
    "http://host.docker.internal:1235/v1",
]


class Settings(BaseSettings):
    DATABASE_URL: str
    REDIS_BROKER_URL: SecretStr | None = None
    DEV_REDIS_PASSWORD: SecretStr | None = None
    AI_BASE_URL: LocalAIBaseURL = "http://127.0.0.1:1235/v1"
    MAX_UPLOAD_BYTES: UploadLimit = DEFAULT_MAX_UPLOAD_BYTES
    EMBEDDING_CHUNK_BYTES: EmbeddingChunkBytes = 1536
    S3_ENDPOINT: str = "http://127.0.0.1:8333"
    S3_BUCKET: str = "documind-dev"
    S3_ACCESS_KEY_ID: str = "documind-dev"
    DEV_S3_SECRET_KEY: SecretStr | None = None

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.infra"), env_file_encoding="utf-8", extra="ignore"
    )

    def redis_broker_url(self) -> str:
        if self.REDIS_BROKER_URL is not None:
            return self.REDIS_BROKER_URL.get_secret_value()
        if self.DEV_REDIS_PASSWORD is None:
            raise RuntimeError("Set REDIS_BROKER_URL or DEV_REDIS_PASSWORD.")
        password = quote(self.DEV_REDIS_PASSWORD.get_secret_value(), safe="")
        return f"redis://:{password}@127.0.0.1:6379/0"


TestSecret = Annotated[SecretStr, Field(min_length=32, max_length=64)]


class IsolatedTestSettings(BaseSettings):
    AI_BASE_URL: LocalAIBaseURL = "http://127.0.0.1:1235/v1"
    MAX_UPLOAD_BYTES: UploadLimit = DEFAULT_MAX_UPLOAD_BYTES
    EMBEDDING_CHUNK_BYTES: EmbeddingChunkBytes = 1536
    TEST_POSTGRES_TARGET: Literal["127.0.0.1:5434/documind_test"]
    TEST_POSTGRES_PASSWORD: TestSecret
    TEST_REDIS_ENDPOINT: Literal["127.0.0.1:6380"]
    TEST_REDIS_PASSWORD: TestSecret
    TEST_S3_ENDPOINT: Literal["http://127.0.0.1:8334"]
    TEST_S3_BUCKET: Literal["documind-test"]
    TEST_S3_SECRET_KEY: TestSecret

    model_config = SettingsConfigDict(case_sensitive=True)

    @model_validator(mode="after")
    def validate_credentials(self) -> IsolatedTestSettings:
        secrets = {
            self.TEST_POSTGRES_PASSWORD.get_secret_value(),
            self.TEST_REDIS_PASSWORD.get_secret_value(),
            self.TEST_S3_SECRET_KEY.get_secret_value(),
        }
        if len(secrets) != 3 or any(
            set(secret) - set("0123456789abcdef") for secret in secrets
        ):
            raise ValueError(
                "Use an independently generated hex secret for each service."
            )
        return self

    @property
    def DATABASE_URL(self) -> URL:
        return URL.create(
            "postgresql+asyncpg",
            username="documind_test",
            password=self.TEST_POSTGRES_PASSWORD.get_secret_value(),
            host="127.0.0.1",
            port=5434,
            database="documind_test",
        )

    def redis_broker_url(self) -> str:
        password = self.TEST_REDIS_PASSWORD.get_secret_value()
        return f"redis://documind-test:{password}@{self.TEST_REDIS_ENDPOINT}/0"


class TestIsolationError(RuntimeError):
    __test__ = False


@cache
def get_settings() -> Settings | IsolatedTestSettings:
    mode = os.environ.get("DOCUMIND_ENV", "development")
    if mode == "development":
        return Settings()
    if mode != "test":
        raise RuntimeError("DOCUMIND_ENV must be development or test.")

    try:
        return IsolatedTestSettings()
    except ValidationError as error:
        fields = ", ".join(
            str(item["loc"][0]) for item in error.errors() if item["loc"]
        )
        message = fields or "test service credentials"
        raise TestIsolationError(
            f"Invalid or missing test settings: {message}."
        ) from None
