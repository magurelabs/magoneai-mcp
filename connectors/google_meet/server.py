"""The google-meet connector: create Meet meetings and read what happened in them.

9 tools, 7 of them proposed read-only.

Everything goes through the official Google Meet REST API (v2) with the
caller's own Google OAuth credentials, sent per call as the
`X-Google-Refresh-Token`, `X-Google-Client-Id` and `X-Google-Client-Secret`
headers. The refresh token needs the `meetings.space.created` scope to create
meetings and `meetings.space.readonly` to read any meeting the account can see.

Creating a meeting only creates its link: nobody is invited or emailed.
Recordings and transcripts exist only when the Google Workspace plan allows
them and someone turned them on in the meeting; recordings are returned as
their Google Drive links, transcripts as text. Conference records expire 30
days after a meeting ends.
"""

from typing import Annotated, Any, Literal

from mcp.types import ToolAnnotations
from pydantic import Field

from magone_mcp_core import ConnectorServer

from ._client import (
    CREDENTIAL_HEADERS,
    SCOPE_CREATED,
    SCOPE_READONLY,
    access_token,
    conference_record_name,
    is_meeting_code,
    list_all,
    meet_request,
    participant_name,
    participant_view,
    space_name,
)

SERVER_NAME = "google-meet"
SERVER_VERSION = "0.1.0"

server = ConnectorServer(
    name=SERVER_NAME,
    version=SERVER_VERSION,
    description=(
        "Create Google Meet meetings and read their participants, transcripts and recordings."
    ),
)

READ_GROUP = "read_meetings"
WRITE_GROUP = "create_meetings"
# Ending a call removes everyone from it, so it is granted apart from creating one.
END_GROUP = "end_meetings"

ConferenceRecord = Annotated[
    str,
    Field(
        description=(
            "Conference record of one past or ongoing meeting, 'conferenceRecords/<id>' "
            "or just '<id>'. Get it from meet_list_conference_records."
        ),
        min_length=1,
    ),
]


def _space_view(space: dict[str, Any]) -> dict[str, Any]:
    config = space.get("config") or {}
    out = {
        "name": space.get("name"),
        "meeting_uri": space.get("meetingUri"),
        "meeting_code": space.get("meetingCode"),
        "access_type": config.get("accessType"),
        "entry_point_access": config.get("entryPointAccess"),
    }
    active = space.get("activeConference") or {}
    out["active_conference"] = active.get("conferenceRecord")
    return {k: v for k, v in out.items() if v is not None}


def _record_view(record: dict[str, Any]) -> dict[str, Any]:
    out = {
        "name": record.get("name"),
        "space": record.get("space"),
        "start_time": record.get("startTime"),
        "end_time": record.get("endTime"),
        "expire_time": record.get("expireTime"),
    }
    out["ongoing"] = not record.get("endTime")
    return {k: v for k, v in out.items() if v is not None}


def _artifact_view(item: dict[str, Any], destination_key: str) -> dict[str, Any]:
    destination = item.get(destination_key) or {}
    out = {
        "name": item.get("name"),
        "state": item.get("state"),
        "start_time": item.get("startTime"),
        "end_time": item.get("endTime"),
        "file": destination.get("file") or destination.get("document"),
        "link": destination.get("exportUri"),
    }
    return {k: v for k, v in out.items() if v is not None}


