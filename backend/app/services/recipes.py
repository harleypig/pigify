"""
Filtered temporary playlist (recipe) engine.

A recipe assembles an ad-hoc track list from one or more "buckets". Each
bucket points at a source (a Spotify playlist or the user's Liked Songs),
applies a list of filters, sorts, and takes the first N tracks. Buckets are
then merged according to a combine strategy.

This module is the resolver: given a recipe + a SpotifyService + (optional)
Last.fm credentials it returns the ordered list of resolved tracks.

Design notes:
- Filters and sort fields share the same registry as the existing per-track
  sort feature (`app.services.sort_fields`), so users get a familiar
  vocabulary.
- Hydration (audio features / Last.fm) is fetched once per source on demand,
  driven by which fields the bucket's filters and sort actually reference.
- The resolver intentionally never writes to Spotify; play and materialize
  endpoints in the API layer do that explicitly.
"""

from __future__ import annotations

import asyncio
import logging
import random
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any

from pydantic import BaseModel, Field

from app.config import settings
from app.models.playlist import Track
from app.services import lastfm
from app.services.sort_fields import SORT_FIELD_KEYS, get_sort_field
from app.services.spotify import SpotifyService

logger = logging.getLogger(__name__)

# Process-wide TTL cache for `playlist_id -> display_name`. Playlist names
# change rarely; caching them between resolves removes a per-recipe burst of
# Spotify GETs (and overlaps nicely with the proposed recents preview cache).
_PLAYLIST_NAME_TTL_SEC = 300  # 5 minutes
_playlist_name_cache: dict[str, tuple[float, str]] = {}


# ============================ Recipe schema =================================


class FilterClause(BaseModel):
    """A single filter row.

    op:
      - "lt", "lte", "gt", "gte", "eq", "ne": value compared against `value`
      - "between": value in [value, value2] inclusive
      - "contains": substring match (string fields)
      - "in" / "not_in": value membership in `value` (a list)
    """

    field: str
    op: str = Field(..., pattern="^(lt|lte|gt|gte|eq|ne|between|contains|in|not_in)$")
    value: Any = None
    value2: Any = None


class SortClause(BaseModel):
    field: str
    direction: str = Field("asc", pattern="^(asc|desc)$")


class Bucket(BaseModel):
    name: str | None = None
    # Source spec strings:
    #   "liked"
    #   "playlist:{spotify_playlist_id}"
    #   "playlists:{id1},{id2},..."  (multiple playlists, de-duped)
    #   "all_playlists"              (every playlist owned/followed by the user)
    source: str = Field(..., min_length=1)
    filters: list[FilterClause] = Field(default_factory=list)
    sort: SortClause | None = None
    count: int = Field(50, ge=1, le=500)


class Recipe(BaseModel):
    name: str = Field(..., min_length=1, max_length=120)
    buckets: list[Bucket] = Field(..., min_length=1)
    combine: str = Field("in_order", pattern="^(in_order|interleave|shuffled)$")


class StoredRecipe(Recipe):
    id: str
    created_at: str
    updated_at: str


# ============================ Source loading ================================


class RecipeSourceTooLargeError(ValueError):
    """A source reaches more playlists than ``RECIPE_MAX_PLAYLISTS``.

    The message is fixed text naming the cap, safe to show the user. An
    explicit ``playlists:`` list and ``all_playlists`` get different advice,
    since only the second is fixed by picking specific playlists.
    """

    def __init__(self, cap: int, *, explicit: bool) -> None:
        if explicit:
            message = (
                f"This recipe lists more than {cap} playlists, the most one "
                "source may use. Remove some playlists from it."
            )
        else:
            message = (
                f"Your library has more than {cap} playlists, the most one "
                "source may use, so all_playlists cannot run. Pick specific "
                "playlists instead."
            )
        super().__init__(message)


async def _load_liked_tracks(spotify: SpotifyService, max_tracks: int) -> list[Track]:
    raw = await spotify.get_saved_tracks(max_tracks=max_tracks)
    out: list[Track] = []
    for t in raw:
        if not t.get("id"):
            continue
        out.append(
            Track(
                id=t["id"],
                name=t.get("name", ""),
                artists=t.get("artists") or ([t["artist"]] if t.get("artist") else []),
                album=t.get("album", ""),
                duration_ms=int(t.get("duration_ms") or 0),
                uri=t.get("uri", ""),
                image_url=t.get("image_url", ""),
                added_at=t.get("added_at"),
            )
        )
    return out


