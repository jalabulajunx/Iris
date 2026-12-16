import json
import time
import urllib.parse

import pytest
from mopidy.models import Album, Artist, Track

from mopidy_iris import importer
from mopidy_iris.history import History
from mopidy_iris.importer import (
    ImportError_,
    ImportJob,
    Matcher,
    SubsonicClient,
    local_track_uri,
)

# Local library: media_dir is the parent of the Subsonic music folder
LOCAL = {}


def add_local(path, title, album, artist, length_s, track_no=1):
    uri = local_track_uri("music/" + path)
    LOCAL[uri] = Track(
        uri=uri,
        name=title,
        album=Album(uri="local:album:md5:" + normal(album), name=album),
        artists=[Artist(uri="local:artist:md5:" + normal(artist), name=artist)],
        length=length_s * 1000,
        track_no=track_no,
    )
    return uri


def normal(s):
    return "".join(c for c in s.lower() if c.isalnum())


add_local(
    "Ilaiyaraaja/Thalapathi (1991)/01 Rakkamma.flac",
    "Rakkamma Kaiya Thattu",
    "Thalapathi",
    "Ilaiyaraaja",
    403,
    1,
)
add_local(
    "Ilaiyaraaja/Thalapathi (1991)/02 Sundari.flac",
    "Sundari Kannal",
    "Thalapathi",
    "Ilaiyaraaja",
    380,
    2,
)
add_local(
    "A. R. Rahman/Roja/03 Chinna Chinna Aasai.mp3",
    "Chinna Chinna Aasai",
    "Roja",
    "A. R. Rahman, Minmini",
    292,
    3,
)
add_local(
    "Other/Roja (Hindi)/03 Dil Hai Chhota Sa.mp3",
    "Chinna Chinna Aasai",
    "Roja",
    "Someone Else",
    290,
    3,
)

SONGS = [
    {
        "id": "s1",
        "title": "Rakkamma Kaiya Thattu",
        "album": "Thalapathi",
        "artist": "Ilaiyaraaja",
        "path": "Ilaiyaraaja/Thalapathi (1991)/01 Rakkamma.flac",
        "duration": 403,
        "track": 1,
        "playCount": 12,
        "played": "2025-06-01T20:15:00.123456789Z",
    },
    {
        "id": "s2",
        "title": "Sundari Kannal",
        "album": "Thalapathi",
        "artist": "Ilaiyaraaja",
        "path": "Ilaiyaraaja/Thalapathi (1991)/02 Sundari.flac",
        "duration": 380,
        "track": 2,
        "playCount": 4,
        "played": "2025-05-30T10:00:00-04:00",
    },
    {
        "id": "s3",
        "title": "Chinna Chinna Aasai",
        "album": "Roja",
        "artist": "A. R. Rahman",
        "path": "A. R. Rahman/Roja/03 Chinna Chinna Aasai.mp3",
        "duration": 293,
        "track": 3,
        "playCount": 7,
        "played": "2026-12-15T22:10:50-05:00",
    },
    {
        "id": "s4",
        "title": "Not In Mopidy",
        "album": "Nowhere",
        "artist": "Nobody",
        "path": "Nobody/Nowhere/01.flac",
        "duration": 100,
        "track": 1,
        "playCount": 2,
        "played": "2026-01-01T00:00:00Z",
    },
    {
        "id": "s5",
        "title": "Never played",
        "album": "Roja",
        "artist": "A. R. Rahman",
        "path": "A. R. Rahman/Roja/09.mp3",
        "duration": 200,
        "track": 9,
        "playCount": 0,
    },
]
ALBUMS = [
    {"id": "al1", "name": "Thalapathi", "playCount": 16},
    {"id": "al2", "name": "Roja", "playCount": 7},
    {"id": "al3", "name": "Nowhere", "playCount": 2},
]
ALBUM_SONGS = {"al1": ["s1", "s2"], "al2": ["s3", "s5"], "al3": ["s4"]}


def fake_server(real_paths=True, password_ok=True, calls=None):
    def fetch(url):
        parts = urllib.parse.urlsplit(url)
        method = parts.path.rsplit("/", 1)[-1]
        q = dict(urllib.parse.parse_qsl(parts.query))
        if calls is not None:
            calls.append((method, q))
        assert q["f"] == "json" and q["c"] == "iris" and "p" not in q
        if not password_ok:
            return json.dumps(
                {
                    "subsonic-response": {
                        "status": "failed",
                        "error": {
                            "code": 40,
                            "message": "Wrong username or password",
                        },
                    }
                }
            )
        body = {"status": "ok", "version": "1.16.1"}
        if method == "getAlbumList2":
            offset = int(q.get("offset", 0))
            body["albumList2"] = {
                "album": ALBUMS[offset : offset + int(q["size"])]
            }
        elif method == "getAlbum":
            songs = [dict(s) for s in SONGS if s["id"] in ALBUM_SONGS[q["id"]]]
            if not real_paths:
                for s in songs:
                    s["path"] = "%s/%s/%02d - %s.flac" % (
                        s["artist"],
                        s["album"],
                        s["track"],
                        s["title"],
                    )
            body["album"] = {"id": q["id"], "song": songs}
        return json.dumps({"subsonic-response": body}).encode()

    return fetch


def lookup(uris):
    return {u: [LOCAL[u]] for u in uris if u in LOCAL}


SEARCHES = []


def search(title, album):
    SEARCHES.append((title, album))
    return [
        t for t in LOCAL.values() if t.name == title and t.album.name == album
    ]


@pytest.fixture(autouse=True)
def reset():
    SEARCHES.clear()


def client(fetch, url="http://nas:4533"):
    return SubsonicClient(url, "alice", "tok", "salt", fetch)


