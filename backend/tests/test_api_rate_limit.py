"""Tests for the per-user rate limits on the expensive endpoints.

Requests go through the real session seam: a tiny ``__test__/login`` route
establishes a session for a Spotify id, and the routes under test read it
through their normal auth dependencies. ``SpotifyService`` is replaced by a
mock, so no real HTTP runs. The limiter's clock is patched where a test
needs to move time.
"""

from __future__ import annotations

import unittest
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

from fastapi import FastAPI, Request
from fastapi.testclient import TestClient
from starlette.middleware.sessions import SessionMiddleware

from app.api import playlists as playlists_mod
from app.api import rate_limit as rate_limit_mod
from app.api import recipes as recipes_mod
from app.auth.session import establish_session
from app.config import settings
from app.services.recipes import ResolveResult


def _build_app() -> FastAPI:
    app = FastAPI()
    app.add_middleware(SessionMiddleware, secret_key="test-secret")
    app.include_router(playlists_mod.router, prefix="/api/playlists")
    app.include_router(recipes_mod.router, prefix="/api/recipes")

    @app.post("/__test__/login/{spotify_id}")
    async def _login(request: Request, spotify_id: str) -> dict[str, str]:
        establish_session(request, spotify_id=spotify_id, access_token="tok")
        return {"ok": spotify_id}

    @app.post("/__test__/token-only/{shape}")
    async def _token_only(request: Request, shape: str) -> dict[str, str]:
        # A session holding a token but no usable Spotify id, as a legacy
        # cookie could: the id key empty, or missing altogether.
        request.session["access_token"] = "tok"
        if shape == "empty":
            request.session["spotify_user_id"] = ""
        return {"ok": shape}

    return app


def _recipe(source: str = "liked") -> dict:
    return {"name": "r", "buckets": [{"source": source}]}


class _Clock:
    """A stand-in for ``time.monotonic`` that only moves when told."""

    def __init__(self) -> None:
        self.now = 1000.0

    def __call__(self) -> float:
        return self.now


