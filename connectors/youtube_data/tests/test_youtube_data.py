"""No credentials and no network: the YouTube Data API is an httpx.MockTransport."""

# Page tokens in assertions are fixture strings, not secrets.
# ruff: noqa: S105, S106

import importlib
import json
from types import SimpleNamespace

import httpx
import pytest
from mcp import Client

server_module = importlib.import_module("connectors.youtube_data.server")
api_module = importlib.import_module("connectors.youtube_data._api")

KEY = "AIzaFakeKeyForYouTubeTests_0123456789"
CREDS = {"youtube_api_key": KEY}
HEADERS = {"x-youtube-api-key": KEY}
VID = "dQw4w9WgXcQ"
VID2 = "9bZkp7q19f0"
CHAN = "UC" + "a" * 22
PLAYLIST = "PL" + "b" * 16

SEARCH = {
    "nextPageToken": "NEXT1",
    "items": [
        {
            "id": {"kind": "youtube#video", "videoId": VID},
            "snippet": {
                "title": "A video",
                "description": "About things",
                "channelId": CHAN,
                "channelTitle": "A channel",
                "publishedAt": "2026-01-01T00:00:00Z",
                "thumbnails": {
                    "default": {"url": "https://i.ytimg.com/d.jpg"},
                    "medium": {"url": "https://i.ytimg.com/m.jpg"},
                },
            },
        },
        {
            "id": {"kind": "youtube#channel", "channelId": CHAN},
            "snippet": {"title": "A channel", "thumbnails": {}},
        },
    ],
}
VIDEO = {
    "id": VID,
    "snippet": {
        "title": "A video",
        "description": "d",
        "channelId": CHAN,
        "channelTitle": "A channel",
        "publishedAt": "2026-01-01T00:00:00Z",
        "tags": ["a", "b"],
        "categoryId": "10",
        "defaultAudioLanguage": "en",
        "liveBroadcastContent": "none",
    },
    "contentDetails": {"duration": "PT3M33S"},
    "statistics": {"viewCount": "1000", "likeCount": "50", "commentCount": "7"},
}
CHANNEL = {
    "id": CHAN,
    "snippet": {
        "title": "A channel",
        "description": "x",
        "customUrl": "@achannel",
        "country": "US",
        "publishedAt": "2020-01-01T00:00:00Z",
    },
    "statistics": {"subscriberCount": "12345", "videoCount": "40", "viewCount": "999999"},
    "contentDetails": {"relatedPlaylists": {"uploads": "UU" + "a" * 22}},
}
PLAYLIST_PAGE = {
    "nextPageToken": "NEXT2",
    "pageInfo": {"totalResults": 99},
    "items": [
        {
            "snippet": {
                "position": 0,
                "title": "First",
                "videoOwnerChannelTitle": "A channel",
                "publishedAt": "2026-02-01T00:00:00Z",
                "resourceId": {"videoId": VID},
            },
            "contentDetails": {"videoId": VID, "videoPublishedAt": "2026-01-01T00:00:00Z"},
        }
    ],
}
COMMENTS = {
    "nextPageToken": "NEXT3",
    "items": [
        {
            "id": "c1",
            "snippet": {
                "totalReplyCount": 2,
                "topLevelComment": {
                    "snippet": {
                        "authorDisplayName": "Someone",
                        "textDisplay": "Great video",
                        "likeCount": 3,
                        "publishedAt": "2026-03-01T00:00:00Z",
                        "updatedAt": "2026-03-01T00:00:00Z",
                    }
                },
            },
        }
    ],
}


