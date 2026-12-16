"""Rules for Iris library mixes.

Pure functions: they take candidate URIs and play statistics (see history.py)
and return ordered URIs. No Mopidy imports, so they test on their own.

Randomness is seeded (e.g. with the date and a reshuffle counter) so a row
stays the same all day and changes when the user asks for a reshuffle.
"""

import math
import random
from datetime import datetime, timezone

from .history import DAY_MS, now_ms

# Defaults (days)
ON_REPEAT_DAYS = 30
REDISCOVER_AFTER_DAYS = 90
REDISCOVER_MIN_PLAYS = 3
RECENT_EXCLUDE_DAYS = 2
SKIP_EXCLUDE_DAYS = 7
ON_THIS_DAY_WINDOW_DAYS = 3


def history_now():
    return now_ms()


def rng(seed):
    return random.Random(str(seed))


def _recently_played(stats, now, days=RECENT_EXCLUDE_DAYS):
    return (
        stats.last_played is not None
        and stats.last_played >= now - days * DAY_MS
    )


def random_albums(albums, n, seed):
    """n albums from the candidate URIs, stable for a given seed."""
    albums = list(dict.fromkeys(albums))
    if len(albums) <= n:
        result = albums[:]
        rng(seed).shuffle(result)
        return result
    return rng(seed).sample(albums, n)


def never_played(albums, album_stats, n, seed):
    unplayed = [uri for uri in dict.fromkeys(albums) if uri not in album_stats]
    return random_albums(unplayed, n, seed)


def on_repeat(track_stats, now, n, days=ON_REPEAT_DAYS):
    """Most completed plays in the last `days` days (at least 2)."""
    since = now - days * DAY_MS
    scored = []
    for uri, s in track_stats.items():
        recent = s.completed_since.get("on_repeat")
        if recent is None:
            continue
        if recent >= 2 and s.last_completed and s.last_completed >= since:
            scored.append((-recent, -s.last_completed, uri))
    scored.sort()
    return [uri for _, _, uri in scored[:n]]


def _rediscover(stats_by_uri, now, n, after_days, min_plays):
    cutoff = now - after_days * DAY_MS
    scored = []
    for uri, s in stats_by_uri.items():
        if s.completed < min_plays or s.last_completed is None:
            continue
        if s.last_played is not None and s.last_played >= cutoff:
            continue  # still in rotation (even a skip counts as a touch)
        days_since = (now - s.last_completed) / DAY_MS
        score = s.completed * math.log(1 + days_since)
        scored.append((-score, uri))
    scored.sort()
    return [uri for _, uri in scored[:n]]


def rediscover(
    album_stats,
    now,
    n,
    after_days=REDISCOVER_AFTER_DAYS,
    min_plays=REDISCOVER_MIN_PLAYS,
):
    """Albums you played a lot, untouched for `after_days` days."""
    return _rediscover(album_stats, now, n, after_days, min_plays)


def forgotten_tracks(
    track_stats,
    now,
    n,
    after_days=REDISCOVER_AFTER_DAYS,
    min_plays=REDISCOVER_MIN_PLAYS,
):
    return _rediscover(track_stats, now, n, after_days, min_plays)


def _day_of_year(ms):
    d = datetime.fromtimestamp(ms / 1000, tz=timezone.utc)
    return d.year, d.timetuple().tm_yday


def on_this_day(
    plays, now, n, window_days=ON_THIS_DAY_WINDOW_DAYS, completed=None
):
    """Albums played around this date in earlier years, most played first.

    plays: dicts from History.all_plays(); completed: predicate on a play.
    """
    this_year, this_day = _day_of_year(now)
    counts = {}
    last = {}
    for p in plays:
        if not p.get("album_uri"):
            continue
        if completed is not None and not completed(p):
            continue
        year, day = _day_of_year(p["started_at"])
        if year >= this_year:
            continue
        diff = abs(day - this_day)
        diff = min(diff, 365 - diff)
        if diff > window_days:
            continue
        uri = p["album_uri"]
        counts[uri] = counts.get(uri, 0) + 1
        last[uri] = max(last.get(uri, 0), p["started_at"])
    ranked = sorted(counts, key=lambda u: (-counts[u], -last[u]))
    return ranked[:n]


def excluded_tracks(
    track_stats,
    now,
    recent_days=RECENT_EXCLUDE_DAYS,
    skip_days=SKIP_EXCLUDE_DAYS,
):
    """Tracks to leave out of a mix: played very recently or skipped lately."""
    out = set()
    for uri, s in track_stats.items():
        if _recently_played(s, now, recent_days):
            out.add(uri)
        elif (
            s.last_skip is not None and s.last_skip >= now - skip_days * DAY_MS
        ):
            out.add(uri)
    return out


def familiar_tracks(track_stats, now, n, seed):
    """Often-played tracks, weighted by completed plays, for a mix."""
    pool = [
        (uri, s.completed) for uri, s in track_stats.items() if s.completed >= 2
    ]
    r = rng(seed)
    # weighted sample without replacement (Efraimidis–Spirakis)
    keyed = sorted(pool, key=lambda item: -(r.random() ** (1.0 / item[1])))
    return [uri for uri, _ in keyed[:n]]


def spread_artists(items, n, max_per_artist=2):
    """Order (uri, artists) items so one artist doesn't play back to back
    and appears at most max_per_artist times. Keeps the input order otherwise.
    """
    per_artist = {}
    pending = []
    for uri, artists in items:
        key = tuple(sorted(artists or [])) or (uri,)
        if any(per_artist.get(a, 0) >= max_per_artist for a in key):
            continue
        for a in key:
            per_artist[a] = per_artist.get(a, 0) + 1
        pending.append((uri, set(key)))

    result = []
    last = set()
    while pending and len(result) < n:
        for i, (uri, key) in enumerate(pending):
            if not (key & last):
                break
        else:
            i = 0  # nothing fits; accept a repeat rather than stop
        uri, key = pending.pop(i)
        result.append(uri)
        last = key
    return result


def library_mix(
    familiar,
    rediscovered,
    fresh,
    n,
    seed,
    excluded=(),
    shares=(0.4, 0.3, 0.3),
    max_per_artist=2,
):
    """Blend three pools of (uri, artists) into one mix of up to n tracks.

    familiar: often played; rediscovered: played a lot long ago; fresh:
    never or rarely played. Shares are filled from the other pools when one
    runs short (e.g. no history yet → all fresh).
    """
    excluded = set(excluded)
    pools = []
    for pool in (familiar, rediscovered, fresh):
        seen = set()
        clean = []
        for uri, artists in pool:
            if uri in excluded or uri in seen:
                continue
            seen.add(uri)
            clean.append((uri, artists))
        pools.append(clean)

    r = rng(seed)
    for pool in pools:
        r.shuffle(pool)

    want = [int(round(n * share)) for share in shares]
    picked = []
    used = set()
    for pool, count in zip(pools, want):
        for item in pool[:count]:
            if item[0] not in used:
                used.add(item[0])
                picked.append(item)
    reserve = []
    for pool in pools:
        for item in pool:
            if item[0] not in used:
                used.add(item[0])
                reserve.append(item)
    # a pool that ran short is topped up from the others
    while len(picked) < n and reserve:
        picked.append(reserve.pop(0))

    r.shuffle(picked)
    # the reserve stands in for anything the artist rules drop
    return spread_artists(picked + reserve, n, max_per_artist)