class RateLimitApiTest(unittest.TestCase):
    def setUp(self) -> None:
        self.app = _build_app()
        self.spotify = MagicMock()
        self.spotify.add_to_queue = AsyncMock()
        self.spotify.get_all_playlist_tracks = AsyncMock(return_value=[])
        self.spotify.get_playlist_tracks = AsyncMock(return_value=[])
        self.spotify.get_audio_features = AsyncMock(return_value={})
        self.spotify.play_uris = AsyncMock()

        cls = MagicMock(return_value=self.spotify)
        for target in (playlists_mod, recipes_mod):
            patcher = patch.object(target, "SpotifyService", cls)
            patcher.start()
            self.addCleanup(patcher.stop)

    def _client(self, spotify_id: str | None = "alice") -> TestClient:
        client = TestClient(self.app)
        client.__enter__()
        self.addCleanup(client.__exit__, None, None, None)
        if spotify_id is not None:
            client.post(f"/__test__/login/{spotify_id}")
        return client

    def _queue(self, client: TestClient):
        return client.post(
            "/api/playlists/p1/queue", json={"uris": ["spotify:track:a"]}
        )

    # ----- under / over the limit -----------------------------------------

    def test_requests_under_the_limit_succeed(self) -> None:
        client = self._client()

        with patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 3):
            statuses = [self._queue(client).status_code for _ in range(3)]

        self.assertEqual(statuses, [200, 200, 200])
        self.assertEqual(self.spotify.add_to_queue.await_count, 3)

    def test_request_over_the_limit_is_429_with_retry_after(self) -> None:
        client = self._client()
        clock = _Clock()

        with (
            patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 3),
            patch.object(settings, "RATE_LIMIT_WINDOW_SEC", 60),
            patch.object(rate_limit_mod, "monotonic", clock),
        ):
            for _ in range(3):
                self._queue(client)
            clock.now += 10
            resp = self._queue(client)

        self.assertEqual(resp.status_code, 429)
        # The oldest request ages out 50 s from now.
        self.assertEqual(resp.headers["Retry-After"], "50")
        self.assertIn("50 seconds", resp.json()["detail"])
        # The refused request did no upstream work.
        self.assertEqual(self.spotify.add_to_queue.await_count, 3)

    def test_window_expiry_allows_requests_again(self) -> None:
        client = self._client()
        clock = _Clock()

        with (
            patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 1),
            patch.object(settings, "RATE_LIMIT_WINDOW_SEC", 60),
            patch.object(rate_limit_mod, "monotonic", clock),
        ):
            first = self._queue(client)
            clock.now += 59.5
            refused = self._queue(client)
            clock.now += 0.5
            again = self._queue(client)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(refused.status_code, 429)
        self.assertEqual(refused.headers["Retry-After"], "1")
        self.assertEqual(again.status_code, 200)

    def test_limits_are_per_user(self) -> None:
        alice = self._client("alice")
        bob = self._client("bob")

        with patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 2):
            self._queue(alice)
            self._queue(alice)
            alice_over = self._queue(alice)
            bob_first = self._queue(bob)
            alice_still_over = self._queue(alice)

        self.assertEqual(alice_over.status_code, 429)
        self.assertEqual(bob_first.status_code, 200)
        self.assertEqual(alice_still_over.status_code, 429)

    def test_zero_limit_turns_the_check_off(self) -> None:
        client = self._client()

        with patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 0):
            statuses = {self._queue(client).status_code for _ in range(25)}

        self.assertEqual(statuses, {200})

    def test_unauthenticated_requests_are_not_counted(self) -> None:
        anon = self._client(spotify_id=None)

        with patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 1):
            statuses = [self._queue(anon).status_code for _ in range(3)]

        # Refused by auth, never by the limiter, and nothing upstream ran.
        self.assertEqual(statuses, [401, 401, 401])
        self.spotify.add_to_queue.assert_not_awaited()

    def test_token_session_without_spotify_id_is_never_unlimited(self) -> None:
        for shape in ("empty", "missing"):
            with self.subTest(shape=shape):
                self.spotify.add_to_queue.reset_mock()
                client = self._client(spotify_id=None)
                client.post(f"/__test__/token-only/{shape}")

                with patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 1):
                    statuses = [self._queue(client).status_code for _ in range(4)]

                # It cannot be attributed to a user, so it is refused rather
                # than served without a limit.
                self.assertEqual(statuses, [401, 401, 401, 401])
                self.spotify.add_to_queue.assert_not_awaited()

    # ----- which routes are limited ---------------------------------------

    def test_full_track_listing_is_limited_but_paged_listing_is_not(self) -> None:
        client = self._client()

        with patch.object(settings, "RATE_LIMIT_PLAYLIST_TRACKS_ALL", 1):
            all_first = client.get("/api/playlists/p1/tracks?all=true")
            all_second = client.get("/api/playlists/p1/tracks?all=true")
            paged = [
                client.get("/api/playlists/p1/tracks").status_code for _ in range(3)
            ]

        self.assertEqual(all_first.status_code, 200)
        self.assertEqual(all_second.status_code, 429)
        self.assertIn("Retry-After", all_second.headers)
        self.assertEqual(paged, [200, 200, 200])

    def test_refused_full_listing_never_reads_the_token(self) -> None:
        # Reading the token can refresh it upstream, so a refused request
        # must not get that far.
        client = self._client()
        require_token = AsyncMock(return_value="tok")

        with (
            patch.object(settings, "RATE_LIMIT_PLAYLIST_TRACKS_ALL", 1),
            patch.object(playlists_mod, "_require_token", require_token),
        ):
            client.get("/api/playlists/p1/tracks?all=true")
            refused = client.get("/api/playlists/p1/tracks?all=true")

        self.assertEqual(refused.status_code, 429)
        self.assertEqual(require_token.await_count, 1)

    def test_hydrate_is_limited(self) -> None:
        client = self._client()
        body = {"track_ids": ["t1"], "sources": ["audio_features"]}

        with patch.object(settings, "RATE_LIMIT_PLAYLIST_HYDRATE", 1):
            first = client.post("/api/playlists/p1/hydrate", json=body)
            second = client.post("/api/playlists/p1/hydrate", json=body)

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 429)

    def test_recipe_routes_share_one_budget(self) -> None:
        client = self._client()
        result = ResolveResult(tracks=[], bucket_counts=[0])
        resolve = AsyncMock(return_value=result)

        with (
            patch.object(settings, "RATE_LIMIT_RECIPE_RESOLVE", 2),
            patch.object(recipes_mod, "resolve_recipe", resolve),
        ):
            first = client.post("/api/recipes/resolve", json=_recipe())
            # Zero tracks is a 400, but it still spent budget.
            second = client.post("/api/recipes/play-adhoc", json=_recipe())
            third = client.post("/api/recipes/resolve", json=_recipe())

        self.assertEqual(first.status_code, 200)
        self.assertEqual(second.status_code, 400)
        self.assertEqual(third.status_code, 429)
        self.assertEqual(resolve.await_count, 2)

    def test_every_recipe_route_draws_on_the_shared_budget(self) -> None:
        # (method path, JSON body) for each of the five recipe routes.
        routes = {
            "resolve": ("/api/recipes/resolve", _recipe()),
            "resolve_saved": ("/api/recipes/r1/resolve", None),
            "play": ("/api/recipes/r1/play", {}),
            "play_adhoc": ("/api/recipes/play-adhoc", _recipe()),
            "materialize": ("/api/recipes/r1/materialize", {}),
        }
        result = ResolveResult(tracks=[], bucket_counts=[0])

        for target, (path, body) in routes.items():
            # Spend the one-request budget on a different route, then expect
            # the target to be refused before its handler runs.
            spender = "play_adhoc" if target == "resolve" else "resolve"
            spend_path, spend_body = routes[spender]

            with self.subTest(target=target):
                rate_limit_mod.reset()
                client = self._client()

                with (
                    patch.object(settings, "RATE_LIMIT_RECIPE_RESOLVE", 1),
                    patch.object(
                        recipes_mod, "resolve_recipe", AsyncMock(return_value=result)
                    ),
                    patch.object(
                        recipes_mod,
                        "_load_recipe_payload",
                        AsyncMock(return_value=_recipe()),
                    ),
                ):
                    spent = client.post(spend_path, json=spend_body)
                    resp = client.post(path, json=body)

                self.assertNotEqual(spent.status_code, 429)
                self.assertEqual(resp.status_code, 429)
                self.assertIn("Retry-After", resp.headers)

    def test_buckets_are_independent(self) -> None:
        client = self._client()
        body = {"track_ids": ["t1"], "sources": ["audio_features"]}

        with (
            patch.object(settings, "RATE_LIMIT_PLAYLIST_QUEUE", 1),
            patch.object(settings, "RATE_LIMIT_PLAYLIST_HYDRATE", 1),
        ):
            queued = self._queue(client)
            hydrated = client.post("/api/playlists/p1/hydrate", json=body)
            queue_again = self._queue(client)

        self.assertEqual(queued.status_code, 200)
        self.assertEqual(hydrated.status_code, 200)
        self.assertEqual(queue_again.status_code, 429)

    # ----- the all_playlists cap, end to end ------------------------------

    def test_recipe_over_the_playlist_cap_is_422(self) -> None:
        client = self._client()
        playlists = [SimpleNamespace(id=f"p{i}") for i in range(3)]
        self.spotify.get_user_playlists = AsyncMock(return_value=playlists)

        with patch.object(settings, "RECIPE_MAX_PLAYLISTS", 2):
            resp = client.post("/api/recipes/resolve", json=_recipe("all_playlists"))

        self.assertEqual(resp.status_code, 422)
        self.assertIn("more than 2 playlists", resp.json()["detail"])
        # Refused before any playlist's tracks were fetched.
        self.spotify.get_all_playlist_tracks.assert_not_awaited()


if __name__ == "__main__":
    unittest.main()
