"""Tests for ``app.services.recipes.resolve_recipe`` source loading.

``SpotifyService`` is replaced by a ``MagicMock`` whose async methods are
``AsyncMock``s, so no real HTTP runs.
"""

from __future__ import annotations

import unittest
from unittest.mock import AsyncMock, MagicMock

from app.services.recipes import Bucket, Recipe, resolve_recipe


def _recipe(source: str) -> Recipe:
    return Recipe(name="r", buckets=[Bucket(source=source)])


class ResolveSourceErrorTest(unittest.IsolatedAsyncioTestCase):
    async def test_failed_source_warning_hides_exception_text(self) -> None:
        leaked = "https://api.spotify.com/v1/playlists/p1/tracks?offset=0"
        spotify = MagicMock()
        spotify.get_all_playlist_tracks = AsyncMock(side_effect=RuntimeError(leaked))

        result = await resolve_recipe(_recipe("playlist:p1"), spotify)

        self.assertEqual(result.tracks, [])
        self.assertEqual(result.warnings, ["Bucket 1: failed to load source"])
        self.assertNotIn(leaked, " ".join(result.warnings))


if __name__ == "__main__":
    unittest.main()