@server.tool(
    name="meet_create_meeting",
    description=(
        "Create a new Google Meet meeting and return its link and meeting code. "
        "Nobody is invited: share the link yourself."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=WRITE_GROUP,
    required_scopes=[SCOPE_CREATED],
)
async def meet_create_meeting(
    credentials: dict,
    access_type: Annotated[
        Literal["DEFAULT", "OPEN", "TRUSTED", "RESTRICTED"],
        Field(
            description=(
                "Who can join without asking: OPEN anyone with the link, TRUSTED people "
                "in the host's organisation and invited people, RESTRICTED invited people "
                "only. DEFAULT keeps the account's own setting. Personal Google accounts "
                "cannot change it; only Google Workspace accounts can."
            )
        ),
    ] = "DEFAULT",
) -> dict[str, Any]:
    """Create one meeting space."""
    token = await access_token(credentials)
    body = {} if access_type == "DEFAULT" else {"config": {"accessType": access_type}}
    space = await meet_request(token, "POST", "spaces", json_body=body)
    return {"meeting": _space_view(space)}


@server.tool(
    name="meet_get_meeting",
    description=(
        "Get a meeting's details: link, meeting code, access settings and the "
        "conference running in it now, if any."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    required_scopes=[SCOPE_READONLY],
)
async def meet_get_meeting(
    credentials: dict,
    meeting: Annotated[
        str,
        Field(
            description=(
                "The meeting: its space name ('spaces/<id>'), meeting code "
                "('abc-mnop-xyz') or link ('https://meet.google.com/abc-mnop-xyz')."
            ),
            min_length=1,
        ),
    ],
) -> dict[str, Any]:
    """Return one meeting space."""
    name = space_name(meeting)
    token = await access_token(credentials)
    space = await meet_request(token, "GET", name)
    return {"meeting": _space_view(space)}


@server.tool(
    name="meet_list_conference_records",
    description=(
        "List past and ongoing conferences (one per time a meeting was used), newest "
        "first, optionally for one meeting only. Each has the id the participant, "
        "transcript and recording tools take."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    required_scopes=[SCOPE_READONLY],
)
async def meet_list_conference_records(
    credentials: dict,
    meeting: Annotated[
        str | None,
        Field(
            description=(
                "Only conferences of this meeting: space name, meeting code or Meet link. "
                "Omit for every meeting the account can see."
            )
        ),
    ] = None,
    limit: Annotated[
        int, Field(description="How many records to return, 1 to 100.", ge=1, le=100)
    ] = 20,
) -> dict[str, Any]:
    """Return conference records."""
    params: dict[str, Any] = {}
    if meeting:
        name = space_name(meeting)
        code = name.removeprefix("spaces/")
        params["filter"] = (
            f'space.meeting_code = "{code}"' if is_meeting_code(code) else f'space.name = "{name}"'
        )
    token = await access_token(credentials)
    records, more = await list_all(
        token, "conferenceRecords", "conferenceRecords", limit=limit, params=params
    )
    return {
        "count": len(records),
        "has_more": more,
        "conference_records": [_record_view(r) for r in records],
    }


@server.tool(
    name="meet_list_participants",
    description=(
        "List the people who joined one conference, with when they first joined and last left."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    required_scopes=[SCOPE_READONLY],
)
async def meet_list_participants(
    credentials: dict,
    conference_record: ConferenceRecord,
    limit: Annotated[
        int, Field(description="How many participants to return, 1 to 250.", ge=1, le=250)
    ] = 100,
) -> dict[str, Any]:
    """Return the participants of one conference."""
    parent = conference_record_name(conference_record)
    token = await access_token(credentials)
    people, more = await list_all(token, f"{parent}/participants", "participants", limit=limit)
    return {
        "conference_record": parent,
        "count": len(people),
        "has_more": more,
        "participants": [participant_view(p) for p in people],
    }


@server.tool(
    name="meet_get_participant",
    description=(
        "Get one participant of a conference and each session they had in it "
        "(a person who rejoined has several)."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    required_scopes=[SCOPE_READONLY],
)
async def meet_get_participant(
    credentials: dict,
    participant: Annotated[
        str,
        Field(
            description=(
                "The participant's full name, 'conferenceRecords/<id>/participants/<id>', "
                "from meet_list_participants."
            ),
            min_length=1,
        ),
    ],
) -> dict[str, Any]:
    """Return one participant with their sessions."""
    name = participant_name(participant)
    token = await access_token(credentials)
    person = await meet_request(token, "GET", name)
    sessions, more = await list_all(
        token, f"{name}/participantSessions", "participantSessions", limit=100
    )
    return {
        "participant": participant_view(person),
        "sessions": [
            {
                k: v
                for k, v in (("start_time", s.get("startTime")), ("end_time", s.get("endTime")))
                if v
            }
            for s in sessions
        ],
        "sessions_has_more": more,
    }


@server.tool(
    name="meet_get_transcripts",
    description=(
        "Get the transcripts of one conference, with the spoken text and who said "
        "it. Empty when transcription was not turned on or the plan does not include it."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    required_scopes=[SCOPE_READONLY],
)
async def meet_get_transcripts(
    credentials: dict,
    conference_record: ConferenceRecord,
    include_text: Annotated[
        bool,
        Field(
            description=(
                "Include the spoken text. False returns only each transcript's Google Docs link."
            )
        ),
    ] = True,
    max_entries: Annotated[
        int,
        Field(description="Most spoken lines to return per transcript, 1 to 2000.", ge=1, le=2000),
    ] = 500,
) -> dict[str, Any]:
    """Return transcripts, with their text."""
    parent = conference_record_name(conference_record)
    token = await access_token(credentials)
    transcripts, _ = await list_all(token, f"{parent}/transcripts", "transcripts", limit=100)
    speakers: dict[str, str] = {}
    if include_text and transcripts:
        people, _ = await list_all(token, f"{parent}/participants", "participants", limit=500)
        speakers = {p.get("name"): participant_view(p).get("display_name") or "" for p in people}

    out = []
    for transcript in transcripts:
        view = _artifact_view(transcript, "docsDestination")
        if include_text:
            entries, more = await list_all(
                token, f"{transcript['name']}/entries", "transcriptEntries", limit=max_entries
            )
            view["entries"] = [
                {
                    "speaker": speakers.get(e.get("participant")) or e.get("participant"),
                    "text": e.get("text"),
                    "start_time": e.get("startTime"),
                }
                for e in entries
            ]
            view["entries_has_more"] = more
        out.append(view)
    return {"conference_record": parent, "count": len(out), "transcripts": out}


@server.tool(
    name="meet_get_recordings",
    description=(
        "Get the recordings of one conference, each with its Google Drive link. "
        "Empty when nobody recorded or the plan does not include recording."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    required_scopes=[SCOPE_READONLY],
)
async def meet_get_recordings(
    credentials: dict, conference_record: ConferenceRecord
) -> dict[str, Any]:
    """Return recordings."""
    parent = conference_record_name(conference_record)
    token = await access_token(credentials)
    recordings, _ = await list_all(token, f"{parent}/recordings", "recordings", limit=100)
    return {
        "conference_record": parent,
        "count": len(recordings),
        "recordings": [_artifact_view(r, "driveDestination") for r in recordings],
    }


@server.tool(
    name="meet_get_meeting_artifacts",
    description=(
        "Get everything one conference produced in one call: its record, "
        "recordings, transcripts and Gemini smart notes, as links (no transcript "
        "text; use meet_get_transcripts for that)."
    ),
    annotations=ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=READ_GROUP,
    required_scopes=[SCOPE_READONLY],
)
async def meet_get_meeting_artifacts(
    credentials: dict, conference_record: ConferenceRecord
) -> dict[str, Any]:
    """Return a conference's record and every artifact it has."""
    parent = conference_record_name(conference_record)
    token = await access_token(credentials)
    record = await meet_request(token, "GET", parent)
    recordings, _ = await list_all(token, f"{parent}/recordings", "recordings", limit=100)
    transcripts, _ = await list_all(token, f"{parent}/transcripts", "transcripts", limit=100)
    out: dict[str, Any] = {
        "conference_record": _record_view(record),
        "recordings": [_artifact_view(r, "driveDestination") for r in recordings],
        "transcripts": [_artifact_view(t, "docsDestination") for t in transcripts],
    }
    # Smart notes need a Gemini add-on, and accounts without one are refused
    # rather than answered with an empty list. That must not fail the rest.
    try:
        notes, _ = await list_all(token, f"{parent}/smartNotes", "smartNotes", limit=100)
        out["smart_notes"] = [_artifact_view(n, "docsDestination") for n in notes]
    except ValueError as exc:
        out["smart_notes"] = []
        out["smart_notes_unavailable"] = str(exc)
    return out


@server.tool(
    name="meet_end_active_conference",
    description=(
        "End the conference running in a meeting now, removing everyone from the "
        "call. The meeting link stays valid for later use."
    ),
    annotations=ToolAnnotations(readOnlyHint=False, destructiveHint=True, openWorldHint=False),
    credential_headers=CREDENTIAL_HEADERS,
    permission_group=END_GROUP,
    required_scopes=[SCOPE_CREATED],
)
async def meet_end_active_conference(
    credentials: dict,
    meeting: Annotated[
        str,
        Field(
            description="The meeting: space name ('spaces/<id>'), meeting code or Meet link.",
            min_length=1,
        ),
    ],
) -> dict[str, Any]:
    """End the active conference in a space.

    Google accepts a meeting code in place of the space id only on
    `spaces.get`, so the space is read first and its own name is what the end
    call uses: a link or code pasted by a person then works here too.
    """
    requested = space_name(meeting)
    token = await access_token(credentials)
    space = await meet_request(token, "GET", requested)
    name = space.get("name") or requested
    if not (space.get("activeConference") or {}).get("conferenceRecord"):
        return {
            "error": f"No conference is running in {name} right now, so there is nothing to end."
        }
    await meet_request(token, "POST", f"{name}:endActiveConference", json_body={})
    return {"ended": True, "meeting": name}
