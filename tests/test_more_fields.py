"""Fields added in 2.1: ids, album/track/artist/playlist details, public-API genres."""

from __future__ import annotations

import asyncio

import pytest

from mcp_deezer import catalog, public_api
from mcp_deezer.errors import ToolError
from tests.fakes import FakeClient, album_payload, connection, playlist_payload, track_payload

PUBLIC_ALBUM = {
    "id": 302127,
    "title": "Discovery",
    "upc": "724384960650",
    "record_type": "album",
    "genre_id": 113,
    "genres": {"data": [{"id": 113, "name": "Dance"}, {"id": 106, "name": "Electro"}]},
}


def call(tool: str, client: FakeClient, **args) -> dict:
    return asyncio.run(catalog.REGISTRY[tool].handler(client, args))


def public(monkeypatch, answers: dict[str, dict]) -> list[str]:
    seen: list[str] = []

    async def fake_fetch(path):
        seen.append(path)
        if path not in answers:
            raise ToolError("no data")
        return answers[path]

    monkeypatch.setattr(public_api, "fetch", fake_fetch)
    return seen


def test_track_detail_carries_ids_credits_and_bpm(monkeypatch):
    seen = public(monkeypatch, {"track/3135556": {"bpm": 123.4}})
    payload = track_payload() | {
        "disk_info": {"disk_number": 1, "track_number": 1},
        "gain": -9.5,
        "is_atmos": True,
        "is_banned_from_recommendation": True,
        "album": {
            "id": "302127",
            "display_title": "Discovery",
            "cover": {"urls": ["https://c/1.jpg"]},
        },
    }
    result = call(
        "get_track", FakeClient({"get_track": payload}), track_id="3135556", include_images=True
    )

    assert result["artist_id"] == "27"
    assert result["album_id"] == "302127"
    assert result["contributors"] == [
        {"id": "27", "name": "Daft Punk", "roles": ["MAIN"]},
        {"id": "28", "name": "Romanthony", "roles": ["FEATURED"]},
    ]
    assert result["disk_number"] == 1 and result["track_number"] == 1
    assert result["gain"] == -9.5
    assert result["atmos"] is True
    assert result["banned_from_recommendations"] is True
    assert result["image_url"] == "https://c/1.jpg"
    assert result["bpm"] == 123.4
    assert seen == ["track/3135556"]


def test_unknown_bpm_is_omitted_and_public_failure_is_harmless(monkeypatch):
    public(monkeypatch, {"track/3135556": {"bpm": 0}})
    result = call("get_track", FakeClient({"get_track": track_payload()}), track_id="3135556")
    assert "bpm" not in result

    public(monkeypatch, {})
    result = call("get_track", FakeClient({"get_track": track_payload()}), track_id="3135556")
    assert result["id"] == "3135556" and "bpm" not in result


def test_album_has_details_and_public_genres(monkeypatch):
    public(monkeypatch, {"album/302127": PUBLIC_ALBUM})
    payload = album_payload() | {
        "type_": "ALBUM",
        "label": "Parlophone",
        "copyright": "(P) 2001 Daft Life",
        "fans_count": 900,
        "is_explicit": False,
        "duration": 3660,
        "discs_count": 1,
        "subtypes": {
            "is_studio": True,
            "is_live": False,
            "is_compilation": True,
            "is_karaoke": False,
        },
        "cover": {"urls": ["https://c/a.jpg"]},
        "tracks": connection([track_payload()]),
    }
    result = call("get_album", FakeClient({"get_album": payload}), album_id="302127")
    assert "image_url" not in result  # images are opt-in
    result = call(
        "get_album", FakeClient({"get_album": payload}), album_id="302127", include_images=True
    )

    assert result["genres"] == ["Dance", "Electro"]
    assert result["genre_id"] == 113
    assert result["upc"] == "724384960650"
    assert result["record_type"] == "album"
    assert result["artist_id"] == "27"
    assert result["type"] == "ALBUM"
    assert result["label"] == "Parlophone"
    assert result["copyright"] == "(P) 2001 Daft Life"
    assert result["fans"] == 900
    assert result["duration"] == 3660 and result["discs_count"] == 1
    assert result["subtypes"] == ["compilation"]
    assert result["image_url"] == "https://c/a.jpg"
    assert "explicit" not in result
    assert result["tracks"]["items"][0]["album_id"] == "302127"


def test_artist_links_and_picture():
    payload = {
        "id": "27",
        "name": "Daft Punk",
        "fans_count": 1,
        "picture": {"urls": ["https://p/27.jpg"]},
        "social": {"website": "https://daftpunk.com", "twitter": None, "instagram": "daftpunk"},
    }
    result = call(
        "get_artist",
        FakeClient({"get_artist": payload}),
        artist_id="27",
        include_top_tracks=False,
        include_albums=False,
        include_images=True,
    )
    assert result["image_url"] == "https://p/27.jpg"
    assert result["links"] == {"website": "https://daftpunk.com", "instagram": "daftpunk"}


