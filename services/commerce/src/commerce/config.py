from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

# Startup errors must not print values, because a database URL contains a password.
CONFIG = SettingsConfigDict(env_prefix="COMMERCE_", hide_input_in_errors=True)


class Settings(BaseSettings):
    """The running service. It gets a database role that can only read."""

    model_config = CONFIG

    database_url: SecretStr
    # Shared with ResolveOps only. It signs the tokens that ResolveOps sends.
    client_secret: SecretStr = Field(min_length=32)
    # The Host headers that are accepted, separated by commas. A port can be "*".
    allowed_hosts: str = "127.0.0.1:*,localhost:*"


class OwnerSettings(BaseSettings):
    """Used only to create the tables and load the fictional records."""

    model_config = CONFIG

    owner_database_url: SecretStr
