"""Claude through the official SDK. Only the evaluation runner uses this.

The application cannot select it. See decision D-027.
"""

from typing import Any

import anthropic
import httpx2
from anthropic import transform_schema
from anthropic.types.message_create_params import MessageCreateParamsNonStreaming

from resolveops_api.answers import InvalidGeneration, Usage
from resolveops_api.generation import Generation, GenerationUnavailable, Prompt

DEFAULT_MODEL = "claude-haiku-5-5"
MAX_OUTPUT_TOKENS = 4096  # A hard limit. Includes the model's thinking.
TIMEOUT_SECONDS = 20.0


def request_body(prompt: Prompt, model: str) -> MessageCreateParamsNonStreaming:
    """Everything that is sent. There are no tools, no cache and no fallback."""
    schema: dict[str, Any] = transform_schema(prompt.schema)
    return {
        "model": model,
        "max_tokens": MAX_OUTPUT_TOKENS,
        # Stated because a workspace can default to US-only processing, which costs 10% more.
        "inference_geo": "global",
        "system": prompt.instructions,
        "messages": [{"role": "user", "content": prompt.message}],
        "output_config": {
            "effort": "medium",
            "format": {"type": "json_schema", "schema": schema},
        },
    }


class AnthropicGenerator:
    provider = "anthropic"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            # Otherwise the SDK would look for other credentials on this computer.
            raise ValueError("an API key is required")
        self.model = model
        self._client = anthropic.Anthropic(
            api_key=api_key,
            base_url="https://api.anthropic.com",
            timeout=TIMEOUT_SECONDS,
            # One question is at most one HTTP request: no retry, and no redirect, which the
            # SDK's own client would follow.
            max_retries=0,
            http_client=httpx2.Client(transport=transport, follow_redirects=False),
        )

    def generate(self, prompt: Prompt) -> Generation:
        try:
            response = self._client.messages.create(**request_body(prompt, self.model))
        except anthropic.APITimeoutError as error:
            raise GenerationUnavailable("timeout") from error
        except anthropic.RateLimitError as error:
            raise GenerationUnavailable("rate_limited") from error
        except (anthropic.AuthenticationError, anthropic.PermissionDeniedError) as error:
            raise GenerationUnavailable("access_refused") from error
        except anthropic.APIStatusError as error:
            code = "provider_error" if error.status_code >= 500 else "request_refused"
            raise GenerationUnavailable(code) from error
        except anthropic.APIError as error:
            raise GenerationUnavailable("unreachable") from error
        used = response.usage
        usage = Usage(
            response.model,
            # Cached input is reported apart. This request uses no cache, so both should be 0.
            used.input_tokens
            + (used.cache_creation_input_tokens or 0)
            + (used.cache_read_input_tokens or 0),
            used.output_tokens,
        )
        if response.stop_reason == "refusal":
            raise GenerationUnavailable("model_declined", usage)
        if response.stop_reason == "max_tokens":
            raise InvalidGeneration("truncated", usage)
        if response.stop_reason != "end_turn":
            raise InvalidGeneration("schema", usage)
        return Generation(
            output=next((b.text for b in response.content if b.type == "text"), ""),
            model=usage.model,
            input_tokens=usage.input_tokens,
            output_tokens=usage.output_tokens,
            request_id=response._request_id,
        )