def test_playlist_owner_id_dates_and_fans():
    payload = playlist_payload() | {
        "last_modification_date": "2026-12-01T10:00:00Z",
        "fans_count": 3,
        "picture": {"urls": ["https://p/pl.jpg"]},
        "tracks": connection([]),
    }
    client = FakeClient({"get_playlist": payload})
    result = call("get_playlist", client, playlist_id="908622995")
    assert "image_url" not in result
    result = call("get_playlist", client, playlist_id="908622995", include_images=True)
    assert result["owner_id"] == "1"
    assert result["last_modified"] == "2026-12-01T10:00:00Z"
    assert result["fans"] == 3
    assert result["image_url"] == "https://p/pl.jpg"


def test_album_genres_batch_dedupes_and_reports_missing(monkeypatch):
    seen = public(monkeypatch, {"album/302127": PUBLIC_ALBUM})
    result = call("get_album_genres", FakeClient(), album_ids=["302127", "999", "302127"])

    assert result["count"] == 1
    assert result["items"][0] == {
        "album_id": "302127",
        "title": "Discovery",
        "genre_id": 113,
        "genres": ["Dance", "Electro"],
        "upc": "724384960650",
        "record_type": "album",
    }
    assert result["missing"] == ["999"]
    assert sorted(seen) == ["album/302127", "album/999"]


def test_album_extras_ignore_empty_values():
    assert public_api.album_extras({"genre_id": -1, "genres": {"data": []}}) == {}
    assert public_api.track_extras({"bpm": None}) == {}


class _Response:
    def __init__(self, status, body):
        self.status, self.body = status, body

    async def __aenter__(self):
        return self

    async def __aexit__(self, *exc):
        return False

    async def json(self, content_type=None):
        return self.body


class _Session:
    def __init__(self, answers):
        self.answers, self.urls = list(answers), []

    def get(self, url):
        self.urls.append(url)
        return _Response(*self.answers.pop(0))


@pytest.fixture
def real_fetch(monkeypatch):
    monkeypatch.undo()  # drop the autouse offline stub for these tests
    monkeypatch.setattr(public_api, "MIN_INTERVAL", 0)
    monkeypatch.setattr(public_api, "_cache", {})

    async def no_sleep(_seconds):
        return None

    monkeypatch.setattr(public_api.asyncio, "sleep", no_sleep)
    return monkeypatch


def test_fetch_retries_quota_errors_then_caches(real_fetch):
    session = _Session(
        [(200, {"error": {"code": 4, "message": "Quota limit exceeded"}}), (200, PUBLIC_ALBUM)]
    )
    real_fetch.setattr(public_api, "_get_session", lambda: session)

    async def twice():
        return await public_api.fetch("album/302127"), await public_api.fetch("album/302127")

    first, second = asyncio.run(twice())
    assert first == second == PUBLIC_ALBUM
    assert session.urls == ["https://api.deezer.com/album/302127"] * 2  # the retry, then cached


def test_fetch_raises_on_not_found(real_fetch):
    session = _Session([(200, {"error": {"code": 800, "message": "no data"}})])
    real_fetch.setattr(public_api, "_get_session", lambda: session)
    with pytest.raises(ToolError, match="no data"):
        asyncio.run(public_api.fetch("album/1"))


@pytest.mark.parametrize(
    ("module", "model", "fields"),
    [
        ("fragments", "TrackFields", ["disk_info", "gain", "is_banned_from_recommendation"]),
        ("get_track", "GetTrackTrack", ["is_atmos", "release_date", "contributors"]),
        (
            "fragments",
            "AlbumFields",
            ["type_", "label", "copyright", "fans_count", "subtypes", "cover", "is_explicit"],
        ),
        ("get_album", "GetAlbumAlbum", ["duration", "discs_count"]),
        ("fragments", "ArtistFields", ["picture", "is_banned_from_recommendation"]),
        ("get_artist", "GetArtistArtist", ["social"]),
        ("fragments", "PlaylistFields", ["last_modification_date", "fans_count", "picture"]),
    ],
)
def test_new_fields_exist_on_the_client_models(module, model, fields):
    import importlib

    cls = getattr(importlib.import_module(f"deezer_python_gql.generated.{module}"), model)
    for field in fields:
        assert field in cls.model_fields, f"{model}.{field} is gone from deezer-python-gql"


def test_favorite_tracks_get_album_genres_once_per_album(monkeypatch):
    seen = public(monkeypatch, {"album/302127": PUBLIC_ALBUM})
    orphan = track_payload("9", "Ghost sYMbOL")
    del orphan["album"]
    tracks = [track_payload(), track_payload("3135557", "Aerodynamic"), orphan]
    client = FakeClient({"get_favorite_tracks": {"user_favorites": {"tracks": connection(tracks)}}})

    items = call("get_favorites", client, kind="track", include_genres=True)["items"]

    assert seen == ["album/302127"]
    assert [i["genres"] for i in items] == [["Dance", "Electro"], ["Dance", "Electro"], []]
    assert items[0]["genre_id"] == 113 and "genre_id" not in items[2]


def test_favorites_skip_genres_by_default(monkeypatch):
    seen = public(monkeypatch, {})
    client = FakeClient(
        {"get_favorite_tracks": {"user_favorites": {"tracks": connection([track_payload()])}}}
    )

    items = call("get_favorites", client, kind="track")["items"]

    assert seen == [] and "genres" not in items[0]
