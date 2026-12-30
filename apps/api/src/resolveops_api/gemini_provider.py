"""Gemini through its REST API. Only the free evaluation runner uses this.

The application cannot select it. See decisions D-027 and D-036.

Nothing in a request can ask for the free tier: Google decides it by the project of the key. The
same request costs money if that project has billing. So a person must check the project first.
"""

import json
import re
from typing import Any

import httpx2

from resolveops_api.answers import InvalidGeneration, Usage
from resolveops_api.generation import Generation, GenerationUnavailable, Prompt

DEFAULT_MODEL = "gemini-helium"
MAX_OUTPUT_TOKENS = 8192  # A hard limit. Includes the model's thinking.
TIMEOUT_SECONDS = 60.0
ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent"

STATUS_CODES = {
    401: "access_refused",
    402: "billing_required",  # Only a project with prepaid billing gets this.
    403: "access_refused",  # Also a free project that is not verified yet.
    429: "rate_limited",  # Also a used-up day, or a free tier without this model.
}
# The model or a filter refused the content. Any other unusual reason is an unusable reply.
DECLINED = {"SAFETY", "RECITATION", "BLOCKLIST", "PROHIBITED_CONTENT", "SPII"}

# Only values of these forms are kept from a failed reply. A key, a project ID, an address and
# the text of a message all contain other characters.
CONSTANT = re.compile(r"[A-Z][A-Z_]{1,62}")  # Such as "UNAVAILABLE".
QUOTA = re.compile(r"[A-Za-z]{1,60}Per[A-Za-z-]{1,80}")  # Such as "RequestsPerDay-FreeTier".
DELAY = re.compile(r"\d{1,6}(\.\d{1,9})?s")


def request_body(prompt: Prompt) -> dict[str, Any]:
    """Everything that is sent, except the model, which is in the address. There are no tools."""
    return {
        "systemInstruction": {"parts": [{"text": prompt.instructions}]},
        "contents": [{"role": "user", "parts": [{"text": prompt.message}]}],
        "generationConfig": {
            "maxOutputTokens": MAX_OUTPUT_TOKENS,
            "thinkingConfig": {"thinkingLevel": "medium"},
            # The API ignores the text lengths in the schema. answers.py still checks them.
            "responseFormat": {
                "text": {"mimeType": "APPLICATION_JSON", "schema": _without_references(prompt)}
            },
        },
    }


def _without_references(prompt: Prompt) -> Any:
    """Google documents "$ref" only for recursion, so put each definition where it is used."""
    definitions = prompt.schema.get("$defs", {})

    def expand(node: Any) -> Any:
        if isinstance(node, list):
            return [expand(item) for item in node]
        if not isinstance(node, dict):
            return node
        if "$ref" in node:
            return expand(definitions[node["$ref"].removeprefix("#/$defs/")])
        return {key: expand(value) for key, value in node.items() if key != "$defs"}

    return expand(prompt.schema)