async def _list_all_user_playlist_ids(
    spotify: SpotifyService, max_ids: int | None
) -> list[str]:
    """Page through the playlists the user owns or follows, returning IDs.

    Stops paging once more than ``max_ids`` are collected, so the result is
    over ``max_ids`` exactly when the library is. ``None`` pages them all.
    """
    ids: list[str] = []
    offset = 0
    page_size = 50
    while max_ids is None or len(ids) <= max_ids:
        page = await spotify.get_user_playlists(limit=page_size, offset=offset)
        if not page:
            break
        for p in page:
            pid = getattr(p, "id", None)
            if pid:
                ids.append(pid)
        if len(page) < page_size:
            break
        offset += page_size
    return ids


async def _load_source_tracks(
    spotify: SpotifyService, source: str, max_tracks: int = 1000
) -> tuple[list[Track], dict[str, list[str]]]:
    """Resolve a source spec into a flat list of Track objects plus an
    origin map (track_id -> list of source identifiers, in first-seen order).

    Origin identifiers are either a Spotify playlist id or the sentinel
    string ``"liked"`` for the user's Liked Songs.

    Multi-playlist specs (`playlists:a,b,c` and `all_playlists`) load each
    playlist concurrently and de-duplicate by track id, preserving the
    first-seen order so combine/sort behaviour stays deterministic. Origin
    lists collect every playlist a track appeared in, even after dedup.
    """
    if source == "liked":
        tracks = await _load_liked_tracks(spotify, max_tracks)
        return tracks, {t.id: ["liked"] for t in tracks if t.id}

    if source.startswith("playlist:"):
        pid = source.split(":", 1)[1].strip()
        if not pid:
            return [], {}
        tracks = await spotify.get_all_playlist_tracks(pid)
        return tracks, {t.id: [pid] for t in tracks if t.id}

    if source.startswith("playlists:") or source == "all_playlists":
        # 0 means no cap.
        cap = settings.RECIPE_MAX_PLAYLISTS or None
        explicit = source != "all_playlists"
        if explicit:
            listed = (p.strip() for p in source.split(":", 1)[1].split(","))
            # De-duplicate (order kept) so a repeated id neither counts twice
            # against the cap nor is fetched twice.
            pids = list(dict.fromkeys(p for p in listed if p))
        else:
            pids = await _list_all_user_playlist_ids(spotify, cap)
        if cap is not None and len(pids) > cap:
            raise RecipeSourceTooLargeError(cap, explicit=explicit)
        if not pids:
            return [], {}
        # Fetch concurrently, but cap parallelism to avoid hammering Spotify.
        sem = asyncio.Semaphore(max(1, settings.PLAYLIST_FETCH_CONCURRENCY))

        async def fetch(pid: str) -> tuple[str, list[Track]]:
            async with sem:
                try:
                    return pid, await spotify.get_all_playlist_tracks(pid)
                except Exception:
                    return pid, []

        results = await asyncio.gather(*(fetch(p) for p in pids))
        seen: set[str] = set()
        merged: list[Track] = []
        origins: dict[str, list[str]] = {}
        for pid, tracks in results:
            for t in tracks:
                if not t.id:
                    continue
                if t.id not in seen:
                    seen.add(t.id)
                    merged.append(t)
                lst = origins.setdefault(t.id, [])
                if pid not in lst:
                    lst.append(pid)
        return merged, origins

    raise ValueError(f"Unknown source: {source}")


# ============================ Hydration =====================================


def _fields_used(bucket: Bucket) -> list[str]:
    keys: list[str] = []
    for f in bucket.filters:
        keys.append(f.field)
    if bucket.sort:
        keys.append(bucket.sort.field)
    return keys


def _required_sources(field_keys: Iterable[str]) -> list[str]:
    out: set[str] = set()
    for k in field_keys:
        info = get_sort_field(k)
        if not info or not info.get("requires_hydration"):
            continue
        src = info.get("source")
        if src in ("audio_features", "lastfm"):
            out.add(src)  # type: ignore[arg-type]
    return list(out)