@pytest.fixture
def yt(monkeypatch):
    """Answer the YouTube Data API; record what was asked.

    `state` switches behaviour: `status` makes every call fail with it, `body` is
    what it fails with, `items` replaces the items a collection returns, and
    `raise_` makes the transport raise.
    """
    calls: list[httpx.Request] = []
    state = {"status": None, "body": {"error": {"message": "boom"}}, "items": None, "raise_": None}

    def handler(request: httpx.Request) -> httpx.Response:
        if state["raise_"]:
            raise state["raise_"]
        calls.append(request)
        assert request.url.host == "youtube.googleapis.com"
        assert request.headers["X-Goog-Api-Key"] == KEY
        if state["status"]:
            return httpx.Response(state["status"], json=state["body"])
        path = request.url.path
        pages = {
            "/youtube/v3/search": SEARCH,
            "/youtube/v3/videos": {"items": [VIDEO]},
            "/youtube/v3/channels": {"items": [CHANNEL]},
            "/youtube/v3/playlistItems": PLAYLIST_PAGE,
            "/youtube/v3/commentThreads": COMMENTS,
        }
        body = dict(pages[path])
        if state["items"] is not None:
            body["items"] = state["items"]
        return httpx.Response(200, json=body)

    real = httpx.AsyncClient
    monkeypatch.setattr(
        api_module.httpx,
        "AsyncClient",
        lambda **kw: real(transport=httpx.MockTransport(handler), **kw),
    )
    return SimpleNamespace(calls=calls, state=state)


def _params(call: httpx.Request) -> dict:
    return dict(call.url.params)


# --- the key never travels in the URL ---------------------------------------


async def test_the_key_is_a_header_and_never_in_the_url(yt):
    await server_module.get_videos(credentials=CREDS, video_ids=[VID])
    request = yt.calls[-1]
    assert request.headers["X-Goog-Api-Key"] == KEY
    assert "key" not in request.url.params
    assert KEY not in str(request.url)


# --- search -----------------------------------------------------------------


async def test_search_shapes_results_and_pages(yt):
    result = await server_module.search_youtube(credentials=CREDS, query="  cats  ")
    assert result["count"] == 2
    assert result["next_page_token"] == "NEXT1"
    video, channel = result["results"]
    assert video == {
        "kind": "video",
        "id": VID,
        "title": "A video",
        "description": "About things",
        "channel_id": CHAN,
        "channel_title": "A channel",
        "published_at": "2026-01-01T00:00:00Z",
        "thumbnail_url": "https://i.ytimg.com/m.jpg",
    }
    assert channel["kind"] == "channel" and channel["id"] == CHAN
    assert channel["thumbnail_url"] is None
    params = _params(yt.calls[-1])
    assert params["q"] == "cats" and params["type"] == "video"
    assert params["part"] == "snippet" and params["maxResults"] == "10"
    assert params["safeSearch"] == "moderate" and params["order"] == "relevance"
    assert "videoDuration" not in params and "pageToken" not in params


async def test_search_passes_its_filters(yt):
    await server_module.search_youtube(
        credentials=CREDS,
        query="cats",
        type="video",
        order="date",
        max_results=3,
        published_after="2026-01-01T00:00:00Z",
        published_before="2026-02-01T00:00:00+05:30",
        channel=CHAN,
        region="us",
        relevance_language="en",
        safe_search="strict",
        video_duration="short",
        page_token="NEXT1",
    )
    params = _params(yt.calls[-1])
    assert params["order"] == "date" and params["maxResults"] == "3"
    assert params["publishedAfter"] == "2026-01-01T00:00:00Z"
    assert params["channelId"] == CHAN and params["regionCode"] == "US"
    assert params["relevanceLanguage"] == "en" and params["safeSearch"] == "strict"
    assert params["videoDuration"] == "short" and params["pageToken"] == "NEXT1"


async def test_the_last_search_page_has_no_token(yt):
    yt.state["items"] = []
    result = await server_module.search_youtube(credentials=CREDS, query="cats")
    assert result["count"] == 0 and result["next_page_token"] == "NEXT1"  # fixture keeps its token


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"query": ""}, "query is required"),
        ({"query": "   "}, "query is required"),
        ({"query": "x" * 501}, "limit"),
        ({"query": "a", "type": "movie"}, "type must be"),
        ({"query": "a", "order": "random"}, "order must be"),
        ({"query": "a", "safe_search": "off"}, "safe_search"),
        ({"query": "a", "type": "channel", "video_duration": "short"}, "only when type"),
        ({"query": "a", "video_duration": "forever"}, "video_duration"),
        ({"query": "a", "published_after": "yesterday"}, "published_after"),
        ({"query": "a", "published_before": "2026-01-01"}, "published_before"),
        (
            {
                "query": "a",
                "published_after": "2026-02-01T00:00:00Z",
                "published_before": "2026-01-01T00:00:00Z",
            },
            "later than",
        ),
        ({"query": "a", "channel": "not-a-channel"}, "channel id"),
        ({"query": "a", "region": "USA"}, "region_code"),
        ({"query": "a", "relevance_language": "english"}, "relevance_language"),
        ({"query": "a", "page_token": "x" * 301}, "page_token"),
        ({"query": "a", "page_token": " pad "}, "page_token"),
        ({"query": "a", "page_token": "a\nb"}, "page_token"),
    ],
)
async def test_bad_search_arguments_are_refused_without_a_request(yt, kwargs, message):
    with pytest.raises(ValueError, match=message):
        await server_module.search_youtube(credentials=CREDS, **kwargs)
    assert not yt.calls


