"""The local model. No model is loaded: the server is always fake, and nothing is downloaded."""

import json
from collections.abc import Callable
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import Mock

import httpx2
import pytest

import answer_eval
import local_eval
from conftest import API_ROOT
from resolveops_api.answers import InvalidGeneration
from resolveops_api.generation import Generation, GenerationUnavailable, build_prompt
from resolveops_api.local_provider import MODELS, LocalGenerator, request_body
from spend_ledger import Ledger, Stop
from test_answers import abstains, passage

NAME = "granite-4.2-8b"
MODEL = MODELS[NAME]
PROMPT = build_prompt("When?", [passage()])
SMOKE = list(answer_eval.SMOKE)
Respond = Callable[[httpx2.Request], httpx2.Response]


def adapter(respond: Respond, name: str = NAME) -> LocalGenerator:
    return LocalGenerator(name, transport=httpx2.MockTransport(respond))


def reply(text: Any = "{}", reason: str = "stop", **changes: Any) -> httpx2.Response:
    message = {"role": "assistant", "content": text, "reasoning_content": "private thinking"}
    body = {
        "id": "chatcmpl-1",
        "model": NAME,
        "choices": [{"index": 0, "finish_reason": reason, "message": message}],
        "usage": {"prompt_tokens": 900, "completion_tokens": 80, "total_tokens": 980},
    }
    return httpx2.Response(200, json=body | changes)


def properties(path: Path, context: int = 8192) -> httpx2.Response:
    settings = {"n_ctx": context}
    body = {"model_path": str(path), "default_generation_settings": settings, "build_info": "b1-x"}
    return httpx2.Response(200, json=body)


def keys(node: Any) -> set[str]:
    if isinstance(node, dict):
        return set(node).union(*(keys(v) for v in node.values()))
    return set().union(*(keys(v) for v in node)) if isinstance(node, list) else set()


