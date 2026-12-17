"""No credentials and no network: the token endpoint and the Meet API are an httpx.MockTransport.

What an agent depends on, pinned here:

* one refresh per tool call, with the caller's own client and refresh token;
* each tool reads the Meet resource it claims, following pages to its limit
  and saying when a list was cut;
* Google's own error text survives, with a hint an agent can act on;
* a meeting can be named the three ways people have one (space name, meeting
  code, link), and anything else is refused before a request is made.
"""

import importlib
import json

import httpx
import pytest

server_module = importlib.import_module("connectors.google_meet.server")
client_module = importlib.import_module("connectors.google_meet._client")

CREDS = {
    "google_refresh_token": "1//refresh-test",
    "google_client_id": "client.apps.googleusercontent.com",
    "google_client_secret": "secret-test",
}
TOKEN_URL = "https://oauth2.googleapis.com/token"  # noqa: S105 - a URL
API = "https://meet.googleapis.com/v2"

SPACE = {
    "name": "spaces/abc123",
    "meetingUri": "https://meet.google.com/abc-mnop-xyz",
    "meetingCode": "abc-mnop-xyz",
    "config": {"accessType": "TRUSTED", "entryPointAccess": "ALL"},
}
RECORD = {
    "name": "conferenceRecords/rec1",
    "startTime": "2026-12-16T10:00:00Z",
    "endTime": "2026-12-16T10:30:00Z",
    "expireTime": "2027-01-15T10:30:00Z",
    "space": "spaces/abc123",
}
ALICE = {
    "name": "conferenceRecords/rec1/participants/p1",
    "earliestStartTime": "2026-12-16T10:00:05Z",
    "latestEndTime": "2026-12-16T10:29:00Z",
    "signedinUser": {"user": "users/111", "displayName": "Alice"},
}
CALLER = {
    "name": "conferenceRecords/rec1/participants/p2",
    "phoneUser": {"displayName": "+1 *** 55"},
}