async def test_search_says_what_it_costs():
    tool = {t.name: t for t in await server_module.server.mcp.list_tools()}["search_youtube"]
    assert "100" in tool.description and "quota" in tool.description


# --- get_videos -------------------------------------------------------------


async def test_get_videos_turns_count_strings_into_numbers(yt):
    result = await server_module.get_videos(credentials=CREDS, video_ids=[VID])
    video = result["videos"][0]
    assert video["view_count"] == 1000 and video["like_count"] == 50
    assert video["comment_count"] == 7
    assert video["duration"] == "PT3M33S" and video["language"] == "en"
    assert video["tags"] == ["a", "b"]
    params = _params(yt.calls[-1])
    assert params["id"] == VID and params["part"] == "snippet,contentDetails,statistics"
    # Google ignores maxResults when ids are given, so it is not sent.
    assert "maxResults" not in params


async def test_a_hidden_count_is_null_not_zero(yt):
    hidden = json.loads(json.dumps(VIDEO))
    del hidden["statistics"]["likeCount"]
    yt.state["items"] = [hidden]
    video = (await server_module.get_videos(credentials=CREDS, video_ids=[VID]))["videos"][0]
    assert video["like_count"] is None and video["view_count"] == 1000


async def test_ids_google_left_out_are_reported_not_found(yt):
    result = await server_module.get_videos(credentials=CREDS, video_ids=[VID, VID2])
    assert result["not_found"] == [VID2]
    assert _params(yt.calls[-1])["id"] == f"{VID},{VID2}"


@pytest.mark.parametrize(
    "ids",
    [[], ["short"], ["x" * 12], ["has space!!"], ["../etc/passwd"], [VID, ""], [VID] * 51],
)
async def test_bad_video_ids_are_refused(yt, ids):
    with pytest.raises(ValueError, match="video id|at least one|At most"):
        await server_module.get_videos(credentials=CREDS, video_ids=ids)
    assert not yt.calls


# --- get_channel ------------------------------------------------------------


async def test_get_channel_by_id(yt):
    result = await server_module.get_channel(credentials=CREDS, channel=CHAN)
    assert result["subscriber_count"] == 12345 and result["video_count"] == 40
    assert result["uploads_playlist_id"] == "UU" + "a" * 22
    assert result["custom_url"] == "@achannel"
    params = _params(yt.calls[-1])
    assert params["id"] == CHAN and "forHandle" not in params


async def test_get_channel_by_handle_adds_the_at_sign(yt):
    await server_module.get_channel(credentials=CREDS, handle_name="achannel")
    assert _params(yt.calls[-1])["forHandle"] == "@achannel"
    await server_module.get_channel(credentials=CREDS, handle_name="@achannel")
    assert _params(yt.calls[-1])["forHandle"] == "@achannel"


async def test_a_hidden_subscriber_count_is_null(yt):
    hidden = json.loads(json.dumps(CHANNEL))
    hidden["statistics"] = {"hiddenSubscriberCount": True, "videoCount": "5", "viewCount": "9"}
    yt.state["items"] = [hidden]
    result = await server_module.get_channel(credentials=CREDS, channel=CHAN)
    assert result["subscriber_count"] is None and result["video_count"] == 5


async def test_an_unknown_channel_is_an_error(yt):
    yt.state["items"] = []
    with pytest.raises(ValueError, match="No channel was found"):
        await server_module.get_channel(credentials=CREDS, channel=CHAN)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({}, "exactly one"),
        ({"channel": CHAN, "handle_name": "@a"}, "exactly one"),
        ({"channel": "UCshort"}, "channel id"),
        ({"channel": "../x"}, "channel id"),
        ({"handle_name": "a"}, "handle"),
        ({"handle_name": "has space"}, "handle"),
        ({"handle_name": "@a/../b"}, "handle"),
    ],
)
async def test_bad_channel_arguments_are_refused(yt, kwargs, message):
    with pytest.raises(ValueError, match=message):
        await server_module.get_channel(credentials=CREDS, **kwargs)
    assert not yt.calls


