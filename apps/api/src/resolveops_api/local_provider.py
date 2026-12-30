"""A model on this computer, through llama.cpp's server. Only the local evaluation runner uses this.

The application cannot select it. See decisions D-027 and D-041.

The address is always this computer, so nothing can be sent elsewhere, cost money or need a key.
A model must be named: there is no default, and no fallback to another model or provider.
"""

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx2

from resolveops_api.answers import InvalidGeneration, Usage
from resolveops_api.generation import Generation, GenerationUnavailable, Prompt

HOST = "127.0.0.1"
DEFAULT_PORT = 8099
# Room for 8 passages of 512 tokens, the instructions, the schema and the longest answer.
CONTEXT_TOKENS = 8192
MAX_OUTPUT_TOKENS = 2048
TIMEOUT_SECONDS = 300.0  # A laptop needs much longer than a cloud service.
# llama.cpp forces the output into the schema, but does not show the schema to the model.
FORMAT = "\n\nReply with one JSON object and nothing else. It must match this JSON schema:\n"


@dataclass(frozen=True)
class LocalModel:
    """One exact file. The hash decides whether a download is the right one."""

    name: str
    repository: str
    revision: str
    file: str
    bytes: int
    sha256: str
    licence: str
    sampling: dict[str, float]

    @property
    def url(self) -> str:
        return f"https://huggingface.co/{self.repository}/resolve/{self.revision}/{self.file}"


MODELS = {
    name: LocalModel(name=name, **values)
    for name, values in json.loads(
        Path(__file__).with_name("local_models.json").read_text()
    ).items()
}


def request_body(prompt: Prompt, model: LocalModel) -> dict[str, Any]:
    """Everything that is sent, except the seed. There are no tools."""
    schema = _expand(prompt.schema, prompt.schema.get("$defs", {}))
    shown = json.dumps(schema, ensure_ascii=False)
    return {
        "model": model.name,
        "messages": [
            {"role": "system", "content": prompt.instructions + FORMAT + shown},
            {"role": "user", "content": prompt.message},
        ],
        "max_tokens": MAX_OUTPUT_TOKENS,
        **model.sampling,
        "chat_template_kwargs": {"enable_thinking": False},
        "cache_prompt": False,  # An earlier question must not change a result.
        # Text lengths would make the grammar very large. answers.py still checks them.
        "response_format": {
            "type": "json_schema",
            "json_schema": {"name": "answer", "strict": True, "schema": _without_lengths(schema)},
        },
    }


def _expand(node: Any, definitions: dict[str, Any]) -> Any:
    """Put each definition where it is used. llama.cpp documents nested "$ref" as broken."""
    if isinstance(node, list):
        return [_expand(item, definitions) for item in node]
    if not isinstance(node, dict):
        return node
    if "$ref" in node:
        return _expand(definitions[node["$ref"].removeprefix("#/$defs/")], definitions)
    return {k: _expand(v, definitions) for k, v in node.items() if k != "$defs"}


def _without_lengths(node: Any) -> Any:
    if isinstance(node, list):
        return [_without_lengths(item) for item in node]
    if not isinstance(node, dict):
        return node
    return {k: _without_lengths(v) for k, v in node.items() if k != "maxLength"}


@dataclass(frozen=True)
class ServerInfo:
    model_path: str
    context_tokens: int
    build: str


class LocalGenerator:
    provider = "local"

    def __init__(
        self,
        model_name: str,
        port: int = DEFAULT_PORT,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        if model_name not in MODELS:
            raise ValueError(f"unknown local model. Choose one of: {', '.join(MODELS)}")
        self.model = model_name
        self.seed = 1
        # Why the last request failed, in values that are safe to store. Empty after a success.
        self.failure: dict[str, str | int] = {}
        # No retry, no redirect and no proxy, so a request cannot leave this computer.
        self._client = httpx2.Client(
            base_url=f"http://{HOST}:{port}",
            timeout=TIMEOUT_SECONDS,
            transport=transport or httpx2.HTTPTransport(retries=0, trust_env=False),
            follow_redirects=False,
            trust_env=False,
        )

    def server(self) -> ServerInfo:
        """What the server itself says that it has loaded. It generates nothing."""
        body = self._json(lambda: self._client.get("/props"))
        try:
            return ServerInfo(
                str(body["model_path"]),
                int(body["default_generation_settings"]["n_ctx"]),
                str(body["build_info"]),
            )
        except KeyError, TypeError, ValueError:
            self.failure = {"http_status": 200, "body": "unexpected_form"}
            raise GenerationUnavailable("provider_error") from None

    def generate(self, prompt: Prompt) -> Generation:
        content = request_body(prompt, MODELS[self.model]) | {"seed": self.seed}
        body = self._json(lambda: self._client.post("/v1/chat/completions", json=content))
        try:
            return self._read(body)
        except (KeyError, TypeError, AttributeError, IndexError) as error:
            # The original error could contain the reply, so only its type is kept.
            self.failure = {"http_status": 200, "body": f"unexpected_form:{type(error).__name__}"}
            raise InvalidGeneration("schema") from None

    def _json(self, send: Any) -> Any:
        self.failure = {}
        try:
            response = send()
        except httpx2.TimeoutException as error:
            self.failure = {"exception": type(error).__name__}
            raise GenerationUnavailable("timeout") from error
        except httpx2.HTTPError as error:  # Usually: the server is not running.
            self.failure = {"exception": type(error).__name__}
            raise GenerationUnavailable("unreachable") from error
        if response.status_code != 200:
            self.failure = {"http_status": response.status_code}
            code = "provider_error" if response.status_code >= 500 else "request_refused"
            raise GenerationUnavailable("loading" if response.status_code == 503 else code)
        try:
            return response.json()
        except ValueError:
            self.failure = {"http_status": 200, "body": "not_json"}
            raise InvalidGeneration("schema") from None

    def _read(self, body: Any) -> Generation:
        used = body["usage"]
        usage = Usage(body["model"], used["prompt_tokens"], used["completion_tokens"])
        if usage.model != self.model:
            self.failure = {"http_status": 200, "body": "other_model"}
            raise GenerationUnavailable("wrong_model")
        choice = body["choices"][0]
        reason = choice["finish_reason"]
        if reason != "stop":
            truncated = reason == "length"
            self.failure = {"finish_reason": "length" if truncated else "other"}
            raise InvalidGeneration("truncated" if truncated else "schema", usage)
        output = choice["message"]["content"]
        if not isinstance(output, str):
            self.failure = {"body": "no_content"}
            raise InvalidGeneration("schema", usage)
        return Generation(
            output=output,
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            request_id=body.get("id"),
        )


def wire(prompt: Prompt, model_name: str) -> bytes:
    """The request as text, to notice any change to it."""
    body = request_body(prompt, MODELS[model_name])
    return json.dumps(body, ensure_ascii=False, sort_keys=True).encode()
