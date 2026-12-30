"""Print the OpenAPI document that the web application's types are generated from."""

import json

from pydantic import SecretStr

from resolveops_api.config import Settings
from resolveops_api.main import create_app

if __name__ == "__main__":
    settings = Settings(
        env="development",
        dev_auth_enabled=True,
        database_url=SecretStr("postgresql+psycopg://unused@localhost/unused"),
    )
    print(json.dumps(create_app(settings).openapi(), indent=2))