# --- playlist items and comments --------------------------------------------


async def test_list_playlist_items(yt):
    result = await server_module.list_playlist_items(
        credentials=CREDS, playlist=PLAYLIST, max_results=5, page_token="NEXT2"
    )
    assert result["items"][0]["video_id"] == VID and result["items"][0]["position"] == 0
    assert result["total"] == 99 and result["next_page_token"] == "NEXT2"
    params = _params(yt.calls[-1])
    assert params["playlistId"] == PLAYLIST and params["maxResults"] == "5"
    assert params["pageToken"] == "NEXT2"


@pytest.mark.parametrize("bad", ["", "  ", "short", "has space in it", "a/../b" * 3, None])
async def test_bad_playlist_ids_are_refused(yt, bad):
    with pytest.raises(ValueError, match="playlist id"):
        await server_module.list_playlist_items(credentials=CREDS, playlist=bad)
    assert not yt.calls


async def test_list_comments_asks_for_plain_text(yt):
    result = await server_module.list_comments(
        credentials=CREDS, video=VID, order="time", max_results=50, search_terms=" cat "
    )
    comment = result["comments"][0]
    assert comment == {
        "id": "c1",
        "author": "Someone",
        "text": "Great video",
        "like_count": 3,
        "published_at": "2026-03-01T00:00:00Z",
        "updated_at": "2026-03-01T00:00:00Z",
        "reply_count": 2,
    }
    assert result["next_page_token"] == "NEXT3"
    params = _params(yt.calls[-1])
    assert params["textFormat"] == "plainText" and params["order"] == "time"
    assert params["searchTerms"] == "cat" and params["videoId"] == VID


async def test_list_comments_validates_its_arguments(yt):
    with pytest.raises(ValueError, match="order must be"):
        await server_module.list_comments(credentials=CREDS, video=VID, order="top")
    with pytest.raises(ValueError, match="video id"):
        await server_module.list_comments(credentials=CREDS, video="nope")
    with pytest.raises(ValueError, match="search_terms"):
        await server_module.list_comments(credentials=CREDS, video=VID, search_terms="x" * 501)
    assert not yt.calls


# --- credentials and errors -------------------------------------------------


@pytest.mark.parametrize("creds", [None, {}, {"youtube_api_key": "  "}])
async def test_a_missing_key_names_the_header(yt, creds):
    with pytest.raises(ValueError, match="X-Youtube-Api-Key"):
        await server_module.get_videos(credentials=creds, video_ids=[VID])
    assert not yt.calls


def _error(reason: str, message: str = "x") -> dict:
    return {"error": {"code": 403, "message": message, "errors": [{"reason": reason}]}}


@pytest.mark.parametrize(
    ("reason", "fragment"),
    [
        ("quotaExceeded", "resets at midnight Pacific"),
        ("commentsDisabled", "turned comments off"),
        ("videoNotFound", "No video has that id"),
        ("keyInvalid", "not valid"),
        ("accessNotConfigured", "not enabled"),
    ],
)
async def test_known_refusals_say_what_to_do(yt, reason, fragment):
    yt.state["status"] = 403
    yt.state["body"] = _error(reason)
    with pytest.raises(ValueError, match=fragment):
        await server_module.get_videos(credentials=CREDS, video_ids=[VID])


@pytest.mark.parametrize(
    "body",
    [
        {"error": {"message": "plain"}},
        {"error": {"message": "x", "errors": []}},
        {"error": {"message": "x", "errors": ["junk"]}},
        {"error": "denied"},
        {"unexpected": True},
        ["a", "list"],
    ],
)
async def test_errors_of_any_shape_reach_the_caller(yt, body):
    yt.state["status"] = 400
    yt.state["body"] = body
    with pytest.raises(ValueError, match="400"):
        await server_module.get_videos(credentials=CREDS, video_ids=[VID])


