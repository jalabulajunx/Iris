import pytest

from mopidy_iris import history
from mopidy_iris.history import DAY_MS, History

NOW = 1_800_000_000_000  # fixed clock (ms)


@pytest.fixture
def db():
    h = History(":memory:")
    yield h
    h.close()


def test_completed_rule():
    assert history.is_completed(100_000, 200_000)  # half
    assert not history.is_completed(99_999, 200_000)
    assert history.is_completed(240_000, 3_600_000)  # 4 minutes of a long track
    assert not history.is_completed(10_000, None)
    assert not history.is_completed(None, 200_000)


def test_skip_rule():
    assert history.is_skip(29_999)
    assert not history.is_skip(30_000)
    assert not history.is_skip(None)


def test_record_and_read(db):
    assert db.record(
        "local:track:a.flac",
        album_uri="local:album:md5:1",
        artist_uris=["local:artist:x", "local:artist:y"],
        started_at=NOW,
        played_ms=200_000,
        length_ms=210_000,
    )
    assert db.count() == 1
    row = db.recent()[0]
    assert row["track_uri"] == "local:track:a.flac"
    assert row["album_uri"] == "local:album:md5:1"
    assert row["artist_uris"] == ["local:artist:x", "local:artist:y"]
    assert row["started_at"] == NOW
    assert db.first_play() == NOW


def test_streams_are_not_recorded(db):
    assert not db.record("http://radio.example/stream", played_ms=600_000)
    assert not db.record("tunein:station:s1", played_ms=600_000)
    assert not db.record("", played_ms=600_000)
    assert db.count() == 0


def test_started_at_defaults_to_now_minus_played(db, monkeypatch):
    monkeypatch.setattr(history, "now_ms", lambda: NOW)
    db.record("local:track:a", played_ms=60_000)
    assert db.recent()[0]["started_at"] == NOW - 60_000


def test_track_stats_windows(db):
    t = "local:track:a"
    db.record(
        t,
        "local:album:1",
        started_at=NOW - 100 * DAY_MS,
        played_ms=200_000,
        length_ms=200_000,
    )
    db.record(
        t,
        "local:album:1",
        started_at=NOW - 10 * DAY_MS,
        played_ms=200_000,
        length_ms=200_000,
    )
    db.record(
        t,
        "local:album:1",
        started_at=NOW - 1 * DAY_MS,
        played_ms=5_000,
        length_ms=200_000,
    )
    stats = db.stats("track", now=NOW, windows={"30d": 30, "365d": 365})[t]
    assert stats.plays == 3
    assert stats.completed == 2
    assert stats.skips == 1
    assert stats.completed_since == {"30d": 1, "365d": 2}
    assert stats.last_completed == NOW - 10 * DAY_MS
    assert stats.last_played == NOW - 1 * DAY_MS
    assert stats.last_skip == NOW - 1 * DAY_MS
    assert stats.first_played == NOW - 100 * DAY_MS


def test_album_stats_group_tracks(db):
    db.record(
        "local:track:a",
        "local:album:1",
        ["local:artist:x"],
        NOW - DAY_MS,
        200_000,
        200_000,
    )
    db.record(
        "local:track:b",
        "local:album:1",
        ["local:artist:x"],
        NOW,
        200_000,
        200_000,
    )
    db.record("local:track:c", None, [], NOW, 200_000, 200_000)
    stats = db.stats("album", now=NOW)
    assert list(stats) == ["local:album:1"]
    assert stats["local:album:1"].completed == 2
    assert stats["local:album:1"].artist_uris == ["local:artist:x"]


def test_stats_key_validated(db):
    with pytest.raises(ValueError):
        db.stats("artist")


def test_plays_between_and_clear(db):
    db.record("local:track:a", started_at=NOW - 2 * DAY_MS, played_ms=1)
    db.record("local:track:b", started_at=NOW, played_ms=1)
    assert [
        p["track_uri"] for p in db.plays_between(NOW - DAY_MS, NOW + 1)
    ] == ["local:track:b"]
    db.clear()
    assert db.count() == 0
    assert db.first_play() is None


def test_persists_across_reopen(tmp_path):
    path = tmp_path / "history.sqlite3"
    h = History(path)
    h.record(
        "local:track:a", started_at=NOW, played_ms=100_000, length_ms=100_000
    )
    h.close()
    h2 = History(path)
    assert h2.count() == 1
    h2.close()


class FakeClock:
    def __init__(self, t=NOW):
        self.t = t

    def __call__(self):
        return self.t


def make_track(uri="local:track:a", length=200_000):
    from mopidy.models import Album, Artist, Track

    return Track(
        uri=uri,
        length=length,
        album=Album(uri="local:album:1", name="A"),
        artists=[
            Artist(uri="local:artist:y", name="Y"),
            Artist(uri="local:artist:x", name="X"),
        ],
    )


def test_tracker_full_play(db):
    clock = FakeClock()
    tracker = history.PlaybackTracker(db, clock)
    track = make_track()
    tracker.started(track)
    clock.t += 200_000
    assert tracker.ended(track, 200_000)
    row = db.recent()[0]
    assert row["played_ms"] == 200_000
    assert row["started_at"] == NOW
    assert row["album_uri"] == "local:album:1"
    assert row["artist_uris"] == ["local:artist:x", "local:artist:y"]
    assert row["length_ms"] == 200_000


def test_tracker_pause_not_counted(db):
    clock = FakeClock()
    tracker = history.PlaybackTracker(db, clock)
    track = make_track()
    tracker.started(track)
    clock.t += 50_000
    tracker.paused()
    clock.t += 1_000_000
    tracker.resumed()
    clock.t += 50_000
    tracker.ended(track, 100_000)
    assert db.recent()[0]["played_ms"] == 100_000


def test_tracker_seek_to_end_is_not_a_full_play(db):
    clock = FakeClock()
    tracker = history.PlaybackTracker(db, clock)
    track = make_track()
    tracker.started(track)
    clock.t += 10_000
    tracker.ended(track, 199_000)  # seeked near the end after 10 s
    played = db.recent()[0]["played_ms"]
    assert played == 10_000
    assert history.is_skip(played)


def test_tracker_missed_start_uses_position(db):
    clock = FakeClock()
    tracker = history.PlaybackTracker(db, clock)
    tracker.ended(make_track(), 150_000)
    row = db.recent()[0]
    assert row["played_ms"] == 150_000
    assert row["started_at"] == NOW - 150_000


def test_tracker_ignores_streams(db):
    from mopidy.models import Track

    tracker = history.PlaybackTracker(db, FakeClock())
    stream = Track(uri="http://radio.example/live")
    tracker.started(stream)
    assert not tracker.ended(stream, 600_000)
    assert db.count() == 0