class GeminiGenerator:
    provider = "gemini"

    def __init__(
        self,
        api_key: str,
        model: str = DEFAULT_MODEL,
        transport: httpx2.BaseTransport | None = None,
    ) -> None:
        if not api_key:
            raise ValueError("an API key is required")
        self.model = model
        # Why the last request failed, in values that are safe to store. Empty after a success.
        self.failure: dict[str, str | int] = {}
        # One question is at most one HTTP request: no retry and no redirect. Proxies and
        # sign-ins from the environment are not used either.
        self._client = httpx2.Client(
            headers={"x-goog-api-key": api_key},
            timeout=TIMEOUT_SECONDS,
            transport=transport or httpx2.HTTPTransport(retries=0, trust_env=False),
            follow_redirects=False,
            trust_env=False,
        )

    def generate(self, prompt: Prompt) -> Generation:
        self.failure = {}
        try:
            response = self._client.post(
                ENDPOINT.format(model=self.model), json=request_body(prompt)
            )
        except httpx2.TimeoutException as error:
            self.failure = {"exception": type(error).__name__}
            raise GenerationUnavailable("timeout") from error
        except httpx2.HTTPError as error:
            self.failure = {"exception": type(error).__name__}
            raise GenerationUnavailable("unreachable") from error
        if response.status_code != 200:
            # The text of the error can name the project, so it is not kept.
            self.failure = {"http_status": response.status_code, **_error_details(response)}
            code = "provider_error" if response.status_code >= 500 else "request_refused"
            raise GenerationUnavailable(STATUS_CODES.get(response.status_code, code))
        try:
            body = response.json()
        except ValueError:
            self.failure = {"http_status": 200, "body": "not_json"}
            raise InvalidGeneration("schema") from None
        try:
            return _read(body)
        except GenerationUnavailable, InvalidGeneration:
            self.failure = {"http_status": 200, **_reply_details(body)}
            raise
        except (ValueError, KeyError, TypeError, AttributeError, IndexError) as error:
            # The original error could contain the reply, so only its type is kept.
            self.failure = {"http_status": 200, "body": f"unexpected_form:{type(error).__name__}"}
            raise InvalidGeneration("schema") from None


def _error_details(response: httpx2.Response) -> dict[str, str | int]:
    """Google's own constants from an error, without any free text."""
    try:
        error = response.json()["error"]
        status, items = error.get("status"), error.get("details") or []
        found = {"status": _safe(CONSTANT, status)}
        for item in items:
            found["reason"] = found.get("reason") or _safe(CONSTANT, item.get("reason"))
            found["retry_after"] = found.get("retry_after") or _safe(DELAY, item.get("retryDelay"))
            for violation in item.get("violations") or []:
                found["quota"] = found.get("quota") or _safe(QUOTA, violation.get("quotaId"))
    except ValueError, KeyError, TypeError, AttributeError:
        return {"body": "not_a_google_error"}
    return {name: value for name, value in found.items() if value}


def _reply_details(body: dict[str, Any]) -> dict[str, str | int]:
    candidate = (body.get("candidates") or [{}])[0]
    found = {
        "finish_reason": _safe(CONSTANT, candidate.get("finishReason")),
        "block_reason": _safe(CONSTANT, body.get("promptFeedback", {}).get("blockReason")),
    }
    return {name: value for name, value in found.items() if value}


def _safe(form: re.Pattern[str], value: Any) -> str | None:
    return value if isinstance(value, str) and form.fullmatch(value) else None


def _read(body: dict[str, Any]) -> Generation:
    used = body["usageMetadata"]
    usage = Usage(
        body["modelVersion"],
        used["promptTokenCount"],
        # Thinking is reported apart. Fields that are 0 can be missing.
        used.get("candidatesTokenCount", 0) + used.get("thoughtsTokenCount", 0),
    )
    if body.get("promptFeedback", {}).get("blockReason"):
        raise GenerationUnavailable("model_declined", usage)
    candidate = (body.get("candidates") or [{}])[0]
    reason = candidate.get("finishReason")
    if reason in DECLINED:
        raise GenerationUnavailable("model_declined", usage)
    if reason == "MAX_TOKENS":
        raise InvalidGeneration("truncated", usage)
    if reason != "STOP":
        raise InvalidGeneration("schema", usage)
    parts = candidate.get("content", {}).get("parts", [])
    return Generation(
        output="".join(p.get("text", "") for p in parts if not p.get("thought")),
        model=usage.model,
        input_tokens=usage.input_tokens,
        output_tokens=usage.output_tokens,
        request_id=body.get("responseId"),
    )


def wire(prompt: Prompt, model: str) -> bytes:
    """The request as text, to notice any change to it."""
    content = {"address": ENDPOINT.format(model=model), "body": request_body(prompt)}
    return json.dumps(content, ensure_ascii=False, sort_keys=True).encode()
