from functools import lru_cache
from typing import Any

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = Field(default="Interview LLaMA API", validation_alias="APP_NAME")
    debug: bool = Field(default=False, validation_alias="DEBUG")
    api_v1_prefix: str = Field(default="/api/v1", validation_alias="API_V1_PREFIX")

    mongo_uri: str = Field(default="mongodb://localhost:27017", validation_alias="MONGO_URI")
    mongo_db: str = Field(default="interview_llama", validation_alias="MONGO_DB")

    jwt_secret_key: str = Field(default="change-me", validation_alias="JWT_SECRET_KEY")
    jwt_algorithm: str = Field(default="HS256", validation_alias="JWT_ALGORITHM")
    access_token_expire_minutes: int = Field(default=60, validation_alias="ACCESS_TOKEN_EXPIRE_MINUTES")
    refresh_token_expire_days: int = Field(default=14, validation_alias="REFRESH_TOKEN_EXPIRE_DAYS")

    ollama_base_url: str = Field(default="http://localhost:11434", validation_alias="OLLAMA_BASE_URL")
    ollama_model: str = Field(default="llama3:latest", validation_alias="OLLAMA_MODEL")
    ollama_timeout_seconds: int = Field(default=45, validation_alias="OLLAMA_TIMEOUT_SECONDS")
    ollama_max_retries: int = Field(default=3, validation_alias="OLLAMA_MAX_RETRIES")
    ollama_fast_timeout_seconds: int = Field(default=20, validation_alias="OLLAMA_FAST_TIMEOUT_SECONDS")
    ollama_fast_max_retries: int = Field(default=1, validation_alias="OLLAMA_FAST_MAX_RETRIES")
    resume_parse_llm_timeout_seconds: int = Field(default=5, validation_alias="RESUME_PARSE_LLM_TIMEOUT_SECONDS")
    resume_parse_total_budget_seconds: int = Field(default=10, validation_alias="RESUME_PARSE_TOTAL_BUDGET_SECONDS")
    resume_parse_max_chunks: int = Field(default=2, validation_alias="RESUME_PARSE_MAX_CHUNKS")
    resume_parse_quality_target: int = Field(default=8, validation_alias="RESUME_PARSE_QUALITY_TARGET")

    cors_origins: list[str] = Field(default=["http://localhost:5173"], validation_alias="CORS_ORIGINS")
    max_upload_mb: int = Field(default=10, validation_alias="MAX_UPLOAD_MB")

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        case_sensitive=False,
        extra="ignore",
    )

    @field_validator("cors_origins", mode="before")
    @classmethod
    def parse_cors_origins(cls, value: Any) -> list[str]:
        if isinstance(value, str):
            return [item.strip() for item in value.split(",") if item.strip()]
        return value


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
