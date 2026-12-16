import asyncio
from unittest import mock

import pytest
from mopidy.models import Album, Artist, Ref, Track

from mopidy_iris import mixes
from mopidy_iris.core import IrisCore
from mopidy_iris.history import DAY_MS, History, PlaybackTracker

NOW = 1_800_000_000_000
FULL = dict(played_ms=200_000, length_ms=200_000)


def future(value):
    f = mock.Mock()
    f.get.return_value = value
    return f


ALBUM_REFS = [
    Ref.album(uri="local:album:md5:%02d" % i, name="A%d" % i) for i in range(40)
]
RECENT_REFS = [
    Ref.directory(
        uri="local:directory?max-age=2592000&type=track&album=local:album:md5:05",
        name="A5",
    ),
    Ref.directory(
        uri="local:directory?max-age=2592000&type=track&album=local:album:md5:07",
        name="A7",
    ),
]


def album_tracks(uri):
    n = int(uri[-2:])
    return [
        Track(
            uri="local:track:%02d-%d" % (n, i),
            album=Album(uri=uri),
            artists=[Artist(uri="local:artist:%d" % (n % 10), name="X")],
            length=200_000,
        )
        for i in range(3)
    ]


def make_core(history=True, schemes=("local", "file")):
    core = IrisCore()
    core.library_cache = {}
    mopidy_core = mock.Mock()

    def browse(uri):
        if "max-age" in uri:
            return future(RECENT_REFS)
        return future(ALBUM_REFS)

    mopidy_core.library.browse.side_effect = browse
    mopidy_core.library.lookup.side_effect = lambda uris: future(
        {u: album_tracks(u) for u in uris}
    )
    mopidy_core.get_uri_schemes.return_value = future(list(schemes))
    core.core = mopidy_core
    core.history = History(":memory:") if history else None
    core.tracker = PlaybackTracker(core.history) if history else None
    return core


@pytest.fixture(autouse=True)
def fixed_now(monkeypatch):
    monkeypatch.setattr(mixes, "history_now", lambda: NOW)


def rows_by_id(result):
    return {row["id"]: row for row in result["rows"]}


def test_cold_start_rows():
    core = make_core()
    result = core.build_library_mixes(seed="2026-12-16:0")
    rows = rows_by_id(result)
    assert len(rows["random_albums"]["uris"]) == 12
    assert rows["recently_added"]["uris"] == [
        "local:album:md5:05",
        "local:album:md5:07",
    ]
    assert len(rows["never_played"]["uris"]) == 12
    for empty in ("rediscover", "on_repeat", "on_this_day", "forgotten_tracks"):
        assert rows[empty]["uris"] == []
    assert result["history"] == {"enabled": True, "plays": 0, "since": None, "imported": []}
    assert result["seed"] == "2026-12-16:0"


def test_rows_are_stable_per_seed_and_reshuffle():
    core = make_core()
    a = rows_by_id(core.build_library_mixes(seed="d:0"))["random_albums"][
        "uris"
    ]
    b = rows_by_id(core.build_library_mixes(seed="d:0"))["random_albums"][
        "uris"
    ]
    c = rows_by_id(core.build_library_mixes(seed="d:1"))["random_albums"][
        "uris"
    ]
    assert a == b and a != c


def test_album_list_is_cached():
    core = make_core()
    core.build_library_mixes(seed="x")
    core.build_library_mixes(seed="y")
    browsed = [c.args[0] for c in core.core.library.browse.call_args_list]
    assert browsed.count(IrisCore.ALBUMS_URI) == 1


def test_history_rows_fill_in():
    core = make_core()
    h = core.history
    for d in (200, 210, 220):
        h.record(
            "local:track:01-0",
            "local:album:md5:01",
            ["local:artist:1"],
            NOW - d * DAY_MS,
            **FULL,
        )
    for d in (1, 2, 3):
        h.record(
            "local:track:02-0",
            "local:album:md5:02",
            ["local:artist:2"],
            NOW - d * DAY_MS,
            **FULL,
        )
    rows = rows_by_id(core.build_library_mixes(seed="s"))
    assert rows["rediscover"]["uris"] == ["local:album:md5:01"]
    assert rows["forgotten_tracks"]["uris"] == ["local:track:01-0"]
    assert rows["on_repeat"]["uris"] == ["local:track:02-0"]
    assert "local:album:md5:01" not in rows["never_played"]["uris"]


def test_no_local_backend_gives_empty_library_rows():
    core = make_core(schemes=("spotify",))
    rows = rows_by_id(core.build_library_mixes(seed="s"))
    assert rows["random_albums"]["uris"] == []
    assert rows["recently_added"]["uris"] == []
    core.core.library.browse.assert_not_called()


def test_history_disabled():
    core = make_core(history=False)
    result = core.build_library_mixes(seed="s")
    assert result["history"]["enabled"] is False
    assert len(rows_by_id(result)["random_albums"]["uris"]) == 12


