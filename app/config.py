from functools import lru_cache
from typing import Literal
from pydantic import AliasChoices
from arq.connections import RedisSettings

from pydantic import (
    Field,
    PostgresDsn,
    RedisDsn,
    SecretStr,
    field_validator,
    model_validator,
)

from pydantic_settings import (
    BaseSettings,
    SettingsConfigDict,
)


class Settings(BaseSettings):

    # Load environment variables from .env.
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
        hide_input_in_errors=True,
    )

    # -----------------------------------------------------
    # Application
    # -----------------------------------------------------

    app_env: Literal[
        "development",
        "test",
        "staging",
        "production",
    ] = "development"

    log_level: Literal[
        "DEBUG",
        "INFO",
        "WARNING",
        "ERROR",
        "CRITICAL",
    ] = "INFO"

    api_key: SecretStr = Field(min_length=32)
    allowed_origins: str = "http://localhost:5173,http://127.0.0.1:5173"
    run_embedded_worker: bool = False

    @property
    def cors_origins(self) -> list[str]:
        return [
            origin.strip().rstrip("/")
            for origin in self.allowed_origins.split(",")
            if origin.strip()
        ]

    # -----------------------------------------------------
    # PostgreSQL
    # -----------------------------------------------------

    database_url: PostgresDsn = Field(repr=False)

    db_pool_size: int = Field(default=5, ge=1)

    db_max_overflow: int = Field(default=5, ge=0)

    db_pool_timeout: float = Field(default=30, gt=0)

    db_pool_recycle: int = Field(default=1800, ge=1)

    # -----------------------------------------------------
    # Redis
    # -----------------------------------------------------

    redis_url: RedisDsn = Field(
        default=RedisDsn("redis://redis:6379/0"),
        repr=False,
    )

    def redis_connection_settings(self) -> RedisSettings:
        redis = RedisSettings.from_dsn(str(self.redis_url))
        if redis.ssl:
            redis.ssl_check_hostname = True
        return redis

    # -----------------------------------------------------
    # Language model configuration
    # -----------------------------------------------------

    llm_provider: Literal[
        "groq",
        "gemini",
        "openai",
        "ollama",
    ] = "groq"

    llm_model: str = "llama-3.3-70b-versatile"

    groq_api_key: SecretStr | None = None

    gemini_api_key: SecretStr | None = None

    openai_api_key: SecretStr | None = None

    ollama_base_url: str = "http://ollama:11434"

    # -----------------------------------------------------
    # Embedding configuration
    # -----------------------------------------------------

    embedding_provider: Literal[
        "gemini",
        "openai",
        "ollama",
        "disabled",
    ] = "gemini"

    embedding_model: str = "gemini-embedding-2"

    # Must match Vector(1536) in models.py.
    embedding_dimensions: int = Field(
        default=1536,
        ge=1536,
        le=1536,
    )

    # -----------------------------------------------------
    # GitHub
    # -----------------------------------------------------

    github_token: SecretStr | None = None

    github_repository: str | None = Field(
        default=None,
        validation_alias=AliasChoices(
            "GITHUB_REPO",
            "GITHUB_REPOSITORY",
            "github_repository",
        ),
    )

    enable_draft_pr: bool = False

    github_base_branch: str | None = None

    # -----------------------------------------------------
    # Agent behaviour
    # -----------------------------------------------------

    confidence_threshold: float = Field(
        default=0.70,
        ge=0.0,
        le=1.0,
    )

    max_correction_iterations: int = Field(
        default=2,
        ge=0,
        le=2,
    )

    # -----------------------------------------------------
    # LangSmith
    # -----------------------------------------------------

    langsmith_tracing: bool = False

    langsmith_api_key: SecretStr | None = None

    langsmith_project: str = "rca-agent"

    @field_validator("database_url", mode="before")
    @classmethod
    def normalize_database_scheme(cls, value):
        if isinstance(value, str):
            scheme, separator, rest = value.partition("://")
            if separator and scheme in {"postgres", "postgresql"}:
                return f"postgresql+asyncpg://{rest}"
        return value

    # Ensure SQLAlchemy uses the asynchronous driver.
    @field_validator("database_url")
    @classmethod
    def require_async_driver(
        cls,
        value: PostgresDsn,
    ) -> PostgresDsn:

        if value.scheme != "postgresql+asyncpg":
            raise ValueError(
                "DATABASE_URL must use postgresql+asyncpg://"
            )

        return value

    # Validate optional integrations only when enabled.
    @model_validator(mode="after")
    def validate_integrations(self):

        if self.enable_draft_pr and (
            not self.github_token
            or not self.github_repository
        ):
            raise ValueError(
                "Draft PRs require GitHub credentials."
            )

        if self.langsmith_tracing and not self.langsmith_api_key:
            raise ValueError(
                "LANGSMITH_API_KEY is required."
            )

        return self


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    # Reuse validated settings throughout the process.
    return Settings()
