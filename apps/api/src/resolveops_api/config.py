from pathlib import Path
from typing import Literal, Self

from pydantic import Field, SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Startup errors must not print values, because a database URL contains a password.
CONFIG = SettingsConfigDict(env_prefix="RESOLVEOPS_", hide_input_in_errors=True)


class Settings(BaseSettings):
    """API settings. The defaults are the safe ones: production, no development sign-in."""

    model_config = CONFIG

    env: Literal["development", "production"] = "production"
    dev_auth_enabled: bool = False
    database_url: SecretStr
    # Comma-separated origins that may send state-changing requests.
    web_origins: str = "http://localhost:3000"
    session_ttl_hours: int = Field(default=8, ge=1, le=24)
    # Without these, only full-text search works. The key needs read access only.
    qdrant_url: str | None = None
    qdrant_api_key: SecretStr | None = None
    model_dir: Path | None = None
    # The commerce service, which has the order, payment and delivery records. Without both, no
    # order can be read. The secret signs our requests to it, and is used for nothing else.
    commerce_url: str | None = None
    commerce_secret: SecretStr | None = Field(default=None, min_length=32)
    commerce_timeout_seconds: float = Field(default=3, gt=0, le=10)
    # "demo" gives scripted answers for tests and demonstrations. There is no live provider
    # here on purpose: only the evaluation runner can call one until its results are reviewed.
    generation_provider: Literal["none", "demo"] = "none"
    # EXPERIMENTAL. "demo" shows scripted explanations of the rule behind an investigation. A model
    # on this computer is no choice here on purpose, see decision D-054.
    explanations: Literal["off", "demo"] = "off"
    # Counts and times at /metrics, without sign-in. Only for a port that is not public.
    metrics_enabled: bool = False
    # How long a reviewer can decide. Stored with each proposal, so a change affects new ones only.
    proposal_ttl_hours: int = Field(default=24, ge=1, le=168)
    answer_retention_days: int = Field(default=30, ge=1, le=365)

    @model_validator(mode="after")
    def demo_answers_only_in_development(self) -> Self:
        if "demo" in (self.generation_provider, self.explanations) and self.env != "development":
            raise ValueError("Demo answers require RESOLVEOPS_ENV=development")
        return self

    @model_validator(mode="after")
    def dev_auth_only_in_development(self) -> Self:
        if self.dev_auth_enabled and self.env != "development":
            raise ValueError("Development sign-in requires RESOLVEOPS_ENV=development")
        return self

    @model_validator(mode="after")
    def encrypted_commerce_outside_development(self) -> Self:
        plain = self.commerce_url is not None and not self.commerce_url.startswith("https://")
        if plain and self.env != "development":
            raise ValueError("RESOLVEOPS_COMMERCE_URL must use https outside development")
        return self

    @property
    def is_development(self) -> bool:
        return self.env == "development"

    @property
    def allowed_origins(self) -> frozenset[str]:
        return frozenset(o.strip().rstrip("/") for o in self.web_origins.split(",") if o.strip())


class OwnerSettings(BaseSettings):
    """Used only by migrations and seeding. The API process never receives these."""

    model_config = CONFIG

    env: Literal["development", "production"] = "production"
    owner_database_url: SecretStr


class IndexerSettings(BaseSettings):
    """Used only by the indexer, which may change the search index."""

    model_config = CONFIG

    database_url: SecretStr
    qdrant_url: str
    qdrant_api_key: SecretStr
    model_dir: Path
