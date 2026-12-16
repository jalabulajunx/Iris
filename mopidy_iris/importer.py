"""Import play counts from a Subsonic-compatible server (Navidrome, Gonic,
Airsonic, ...) into Iris's play history.

The browser computes the Subsonic token (md5(password + salt)), so the
password never reaches this server and nothing is stored.

Subsonic only tells us, per song, how often it was played and when it was
last played. Songs are matched to the local library by file path when the
server reports real paths, otherwise by title + album (+ artist, length).

Mopidy and the network are passed in (lookup/search/fetch callables), so
this module has no Mopidy imports and tests on its own.
"""

import json
import logging
import threading
import time
import unicodedata
import urllib.parse
from datetime import datetime, timezone

logger = logging.getLogger(__name__)

API_VERSION = "1.16.1"
CLIENT_NAME = "iris"
PAGE_SIZE = 500
LOOKUP_BATCH = 50
LENGTH_TOLERANCE_S = 3


class ImportError_(Exception):
    """Something the user should be told about (bad login, wrong URL...)."""


def parse_played(value):
    """Subsonic 'played' (ISO 8601) -> epoch ms, or None."""
    if not value:
        return None
    try:
        text = value.strip().replace("Z", "+00:00")
        # Python < 3.11 can't parse more than 6 fraction digits
        if "." in text:
            head, rest = text.split(".", 1)
            digits = ""
            while rest and rest[0].isdigit():
                digits, rest = digits + rest[0], rest[1:]
            text = head + "." + digits[:6].ljust(6, "0") + rest
        moment = datetime.fromisoformat(text)
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
        return int(moment.timestamp() * 1000)
    except ValueError:
        return None


def normalise(text):
    text = unicodedata.normalize("NFKC", text or "").casefold().strip()
    return " ".join(text.split())


def local_track_uri(relpath):
    """Mopidy-Local's URI for a path relative to its media_dir."""
    return "local:track:" + urllib.parse.quote(relpath.encode("utf-8"))


def local_track_path(uri):
    if not uri or not uri.startswith("local:track:"):
        return None
    return urllib.parse.unquote(uri[len("local:track:") :])


class SubsonicClient:
    def __init__(self, url, username, token, salt, fetch):
        """fetch(url) -> bytes; raises on HTTP/network errors."""
        url = (url or "").strip().rstrip("/")
        if not url.startswith(("http://", "https://")):
            raise ImportError_("Server URL must start with http:// or https://")
        if url.endswith("/rest"):
            url = url[: -len("/rest")]
        if not username or not token or not salt:
            raise ImportError_("Username and password are required")
        self.url = url
        self.username = username
        self.token = token
        self.salt = salt
        self.fetch = fetch

    def call(self, method, **params):
        query = {
            "u": self.username,
            "t": self.token,
            "s": self.salt,
            "v": API_VERSION,
            "c": CLIENT_NAME,
            "f": "json",
        }
        query.update({k: v for k, v in params.items() if v is not None})
        url = "%s/rest/%s?%s" % (
            self.url,
            method,
            urllib.parse.urlencode(query),
        )
        try:
            raw = self.fetch(url)
        except Exception as e:  # noqa: B036
            raise ImportError_("Could not reach %s: %s" % (self.url, e)) from e
        try:
            body = json.loads(raw)["subsonic-response"]
        except (ValueError, KeyError, TypeError) as e:
            raise ImportError_(
                "%s did not answer like a Subsonic server" % self.url
            ) from e
        if body.get("status") != "ok":
            error = body.get("error") or {}
            raise ImportError_(
                "Server said: %s" % (error.get("message") or "unknown error")
            )
        return body

    def ping(self):
        return self.call("ping")


def fetch_played_songs(client, progress=None, should_stop=None):
    """All songs with a play count, via the albums that have plays."""
    albums = []
    offset = 0
    while True:
        body = client.call(
            "getAlbumList2", type="frequent", size=PAGE_SIZE, offset=offset
        )
        page = (body.get("albumList2") or {}).get("album") or []
        played = [a for a in page if (a.get("playCount") or 0) > 0]
        albums.extend(played)
        if len(page) < PAGE_SIZE or len(played) < len(page):
            break
        offset += PAGE_SIZE

    songs = []
    for i, album in enumerate(albums):
        if should_stop and should_stop():
            break
        if progress:
            progress("albums", i, len(albums))
        body = client.call("getAlbum", id=album["id"])
        for song in (body.get("album") or {}).get("song") or []:
            if (song.get("playCount") or 0) > 0:
                songs.append(song)
    if progress:
        progress("albums", len(albums), len(albums))
    return songs


# Placeholders servers use for missing tags
PLACEHOLDERS = {
    "[unknown album]",
    "[unknown artist]",
    "unknown album",
    "unknown artist",
}


def _loose(text):
    """Album names compared loosely: letters and digits only."""
    return "".join(c for c in normalise(text) if c.isalnum())


def _artist_names(track):
    return [
        normalise(a.name)
        for a in (getattr(track, "artists", None) or [])
        if a.name
    ]


def _length_ok(track, song):
    duration = song.get("duration")
    length = getattr(track, "length", None)
    if not duration or not length:
        return True
    return abs(length / 1000.0 - duration) <= LENGTH_TOLERANCE_S


def _artist_ok(track, song):
    wanted = normalise(song.get("artist"))
    names = _artist_names(track)
    if not wanted or wanted in PLACEHOLDERS or not names:
        return True
    return any(n in wanted or wanted in n for n in names)