def test_parse_played():
    assert importer.parse_played("2026-12-15T22:10:50-05:00") == 1797390650000
    assert (
        importer.parse_played("2025-06-01T20:15:00.123456789Z") == 1748808900123
    )
    assert importer.parse_played("2025-06-01T20:15:00Z") == 1748808900000
    assert importer.parse_played(None) is None
    assert importer.parse_played("yesterday") is None


def test_client_validates_input():
    with pytest.raises(ImportError_):
        SubsonicClient("nas:4533", "u", "t", "s", None)
    with pytest.raises(ImportError_):
        SubsonicClient("http://nas:4533", "", "t", "s", None)
    assert (
        SubsonicClient("http://nas:4533/rest/", "u", "t", "s", None).url
        == "http://nas:4533"
    )


def test_client_reports_server_errors():
    with pytest.raises(ImportError_, match="Wrong username or password"):
        client(fake_server(password_ok=False)).ping()
    with pytest.raises(ImportError_, match="Could not reach"):
        client(lambda url: (_ for _ in ()).throw(OSError("refused"))).ping()
    with pytest.raises(ImportError_, match="Subsonic"):
        client(lambda url: b"<html>login</html>").ping()


def test_fetch_played_songs_skips_unplayed():
    songs = importer.fetch_played_songs(client(fake_server()))
    assert sorted(s["id"] for s in songs) == ["s1", "s2", "s3", "s4"]


def test_fetch_pages_through_album_list(monkeypatch):
    monkeypatch.setattr(importer, "PAGE_SIZE", 2)
    calls = []
    songs = importer.fetch_played_songs(client(fake_server(calls=calls)))
    assert len(songs) == 4
    offsets = [q["offset"] for m, q in calls if m == "getAlbumList2"]
    assert offsets == ["0", "2"]


def test_match_by_real_path_learns_prefix():
    songs = importer.fetch_played_songs(client(fake_server()))
    matcher = Matcher(lookup, search)
    matched, unmatched = matcher.match(songs)
    assert matcher.prefix == "music/"
    assert {s["id"]: t.uri for s, t in matched} == {
        "s1": local_track_uri(
            "music/Ilaiyaraaja/Thalapathi (1991)/01 Rakkamma.flac"
        ),
        "s2": local_track_uri(
            "music/Ilaiyaraaja/Thalapathi (1991)/02 Sundari.flac"
        ),
        "s3": local_track_uri(
            "music/A. R. Rahman/Roja/03 Chinna Chinna Aasai.mp3"
        ),
    }
    assert [s["id"] for s in unmatched] == ["s4"]


def test_match_by_tags_when_paths_are_made_up():
    songs = importer.fetch_played_songs(client(fake_server(real_paths=False)))
    matcher = Matcher(lookup, search)
    matched, unmatched = matcher.match(songs)
    assert matcher.prefix is None
    ids = {s["id"]: t.uri for s, t in matched}
    # The Roja song exists twice locally with the same title/album: the artist decides
    assert ids["s3"] == local_track_uri(
        "music/A. R. Rahman/Roja/03 Chinna Chinna Aasai.mp3"
    )
    assert set(ids) == {"s1", "s2", "s3"}
    assert [s["id"] for s in unmatched] == ["s4"]


def test_match_rejects_wrong_length():
    song = dict(SONGS[0], path=None, duration=200)
    matched, unmatched = Matcher(lookup, search).match([song])
    assert matched == [] and len(unmatched) == 1


def test_job_imports_into_history():
    history = History(":memory:")
    job = ImportJob()
    c = client(fake_server())
    source = importer.source_name(c.url, "alice")
    assert source == "subsonic:nas:4533:alice"
    job.start(c, Matcher(lookup, search), history, source)
    for _ in range(100):
        if job.status()["state"] != "running":
            break
        time.sleep(0.02)
    status = job.status()
    assert status["state"] == "done", status
    assert status["matched"] == 3 and status["unmatched"] == 1
    assert status["plays"] == 23
    assert status["unmatched_examples"] == ["Nobody - Not In Mopidy (Nowhere)"]
    sources = history.imported_sources()
    assert sources[0]["source"] == source and sources[0]["tracks"] == 3
    album = history.stats("album")["local:album:md5:thalapathi"]
    assert album.completed == 16
    assert album.last_completed == 1748808900123


def test_job_reports_login_error():
    job = ImportJob()
    job.start(
        client(fake_server(password_ok=False)),
        Matcher(lookup, search),
        History(":memory:"),
        "s",
    )
    for _ in range(100):
        if job.status()["state"] != "running":
            break
        time.sleep(0.02)
    assert job.status()["state"] == "error"
    assert "Wrong username or password" in job.status()["message"]


def test_title_only_fallback_when_album_tag_differs():
    song = dict(SONGS[0], album="Thalapathi (Original Soundtrack)", path=None)
    matched, _ = Matcher(lookup, search_title_only).match([song])
    assert matched and matched[0][1].name == "Rakkamma Kaiya Thattu"


def test_placeholder_album_and_artist():
    song = dict(
        SONGS[0], album="[Unknown Album]", artist="[Unknown Artist]", path=None
    )
    matched, _ = Matcher(lookup, search_title_only).match([song])
    assert matched and matched[0][1].name == "Rakkamma Kaiya Thattu"


def test_title_only_needs_one_clear_choice():
    # two local "Chinna Chinna Aasai" on different albums, wrong album and no artist help
    song = dict(
        SONGS[2], album="Something Else", artist="", path=None, duration=None
    )
    matched, unmatched = Matcher(lookup, search_title_only).match([song])
    assert matched == [] and unmatched


def search_title_only(title, album):
    return [
        t
        for t in LOCAL.values()
        if t.name == title and (album is None or t.album.name == album)
    ]