async def _hydrate(
    spotify: SpotifyService,
    tracks: list[Track],
    sources: list[str],
    lastfm_username: str | None,
) -> dict[str, dict[str, Any]]:
    """Fetch audio features / Last.fm payloads for the given tracks.

    Returns a mapping like {"audio_features": {tid: {...}}, "lastfm": {tid: {...}}}.
    """
    out: dict[str, dict[str, Any]] = {"audio_features": {}, "lastfm": {}}
    track_ids = [t.id for t in tracks if t.id]
    if not track_ids:
        return out

    if "audio_features" in sources:
        try:
            feats = await spotify.get_audio_features(track_ids)
        except Exception:
            feats = {}
        for tid, f in feats.items():
            if not f:
                continue
            out["audio_features"][tid] = {
                k: f.get(k)
                for k in (
                    "tempo",
                    "energy",
                    "danceability",
                    "valence",
                    "acousticness",
                    "instrumentalness",
                    "loudness",
                    "speechiness",
                )
            }

    if "lastfm" in sources:
        sem = asyncio.Semaphore(max(1, settings.LASTFM_HYDRATE_CONCURRENCY))

        async def fetch(t: Track) -> tuple[str, dict | None]:
            artist = (t.artists[0] if t.artists else "").strip()
            title = (t.name or "").strip()
            if not artist or not title:
                return t.id, None
            async with sem:
                info, _err = await lastfm.safe_call(
                    lastfm.get_track_info(artist, title, username=lastfm_username)
                )
            if not info:
                return t.id, None
            tr = (info or {}).get("track", {})
            return t.id, {
                "playcount": int(tr.get("playcount") or 0) or None,
                "listeners": int(tr.get("listeners") or 0) or None,
                "user_playcount": (
                    int(tr.get("userplaycount") or 0)
                    if lastfm_username and tr.get("userplaycount") is not None
                    else None
                ),
            }

        results = await asyncio.gather(
            *(fetch(t) for t in tracks), return_exceptions=True
        )
        for r in results:
            if isinstance(r, BaseException):
                continue
            tid, payload = r
            if payload is not None:
                out["lastfm"][tid] = payload

    return out


# ============================ Field value lookup ============================


def _get_value(field_key: str, track: Track, hyd: dict[str, dict[str, Any]]) -> Any:
    info = get_sort_field(field_key)
    if not info:
        return None
    src = info.get("source")
    if src == "spotify_track":
        if field_key == "artist":
            return track.artists[0] if track.artists else None
        if field_key in (
            "name",
            "album",
            "duration_ms",
            "added_at",
            "release_date",
            "popularity",
            "explicit",
            "track_number",
            "disc_number",
        ):
            return getattr(track, field_key, None)
        return None
    if src == "audio_features":
        f = hyd["audio_features"].get(track.id) or {}
        return f.get(field_key)
    if src == "lastfm":
        lf = hyd["lastfm"].get(track.id) or {}
        if field_key == "lastfm_playcount":
            return lf.get("playcount")
        if field_key == "lastfm_listeners":
            return lf.get("listeners")
        if field_key == "lastfm_user_playcount":
            return lf.get("user_playcount")
    return None


# ============================ Filtering & sorting ===========================


def _coerce(value: Any, ftype: str) -> Any:
    if value is None:
        return None
    if ftype == "number":
        try:
            return float(value)
        except (TypeError, ValueError):
            return None
    if ftype == "date":
        try:
            s = str(value)
            # Spotify often returns just "YYYY" or "YYYY-MM"
            if len(s) == 4:
                s = s + "-01-01"
            elif len(s) == 7:
                s = s + "-01"
            return datetime.fromisoformat(s.replace("Z", "+00:00")).timestamp()
        except (TypeError, ValueError):
            return None
    if ftype == "string":
        return str(value).lower()
    if ftype == "enum":
        return value
    return value