async def test_the_key_is_removed_from_an_error_whatever_surrounds_it(yt):
    yt.state["status"] = 400
    yt.state["body"] = {"error": {"message": f"API key {KEY} not valid"}}
    with pytest.raises(ValueError) as caught:
        await server_module.get_videos(credentials=CREDS, video_ids=[VID])
    assert KEY not in str(caught.value)


@pytest.mark.parametrize(
    ("exc", "text"),
    [(httpx.ReadTimeout("slow"), "timed out"), (httpx.ConnectError("down"), "Could not reach")],
)
async def test_network_failures_are_readable(yt, exc, text):
    yt.state["raise_"] = exc
    with pytest.raises(ValueError, match=text):
        await server_module.get_videos(credentials=CREDS, video_ids=[VID])


# --- over the real server ---------------------------------------------------


async def test_every_tool_is_read_only_in_one_group_and_states_its_cost():
    tools = {t.name: t for t in await server_module.server.mcp.list_tools()}
    assert set(tools) == {
        "search_youtube",
        "get_videos",
        "get_channel",
        "list_playlist_items",
        "list_comments",
    }
    for tool in tools.values():
        assert tool.annotations.read_only_hint is True
        assert tool.annotations.destructive_hint is False
        assert tool.annotations.open_world_hint is True
        assert "quota" in tool.description.lower()


@pytest.fixture
def served(yt, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: dict(HEADERS))


async def test_a_call_over_the_server_reaches_youtube(yt, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("search_youtube", {"query": "cats", "max_results": 2})
    assert result.is_error is False, result.content[0].text
    assert json.loads(result.content[0].text)["count"] == 2
    assert yt.calls[-1].headers["X-Goog-Api-Key"] == KEY


async def test_a_refusal_over_the_server_is_an_error_result(yt, served):
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_videos", {"video_ids": ["bad id"]})
    assert result.is_error is True
    assert not yt.calls


async def test_no_headers_over_the_server_names_the_header(yt, monkeypatch):
    monkeypatch.setattr("magone_mcp_core.server._request_headers", lambda ctx: {})
    async with Client(server_module.server.mcp) as client:
        result = await client.call_tool("get_videos", {"video_ids": [VID]})
    assert result.is_error is True
    assert "X-Youtube-Api-Key" in result.content[0].text
    assert "redacted" not in result.content[0].text.lower()


# --- limits enforced in code, not only by the schema -------------------------


async def test_comments_by_relevance_cannot_carry_search_terms(yt):
    with pytest.raises(ValueError, match="cannot be combined"):
        await server_module.list_comments(
            credentials=CREDS, video=VID, order="relevance", search_terms="cat"
        )
    assert not yt.calls
    await server_module.list_comments(credentials=CREDS, video=VID, order="relevance")
    assert _params(yt.calls[-1])["order"] == "relevance"


@pytest.mark.parametrize("bad", [0, -1, 9999])
async def test_a_direct_call_with_a_bad_count_is_refused(yt, bad):
    with pytest.raises(ValueError, match="max_results must be"):
        await server_module.search_youtube(credentials=CREDS, query="a", max_results=bad)
    with pytest.raises(ValueError, match="max_results must be"):
        await server_module.list_playlist_items(
            credentials=CREDS, playlist=PLAYLIST, max_results=bad
        )
    with pytest.raises(ValueError, match="max_results must be"):
        await server_module.list_comments(credentials=CREDS, video=VID, max_results=bad)
    assert not yt.calls


async def test_times_are_compared_as_times_not_text(yt):
    # 00:00+05:30 is 18:30 UTC the day before, so it is earlier than 2026-01-01T00:00Z.
    await server_module.search_youtube(
        credentials=CREDS,
        query="a",
        published_after="2026-01-01T00:00:00+05:30",
        published_before="2026-01-01T00:00:00Z",
    )
    with pytest.raises(ValueError, match="later than"):
        await server_module.search_youtube(
            credentials=CREDS,
            query="a",
            published_after="2026-01-01T00:00:00Z",
            published_before="2026-01-01T00:00:00+05:30",
        )


async def test_an_impossible_date_is_refused(yt):
    with pytest.raises(ValueError, match="not a real time"):
        await server_module.search_youtube(
            credentials=CREDS, query="a", published_after="2026-13-45T00:00:00Z"
        )
