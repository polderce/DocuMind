import os
from functools import cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, ValidationError, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict
from sqlalchemy import URL


class Settings(BaseSettings):
    DATABASE_URL: str

    model_config = SettingsConfigDict(
        env_file=(".env", ".env.infra"), env_file_encoding="utf-8", extra="ignore"
    )


TestSecret = Annotated[SecretStr, Field(min_length=32, max_length=64)]


class IsolatedTestSettings(BaseSettings):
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