def _matches(
    track: Track, clause: FilterClause, hyd: dict[str, dict[str, Any]]
) -> bool:
    info = get_sort_field(clause.field)
    if not info:
        return True
    ftype = info.get("type", "string")
    raw = _get_value(clause.field, track, hyd)
    lhs = _coerce(raw, ftype)
    op = clause.op

    # Missing values fail every filter except "ne" (be permissive: missing
    # data shouldn't silently match strict criteria).
    if lhs is None:
        return False

    if op in ("lt", "lte", "gt", "gte", "eq", "ne"):
        rhs = _coerce(clause.value, ftype)
        if rhs is None and op != "ne":
            return False
        if op == "lt":
            return lhs < rhs
        if op == "lte":
            return lhs <= rhs
        if op == "gt":
            return lhs > rhs
        if op == "gte":
            return lhs >= rhs
        if op == "eq":
            return lhs == rhs
        if op == "ne":
            return lhs != rhs
    if op == "between":
        a = _coerce(clause.value, ftype)
        b = _coerce(clause.value2, ftype)
        if a is None or b is None:
            return False
        lo, hi = (a, b) if a <= b else (b, a)
        return lo <= lhs <= hi
    if op == "contains":
        rhs = _coerce(clause.value, "string") or ""
        return rhs in (lhs if isinstance(lhs, str) else str(lhs))
    if op == "in":
        values = clause.value if isinstance(clause.value, list) else [clause.value]
        return lhs in [_coerce(v, ftype) for v in values]
    if op == "not_in":
        values = clause.value if isinstance(clause.value, list) else [clause.value]
        return lhs not in [_coerce(v, ftype) for v in values]
    return True


def _sort_tracks(
    tracks: list[Track],
    clause: SortClause,
    hyd: dict[str, dict[str, Any]],
) -> list[Track]:
    info = get_sort_field(clause.field)
    if not info:
        return tracks
    ftype = info.get("type", "string")
    sign = -1 if clause.direction == "desc" else 1

    def key(t: Track):
        v = _coerce(_get_value(clause.field, t, hyd), ftype)
        # Missing always last
        missing = v is None
        if ftype == "string":
            return (missing, sign * 0, v or "")
        return (missing, (sign * v) if v is not None else 0)

    # Two-pass: split missing vs present so direction works across types.
    present = [t for t in tracks if _get_value(clause.field, t, hyd) is not None]
    missing = [t for t in tracks if _get_value(clause.field, t, hyd) is None]
    if ftype == "string":
        present.sort(
            key=lambda t: str(_get_value(clause.field, t, hyd) or "").lower(),
            reverse=(clause.direction == "desc"),
        )
    else:
        present.sort(
            key=lambda t: _coerce(_get_value(clause.field, t, hyd), ftype) or 0,
            reverse=(clause.direction == "desc"),
        )
    return present + missing


# ============================ Combine strategies ============================


def _combine(buckets: list[list[Track]], strategy: str) -> list[Track]:
    seen: set[str] = set()
    out: list[Track] = []

    if strategy == "in_order":
        for b in buckets:
            for t in b:
                if t.id in seen:
                    continue
                seen.add(t.id)
                out.append(t)
        return out

    if strategy == "interleave":
        i = 0
        while True:
            added = False
            for b in buckets:
                if i < len(b):
                    t = b[i]
                    if t.id not in seen:
                        seen.add(t.id)
                        out.append(t)
                    added = True
            if not added:
                break
            i += 1
        return out

    if strategy == "shuffled":
        for b in buckets:
            for t in b:
                if t.id in seen:
                    continue
                seen.add(t.id)
                out.append(t)
        random.shuffle(out)
        return out

    return out


# ============================ Public entrypoint =============================


@dataclass
class ResolveResult:
    tracks: list[Track]
    warnings: list[str] = field(default_factory=list)
    bucket_counts: list[int] = field(default_factory=list)
    # track_id -> list of {"id": <playlist id or "liked">, "name": <display name>}
    track_sources: dict[str, list[dict[str, str]]] = field(default_factory=dict)