class Google:
    """Answers by path; a list answer is served one page per request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.routes: dict[tuple[str, str], object] = {}

    def route(self, method: str, path: str, answer) -> None:
        self.routes[(method, path)] = answer

    def handler(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        if str(request.url) == TOKEN_URL:
            return self.routes.get(
                ("POST", "token"), httpx.Response(200, json={"access_token": "ya29.test"})
            )
        path = request.url.path.removeprefix("/v2/")
        answer = self.routes.get((request.method, path))
        if answer is None:
            return httpx.Response(
                404,
                json={"error": {"code": 404, "message": f"no route {path}", "status": "NOT_FOUND"}},
            )
        if isinstance(answer, list):  # pages
            return answer.pop(0)
        return answer

    def api_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if str(r.url) != TOKEN_URL]

    def token_requests(self) -> list[httpx.Request]:
        return [r for r in self.requests if str(r.url) == TOKEN_URL]


def ok(body) -> httpx.Response:
    return httpx.Response(200, json=body)


@pytest.fixture
def google(monkeypatch):
    fake = Google()
    real = httpx.AsyncClient
    monkeypatch.setattr(
        client_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(fake.handler), **kw),
    )
    return fake


# -- credentials ---------------------------------------------------------------


async def test_missing_credentials_name_the_headers():
    with pytest.raises(ValueError, match="X-Google-Refresh-Token, X-Google-Client-Secret"):
        await server_module.meet_create_meeting(credentials={"google_client_id": "c"})


async def test_one_refresh_per_call_with_the_callers_own_client(google):
    google.route("GET", "conferenceRecords/rec1", ok(RECORD))
    google.route("GET", "conferenceRecords/rec1/recordings", ok({}))
    google.route("GET", "conferenceRecords/rec1/transcripts", ok({}))
    google.route("GET", "conferenceRecords/rec1/smartNotes", ok({}))
    await server_module.meet_get_meeting_artifacts(credentials=CREDS, conference_record="rec1")
    tokens = google.token_requests()
    assert len(tokens) == 1
    form = dict(httpx.QueryParams(tokens[0].content.decode()))
    assert form == {
        "client_id": CREDS["google_client_id"],
        "client_secret": CREDS["google_client_secret"],
        "refresh_token": CREDS["google_refresh_token"],
        "grant_type": "refresh_token",
    }
    assert all(r.headers["authorization"] == "Bearer ya29.test" for r in google.api_requests())


async def test_a_refused_refresh_says_to_reconnect(google):
    google.route(
        "POST",
        "token",
        httpx.Response(
            400,
            json={
                "error": "invalid_grant",
                "error_description": "Token has been expired or revoked.",
            },
        ),
    )
    with pytest.raises(ValueError) as caught:
        await server_module.meet_get_meeting(credentials=CREDS, meeting="abc-mnop-xyz")
    message = str(caught.value)
    assert "invalid_grant: Token has been expired or revoked" in message
    assert "Reconnect the Google account" in message
    assert CREDS["google_client_secret"] not in message


async def test_a_transport_failure_is_reported_by_kind(monkeypatch):
    def boom(request):
        raise httpx.ConnectTimeout("timed out", request=request)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        client_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(boom), **kw),
    )
    with pytest.raises(
        ValueError, match=r"Could not reach Google to refresh the token \(ConnectTimeout\)"
    ):
        await server_module.meet_get_meeting(credentials=CREDS, meeting="abc-mnop-xyz")


# -- meetings ------------------------------------------------------------------


async def test_create_meeting_posts_a_space_and_invites_nobody(google):
    google.route("POST", "spaces", ok(SPACE))
    result = await server_module.meet_create_meeting(credentials=CREDS)
    request = google.api_requests()[0]
    assert str(request.url) == f"{API}/spaces"
    assert json.loads(request.content) == {}
    assert result == {
        "meeting": {
            "name": "spaces/abc123",
            "meeting_uri": "https://meet.google.com/abc-mnop-xyz",
            "meeting_code": "abc-mnop-xyz",
            "access_type": "TRUSTED",
            "entry_point_access": "ALL",
        }
    }


async def test_create_meeting_passes_an_access_type(google):
    google.route("POST", "spaces", ok(SPACE))
    await server_module.meet_create_meeting(credentials=CREDS, access_type="RESTRICTED")
    assert json.loads(google.api_requests()[0].content) == {"config": {"accessType": "RESTRICTED"}}


@pytest.mark.parametrize(
    "meeting",
    [
        "spaces/abc123",
        "abc123",
        "abc-mnop-xyz",
        "https://meet.google.com/abc-mnop-xyz",
        "meet.google.com/abc-mnop-xyz?authuser=0",
    ],
)
async def test_a_meeting_is_named_any_of_the_ways_people_have_one(google, meeting):
    google.route("GET", "spaces/abc123", ok(SPACE))
    google.route("GET", "spaces/abc-mnop-xyz", ok(SPACE))
    result = await server_module.meet_get_meeting(credentials=CREDS, meeting=meeting)
    assert result["meeting"]["name"] == "spaces/abc123"


@pytest.mark.parametrize(
    "meeting", ["../../etc/passwd", "spaces/a/b", "https://evil.example/abc", "abc def", " "]
)
async def test_anything_else_is_refused_before_a_request(google, meeting):
    with pytest.raises(ValueError):
        await server_module.meet_get_meeting(credentials=CREDS, meeting=meeting)
    assert google.requests == []


async def test_google_error_text_survives_with_a_hint(google):
    google.route(
        "GET",
        "spaces/abc-mnop-xyz",
        httpx.Response(
            403,
            json={
                "error": {
                    "code": 403,
                    "message": "Permission denied on resource MeetingSpace.",
                    "status": "PERMISSION_DENIED",
                }
            },
        ),
    )
    with pytest.raises(ValueError) as caught:
        await server_module.meet_get_meeting(credentials=CREDS, meeting="abc-mnop-xyz")
    message = str(caught.value)
    assert message.startswith(
        "Google Meet answered 403: Permission denied on resource MeetingSpace. "
        "If this is about access"
    )
    assert ".." not in message


LIVE_SPACE = {**SPACE, "activeConference": {"conferenceRecord": "conferenceRecords/rec1"}}


@pytest.mark.parametrize(
    "meeting", ["spaces/abc123", "abc-mnop-xyz", "https://meet.google.com/abc-mnop-xyz"]
)
async def test_end_active_conference_resolves_the_space_id_first(google, meeting):
    """Google takes a meeting code only on spaces.get, so the end call needs the real id."""
    google.route("GET", "spaces/abc123", ok(LIVE_SPACE))
    google.route("GET", "spaces/abc-mnop-xyz", ok(LIVE_SPACE))
    google.route("POST", "spaces/abc123:endActiveConference", ok({}))
    result = await server_module.meet_end_active_conference(credentials=CREDS, meeting=meeting)
    assert result == {"ended": True, "meeting": "spaces/abc123"}
    assert google.api_requests()[-1].url.path == "/v2/spaces/abc123:endActiveConference"


async def test_end_active_conference_with_nothing_running_ends_nothing(google):
    google.route("GET", "spaces/abc-mnop-xyz", ok(SPACE))
    result = await server_module.meet_end_active_conference(
        credentials=CREDS, meeting="abc-mnop-xyz"
    )
    assert "No conference is running" in result["error"]
    assert [r.method for r in google.api_requests()] == ["GET"]


async def test_a_token_answer_that_is_not_an_object_is_an_error(google):
    google.route("POST", "token", httpx.Response(200, json=["unexpected"]))
    with pytest.raises(ValueError, match="no access_token"):
        await server_module.meet_get_meeting(credentials=CREDS, meeting="abc-mnop-xyz")


# -- conference records and participants ----------------------------------------


async def test_conference_records_filter_by_meeting_code_or_space(google):
    google.route(
        "GET",
        "conferenceRecords",
        [ok({"conferenceRecords": [RECORD]}), ok({"conferenceRecords": [RECORD]})],
    )
    result = await server_module.meet_list_conference_records(
        credentials=CREDS, meeting="https://meet.google.com/abc-mnop-xyz"
    )
    assert google.api_requests()[0].url.params["filter"] == 'space.meeting_code = "abc-mnop-xyz"'
    assert result["conference_records"][0] == {
        "name": "conferenceRecords/rec1",
        "space": "spaces/abc123",
        "start_time": "2026-12-16T10:00:00Z",
        "end_time": "2026-12-16T10:30:00Z",
        "expire_time": "2027-01-15T10:30:00Z",
        "ongoing": False,
    }
    await server_module.meet_list_conference_records(credentials=CREDS, meeting="spaces/abc123")
    assert google.api_requests()[1].url.params["filter"] == 'space.name = "spaces/abc123"'


async def test_lists_follow_pages_to_the_limit_and_say_when_cut(google):
    google.route(
        "GET",
        "conferenceRecords/rec1/participants",
        [
            ok({"participants": [ALICE], "nextPageToken": "t2"}),
            ok({"participants": [CALLER], "nextPageToken": "t3"}),
        ],
    )
    result = await server_module.meet_list_participants(
        credentials=CREDS, conference_record="conferenceRecords/rec1", limit=2
    )
    first, second = google.api_requests()
    assert first.url.params["pageSize"] == "2" and "pageToken" not in first.url.params
    assert second.url.params["pageToken"] == "t2" and second.url.params["pageSize"] == "1"
    assert result["count"] == 2 and result["has_more"] is True
    assert result["participants"] == [
        {
            "name": "conferenceRecords/rec1/participants/p1",
            "kind": "signed_in",
            "display_name": "Alice",
            "user": "users/111",
            "joined_at": "2026-12-16T10:00:05Z",
            "left_at": "2026-12-16T10:29:00Z",
        },
        {
            "name": "conferenceRecords/rec1/participants/p2",
            "kind": "phone",
            "display_name": "+1 *** 55",
        },
    ]


async def test_get_participant_includes_sessions(google):
    google.route("GET", "conferenceRecords/rec1/participants/p1", ok(ALICE))
    google.route(
        "GET",
        "conferenceRecords/rec1/participants/p1/participantSessions",
        ok({"participantSessions": [{"startTime": "a", "endTime": "b"}, {"startTime": "c"}]}),
    )
    result = await server_module.meet_get_participant(credentials=CREDS, participant=ALICE["name"])
    assert result["participant"]["display_name"] == "Alice"
    assert result["sessions"] == [{"start_time": "a", "end_time": "b"}, {"start_time": "c"}]


@pytest.mark.parametrize(
    "participant", ["p1", "conferenceRecords/rec1", "conferenceRecords/rec1/participants/../x"]
)
async def test_a_participant_must_be_its_full_name(google, participant):
    with pytest.raises(ValueError, match="conferenceRecords/<id>/participants/<id>"):
        await server_module.meet_get_participant(credentials=CREDS, participant=participant)
    assert google.requests == []


# -- artifacts -------------------------------------------------------------------


def _artifact_routes(google: Google) -> None:
    google.route(
        "GET",
        "conferenceRecords/rec1/transcripts",
        ok(
            {
                "transcripts": [
                    {
                        "name": "conferenceRecords/rec1/transcripts/t1",
                        "state": "FILE_GENERATED",
                        "docsDestination": {
                            "document": "doc1",
                            "exportUri": "https://docs.google.com/d/doc1",
                        },
                    }
                ]
            }
        ),
    )
    google.route(
        "GET",
        "conferenceRecords/rec1/recordings",
        ok(
            {
                "recordings": [
                    {
                        "name": "conferenceRecords/rec1/recordings/r1",
                        "state": "FILE_GENERATED",
                        "driveDestination": {
                            "file": "f1",
                            "exportUri": "https://drive.google.com/f1",
                        },
                    }
                ]
            }
        ),
    )


async def test_transcripts_carry_the_spoken_text_with_speaker_names(google):
    _artifact_routes(google)
    google.route("GET", "conferenceRecords/rec1/participants", ok({"participants": [ALICE]}))
    google.route(
        "GET",
        "conferenceRecords/rec1/transcripts/t1/entries",
        ok(
            {
                "transcriptEntries": [
                    {"participant": ALICE["name"], "text": "Hello all", "startTime": "s1"},
                    {
                        "participant": "conferenceRecords/rec1/participants/gone",
                        "text": "Hi",
                        "startTime": "s2",
                    },
                ]
            }
        ),
    )
    result = await server_module.meet_get_transcripts(credentials=CREDS, conference_record="rec1")
    transcript = result["transcripts"][0]
    assert transcript["link"] == "https://docs.google.com/d/doc1"
    assert transcript["entries"] == [
        {"speaker": "Alice", "text": "Hello all", "start_time": "s1"},
        {"speaker": "conferenceRecords/rec1/participants/gone", "text": "Hi", "start_time": "s2"},
    ]
    assert transcript["entries_has_more"] is False


async def test_transcripts_without_text_skip_the_entry_reads(google):
    _artifact_routes(google)
    result = await server_module.meet_get_transcripts(
        credentials=CREDS, conference_record="rec1", include_text=False
    )
    assert "entries" not in result["transcripts"][0]
    assert [r.url.path for r in google.api_requests()] == ["/v2/conferenceRecords/rec1/transcripts"]


async def test_recordings_are_drive_links(google):
    _artifact_routes(google)
    result = await server_module.meet_get_recordings(credentials=CREDS, conference_record="rec1")
    assert result["recordings"] == [
        {
            "name": "conferenceRecords/rec1/recordings/r1",
            "state": "FILE_GENERATED",
            "file": "f1",
            "link": "https://drive.google.com/f1",
        }
    ]


async def test_artifacts_survive_smart_notes_being_unavailable(google):
    _artifact_routes(google)
    google.route("GET", "conferenceRecords/rec1", ok(RECORD))
    google.route(
        "GET",
        "conferenceRecords/rec1/smartNotes",
        httpx.Response(
            403,
            json={
                "error": {
                    "code": 403,
                    "message": "Smart notes are not enabled.",
                    "status": "PERMISSION_DENIED",
                }
            },
        ),
    )
    result = await server_module.meet_get_meeting_artifacts(
        credentials=CREDS, conference_record="rec1"
    )
    assert result["conference_record"]["name"] == "conferenceRecords/rec1"
    assert len(result["recordings"]) == 1 and len(result["transcripts"]) == 1
    assert result["smart_notes"] == []
    assert "Smart notes are not enabled" in result["smart_notes_unavailable"]


async def test_empty_artifacts_are_empty_lists_not_errors(google):
    google.route("GET", "conferenceRecords/rec1/recordings", ok({}))
    result = await server_module.meet_get_recordings(credentials=CREDS, conference_record="rec1")
    assert result == {"conference_record": "conferenceRecords/rec1", "count": 0, "recordings": []}


# -- registration ----------------------------------------------------------------


async def test_the_tools_are_registered_with_described_properties_and_scopes():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert len(tools) == 9
    assert all(name.startswith("meet_") for name in tools)
    writes = {n for n, t in tools.items() if not t.annotations.read_only_hint}
    assert writes == {"meet_create_meeting", "meet_end_active_conference"}
    assert {n for n, t in tools.items() if t.annotations.destructive_hint} == {
        "meet_end_active_conference"
    }
    for name, tool in tools.items():
        props = tool.input_schema.get("properties", {})
        assert "credentials" not in props
        assert all(p.get("description") for p in props.values()), name
        scope = client_module.SCOPE_CREATED if name in writes else client_module.SCOPE_READONLY
        assert tool.meta["io.magone/required_scopes"] == [scope]


async def test_ending_a_call_is_granted_apart_from_creating_one():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    group = {name: tool.meta["io.magone/permission_group"] for name, tool in tools.items()}
    assert group["meet_end_active_conference"] == "end_meetings"
    assert group["meet_create_meeting"] == "create_meetings"
    others = set(tools) - {"meet_create_meeting", "meet_end_active_conference"}
    assert {group[name] for name in others} == {"read_meetings"}
