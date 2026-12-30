import secrets
from typing import Any

import psycopg
import pytest
from fastapi.testclient import TestClient
from httpx2 import Response
from pydantic import SecretStr

from conftest import ORIGIN, SignIn, app_url, owner_url, settings_for
from resolveops_api.main import create_app

TEXT = b"# Policy\n\n## 1. Rule\n\nWait for the carrier.\n"


def new_id() -> str:
    return f"TEST-{secrets.token_hex(5).upper()}"


def upload(client: TestClient, policy_id: str, data: bytes = TEXT, **changes: Any) -> Response:
    filename = changes.pop("filename", "policy.md")
    form = {
        "policy_id": policy_id,
        "title": "Test policy",
        "first_day": "2026-01-01",
        "audience": "all_staff",
    } | changes
    return client.post(
        "/api/documents",
        data={k: v for k, v in form.items() if v is not None},
        files={"file": (filename, data)},
    )


def act(client: TestClient, policy_id: str, version: int, action: str) -> Response:
    return client.post(f"/api/documents/{policy_id}/versions/{version}/{action}")


def test_only_admins_can_upload_publish_and_withdraw(sign_in: SignIn) -> None:
    admin, policy_id = sign_in("usr_admin_01"), new_id()
    assert upload(admin, policy_id).status_code == 201
    for user in ("usr_agent_01", "usr_reviewer_01"):
        client = sign_in(user)
        assert upload(client, new_id()).status_code == 403
        assert act(client, policy_id, 1, "publish").status_code == 403
        # A draft is not visible to other roles in any way.
        assert client.get(f"/api/documents/{policy_id}").status_code == 404
        assert client.get(f"/api/documents/{policy_id}/versions/1").status_code == 404
        listed = client.get("/api/documents?limit=100").json()["items"]
        assert policy_id not in {d["policy_id"] for d in listed}

    assert act(admin, policy_id, 1, "publish").status_code == 200
    agent = sign_in("usr_agent_01")
    assert agent.get(f"/api/documents/{policy_id}/versions/1").json()["source_text"]
    assert act(agent, policy_id, 1, "withdraw").status_code == 403


def test_restricted_documents_are_hidden_from_other_roles(sign_in: SignIn) -> None:
    expected = {"usr_agent_01": 404, "usr_reviewer_01": 200, "usr_admin_01": 200}
    for user, status in expected.items():
        client = sign_in(user)
        assert client.get("/api/documents/POL-REVIEW").status_code == status
        assert client.get("/api/documents/POL-REVIEW/versions/1").status_code == status
        listed = {d["policy_id"] for d in client.get("/api/documents?limit=100").json()["items"]}
        assert ("POL-REVIEW" in listed) == (status == 200)


def test_documents_are_separate_for_each_organization(sign_in: SignIn) -> None:
    """Both organizations have a POL-DELAY, so each must see only its own."""
    northstar, harborlight = sign_in("usr_admin_01"), sign_in("usr_hl_admin_01")
    ours = northstar.get("/api/documents/POL-DELAY/versions/1").json()
    theirs = harborlight.get("/api/documents/POL-DELAY/versions/1").json()
    assert (ours["org_id"], theirs["org_id"]) == ("org_northstar", "org_harborlight")
    assert "Garden furniture" in theirs["source_text"]
    assert "Garden furniture" not in ours["source_text"]
    for path in ("POL-HOLD", "POL-HOLD/versions/1", "POL-DELAY/versions/2"):
        assert harborlight.get(f"/api/documents/{path}").status_code == 404
    assert act(harborlight, "POL-HOLD", 1, "withdraw").status_code == 404
    assert northstar.get("/api/documents/POL-HOLD").json()["versions"][0]["status"] == "published"


@pytest.mark.parametrize(
    ("change", "status", "code"),
    [
        ({"filename": "policy.pdf"}, 422, "invalid_document"),
        ({"filename": "policy"}, 422, "invalid_document"),
        ({"data": b"\xff\xfe# not utf-8"}, 422, "invalid_document"),
        ({"data": b"text with \x00 inside"}, 422, "invalid_document"),
        ({"data": b" \n\t\n"}, 422, "invalid_document"),
        ({"data": b"x" * (256 * 1024 + 1)}, 413, "too_large"),
        ({"data": b"x" * (400 * 1024)}, 413, "too_large"),
        ({"last_day": "2025-12-31"}, 422, "invalid_dates"),
        ({"audience": None}, 422, "audience_required"),
        ({"audience": "everyone"}, 422, "invalid_request"),
        ({"title": "   "}, 422, "invalid_request"),
        ({"policy_id": "../POL@1#2"}, 422, "invalid_request"),
    ],
)
def test_invalid_uploads_are_refused_and_store_nothing(
    sign_in: SignIn, change: dict[str, Any], status: int, code: str
) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    response = upload(client, **({"policy_id": policy_id} | change))
    assert (response.status_code, response.json()["error"]["code"]) == (status, code)
    assert client.get(f"/api/documents/{policy_id}").status_code == 404