async def _resolve_playlist_names(
    spotify: SpotifyService, playlist_ids: Iterable[str]
) -> dict[str, str]:
    """Resolve `{playlist_id: display_name}` with a small process-wide cache.

    Dedup is implicit (the input is iterated once into a set) and we serve
    fresh entries from `_playlist_name_cache`; only IDs that aren't cached
    or whose entry has expired actually hit Spotify.
    """
    pids = {p for p in playlist_ids if p and p != "liked"}
    if not pids:
        return {}

    now = time.time()
    out: dict[str, str] = {}
    misses: list[str] = []
    for pid in pids:
        hit = _playlist_name_cache.get(pid)
        if hit is not None and now - hit[0] < _PLAYLIST_NAME_TTL_SEC:
            out[pid] = hit[1]
        else:
            misses.append(pid)

    if not misses:
        return out

    sem = asyncio.Semaphore(max(1, settings.PLAYLIST_FETCH_CONCURRENCY))

    async def fetch(pid: str) -> tuple[str, str]:
        async with sem:
            try:
                pl = await spotify.get_playlist(pid)
                return pid, pl.name or pid
            except Exception:
                return pid, pid

    results = await asyncio.gather(*(fetch(p) for p in misses))
    fetched_at = time.time()
    for pid, name in results:
        _playlist_name_cache[pid] = (fetched_at, name)
        out[pid] = name
    return out


async def resolve_recipe(
    recipe: Recipe,
    spotify: SpotifyService,
    lastfm_username: str | None = None,
) -> ResolveResult:
    warnings: list[str] = []
    bucket_results: list[list[Track]] = []
    bucket_counts: list[int] = []
    # Aggregated origin map across all buckets, restricted to tracks that
    # survived filtering/limits in at least one bucket.
    aggregated_origins: dict[str, list[str]] = {}

    for idx, bucket in enumerate(recipe.buckets):
        # Validate field references early.
        for clause in bucket.filters:
            if clause.field not in SORT_FIELD_KEYS:
                warnings.append(
                    f"Bucket {idx + 1}: unknown filter field '{clause.field}' skipped"
                )
        if bucket.sort and bucket.sort.field not in SORT_FIELD_KEYS:
            warnings.append(
                f"Bucket {idx + 1}: unknown sort field '{bucket.sort.field}'"
            )

        try:
            tracks, bucket_origins = await _load_source_tracks(spotify, bucket.source)
        except RecipeSourceTooLargeError:
            # Not a per-bucket degradation: the caller turns it into a clear
            # error rather than a warning on a partial result.
            raise
        except Exception:
            # The exception text can carry upstream URLs, so it goes to the log
            # only.
            logger.exception("recipe bucket %d: failed to load source", idx + 1)
            warnings.append(f"Bucket {idx + 1}: failed to load source")
            bucket_results.append([])
            bucket_counts.append(0)
            continue

        sources_needed = _required_sources(_fields_used(bucket))
        hyd = await _hydrate(spotify, tracks, sources_needed, lastfm_username)

        # Apply filters
        filtered = [
            t
            for t in tracks
            if all(
                _matches(t, c, hyd)
                for c in bucket.filters
                if c.field in SORT_FIELD_KEYS
            )
        ]
        # Sort (if specified)
        if bucket.sort and bucket.sort.field in SORT_FIELD_KEYS:
            filtered = _sort_tracks(filtered, bucket.sort, hyd)
        # Take N
        taken = filtered[: bucket.count]
        bucket_results.append(taken)
        bucket_counts.append(len(taken))

        for t in taken:
            srcs = bucket_origins.get(t.id) or []
            existing = aggregated_origins.setdefault(t.id, [])
            for s in srcs:
                if s not in existing:
                    existing.append(s)

    combined = _combine(bucket_results, recipe.combine)

    # Look up display names for every referenced playlist (in parallel).
    referenced = {pid for srcs in aggregated_origins.values() for pid in srcs}
    names = await _resolve_playlist_names(spotify, referenced)

    track_sources: dict[str, list[dict[str, str]]] = {}
    for tid, srcs in aggregated_origins.items():
        entries: list[dict[str, str]] = []
        for s in srcs:
            if s == "liked":
                entries.append({"id": "liked", "name": "Liked Songs"})
            else:
                entries.append({"id": s, "name": names.get(s, s)})
        track_sources[tid] = entries

    return ResolveResult(
        tracks=combined,
        warnings=warnings,
        bucket_counts=bucket_counts,
        track_sources=track_sources,
    )