def test_library_mix_cold_start_uses_fresh_albums():
    core = make_core()
    result = core.build_library_mix(seed="s", size=20)
    uris = result["uris"]
    assert len(uris) == 20 and len(set(uris)) == 20
    assert all(u.startswith("local:track:") for u in uris)


def test_library_mix_excludes_recent_plays():
    core = make_core()
    core.history.record(
        "local:track:03-0", "local:album:md5:03", [], NOW - DAY_MS, **FULL
    )
    core.history.record(
        "local:track:03-0", "local:album:md5:03", [], NOW - 2 * DAY_MS, **FULL
    )
    uris = core.build_library_mix(seed="s", size=30)["uris"]
    assert "local:track:03-0" not in uris


def test_async_method_uses_callback():
    core = make_core()
    got = {}

    def callback(response, error=False):
        got["response"], got["error"] = response, error

    asyncio.run(core.get_library_mixes(data={"seed": "s"}, callback=callback))
    assert got["error"] is False
    assert {r["id"] for r in got["response"]["rows"]} >= {
        "random_albums",
        "never_played",
    }


def test_async_method_reports_errors():
    core = make_core()
    core.core.library.browse.side_effect = RuntimeError("library gone")
    got = {}
    asyncio.run(
        core.get_library_mixes(
            data={}, callback=lambda r, e=False: got.update(r=r, e=e)
        )
    )
    assert got["r"] is False
    assert "library gone" in got["e"]["description"]


def test_play_history_and_clear():
    core = make_core()
    core.history.record("local:track:a", started_at=NOW, played_ms=1)
    got = core.get_play_history(data={"limit": 5})
    assert got["history"]["plays"] == 1
    assert got["plays"][0]["track_uri"] == "local:track:a"
    core.clear_play_history()
    assert core.history.count() == 0


def test_row_seed_reshuffles_only_that_row():
    core = make_core()
    base = rows_by_id(core.build_library_mixes(seed="d:0"))
    again = rows_by_id(core.build_library_mixes(seed="d:0", row_seeds={"random_albums": 0}))
    assert again["random_albums"]["uris"] == base["random_albums"]["uris"]
    moved = rows_by_id(core.build_library_mixes(seed="d:0", row_seeds={"random_albums": 1}))
    assert moved["random_albums"]["uris"] != base["random_albums"]["uris"]
    assert moved["never_played"]["uris"] == base["never_played"]["uris"]
    moved2 = rows_by_id(core.build_library_mixes(seed="d:0", row_seeds={"never_played": 3}))
    assert moved2["never_played"]["uris"] != base["never_played"]["uris"]
    assert moved2["random_albums"]["uris"] == base["random_albums"]["uris"]


def test_row_seeds_passed_through_api():
    core = make_core()
    got = {}
    asyncio.run(core.get_library_mixes(
        data={"seed": "d:0", "row_seeds": {"random_albums": 2}},
        callback=lambda r, e=False: got.update(r=r),
    ))
    expected = rows_by_id(core.build_library_mixes(seed="d:0", row_seeds={"random_albums": 2}))
    assert rows_by_id(got["r"])["random_albums"]["uris"] == expected["random_albums"]["uris"]


def test_import_api_end_to_end(monkeypatch):
    import time as _time

    from __tests__.test_importer import fake_server, LOCAL

    core = make_core()
    core.import_job = None
    monkeypatch.setattr(core, "_subsonic_fetch", fake_server())
    core.core.library.lookup.side_effect = lambda uris: future(
        {u: [LOCAL[u]] for u in uris if u in LOCAL}
    )

    def search(query, uris, exact):
        found = [t for t in LOCAL.values()
                 if t.name == query["track_name"][0] and t.album.name == query["album"][0]]
        result = mock.Mock(tracks=found)
        return future([result])

    core.core.library.search.side_effect = search
    started = core.start_play_history_import(
        data={"url": "http://nas:4533", "username": "alice", "token": "t", "salt": "s"}
    )
    assert started["import"]["state"] == "running"
    for _ in range(100):
        status = core.get_play_history_import()["import"]
        if status["state"] != "running":
            break
        _time.sleep(0.02)
    assert status["state"] == "done", status
    assert status["matched"] == 3
    summary = core.get_play_history_import()["history"]
    assert summary["imported"][0]["source"] == "subsonic:nas:4533:alice"
    rows = rows_by_id(core.build_library_mixes(seed="s"))
    assert "local:album:md5:thalapathi" in rows["rediscover"]["uris"]
    core.clear_imported_play_history(data={"source": "subsonic:nas:4533:alice"})
    assert core.get_play_history_import()["history"]["imported"] == []


def test_import_refused_when_history_off_or_bad_input():
    core = make_core(history=False)
    core.import_job = None
    got = {}
    core.start_play_history_import(
        data={"url": "http://nas:4533", "username": "u", "token": "t", "salt": "s"},
        callback=lambda r, e=False: got.update(r=r, e=e),
    )
    assert got["r"] is False and "off" in got["e"]["message"]
    core = make_core()
    core.import_job = None
    err = core.start_play_history_import(data={"url": "nas", "username": "u", "token": "t", "salt": "s"})
    assert "http" in err["message"]
