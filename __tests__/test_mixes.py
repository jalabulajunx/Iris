from datetime import datetime, timezone

import pytest

from mopidy_iris import mixes
from mopidy_iris.history import DAY_MS, History, is_completed

NOW = int(datetime(2026, 12, 16, 12, tzinfo=timezone.utc).timestamp() * 1000)
FULL = dict(played_ms=200_000, length_ms=200_000)
SKIP = dict(played_ms=5_000, length_ms=200_000)


@pytest.fixture
def db():
    h = History(":memory:")
    yield h
    h.close()


def play(db, track, album=None, days_ago=0, artists=None, **kw):
    kw = kw or FULL
    db.record(track, album, artists or [], NOW - int(days_ago * DAY_MS), **kw)


def album_stats(db):
    return db.stats("album", now=NOW)


def track_stats(db):
    return db.stats(
        "track", now=NOW, windows={"on_repeat": mixes.ON_REPEAT_DAYS}
    )


ALBUMS = ["local:album:%d" % i for i in range(100)]


def test_random_albums_stable_per_seed():
    a = mixes.random_albums(ALBUMS, 12, "2026-12-16:0")
    assert len(a) == 12 and len(set(a)) == 12
    assert a == mixes.random_albums(ALBUMS, 12, "2026-12-16:0")
    assert a != mixes.random_albums(ALBUMS, 12, "2026-12-16:1")


def test_random_albums_small_library_and_duplicates():
    a = mixes.random_albums(["x", "y", "x"], 12, 1)
    assert sorted(a) == ["x", "y"]
    assert mixes.random_albums([], 12, 1) == []


def test_never_played(db):
    play(db, "local:track:1", "local:album:1")
    result = mixes.never_played(ALBUMS[:5], album_stats(db), 10, "s")
    assert sorted(result) == [
        "local:album:0",
        "local:album:2",
        "local:album:3",
        "local:album:4",
    ]


def test_never_played_with_empty_history_is_random(db):
    assert len(mixes.never_played(ALBUMS, album_stats(db), 12, "s")) == 12


def test_on_repeat(db):
    for d in (1, 3, 5):
        play(db, "local:track:hot", days_ago=d)
    for d in (2, 4):
        play(db, "local:track:warm", days_ago=d)
    play(db, "local:track:once", days_ago=1)
    for d in (40, 50, 60):
        play(db, "local:track:old", days_ago=d)
    play(db, "local:track:skipped", days_ago=1, **SKIP)
    play(db, "local:track:skipped", days_ago=2, **SKIP)
    assert mixes.on_repeat(track_stats(db), NOW, 10) == [
        "local:track:hot",
        "local:track:warm",
    ]


def test_rediscover_albums(db):
    for d in (200, 210, 220, 230):
        play(db, "local:track:a1", "local:album:loved_then", days_ago=d)
    for d in (400, 410, 420):
        play(db, "local:track:b1", "local:album:older", days_ago=d)
    for d in (200, 210, 220):
        play(db, "local:track:c1", "local:album:still_playing", days_ago=d)
    play(db, "local:track:c1", "local:album:still_playing", days_ago=5)
    for d in (200, 210):
        play(db, "local:track:d1", "local:album:too_few", days_ago=d)
    result = mixes.rediscover(album_stats(db), NOW, 10)
    assert result == ["local:album:loved_then", "local:album:older"]


def test_rediscover_a_recent_skip_counts_as_touched(db):
    for d in (200, 210, 220):
        play(db, "local:track:a", "local:album:a", days_ago=d)
    play(db, "local:track:a", "local:album:a", days_ago=3, **SKIP)
    assert mixes.rediscover(album_stats(db), NOW, 10) == []


def test_forgotten_tracks(db):
    for d in (100, 120, 140):
        play(db, "local:track:f", days_ago=d)
    assert mixes.forgotten_tracks(track_stats(db), NOW, 10) == ["local:track:f"]


def test_on_this_day(db):
    play(db, "local:track:1", "local:album:last_year", days_ago=365)
    play(db, "local:track:2", "local:album:last_year", days_ago=366)
    play(db, "local:track:3", "local:album:two_years", days_ago=731)
    play(db, "local:track:4", "local:album:wrong_season", days_ago=365 + 60)
    play(db, "local:track:5", "local:album:this_year", days_ago=2)
    play(db, "local:track:6", "local:album:skipped", days_ago=365, **SKIP)
    result = mixes.on_this_day(
        db.all_plays(),
        NOW,
        10,
        completed=lambda p: is_completed(p["played_ms"], p["length_ms"]),
    )
    assert result == ["local:album:last_year", "local:album:two_years"]


def test_excluded_tracks(db):
    play(db, "local:track:yesterday", days_ago=1)
    play(db, "local:track:skipped", days_ago=5, **SKIP)
    play(db, "local:track:fine", days_ago=10)
    play(db, "local:track:old_skip", days_ago=10, **SKIP)
    assert mixes.excluded_tracks(track_stats(db), NOW) == {
        "local:track:yesterday",
        "local:track:skipped",
    }


def test_spread_artists_no_back_to_back_and_cap():
    items = (
        [("t%d" % i, ["artist:A"]) for i in range(5)]
        + [("u%d" % i, ["artist:B"]) for i in range(3)]
        + [("v0", ["artist:C"])]
    )
    result = mixes.spread_artists(items, 10, max_per_artist=2)
    artists = {u: a for u, a in items}
    assert len(result) == 5  # A×2, B×2, C×1
    for prev, cur in zip(result, result[1:]):
        assert artists[prev] != artists[cur]


def test_library_mix_cold_start_is_all_fresh():
    fresh = [
        ("local:track:%d" % i, ["artist:%d" % (i % 30)]) for i in range(200)
    ]
    mix = mixes.library_mix([], [], fresh, 50, "seed")
    assert len(mix) == 50 and len(set(mix)) == 50
    assert mix == mixes.library_mix([], [], fresh, 50, "seed")


def test_library_mix_blends_and_excludes():
    familiar = [("fam%d" % i, ["artist:f%d" % i]) for i in range(40)]
    redisc = [("red%d" % i, ["artist:r%d" % i]) for i in range(40)]
    fresh = [("new%d" % i, ["artist:n%d" % i]) for i in range(40)]
    mix = mixes.library_mix(
        familiar, redisc, fresh, 50, "s", excluded={"fam0", "red0", "new0"}
    )
    assert len(mix) == 50
    assert not {"fam0", "red0", "new0"} & set(mix)
    assert sum(u.startswith("fam") for u in mix) == 20
    assert sum(u.startswith("red") for u in mix) == 15
    assert sum(u.startswith("new") for u in mix) == 15


def test_familiar_tracks_needs_two_plays(db):
    play(db, "local:track:once", days_ago=10)
    for d in (10, 20):
        play(db, "local:track:twice", days_ago=d)
    assert mixes.familiar_tracks(track_stats(db), NOW, 10, "s") == [
        "local:track:twice"
    ]
