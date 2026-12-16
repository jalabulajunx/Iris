"""Play history for Iris library mixes.

A small SQLite log of what was played, written by the Iris frontend when a
track ends. It has no Mopidy imports so it can be tested on its own.

A play is *completed* when at least half the track (or four minutes) played,
the same rule Last.fm uses for scrobbles. A play is a *skip* when it ended
before 30 seconds.
"""

import logging
import sqlite3
import threading
import time

logger = logging.getLogger(__name__)

COMPLETED_MIN_MS = 240 * 1000
SKIP_MAX_MS = 30 * 1000
DAY_MS = 24 * 60 * 60 * 1000

# Only library-like sources are recorded; radio streams and the like are not.
DEFAULT_SCHEMES = ("local", "file", "spotify", "subsonic", "jellyfin", "tidal")

SCHEMA = """
CREATE TABLE IF NOT EXISTS plays (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    track_uri TEXT NOT NULL,
    album_uri TEXT,
    artist_uris TEXT,
    started_at INTEGER NOT NULL,
    played_ms INTEGER NOT NULL,
    length_ms INTEGER
);
CREATE INDEX IF NOT EXISTS plays_track ON plays (track_uri);
CREATE INDEX IF NOT EXISTS plays_album ON plays (album_uri);
CREATE INDEX IF NOT EXISTS plays_started ON plays (started_at);
CREATE TABLE IF NOT EXISTS imported (
    source TEXT NOT NULL,
    track_uri TEXT NOT NULL,
    album_uri TEXT,
    artist_uris TEXT,
    play_count INTEGER NOT NULL,
    last_played INTEGER,
    imported_at INTEGER NOT NULL,
    PRIMARY KEY (source, track_uri)
);
"""


def now_ms():
    return int(time.time() * 1000)


def is_completed(played_ms, length_ms):
    if played_ms is None:
        return False
    if played_ms >= COMPLETED_MIN_MS:
        return True
    if length_ms and length_ms > 0:
        return played_ms * 2 >= length_ms
    return False


def is_skip(played_ms):
    return played_ms is not None and played_ms < SKIP_MAX_MS


def uri_scheme(uri):
    return uri.split(":", 1)[0] if uri and ":" in uri else ""


class PlayStats:
    """What the history knows about one track or album."""

    __slots__ = (
        "uri",
        "plays",
        "completed",
        "skips",
        "first_played",
        "last_played",
        "last_completed",
        "last_skip",
        "completed_since",
        "artist_uris",
    )

    def __init__(self, uri):
        self.uri = uri
        self.plays = 0
        self.completed = 0
        self.skips = 0
        self.first_played = None
        self.last_played = None
        self.last_completed = None
        self.last_skip = None
        # completed plays per window name, see History.stats()
        self.completed_since = {}
        self.artist_uris = []

    def __repr__(self):
        return "PlayStats(%s, completed=%d, last=%s)" % (
            self.uri,
            self.completed,
            self.last_completed,
        )


