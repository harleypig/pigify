"""Tests for ``app.services.recipes.resolve_recipe`` source loading.

``SpotifyService`` is replaced by a ``MagicMock`` whose async methods are
``AsyncMock``s, so no real HTTP runs.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from app.config import settings
from app.models.playlist import Track
from app.services.recipes import (
    Recipe,
    RecipeSourceTooLargeError,
    resolve_recipe,
)


def _recipe(source: str) -> Recipe:
    return Recipe.model_validate({"name": "r", "buckets": [{"source": source}]})


class ResolveSourceErrorTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_source_warning_hides_exception_text(self) -> None:
        leaked = "https://api.spotify.com/v1/playlists/p1/tracks?offset=0"
        spotify = MagicMock()
        spotify.get_all_playlist_tracks = AsyncMock(side_effect=RuntimeError(leaked))

        result = await resolve_recipe(_recipe("playlist:p1"), spotify)

        self.assertEqual(result.tracks, [])
        self.assertEqual(result.warnings, ["Bucket 1: failed to load source"])
        self.assertNotIn(leaked, " ".join(result.warnings))


def _paging_spotify(total: int) -> MagicMock:
    """A Spotify stand-in owning ``total`` playlists, served 50 per page."""
    ids = [f"p{i}" for i in range(total)]

    async def get_user_playlists(limit: int, offset: int):
        return [SimpleNamespace(id=pid) for pid in ids[offset : offset + limit]]

    spotify = MagicMock()
    spotify.get_user_playlists = AsyncMock(side_effect=get_user_playlists)
    spotify.get_all_playlist_tracks = AsyncMock(
        side_effect=lambda pid: [
            Track(
                id=f"t-{pid}",
                name=pid,
                artists=["a"],
                album="b",
                duration_ms=1,
                uri=f"spotify:track:t-{pid}",
            )
        ]
    )
    return spotify


class AllPlaylistsCapTest(unittest.IsolatedAsyncioTestCase):
    async def test_all_playlists_over_the_cap_raises(self) -> None:
        spotify = _paging_spotify(300)

        with (
            patch.object(settings, "RECIPE_MAX_PLAYLISTS", 120),
            self.assertRaisesRegex(RecipeSourceTooLargeError, "more than 120"),
        ):
            await resolve_recipe(_recipe("all_playlists"), spotify)

        # Paging stopped once past the cap (3 pages of 50), not at 6 pages.
        self.assertEqual(spotify.get_user_playlists.await_count, 3)
        spotify.get_all_playlist_tracks.assert_not_awaited()

    async def test_all_playlists_at_the_cap_resolves(self) -> None:
        spotify = _paging_spotify(120)

        with patch.object(settings, "RECIPE_MAX_PLAYLISTS", 120):
            result = await resolve_recipe(_recipe("all_playlists"), spotify)

        self.assertEqual(spotify.get_all_playlist_tracks.await_count, 120)
        self.assertEqual(result.bucket_counts, [50])

    async def test_explicit_playlist_list_over_the_cap_raises(self) -> None:
        spotify = _paging_spotify(0)

        with (
            patch.object(settings, "RECIPE_MAX_PLAYLISTS", 2),
            self.assertRaises(RecipeSourceTooLargeError),
        ):
            await resolve_recipe(_recipe("playlists:a,b,c"), spotify)

        spotify.get_all_playlist_tracks.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