class Matcher:
    """Finds the local track for each Subsonic song.

    lookup(uris) -> {uri: [Track]} for the uris that exist;
    search(title, album) -> [Track] (exact title + album).
    """

    def __init__(self, lookup, search):
        self.lookup = lookup
        self.search = search
        self.prefix = None  # learned: local path = prefix + subsonic path

    def _learn_prefix(self, song, track):
        path = song.get("path")
        local = local_track_path(track.uri)
        if not path or not local or self.prefix is not None:
            return
        if local == path:
            self.prefix = ""
        elif local.endswith("/" + path):
            self.prefix = local[: -len(path)]

    def _pick(self, candidates, song, album_check=False):
        good = [
            t
            for t in candidates
            if t.uri and _length_ok(t, song) and _artist_ok(t, song)
        ]
        if album_check:
            # title-only search: the album must look alike, or the artist
            # and length must leave just one choice
            wanted = _loose(song.get("album"))
            alike = [
                t
                for t in good
                if wanted
                and getattr(t, "album", None) is not None
                and (
                    _loose(t.album.name) in wanted
                    or wanted in _loose(t.album.name)
                )
            ]
            good = alike or (good if len(good) == 1 else [])
        if not good:
            return None
        # prefer the same track number if there is a choice
        number = song.get("track")
        same = [
            t for t in good if number and getattr(t, "track_no", None) == number
        ]
        return (same or good)[0]

    def _by_search(self, song):
        title = song.get("title")
        album = song.get("album")
        if album and normalise(album) in PLACEHOLDERS:
            album = None
        if not title:
            return None
        if album:
            found = self._pick(self.search(title, album) or [], song)
            if found is not None:
                return found
        # Album tags differ (or are missing): title only, checked harder
        return self._pick(
            self.search(title, None) or [], song, album_check=True
        )

    def match(self, songs, progress=None, should_stop=None):
        """-> (matched [(song, Track)], unmatched [song])."""
        matched, unmatched = [], []
        pending = list(songs)
        done = 0

        # 1. Learn the path prefix from the first few songs we can find
        for song in pending[:20]:
            if self.prefix is not None:
                break
            track = self._by_search(song)
            if track is not None:
                self._learn_prefix(song, track)

        # 2. Path matches in batches, search for the rest
        for start in range(0, len(pending), LOOKUP_BATCH):
            if should_stop and should_stop():
                break
            batch = pending[start : start + LOOKUP_BATCH]
            found = {}
            if self.prefix is not None:
                wanted = {
                    local_track_uri(self.prefix + s["path"]): s
                    for s in batch
                    if s.get("path")
                }
                if wanted:
                    result = self.lookup(list(wanted)) or {}
                    for uri, tracks in result.items():
                        if tracks and uri in wanted:
                            found[id(wanted[uri])] = tracks[0]
            for song in batch:
                track = found.get(id(song)) or self._by_search(song)
                if track is not None:
                    matched.append((song, track))
                else:
                    unmatched.append(song)
                done += 1
            if progress:
                progress("matching", done, len(pending))
        return matched, unmatched


def to_rows(matched):
    rows = []
    for song, track in matched:
        album = getattr(track, "album", None)
        rows.append(
            (
                track.uri,
                album.uri if album is not None and album.uri else None,
                sorted(a.uri for a in (track.artists or []) if a.uri),
                int(song.get("playCount") or 0),
                parse_played(song.get("played")),
            )
        )
    return rows


def source_name(url, username):
    host = urllib.parse.urlsplit(url).netloc or url
    return "subsonic:%s:%s" % (host, username)


class ImportJob:
    """One import at a time, run in a background thread; poll status()."""

    def __init__(self):
        self._lock = threading.Lock()
        self._thread = None
        self._status = {"state": "idle"}

    def status(self):
        with self._lock:
            return dict(self._status)

    def _set(self, **changes):
        with self._lock:
            self._status.update(changes)

    def running(self):
        return self._thread is not None and self._thread.is_alive()

    def start(self, client, matcher, history, source):
        if self.running():
            raise ImportError_("An import is already running")
        with self._lock:
            self._status = {
                "state": "running",
                "source": source,
                "phase": "connecting",
                "done": 0,
                "total": 0,
                "started_at": int(time.time() * 1000),
            }
        self._thread = threading.Thread(
            target=self._run,
            args=(client, matcher, history, source),
            name="IrisPlayHistoryImport",
            daemon=True,
        )
        self._thread.start()

    def _run(self, client, matcher, history, source):
        def progress(phase, done, total):
            self._set(phase=phase, done=done, total=total)

        try:
            client.ping()
            songs = fetch_played_songs(client, progress)
            self._set(songs=len(songs))
            matched, unmatched = matcher.match(songs, progress)
            rows = to_rows(matched)
            stored = history.replace_imported(source, rows)
            self._set(
                state="done",
                phase="done",
                matched=len(matched),
                unmatched=len(unmatched),
                stored=stored,
                plays=sum(r[3] for r in rows),
                unmatched_examples=[
                    "%s - %s (%s)"
                    % (s.get("artist"), s.get("title"), s.get("album"))
                    for s in unmatched[:10]
                ],
                finished_at=int(time.time() * 1000),
            )
            logger.info(
                "Iris play history import from %s: %d songs, %d matched, %d not found",
                source,
                len(songs),
                len(matched),
                len(unmatched),
            )
        except ImportError_ as e:
            self._set(state="error", message=str(e))
        except Exception as e:  # noqa: B036
            logger.exception("Iris play history import failed")
            self._set(state="error", message="Import failed: %s" % e)