class History:
    def __init__(self, path, schemes=DEFAULT_SCHEMES):
        self.path = str(path)
        self.schemes = tuple(schemes)
        self._lock = threading.Lock()
        self._conn = sqlite3.connect(
            self.path, check_same_thread=False, isolation_level=None
        )
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.executescript(SCHEMA)

    def close(self):
        with self._lock:
            self._conn.close()

    def should_record(self, track_uri):
        return uri_scheme(track_uri) in self.schemes

    def record(
        self,
        track_uri,
        album_uri=None,
        artist_uris=None,
        started_at=None,
        played_ms=0,
        length_ms=None,
    ):
        """Store one play. Returns True if it was stored."""
        if not track_uri or not self.should_record(track_uri):
            return False
        if started_at is None:
            started_at = now_ms() - (played_ms or 0)
        artists = "\n".join(artist_uris or [])
        with self._lock:
            self._conn.execute(
                "INSERT INTO plays (track_uri, album_uri, artist_uris, "
                "started_at, played_ms, length_ms) VALUES (?, ?, ?, ?, ?, ?)",
                (
                    track_uri,
                    album_uri,
                    artists,
                    int(started_at),
                    int(played_ms or 0),
                    int(length_ms) if length_ms else None,
                ),
            )
        return True

    def count(self):
        with self._lock:
            return self._conn.execute("SELECT COUNT(*) FROM plays").fetchone()[
                0
            ]

    def first_play(self):
        with self._lock:
            row = self._conn.execute(
                "SELECT MIN(started_at) FROM plays"
            ).fetchone()
        return row[0]

    def clear(self):
        """Forget recorded plays (imported counts are kept; see clear_imported)."""
        with self._lock:
            self._conn.execute("DELETE FROM plays")

    ##
    # Imported play counts (e.g. from a Subsonic server). Other players only
    # tell us how often a track was played and when last, not each play.
    ##
    def replace_imported(self, source, rows, imported_at=None):
        """Replace everything imported from `source` with rows of
        (track_uri, album_uri, artist_uris, play_count, last_played)."""
        imported_at = now_ms() if imported_at is None else imported_at
        merged = {}
        for track_uri, album_uri, artist_uris, count, last in rows:
            if not track_uri or not count:
                continue
            prev = merged.get(track_uri)
            if prev:
                # the same file can appear twice (e.g. two albums); add up
                count += prev[3]
                last = max(filter(None, (last, prev[4])), default=None)
            merged[track_uri] = (track_uri, album_uri, artist_uris, count, last)
        with self._lock:
            self._conn.execute("BEGIN")
            try:
                self._conn.execute("DELETE FROM imported WHERE source = ?", (source,))
                self._conn.executemany(
                    "INSERT INTO imported (source, track_uri, album_uri, artist_uris, "
                    "play_count, last_played, imported_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
                    [
                        (
                            source,
                            t,
                            a,
                            "\n".join(ar or []),
                            int(c),
                            int(l) if l else None,
                            int(imported_at),
                        )
                        for t, a, ar, c, l in merged.values()
                    ],
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise
        return len(merged)

    def clear_imported(self, source=None):
        with self._lock:
            if source:
                self._conn.execute("DELETE FROM imported WHERE source = ?", (source,))
            else:
                self._conn.execute("DELETE FROM imported")

    def imported_sources(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT source, COUNT(*), SUM(play_count), MAX(imported_at) "
                "FROM imported GROUP BY source ORDER BY source"
            ).fetchall()
        return [
            {"source": r[0], "tracks": r[1], "plays": r[2], "imported_at": r[3]}
            for r in rows
        ]

    def imported(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT track_uri, album_uri, artist_uris, play_count, last_played "
                "FROM imported"
            ).fetchall()
        return [
            {
                "track_uri": r[0],
                "album_uri": r[1],
                "artist_uris": r[2].split("\n") if r[2] else [],
                "play_count": r[3],
                "last_played": r[4],
            }
            for r in rows
        ]

    def imported_as_plays(self):
        """One completed pseudo-play per imported track, at its last play."""
        return [
            {
                "track_uri": r["track_uri"],
                "album_uri": r["album_uri"],
                "artist_uris": r["artist_uris"],
                "started_at": r["last_played"],
                "played_ms": 1,
                "length_ms": 1,
            }
            for r in self.imported()
            if r["last_played"]
        ]

    def recent(self, limit=50):
        with self._lock:
            rows = self._conn.execute(
                "SELECT track_uri, album_uri, artist_uris, started_at, "
                "played_ms, length_ms FROM plays "
                "ORDER BY started_at DESC, id DESC LIMIT ?",
                (int(limit),),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def plays_between(self, start_ms, end_ms):
        with self._lock:
            rows = self._conn.execute(
                "SELECT track_uri, album_uri, artist_uris, started_at, "
                "played_ms, length_ms FROM plays "
                "WHERE started_at >= ? AND started_at < ? ORDER BY started_at",
                (int(start_ms), int(end_ms)),
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    def all_plays(self):
        with self._lock:
            rows = self._conn.execute(
                "SELECT track_uri, album_uri, artist_uris, started_at, "
                "played_ms, length_ms FROM plays ORDER BY started_at"
            ).fetchall()
        return [self._row_dict(row) for row in rows]

    @staticmethod
    def _row_dict(row):
        return {
            "track_uri": row[0],
            "album_uri": row[1],
            "artist_uris": row[2].split("\n") if row[2] else [],
            "started_at": row[3],
            "played_ms": row[4],
            "length_ms": row[5],
        }

    def stats(self, key="track", now=None, windows=None):
        """Per-track or per-album stats.

        windows: {name: days}; each PlayStats.completed_since[name] counts the
        completed plays in the last `days` days.
        """
        if key not in ("track", "album"):
            raise ValueError("key must be 'track' or 'album'")
        now = now_ms() if now is None else now
        windows = windows or {}
        result = {}
        for play in self.all_plays():
            uri = play["track_uri"] if key == "track" else play["album_uri"]
            if not uri:
                continue
            stats = result.get(uri)
            if stats is None:
                stats = result[uri] = PlayStats(uri)
                for name in windows:
                    stats.completed_since[name] = 0
            started = play["started_at"]
            stats.plays += 1
            if stats.first_played is None or started < stats.first_played:
                stats.first_played = started
            if stats.last_played is None or started > stats.last_played:
                stats.last_played = started
            for artist in play["artist_uris"]:
                if artist not in stats.artist_uris:
                    stats.artist_uris.append(artist)
            if is_completed(play["played_ms"], play["length_ms"]):
                stats.completed += 1
                if (
                    stats.last_completed is None
                    or started > stats.last_completed
                ):
                    stats.last_completed = started
                for name, days in windows.items():
                    if started >= now - days * DAY_MS:
                        stats.completed_since[name] += 1
            elif is_skip(play["played_ms"]):
                stats.skips += 1
                if stats.last_skip is None or started > stats.last_skip:
                    stats.last_skip = started

        # Imported counts: every imported play counts as completed. We only
        # know the last play's date, so it alone counts towards the windows.
        for row in self.imported():
            uri = row["track_uri"] if key == "track" else row["album_uri"]
            if not uri:
                continue
            stats = result.get(uri)
            if stats is None:
                stats = result[uri] = PlayStats(uri)
                for name in windows:
                    stats.completed_since[name] = 0
            count = row["play_count"]
            last = row["last_played"]
            stats.plays += count
            stats.completed += count
            for artist in row["artist_uris"]:
                if artist not in stats.artist_uris:
                    stats.artist_uris.append(artist)
            if last:
                if stats.first_played is None or last < stats.first_played:
                    stats.first_played = last
                if stats.last_played is None or last > stats.last_played:
                    stats.last_played = last
                if stats.last_completed is None or last > stats.last_completed:
                    stats.last_completed = last
                for name, days in windows.items():
                    if last >= now - days * DAY_MS:
                        stats.completed_since[name] += 1
        return result


class PlaybackTracker:
    """Turns Mopidy playback events into play records.

    played_ms is the time actually listened (wall clock minus pauses), capped
    at the position the track ended at, so seeking to the end of a track does
    not count as hearing it.
    """

    def __init__(self, history, clock=None):
        self.history = history
        self.clock = clock or now_ms
        self._current = None

    def started(self, track):
        self._current = {
            "track": track,
            "started_at": self.clock(),
            "paused_at": None,
            "paused_ms": 0,
        }

    def paused(self):
        if self._current and self._current["paused_at"] is None:
            self._current["paused_at"] = self.clock()

    def resumed(self):
        if self._current and self._current["paused_at"] is not None:
            self._current["paused_ms"] += (
                self.clock() - self._current["paused_at"]
            )
            self._current["paused_at"] = None

    def ended(self, track, time_position):
        current, self._current = self._current, None
        if track is None or not getattr(track, "uri", None):
            return False
        if current is None or current["track"].uri != track.uri:
            # We missed the start (e.g. Iris started mid-track): trust position.
            started_at = self.clock() - (time_position or 0)
            played = time_position or 0
        else:
            end = current["paused_at"] or self.clock()
            listened = end - current["started_at"] - current["paused_ms"]
            played = max(0, min(listened, time_position or 0))
            started_at = current["started_at"]
        album = getattr(track, "album", None)
        artists = sorted(
            a.uri for a in (getattr(track, "artists", None) or []) if a.uri
        )
        return self.history.record(
            track.uri,
            album_uri=album.uri if album is not None else None,
            artist_uris=artists,
            started_at=started_at,
            played_ms=played,
            length_ms=getattr(track, "length", None),
        )