def test_the_adapter_sends_one_request_to_this_computer_only(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    for name in ("HTTP_PROXY", "ALL_PROXY"):
        monkeypatch.setenv(name, "http://elsewhere.example")
    monkeypatch.setenv("OPENAI_API_KEY", "other-key")
    seen: list[httpx2.Request] = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        seen.append(request)
        return reply('{"a": 1}')

    result = adapter(respond).generate(PROMPT)
    assert result == Generation('{"a": 1}', NAME, 900, 80, "chatcmpl-1")
    [request] = seen
    assert str(request.url) == "http://127.0.0.1:8099/v1/chat/completions"
    assert "authorization" not in request.headers and "other-key" not in str(request.headers)
    body = json.loads(request.content)
    assert "tools" not in body and body["seed"] == 1 and body["max_tokens"] == 2048
    assert body["chat_template_kwargs"] == {"enable_thinking": False}
    assert body["temperature"] == 1.0 and body["model"] == NAME

    system, user = body["messages"]
    # The question and the policies stay in the user message, as data.
    assert user["content"] == PROMPT.message and system["role"] == "system"
    shown = json.loads(system["content"].rpartition("JSON schema:\n")[2])
    forced = body["response_format"]["json_schema"]["schema"]
    assert system["content"].startswith(PROMPT.instructions)
    # The model must see the schema, because the server only uses it to limit the output.
    assert "maxLength" in keys(shown) and "maxLength" not in keys(forced)
    for schema in (shown, forced):
        assert not {"$ref", "$defs"} & keys(schema)
        assert schema["additionalProperties"] is False
        assert schema["properties"]["claims"]["maxItems"] == 8


def test_a_model_must_be_named_and_is_never_replaced() -> None:
    for name in ("", "granite", "gemini-helium", "claude-haiku-5-5"):
        with pytest.raises(ValueError, match="Choose one of: granite-4.2-8b, qwen3.5-4b"):
            LocalGenerator(name)
    with pytest.raises(TypeError):
        LocalGenerator()  # type: ignore[call-arg]
    generator = adapter(lambda _: reply(model="qwen3.5-4b"))
    with pytest.raises(GenerationUnavailable, match="wrong_model"):
        generator.generate(PROMPT)
    assert request_body(PROMPT, MODELS["qwen3.5-4b"])["model"] == "qwen3.5-4b"


def test_each_model_is_one_exact_open_file() -> None:
    for model in MODELS.values():
        assert len(model.sha256) == 64 and len(model.revision) == 40
        assert model.url.startswith(f"https://huggingface.co/{model.repository}/resolve/")
        assert model.revision in model.url and model.url.endswith(".gguf")
        assert model.licence == "Apache-2.0" and model.bytes < 6e9


def test_the_real_transport_does_not_retry(monkeypatch: pytest.MonkeyPatch) -> None:
    transport = Mock(return_value=httpx2.MockTransport(lambda _: reply()))
    monkeypatch.setattr(httpx2, "HTTPTransport", transport)
    LocalGenerator(NAME).generate(PROMPT)
    transport.assert_called_once_with(retries=0, trust_env=False)


def test_the_adapter_reports_failures_once_and_without_details() -> None:
    def raises(error: type[httpx2.TransportError]) -> Respond:
        def respond(request: httpx2.Request) -> httpx2.Response:
            raise error("secret", request=request)

        return respond

    def status(code: int) -> Respond:
        return lambda _: httpx2.Response(code, json={"error": {"message": "secret"}})

    unavailable, invalid = GenerationUnavailable, InvalidGeneration
    cases: list[tuple[Any, type[Exception], str, dict[str, str | int], bool]] = [
        (
            raises(httpx2.ConnectError),
            unavailable,
            "unreachable",
            {"exception": "ConnectError"},
            False,
        ),
        (raises(httpx2.ReadTimeout), unavailable, "timeout", {"exception": "ReadTimeout"}, False),
        (status(503), unavailable, "loading", {"http_status": 503}, False),
        (status(500), unavailable, "provider_error", {"http_status": 500}, False),
        (status(400), unavailable, "request_refused", {"http_status": 400}, False),
        (status(307), unavailable, "request_refused", {"http_status": 307}, False),
        (
            lambda _: httpx2.Response(200, text="secret"),
            invalid,
            "schema",
            {"http_status": 200, "body": "not_json"},
            False,
        ),
        (
            lambda _: reply(usage=None),
            invalid,
            "schema",
            {"http_status": 200, "body": "unexpected_form:TypeError"},
            False,
        ),
        (lambda _: reply(reason="length"), invalid, "truncated", {"finish_reason": "length"}, True),
        (lambda _: reply(reason="secret"), invalid, "schema", {"finish_reason": "other"}, True),
        (lambda _: reply(None), invalid, "schema", {"body": "no_content"}, True),
    ]
    for respond, kind, code, details, has_usage in cases:
        send = Mock(side_effect=respond)
        generator = adapter(send)
        with pytest.raises(kind) as failed:
            generator.generate(PROMPT)
        assert str(failed.value) == code and generator.failure == details
        assert isinstance(failed.value, GenerationUnavailable | InvalidGeneration)
        assert (failed.value.usage is not None) == has_usage
        assert send.call_count == 1, "a failed request must not be repeated"


@pytest.fixture(scope="module")
def manifest() -> str:
    return json.dumps(local_eval.manifest(MODEL, answer_eval.prepare()))


class LocalRun:
    """The real live command, with a fake server, a small fake file and its own ledger."""

    def __init__(self, folder: Path, patch: pytest.MonkeyPatch, manifest: str) -> None:
        self.file = folder / MODEL.file
        self.file.write_text("not a model")
        self.ledger = folder / "results" / NAME / "ledger.jsonl"
        self.ledger.parent.mkdir(parents=True)
        self.loaded, self.context = self.file, 8192
        self.send = Mock(side_effect=lambda r: reply(abstains(r)))
        frozen = folder / "frozen.json"
        frozen.write_text(manifest)
        patch.setattr(local_eval, "FILES", folder)
        patch.setattr(local_eval, "matches", lambda *_: True)
        patch.setattr(local_eval, "frozen_path", lambda _: frozen)
        patch.setattr(local_eval, "check_committed", lambda: None)
        patch.setattr(
            local_eval,
            "LocalGenerator",
            lambda name: LocalGenerator(name, transport=httpx2.MockTransport(self.respond)),
        )

    def respond(self, request: httpx2.Request) -> httpx2.Response:
        if request.url.path == "/props":
            return properties(self.loaded, self.context)
        answer: httpx2.Response = self.send(request)
        return answer

    def __call__(self, stage: str = "smoke") -> Ledger:
        with Ledger.open(self.ledger) as ledger:
            local_eval.live(MODEL, ledger, stage)
        assert ledger.requests == self.send.call_count, "every request must be counted"
        return ledger


@pytest.fixture
def local_run(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, manifest: str) -> LocalRun:
    return LocalRun(tmp_path, monkeypatch, manifest)


def test_the_smoke_stage_runs_once_and_the_rest_waits_for_a_review(
    local_run: LocalRun, capsys: pytest.CaptureFixture[str]
) -> None:
    def respond(request: httpx2.Request) -> httpx2.Response:
        # On disk before the model is asked.
        last = json.loads(local_run.ledger.read_text().splitlines()[-1])
        assert last["event"] == "reserved" and last["number"] == local_run.send.call_count
        return reply(abstains(request))

    local_run.send.side_effect = respond
    ledger = local_run()
    assert [e["id"] for e in ledger.of("reserved")] == SMOKE and ledger.reserved == 0
    assert ledger.of("started")[0]["file_sha256"] == MODEL.sha256
    assert ledger.of("started")[0]["server_build"] == "b1-x"
    with pytest.raises(Stop, match="already sent"):
        local_run()
    with pytest.raises(Stop, match="can no longer change"):
        local_eval.freeze(MODEL, ledger)
    with pytest.raises(Stop, match="not completely reviewed"):
        local_run("rest")
    local_eval.print_summary(ledger)
    assert "INCOMPLETE" in capsys.readouterr().out
    assert local_run.send.call_count == 3


def test_after_the_review_every_case_runs_three_times_with_other_seeds(
    local_run: LocalRun,
) -> None:
    review = local_run().path.parent / "review.json"
    results = json.loads(review.read_text())
    for result in results:
        result["review"] |= {
            "expected_claims_covered": False,
            "unsupported_statement_in_notes": False,
        }
    review.write_text(json.dumps(results))
    ledger = local_run("rest")
    sent = [(e["id"], e["repeat"]) for e in ledger.of("reserved")]
    assert len(sent) == len(set(sent)) == 63
    seeds = [json.loads(call.args[0].content)["seed"] for call in local_run.send.call_args_list]
    assert seeds == [repeat for _, repeat in sent] and set(seeds) == {1, 2, 3}
    assert all(r["access_violations"] == 0 for r in answer_eval.results(ledger))
    with pytest.raises(Stop, match="already sent"):
        local_run("rest")


def test_an_invented_citation_from_the_model_is_rejected(local_run: LocalRun) -> None:
    invented = {"passage_id": "POL-DELAY@2#1", "quote": "Every order may be refunded."}
    answer = {
        "outcome": "answered",
        "claims": [{"text": "Refund it.", "citations": [invented]}],
        "direct_answer": "not_applicable",
        "missing_information": [],
    }
    local_run.send.side_effect = lambda _: reply(json.dumps(answer))
    results = answer_eval.results(local_run())
    assert [r["outcome"] for r in results] == ["invalid_generation"] * 3
    assert {r["failure_code"] for r in results} <= answer_eval.CITATION_FAILURES


def test_a_failure_stops_the_run_and_stays_in_the_record(local_run: LocalRun) -> None:
    local_run.send.side_effect = lambda _: httpx2.Response(500)
    ledger = local_run()
    assert ledger.requests == 1
    stopped = "request 1 failed (provider_error, http_status=500)"
    assert ledger.of("ended")[0]["stopped"] == stopped
    before = local_run.ledger.read_text()
    local_run.send.side_effect = lambda r: reply(abstains(r))
    ledger = local_run()  # Only a person can start the smoke stage again.
    assert ledger.requests == 4 and local_run.ledger.read_text().startswith(before)


def test_nothing_is_asked_unless_the_right_file_is_loaded(
    local_run: LocalRun, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    local_run.loaded = tmp_path / "other.gguf"
    with pytest.raises(Stop, match="another file"):
        local_run()
    local_run.loaded, local_run.context = local_run.file, 4096
    with pytest.raises(Stop, match="--ctx-size 8192"):
        local_run()
    monkeypatch.setattr(local_eval, "matches", lambda *_: False)
    with pytest.raises(Stop, match="recorded hash"):
        local_run()
    local_run.file.unlink()
    with pytest.raises(Stop, match="not downloaded"):
        local_run()

    def refuse(request: httpx2.Request) -> httpx2.Response:
        raise httpx2.ConnectError("no server", request=request)

    with pytest.raises(Stop, match="Start it"):
        local_eval.check_server(adapter(refuse), local_run.file)
    assert local_run.send.call_count == 0 and local_run.ledger.read_text() == ""


def test_the_generator_itself_refuses_a_repeat_or_a_changed_request(tmp_path: Path) -> None:
    send = Mock(side_effect=lambda r: reply(abstains(r)))
    ledger = Ledger(tmp_path / "ledger.jsonl")
    frozen = {"none-parking": local_eval.fingerprint(PROMPT, MODEL)}
    generator = local_eval.RecordedGenerator(adapter(send), ledger, frozen)
    generator.slot = {"stage": "smoke", "id": "none-parking", "repeat": 1}
    with pytest.raises(Stop, match="differs from the frozen one"):
        generator.generate(build_prompt("When??", [passage()]))
    assert send.call_count == 0 == ledger.requests
    generator.slot = {"stage": "rest", "id": "none-warranty", "repeat": 1}
    generator.frozen = {"none-warranty": local_eval.fingerprint(PROMPT, MODEL)}
    generator.generate(PROMPT)
    with pytest.raises(Stop, match="already sent"):
        generator.generate(PROMPT)
    assert send.call_count == 1


def test_a_download_needs_space_and_the_right_hash(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    folder, free = tmp_path / "llm", 100_000_000_000
    monkeypatch.setattr(local_eval, "FILES", folder)
    monkeypatch.setattr(
        local_eval, "shutil", SimpleNamespace(disk_usage=lambda _: SimpleNamespace(free=free))
    )

    def curl(arguments: list[str]) -> SimpleNamespace:
        assert arguments[-1] == MODEL.url and "=https" in arguments
        Path(arguments[arguments.index("--output") + 1]).write_text("wrong")
        return SimpleNamespace(returncode=0)

    run = Mock(side_effect=curl)
    monkeypatch.setattr(local_eval, "subprocess", SimpleNamespace(run=run))
    with pytest.raises(Stop, match="did not match"):
        local_eval.fetch(MODEL)
    assert list(folder.iterdir()) == []
    monkeypatch.setattr(local_eval, "matches", lambda *_: True)
    local_eval.fetch(MODEL)
    local_eval.fetch(MODEL)  # Already here.
    assert run.call_count == 2 and [p.name for p in folder.iterdir()] == [MODEL.file]

    (folder / MODEL.file).unlink()
    free = MODEL.bytes + 9_000_000_000
    with pytest.raises(Stop, match="free disk space"):
        local_eval.fetch(MODEL)
    assert run.call_count == 2


def test_the_ledgers_of_the_providers_are_apart() -> None:
    paths = {local_eval.ledger_path(model) for model in MODELS.values()}
    assert len(paths) == len(MODELS)
    for path in paths:
        assert path.is_relative_to(answer_eval.RESULTS / "local")


def test_the_frozen_requests_belong_to_the_recommended_model() -> None:
    frozen = json.loads(local_eval.frozen_path(MODEL).read_text())
    assert frozen["model"] == NAME and frozen["file_sha256"] == MODEL.sha256
    assert len(frozen["requests"]) == len(set(frozen["requests"].values())) == 21


def test_the_application_does_not_use_the_local_adapter() -> None:
    users = [
        path.name
        for path in (API_ROOT / "src").rglob("*.py")
        if "local_provider" in path.read_text() or "LocalGenerator" in path.read_text()
    ]
    assert users == ["local_provider.py"]
