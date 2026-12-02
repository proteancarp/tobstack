"""Typed runtime settings, loaded from the environment only.

Secrets are SecretStr so they never appear in repr/logs. DB_URL_MIGRATOR is
deliberately optional: the running API container must not require it.
"""
from functools import lru_cache
from typing import Annotated, Literal

from pydantic import Field, SecretStr, field_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

TRANSPORT_BODY_CAP_BYTES = 100_000


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=None, extra="ignore", frozen=True)

    app_env: Literal["dev", "test", "production"] = "production"
    allowed_origins: Annotated[list[str], NoDecode] = Field(default_factory=list)
    ai_prosecutor_enabled: bool = False
    max_query_chars: int = Field(default=20_000, gt=0)
    # Verify Case invariants and warm the reveal cache at boot. Ignored when app_env=test.
    verify_case_on_startup: bool = True

    db_url_app: SecretStr
    db_url_learner_ro: SecretStr
    db_url_reference_ro: SecretStr
    # Only the scheduled purge job needs this.
    db_url_maintenance: SecretStr | None = None
    # Release job only; never required by the API runtime.
    db_url_migrator: SecretStr | None = None

    @property
    def transport_body_cap_bytes(self) -> int:
        return TRANSPORT_BODY_CAP_BYTES

    @field_validator("allowed_origins", mode="before")
    @classmethod
    def _split_origins(cls, v):
        if isinstance(v, str):
            s = v.strip()
            return [o.strip() for o in s.split(",") if o.strip()]
        return v


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]