def test_requests_without_a_stated_length_are_refused(sign_in: SignIn) -> None:
    response = sign_in("usr_admin_01").post("/api/documents", content=iter([b"x"]))
    assert response.status_code == 411


def test_repeated_upload_returns_the_same_version(sign_in: SignIn) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    assert upload(client, policy_id).json()["version"] == 1
    act(client, policy_id, 1, "publish")
    again = upload(client, policy_id, title="Another title")
    assert again.status_code == 200
    assert again.json() | {"version": 1, "already_exists": True} == again.json()

    # Different text, or the same text from another day, is a new version.
    assert upload(client, policy_id, TEXT + b"More.").json()["version"] == 2
    assert upload(client, policy_id, first_day="2026-02-01").json()["version"] == 3
    # A withdrawn version can be replaced by the same text, under a new number.
    act(client, policy_id, 1, "withdraw")
    assert upload(client, policy_id).json()["version"] == 4
    versions = client.get(f"/api/documents/{policy_id}").json()["versions"]
    assert [(v["version"], v["title"]) for v in versions][-1] == (1, "Test policy")


def test_audience_cannot_change_with_a_new_version(sign_in: SignIn) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    upload(client, policy_id, audience="reviewers")
    response = upload(client, policy_id, TEXT + b"x", audience="all_staff")
    assert response.json()["error"]["code"] == "audience_mismatch"
    assert upload(client, policy_id, TEXT + b"x", audience=None).status_code == 201


def test_publishing_ends_the_open_version_and_refuses_other_overlaps(sign_in: SignIn) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    for number, (first, last) in enumerate(
        [
            ("2026-01-01", None),
            ("2026-03-01", None),  # Ends version 1.
            ("2026-02-15", None),  # Would run into version 2.
            ("2026-03-01", None),  # Starts on the same day as version 2.
            ("2026-02-01", "2026-02-10"),  # Version 1 now has an end date, so this is unclear.
            ("2025-12-01", "2025-12-31"),  # Fits before version 1.
        ],
        start=1,
    ):
        upload(client, policy_id, TEXT + str(number).encode(), first_day=first, last_day=last)

    statuses = [act(client, policy_id, n, "publish").status_code for n in range(1, 7)]
    assert statuses == [200, 200, 409, 409, 409, 200]
    versions = client.get(f"/api/documents/{policy_id}").json()["versions"]
    dates = {
        v["version"]: (v["effective_from"], v["effective_to"])
        for v in versions
        if v["status"] == "published"
    }
    # Midnight in Asia/Singapore is 16:00 UTC on the day before.
    assert dates == {
        6: ("2025-11-30T16:00:00Z", "2025-12-31T16:00:00Z"),
        1: ("2025-12-31T16:00:00Z", "2026-02-28T16:00:00Z"),
        2: ("2026-02-28T16:00:00Z", None),
    }
    assert act(client, policy_id, 2, "publish").json()["error"]["code"] == "not_a_draft"


def test_database_refuses_overlapping_published_versions(owner: psycopg.Connection) -> None:
    """The last line of defence, even if the publishing code has a mistake."""
    with pytest.raises(psycopg.errors.ExclusionViolation):
        owner.execute(
            "UPDATE policy_versions SET effective_to = NULL"
            " WHERE org_id = 'org_northstar' AND policy_id = 'POL-DELAY' AND version = 1"
        )


def test_unusable_documents_are_kept_as_failed_and_cannot_be_published(sign_in: SignIn) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    assert upload(client, policy_id, b"# Only a heading\n").json()["ingestion_status"] == "failed"
    version = client.get(f"/api/documents/{policy_id}/versions/1").json()
    assert "no text" in version["ingestion_message"] and version["passages"] == []
    assert act(client, policy_id, 1, "publish").json()["error"]["code"] == "ingestion_failed"


def test_source_and_passages_stay_the_same_after_later_versions(sign_in: SignIn) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    source = "\ufeff## 1. Règle 🚚\r\n<script>alert(1)</script> & <b>wait</b>\r\n"
    upload(client, policy_id, source.encode())
    act(client, policy_id, 1, "publish")
    path = f"/api/documents/{policy_id}/versions/1"
    first = client.get(path).json()
    # The text is returned exactly, as data. Only the byte order mark is removed.
    assert first["source_text"] == source.removeprefix("\ufeff")
    passage = first["passages"][0]
    assert passage["passage_id"] == f"{policy_id}@1#1"
    span = slice(passage["start_offset"], passage["end_offset"])
    assert first["source_text"][span] == passage["text"]
    assert passage["text"] == "<script>alert(1)</script> & <b>wait</b>"

    upload(client, policy_id, first_day="2026-05-01")
    act(client, policy_id, 2, "publish")
    act(client, policy_id, 1, "withdraw")
    later = client.get(path).json()
    unchanged = ("source_text", "source_hash", "passages", "title", "chunker", "effective_from")
    assert {k: later[k] for k in unchanged} == {k: first[k] for k in unchanged}
    # Staff who relied on the withdrawn version can still open it.
    assert sign_in("usr_agent_01").get(path).json()["status"] == "withdrawn"


@pytest.mark.parametrize(
    "statement",
    [
        "UPDATE policy_versions SET source_text = 'x'",
        "UPDATE policy_versions SET effective_from = now()",
        "UPDATE policy_passages SET text = 'x'",
        "UPDATE policy_documents SET audience = 'all_staff'",
        "DELETE FROM policy_passages",
        "DELETE FROM policy_versions",
    ],
)
def test_api_role_cannot_rewrite_documents(database: str, statement: str) -> None:
    with psycopg.connect(app_url(database).replace("+psycopg", "")) as app:
        app.execute("SELECT set_config('app.org_id', 'org_northstar', true)")
        app.execute("SELECT set_config('app.role', 'admin', true)")
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            app.execute(statement)


def test_document_changes_are_audited(sign_in: SignIn) -> None:
    client, policy_id = sign_in("usr_admin_01"), new_id()
    upload(client, policy_id)
    upload(client, policy_id)
    act(client, policy_id, 1, "publish")
    act(client, policy_id, 1, "withdraw")
    events = client.get("/api/audit-events").json()["items"]
    ours = [e for e in events if e["target_id"] == f"{policy_id}@1"]
    # The repeated upload changed nothing, so it adds no event.
    assert [e["event_type"] for e in reversed(ours)] == [
        "document.uploaded",
        "document.published",
        "document.withdrawn",
    ]
    assert "Wait for the carrier" not in str(ours)


def test_api_filters_hold_without_row_level_security(database: str) -> None:
    settings = settings_for(database, database_url=SecretStr(owner_url(database)))
    with TestClient(create_app(settings), headers={"Origin": ORIGIN}) as client:
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_admin_01"})
        draft = new_id()
        upload(client, draft)
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_agent_01"})
        listed = client.get("/api/documents?limit=100").json()["items"]
        assert {d["org_id"] for d in listed} == {"org_northstar"}
        assert not {draft, "POL-REVIEW"} & {d["policy_id"] for d in listed}
        for hidden in (draft, "POL-REVIEW"):
            assert client.get(f"/api/documents/{hidden}/versions/1").status_code == 404
        client.post("/api/dev-auth/sign-in", json={"user_id": "usr_hl_admin_01"})
        assert client.get("/api/documents/POL-HOLD/versions/1").status_code == 404
        found = client.get("/api/documents/POL-DELAY/versions/1").json()
        assert found["org_id"] == "org_harborlight"
        assert {p["passage_id"] for p in found["passages"]} == {"POL-DELAY@1#1", "POL-DELAY@1#2"}


def test_row_level_security_holds_without_api_filters(
    sign_in: SignIn, owner: psycopg.Connection, database: str
) -> None:
    draft = new_id()
    upload(sign_in("usr_admin_01"), draft)

    def visible(org_id: str | None, role: str | None) -> set[tuple[str, str]]:
        with psycopg.connect(app_url(database).replace("+psycopg", "")) as app:
            for name, value in (("app.org_id", org_id), ("app.role", role)):
                if value:
                    app.execute("SELECT set_config(%s, %s, true)", [name, value])
            query = " UNION ".join(
                f"SELECT org_id, policy_id FROM {table}"
                for table in ("policy_documents", "policy_versions", "policy_passages")
            )
            return {(row[0], row[1]) for row in app.execute(query)}

    assert visible(None, None) == visible("org_northstar", None) == set()
    assert visible("org_harborlight", "admin") == {("org_harborlight", "POL-DELAY")}
    review, draft_row = ("org_northstar", "POL-REVIEW"), ("org_northstar", draft)
    agent = visible("org_northstar", "support_agent")
    assert ("org_northstar", "POL-HOLD") in agent and review not in agent
    assert review in visible("org_northstar", "reviewer")
    assert {review, draft_row} <= visible("org_northstar", "admin")
